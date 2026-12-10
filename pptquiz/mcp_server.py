# -*- coding: utf-8 -*-
"""MCP server for PPT Training Video + Assessment (service-layer edition).

Every tool returns a uniform envelope:
    {"ok": true,  "data": <payload>, "error": null}
    {"ok": false, "data": null, "error": {"code", "message", "retryable"}}

``retryable=false`` means the agent must change arguments (or configure a key)
before calling again; ``true`` means an identical call may succeed later.
"""
import argparse
import functools
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from mcp.server.fastmcp import FastMCP

from . import config, service, usage, widget

mcp = FastMCP(
    "ppt-training-video-quiz-mcp",
    instructions=(
        "第一步调用 usage_guide(scope, language='both')，一次拿到 locales.zh 与 locales.en 两份完整清单。"
        "把勾选表渲染成 widget 时同时内嵌这两份数据：首项 language 默认中文，用户勾 English 时由前端 JS "
        "立即重绘整张表（含 fixed 与流程），不要再调用工具；如果宿主不支持 widget，才用 "
        "usage_guide(scope, language='en') 重新取表。英文 prompt 用 ppt_quiz_workflow(language='en') 或 "
        "pptquiz://usage/en，用户选英文后你后续所有说明都用英文。"
        "每个可调项先勾行首小方框（item.checked，多项可同时勾）启用，再从 choices 里用单选勾 "
        "default（推荐）/系统 option/others 自填；未勾选项用 default，把选中 choice 的 value 映射到对应参数。"
        "fixed 行显示成预勾选且 disabled 的小方框，不可改。"
        "宿主支持时也可读取 ppt_quiz_workflow prompt 或 pptquiz://usage（中文）/ pptquiz://usage/en（英文）resource。"
        "把 PPT 转成带考核题的演讲视频。工具直接调用本地服务层，不依赖 HTTP 服务。"
        "每个工具统一返回 {ok, data, error}；error 含 code/message/retryable。"
        "生成是异步任务：先 start_generation 拿到 task_id，再用 get_task_status 或 "
        "wait_for_task 查看进度；最终产物用 get_artifact 获取。"
        "提交后立刻调用 progress_html(task_id) 拿到 host_path，并用宿主的产物预览能力"
        "（结果区 / 预览面板）打开这个 HTML，让用户实时看到步骤和进度；"
        "该页每 3 秒自动刷新，任务结束后再展示最终产物。"
        "对同一批内容重试用相同 idempotency_key，避免重复计费。"
        "每个工具都要传同一个 scope（用户/会话标识）：不同 scope 的任务、上传和产物互相不可见。"
        "免费档全局串行并强制调用间隔；付费档按配置并行，但每个 scope 有并发配额。"
        "结构化分析可交给 agent 主模型：parse_ppt_* 拿到逐页文本后自行产出 "
        "analysis/stories/quiz，用 validate_analysis 自检，再用 "
        "start_generation(analysis_source='agent') 提交。MCP 只保留确定性工作："
        "校验、出图、TTS、视频合成、HTML/zip、任务状态与产物找回。"
        "校验失败默认拒绝；on_invalid='fallback' 则在入队前用默认 LLM 重做。"
    ),
)


def envelope(func: Callable) -> Callable:
    """Wrap a tool so all outcomes share one response shape."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return {"ok": True, "data": func(*args, **kwargs), "error": None}
        except service.ToolError as exc:
            return {
                "ok": False,
                "data": None,
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "retryable": exc.retryable,
                },
            }
        except Exception as exc:
            return {
                "ok": False,
                "data": None,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "%s: %s" % (type(exc).__name__, str(exc)[:300]),
                    "retryable": False,
                },
            }
    return wrapper


def _configure_http(transport: str, host: str, port: int, path: str):
    """Apply HTTP runtime settings on the module-level FastMCP instance.

    FastMCP reads these fields when building the ASGI app inside ``run()``, so
    mutating settings here (before run) is enough; no second server object is
    created. DNS rebinding protection is relaxed only when the operator lists
    public hostnames, otherwise the SDK default (localhost only) is kept.
    """
    mcp.settings.host = host
    mcp.settings.port = port
    mcp.settings.streamable_http_path = path

    allowed_hosts = config.http_allowed_hosts()
    if not allowed_hosts:
        # In K8s the Ingress routes by hostname, and the client sends a public
        # Host header. Keep localhost defaults plus an explicit allowlist path;
        # if none configured, disable rebinding checks so the public URL works.
        mcp.settings.transport_security = None
        print(
            "[pptquiz] PPTVS_HTTP_ALLOWED_HOSTS 未设置：已关闭 DNS rebinding 防护，"
            "依赖 Ingress/网关做域名与来源控制。公网部署建议设置该变量。",
            file=sys.stderr,
        )
    else:
        from mcp.server.transport_security import TransportSecuritySettings
        hosts = list(allowed_hosts) + ["127.0.0.1:*", "localhost:*", "[::1]:*"]
        origins = ["https://" + h for h in allowed_hosts]
        origins += ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
        mcp.settings.transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=hosts,
            allowed_origins=origins,
        )

    url = config.public_url() or ("http://%s:%d%s" % (
        "localhost" if host in ("0.0.0.0", "::") else host, port, path
    ))
    print("[pptquiz] transport=streamable-http url=%s" % url, file=sys.stderr)


def _register_http_routes():
    """Read-only HTTP endpoints for K8s probes and artifact/progress access.

    Registered unconditionally but harmless in stdio mode (no ASGI server).
    In cloud mode the agent cannot open a container path, so these give the
    plugin/browser a URL. Any path outside storage/tasks is rejected; artifact
    kinds are resolved through the same allowlist as get_artifact.
    """
    from starlette.responses import JSONResponse, Response

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(request):
        return JSONResponse({
            "ok": True,
            "transport": config.transport(),
            "public_url": config.public_url(),
        })

    @mcp.custom_route("/files/{task_id}/{kind}", methods=["GET"])
    async def files(request):
        from . import progress
        task_id = request.path_params["task_id"]
        kind = request.path_params["kind"]
        scope = request.query_params.get("scope") or config.DEFAULT_SCOPE
        try:
            scope = config.normalize_scope(scope)
            if not all(c in "0123456789abcdefABCDEF-" for c in task_id):
                raise service.ToolError("INVALID_ARGUMENT", "非法 task_id", False)
            if kind == "progress":
                path = progress.path_for(task_id, scope)
                mime = "text/html; charset=utf-8"
            else:
                result = service.get_artifact(task_id, kind=kind, scope=scope)
                path = Path(result["path"])
                mime = result["mime"]
            resolved = path.resolve()
            roots = [config.scope_dir(config.STORAGE, scope).resolve(),
                     config.scope_dir(config.TASKS_DIR, scope).resolve()]
            if not any(resolved == root or root in resolved.parents for root in roots):
                raise service.ToolError("PATH_NOT_ALLOWED", "路径越界", False)
            if not resolved.is_file():
                raise service.ToolError("ARTIFACT_NOT_FOUND", "产物不存在", False)
            return Response(resolved.read_bytes(), media_type=mime)
        except service.ToolError as exc:
            return JSONResponse({"ok": False, "error": exc.code}, status_code=404)
        except Exception:
            return JSONResponse({"ok": False, "error": "INTERNAL_ERROR"}, status_code=500)


_register_http_routes()


def main(argv=None):
    """Run the MCP server.

    Default is stdio (local Docker / desktop clients). Use ``--transport
    streamable-http --host 0.0.0.0 --port 8000`` or PPTVS_TRANSPORT env to
    serve over HTTP for a K8s Ingress. Both modes expose the same tools.
    """
    parser = argparse.ArgumentParser(description="pptquiz MCP server")
    parser.add_argument("--transport", default=None,
                        choices=["stdio", "streamable-http"],
                        help="stdio (default, local) or streamable-http (cloud)")
    parser.add_argument("--host", default=None, help="HTTP bind host (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=None, help="HTTP port (default 8000)")
    parser.add_argument("--path", default=None, help="HTTP MCP path (default /mcp)")
    args = parser.parse_args(argv)

    transport = args.transport or config.transport()
    host = args.host or config.http_host()
    port = args.port if args.port is not None else config.http_port()
    path = args.path or config.http_path()

    service.ensure_worker()
    if transport == "streamable-http":
        _configure_http(transport, host, port, path)
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")


@mcp.tool()
@envelope
def usage_guide(scope: Optional[str] = None, language: str = "zh") -> dict[str, Any]:
    """第一步调用：返回勾选表（每项可勾 default/系统选项/others 自填）与固定能力。

    language='zh'（默认）中文；'en' 全英文；'both' 同时返回 locales.zh 与
    locales.en，供 widget 内嵌后在前端即时切换语言，无需再次调用工具。
    """
    if str(language or "").strip().lower() in ("both", "bilingual", "all"):
        return usage.guide_bundle(scope=scope)
    return usage.guide(scope=scope, language=language)


@mcp.tool()
@envelope
def checklist_widget_html(scope: Optional[str] = None) -> dict[str, Any]:
    """生成完整勾选表 widget HTML（内嵌中英两份文案，前端即时切换语言）。

    把返回的 data.html 原样传给 show_widget，不要自己重写 JS 或改用纯文本渲染；
    每行的 checkbox、choices 单选与 fixed 禁用框都已在 HTML 中实现。
    """
    return {"html": widget.checklist_html(scope=scope),
            "scope": scope or config.DEFAULT_SCOPE}


@mcp.prompt()
def ppt_quiz_workflow(language: str = "zh") -> str:
    """标准使用 prompt：可调项勾选表、MCP 固定项与执行顺序，供宿主直接取用。

    language='en' 时整段 prompt 为英文。
    """
    return usage.prompt_text(language=language)


@mcp.resource("pptquiz://usage")
def usage_manifest() -> str:
    """机器可读能力清单（中文）：可调项、固定项、默认值与推荐流程。"""
    return usage.resource_json(language="zh")


@mcp.resource("pptquiz://usage/en")
def usage_manifest_en() -> str:
    """机器可读能力清单（English）：same manifest rendered in English."""
    return usage.resource_json(language="en")


@mcp.tool()
@envelope
def health(scope: Optional[str] = None) -> dict[str, Any]:
    """检查健康状态、密钥、provider、隔离 namespace 与调度档位。"""
    return service.health(scope=scope)


@mcp.tool()
@envelope
def describe_paths(scope: Optional[str] = None) -> dict[str, Any]:
    """返回宿主/容器路径映射规则、scope 与档位配置，agent 据此决定怎么传文件。"""
    return service.config.describe_paths(scope=scope)


@mcp.tool()
@envelope
def parse_ppt_from_path(path: str, scope: Optional[str] = None) -> dict[str, Any]:
    """解析允许目录内的本机 .pptx，返回 upload_id 和逐页文本；上传记录归属于 scope。"""
    return service.parse_ppt_path(path, scope=scope)


@mcp.tool()
@envelope
def parse_ppt_base64(name: str, data: str, scope: Optional[str] = None) -> dict[str, Any]:
    """解析 base64 编码的 .pptx（可带 data URL 前缀），上传记录归属于 scope。"""
    return service.parse_ppt_base64(name, data, scope=scope)


@mcp.tool()
@envelope
def analyze_slides(
    upload_id: Optional[str] = None,
    slides: Optional[list[dict[str, Any]]] = None,
    focus: str = "",
    scope: Optional[str] = None,
) -> dict[str, Any]:
    """把幻灯片分析成 key_points 与故事链；upload_id 必须属于当前 scope。"""
    return service.analyze(upload_id=upload_id, slides=slides, focus=focus, scope=scope)


@mcp.tool()
@envelope
def validate_analysis(
    analysis: dict[str, Any],
    stories: list[dict[str, Any]],
    quiz: Optional[dict[str, Any]] = None,
    slide_count: int = 0,
    scope: Optional[str] = None,
) -> dict[str, Any]:
    """提交前自检 agent 产出的结构化分析：返回 valid/errors/normalized/fingerprint，不排队、不调 LLM。"""
    return service.validate_analysis(
        analysis=analysis, stories=stories, quiz=quiz,
        slide_count=slide_count, scope=scope,
    )


@mcp.tool()
@envelope
def start_generation(
    stories: list[dict[str, Any]],
    analysis: Optional[dict[str, Any]] = None,
    title: str = "PPT 视频演讲",
    aspect: str = "16:9",
    slide_count: int = 0,
    quiz_enabled: bool = True,
    quiz_count: int = 6,
    quiz_type: str = "mixed",
    idempotency_key: Optional[str] = None,
    scope: Optional[str] = None,
    quiz: Optional[dict[str, Any]] = None,
    analysis_source: str = "legacy",
    on_invalid: str = "reject",
    slides: Optional[list[dict[str, Any]]] = None,
    upload_id: Optional[str] = None,
    focus: str = "",
    analysis_model: str = "",
    language: str = "zh",
    video_ratio: float = 0.0,
) -> dict[str, Any]:
    """提交生成任务并返回 task_id。language='en' 时口播稿、TTS 语音、考题与 HTML 全为英文。

    video_ratio: 0-1 的句子比例升级为 CogVideoX 图生视频（其余保持静态图推近）。
    默认 0；勾选表拖动条通常选 0.15 ≈ 每故事 1 段。
    """
    return service.start_generation(
        stories=stories,
        analysis=analysis,
        title=title,
        aspect=aspect,
        slide_count=slide_count,
        quiz_enabled=quiz_enabled,
        quiz_count=quiz_count,
        quiz_type=quiz_type,
        idempotency_key=idempotency_key,
        scope=scope,
        quiz=quiz,
        analysis_source=analysis_source,
        on_invalid=on_invalid,
        slides=slides,
        upload_id=upload_id,
        focus=focus,
        analysis_model=analysis_model,
        language=language,
        video_ratio=video_ratio,
    )


@mcp.tool()
@envelope
def progress_html(task_id: str, scope: Optional[str] = None) -> dict[str, Any]:
    """生成并刷新任务实时进度页（每 3 秒自动刷新），返回宿主路径供结果区预览。"""
    return service.progress_html(task_id, scope=scope)


@mcp.tool()
@envelope
def get_task_status(task_id: str, scope: Optional[str] = None) -> dict[str, Any]:
    """查询任务状态、阶段、进度、日志尾部、视频列表和考核题；跨 scope 返回 TASK_NOT_FOUND。"""
    return service.get_status(task_id, scope=scope)


@mcp.tool()
@envelope
def list_tasks(scope: Optional[str] = None) -> dict[str, Any]:
    """只列出当前 scope 的任务，按创建时间倒序。"""
    return service.list_tasks(scope=scope)


@mcp.tool()
@envelope
def list_artifacts(state: Optional[str] = None, scope: Optional[str] = None) -> dict[str, Any]:
    """只列出当前 scope 的生成物及宿主路径，可按 state 过滤；用于找回历史产物。"""
    return service.list_artifacts(state=state, scope=scope)


@mcp.tool()
@envelope
def wait_for_task(
    task_id: str,
    timeout: float = 120.0,
    interval: float = 2.0,
    scope: Optional[str] = None,
) -> dict[str, Any]:
    """等待当前 scope 的任务进入终态或超时；timeout 上限 300 秒。"""
    return service.wait_for_task(task_id, timeout=timeout, interval=interval, scope=scope)


@mcp.tool()
@envelope
def get_quiz(task_id: str, scope: Optional[str] = None) -> dict[str, Any]:
    """返回当前 scope 任务的考核题（题目、选项、答案、解析）。"""
    return service.get_quiz(task_id, scope=scope)


@mcp.tool()
@envelope
def get_artifact(
    task_id: str,
    kind: str = "zip",
    as_base64: bool = False,
    scope: Optional[str] = None,
) -> dict[str, Any]:
    """定位当前 scope 的产物。kind: zip|html|quiz|meta|log|mp4|mp4:1；as_base64 仅适合小文件。"""
    return service.get_artifact(task_id, kind=kind, as_base64=as_base64, scope=scope)


if __name__ == "__main__":
    main()
