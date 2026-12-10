# -*- coding: utf-8 -*-
"""Core service layer for the MCP edition.

Everything here is importable and callable directly. There is no HTTP server,
no web UI and no dependency on the original ppt-training-video-quiz folder.
"""
import base64
import hashlib
import json
import os
import queue
import re
import subprocess
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Optional

from . import (artifact_sink, config, contract, llm, ppt_parser, presentation,
               progress, quiz_engine, scheduler, story_engine)

TASK_QUEUE: "queue.Queue[tuple[str, str]]" = queue.Queue()
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_WORKER_LOCK = threading.Lock()
_WORKER_STARTED = False
_IDEMPOTENCY_LOCK = threading.Lock()
_MAX_UPLOAD_BYTES = 40 * 1024 * 1024
_MAX_BASE64_BYTES = 20 * 1024 * 1024
_MAX_IDEMPOTENCY_KEY = 128


class ToolError(ValueError):
    """Structured, caller-correctable error raised by the service layer.

    ``code`` is a stable machine identifier, ``retryable`` tells the agent
    whether repeating the exact same call can ever succeed.
    """

    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = bool(retryable)


# ------------------------------------------------------------------ helpers

def _scope(scope=None) -> str:
    try:
        return config.normalize_scope(scope)
    except ValueError as exc:
        raise ToolError("INVALID_ARGUMENT", str(exc), False) from exc


def tasks_dir(scope=None) -> Path:
    return config.scope_dir(config.TASKS_DIR, scope)


def storage_dir(scope=None) -> Path:
    return config.scope_dir(config.STORAGE, scope)


def uploads_dir(scope=None) -> Path:
    return config.scope_dir(config.UPLOADS, scope)


def recover_stale_tasks(now=None, threshold=None, scope=None):
    """Mark only genuinely orphaned tasks as interrupted.

    Multiple MCP client sessions can start separate server processes against
    the same host directories. A newly started process must not clobber a task
    that another process is actively running, so recent tasks are left alone.
    """
    now = time.time() if now is None else float(now)
    threshold = config.stale_task_seconds() if threshold is None else float(threshold)
    recover_scope = scope if scope is not None else os.environ.get(
        "PPTVS_RECOVER_SCOPE", ""
    ).strip()
    interrupted = []
    for path in config.TASKS_DIR.rglob("*.json"):
        try:
            meta = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if recover_scope and config.scope_of_meta(meta) != recover_scope:
            continue
        if meta.get("state") not in ("queued", "running"):
            continue
        stamp = float(meta.get("updated_at") or meta.get("created_at") or 0)
        if now - stamp < threshold:
            continue
        meta["state"] = "interrupted"
        meta["stage"] = "已中断（服务重启）"
        save_meta(meta)
        task_scope = config.scope_of_meta(meta)
        write_log(
            meta.get("id", path.stem),
            "任务因服务重启被标记为中断",
            scope=task_scope,
        )
        interrupted.append(meta.get("id", path.stem))
    return interrupted


def ensure_worker():
    """Recover stale tasks and start the tier-aware worker pool exactly once."""
    global _WORKER_STARTED
    with _WORKER_LOCK:
        if _WORKER_STARTED:
            return
        recover_stale_tasks()
        scheduler.start_workers(_worker_loop, TASK_QUEUE)
        _WORKER_STARTED = True


def meta_path(task_id: str, scope=None) -> Path:
    return tasks_dir(scope) / (task_id + ".json")


def log_path(task_id: str, scope=None) -> Path:
    return tasks_dir(scope) / (task_id + ".log")


def load_meta(task_id: str, scope=None) -> Optional[dict]:
    if not UUID_RE.match(task_id or ""):
        return None
    wanted = _scope(scope)
    path = meta_path(task_id, wanted)
    if not path.exists():
        return None
    try:
        meta = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    if config.scope_of_meta(meta) != wanted:
        return None
    return meta


def save_meta(meta: dict):
    meta["updated_at"] = time.time()
    path = meta_path(meta["id"], config.scope_of_meta(meta))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _refresh_progress(meta)


def _refresh_progress(meta: dict):
    """Keep the self-refreshing progress page in sync with task state."""
    try:
        progress.write_progress(meta)
    except Exception:
        pass


def write_log(task_id: str, text: str, scope=None):
    path = log_path(task_id, scope)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(time.strftime("[%H:%M:%S] ") + str(text) + "\n")
    meta = load_meta(task_id, scope)
    if meta:
        _refresh_progress(meta)


def tail_log(task_id: str, lines: int = 30, scope=None) -> str:
    path = log_path(task_id, scope)
    if not path.exists():
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        return "\n".join(text.splitlines()[-lines:])
    except Exception:
        return ""


def point_text_for(analysis: dict, ids) -> str:
    points = (analysis or {}).get("key_points") or []
    lookup = {int(p.get("id", 0)): p.get("text", "") for p in points if isinstance(p, dict)}
    return "\n".join(
        "- %s" % lookup.get(int(i), "")
        for i in (ids or [])
        if str(i).isdigit() and int(i) in lookup
    )


def bundle_zip(task_dir: Path, stories, title: str) -> Path:
    zpath = task_dir / "presentation_bundle.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        html_file = task_dir / "presentation.html"
        if html_file.exists():
            zf.write(html_file, "presentation.html")
        for story in stories:
            name = story.get("video_file", "")
            target = task_dir / name
            if name and target.exists():
                zf.write(target, name)
        zf.writestr(
            "使用说明.txt",
            "解压后双击 presentation.html 即可翻页演讲并答题。\n"
            "请保持所有 mp4 与 html 在同一目录。\n标题：%s\n" % title,
        )
    return zpath


# ------------------------------------------------------------------- health

def health(scope=None) -> dict:
    return {
        "ok": True,
        "scope": _scope(scope),
        "isolation": "scope-namespaced",
        "tier": config.llm_tier(),
        "global_parallel": config.global_parallel(),
        "tenant_parallel": config.tenant_parallel(),
        "min_call_interval": config.min_call_interval(),
        "transport": config.transport(),
        "public_url": config.public_url(),
        "artifact_sink": artifact_sink.status(),
        "scheduler": scheduler.status(),
        "edition": config.EDITION,
        "key_present": llm.credentials_ready(),
        "provider": llm.get_llm_provider().name,
        "image_provider": llm.get_image_provider().name,
        "python": config.PYTHON.exists(),
        "ffmpeg": config.ffmpeg_available(),
        "voice": config.VOICE,
        "quiz_defaults": {
            "enabled": config.QUIZ_ENABLED,
            "count": config.QUIZ_COUNT,
            "type": config.QUIZ_TYPE,
        },
        "analysis_contract": {
            "version": contract.VERSION,
            "agent_path": "start_generation(analysis_source='agent', ...)",
            "validate_tool": "validate_analysis",
            "strict_by_default": False,
        },
        "queued": TASK_QUEUE.qsize(),
        "sequential": config.llm_tier() == "free" and config.global_parallel() == 1,
    }


# -------------------------------------------------------------- PPT parsing

def _slides_from_upload(upload_id: str, scope=None):
    if not UUID_RE.match(upload_id or ""):
        raise ToolError("INVALID_ARGUMENT", "upload_id 格式无效：%s" % upload_id, False)
    wanted = _scope(scope)
    path = uploads_dir(wanted) / (upload_id + ".json")
    if not path.exists():
        raise ToolError("UPLOAD_NOT_FOUND", "上传记录不存在：%s" % upload_id, False)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ToolError("UPLOAD_UNREADABLE", "上传记录无法读取：%s" % exc, True) from exc
    if config.scope_of_meta(payload) != wanted:
        raise ToolError("UPLOAD_NOT_FOUND", "上传记录不存在：%s" % upload_id, False)
    slides = payload.get("slides")
    if not isinstance(slides, list) or not slides:
        raise ToolError("INVALID_FILE_FORMAT", "上传记录中没有幻灯片", False)
    return slides


def _store_upload(name: str, raw: bytes, scope=None):
    if not raw:
        raise ToolError("INVALID_FILE_FORMAT", "文件为空，不是有效的 .pptx", False)
    if len(raw) > _MAX_UPLOAD_BYTES:
        raise ToolError("FILE_TOO_LARGE", "文件超过 40MB 上限", False)
    wanted = _scope(scope)
    upload_id = str(uuid.uuid4())
    root = uploads_dir(wanted)
    root.mkdir(parents=True, exist_ok=True)
    path = root / (upload_id + ".pptx")
    path.write_bytes(raw)
    try:
        slides = ppt_parser.parse_pptx(path)
    except (zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        path.unlink(missing_ok=True)
        raise ToolError(
            "INVALID_FILE_FORMAT",
            "文件不是有效的 .pptx（zip 容器无法解析）：%s" % exc,
            False,
        ) from exc
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise ToolError(
            "PARSE_FAILED",
            "解析 PPT 失败：%s: %s" % (type(exc).__name__, str(exc)[:200]),
            False,
        ) from exc
    if not isinstance(slides, list) or not slides:
        path.unlink(missing_ok=True)
        raise ToolError("INVALID_FILE_FORMAT", "PPT 中没有可解析的幻灯片", False)
    (root / (upload_id + ".json")).write_text(
        json.dumps({"id": upload_id, "scope": wanted, "name": name, "slides": slides},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {"upload_id": upload_id, "scope": wanted, "name": name, "slides": slides}


def parse_ppt_base64(name: str, data: str, scope=None) -> dict:
    """Decode a base64 .pptx upload, parse it, and return an upload_id."""
    name = str(name or "")
    data = str(data or "")
    if not name.lower().endswith(".pptx") or not data:
        raise ToolError(
            "INVALID_ARGUMENT", "需要 .pptx 文件名和非空的 base64 内容", False
        )
    payload = data.split(",", 1)[-1]
    try:
        raw = base64.b64decode(payload, validate=True)
    except Exception as exc:
        raise ToolError(
            "INVALID_FILE_FORMAT",
            "base64 数据无法解码：%s" % exc,
            False,
        ) from exc
    return _store_upload(name, raw, scope=scope)


def parse_ppt_path(path: str, scope=None) -> dict:
    """Parse a local .pptx path into an upload record (stdio/local use).

    Reads are confined to the directories returned by config.allowed_path_roots().
    """
    source = Path(config.host_to_container(path)).expanduser()
    if not source.is_file():
        raise ToolError("FILE_NOT_FOUND", "文件不存在或不是文件：%s" % path, False)
    if not config.path_is_allowed(source, scope):
        raise ToolError(
            "PATH_NOT_ALLOWED",
            "路径不在允许读取的目录内；可用 PPTVS_ALLOWED_PATHS 配置白名单：%s" % path,
            False,
        )
    if not source.name.lower().endswith(".pptx"):
        raise ToolError(
            "INVALID_ARGUMENT", "仅支持 .pptx 文件：%s" % source.name, False
        )
    try:
        raw = source.read_bytes()
    except OSError as exc:
        raise ToolError(
            "IO_ERROR", "读取文件失败：%s" % exc, True
        ) from exc
    return _store_upload(source.name, raw, scope=scope)


# ------------------------------------------------------------------ analysis

def analyze(upload_id: Optional[str] = None, slides: Optional[list] = None,
            focus: str = "", scope=None) -> dict:
    """Analyze slides into key points and a self-consistent story chain."""
    if not slides and upload_id:
        slides = _slides_from_upload(upload_id, scope=scope)
    if not isinstance(slides, list) or not slides:
        raise ToolError("INVALID_ARGUMENT", "没有可分析的幻灯片，请先解析 PPT", False)
    return story_engine.analyze_slides(slides, str(focus or ""))


# --------------------------------------------------------------- generation

def _clean_stories(stories) -> list:
    if not isinstance(stories, list) or not stories:
        raise ToolError("INVALID_ARGUMENT", "没有可生成的故事", False)
    clean = []
    for item in stories:
        if not isinstance(item, dict) or not str(item.get("synopsis", "")).strip():
            continue
        clean.append({
            "title": str(item.get("title", "故事"))[:80],
            "synopsis": str(item.get("synopsis", ""))[:1000],
            "keywords": [
                str(k).strip() for k in (item.get("keywords") or [])
                if str(k).strip()
            ][:8],
            "point_ids": [
                int(i) for i in (item.get("point_ids") or [])
                if str(i).isdigit()
            ],
        })
    if not clean:
        raise ToolError("INVALID_ARGUMENT", "故事梗概为空", False)
    return clean


def _normalize_quiz_cfg(enabled, count, qtype) -> dict:
    qtype = str(qtype or config.QUIZ_TYPE).strip().lower()
    if qtype not in ("single", "multiple", "mixed"):
        qtype = config.QUIZ_TYPE
    try:
        count = int(count or config.QUIZ_COUNT)
    except (TypeError, ValueError):
        count = config.QUIZ_COUNT
    return {
        "enabled": bool(enabled),
        "count": max(1, min(30, count)),
        "type": qtype,
    }


def _task_id_for_key(key: str, scope=None, fingerprint: str = "") -> str:
    """Derive a stable UUID from an idempotency key (no key material persisted).

    Non-default scopes are prefixed so two users cannot collide on a key.
    The default scope keeps the original derivation for backward compatibility.
    The agent path mixes in a content fingerprint: the same key with different
    analysis/stories/quiz no longer collides on an existing task.
    """
    wanted = _scope(scope)
    value = key if wanted == config.DEFAULT_SCOPE else wanted + ":" + key
    if fingerprint:
        value += ":" + fingerprint
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "pptquiz-generation:" + value))


def validate_analysis(analysis, stories, quiz=None, slide_count: int = 0,
                      scope=None) -> dict:
    """Pre-flight check for agent-supplied analysis. No IO, no LLM, no queue."""
    wanted = _scope(scope)
    normalized, errors = contract.validate(analysis, stories, quiz, slide_count)
    return {
        "scope": wanted,
        "valid": not errors,
        "errors": errors,
        "normalized": normalized,
        "fingerprint": contract.fingerprint(
            normalized["analysis"], normalized["stories"], normalized.get("quiz")
        ) if not errors else "",
        "contract_version": contract.VERSION,
    }


def _agent_fallback(slides, quiz, slide_count, quiz_enabled, quiz_count,
                    quiz_type, focus, errors):
    """Rebuild analysis and quiz with the default LLM before queueing."""
    if not isinstance(slides, list) or not slides:
        raise ToolError(
            "FALLBACK_UNAVAILABLE",
            "agent 分析未通过校验且无法回退：请提供 slides 或 upload_id；"
            + "；".join(errors[:5]),
            False,
        )
    try:
        rebuilt = story_engine.analyze_slides(slides, str(focus or ""))
    except Exception as exc:
        raise ToolError("FALLBACK_FAILED", "默认分析回退失败：%s" % exc, True) from exc
    normalized, rebuild_errors = contract.validate(
        rebuilt, rebuilt.get("stories"), None, slide_count
    )
    if rebuild_errors:
        raise ToolError(
            "FALLBACK_INVALID",
            "默认分析结果也未通过契约校验：" + "；".join(rebuild_errors[:6]),
            True,
        )
    rebuilt_quiz = None
    # A fallback must finish *before* queueing, including quiz generation.
    # Never reuse any part of the agent payload that just failed validation.
    if quiz_enabled:
        try:
            rebuilt_quiz = quiz_engine.generate_quiz(
                normalized["analysis"], quiz_count, quiz_type, slide_count
            )
        except Exception as exc:
            raise ToolError("FALLBACK_FAILED", "默认出题回退失败：%s" % exc, True) from exc
    return normalized, rebuilt_quiz


def start_generation(
    stories: list,
    analysis: Optional[dict] = None,
    title: str = "PPT 视频演讲",
    aspect: str = "16:9",
    slide_count: int = 0,
    quiz_enabled: bool = True,
    quiz_count: int = 6,
    quiz_type: str = "mixed",
    idempotency_key: Optional[str] = None,
    scope=None,
    quiz: Optional[dict] = None,
    analysis_source: str = "legacy",
    on_invalid: str = "reject",
    slides: Optional[list] = None,
    upload_id: Optional[str] = None,
    focus: str = "",
    analysis_model: str = "",
    language: str = "zh",
    video_ratio: float = 0.0,
) -> dict:
    """Queue a generation task and return {"task_id": id, "idempotent": bool}.

    Legacy path (default) is byte-for-byte compatible with earlier callers.
    Agent path (``analysis_source="agent"``) validates analysis/stories/quiz
    before queueing; invalid input is rejected, or rebuilt by the default LLM
    *before* the task enters the queue so no half-finished video is possible.
    """
    wanted = _scope(scope)
    source = str(analysis_source or "legacy").strip().lower()
    if source not in ("legacy", "agent"):
        raise ToolError("INVALID_ARGUMENT", "analysis_source 只能是 legacy 或 agent", False)
    invalid_action = str(on_invalid or "reject").strip().lower()
    if invalid_action not in ("reject", "fallback"):
        raise ToolError("INVALID_ARGUMENT", "on_invalid 只能是 reject 或 fallback", False)

    fingerprint = ""
    model_name = ""
    agent_quiz = None
    if source == "agent":
        normalized, errors = contract.validate(analysis, stories, quiz, slide_count)
        if errors:
            if invalid_action == "reject":
                raise ToolError(
                    "INVALID_ARGUMENT",
                    "agent 结构化分析未通过契约校验：" + "；".join(errors[:8]),
                    False,
                )
            if upload_id and not slides:
                slides = _slides_from_upload(upload_id, scope=wanted)
            normalized, agent_quiz = _agent_fallback(
                slides, quiz, slide_count, quiz_enabled,
                _normalize_quiz_cfg(quiz_enabled, quiz_count, quiz_type)["count"],
                quiz_type, focus, errors,
            )
            source = "llm_fallback"
        clean = normalized["stories"]
        stored_analysis = normalized["analysis"]
        agent_quiz = agent_quiz or normalized.get("quiz")
        fingerprint = contract.fingerprint(stored_analysis, clean, agent_quiz)
        default_model = "agent-main" if source == "agent" else "default-llm"
        model_name = str(analysis_model or stored_analysis.get("model") or default_model)
        stored_analysis["source"] = source
        stored_analysis["model"] = model_name
        stored_analysis["input_fingerprint"] = fingerprint
    else:
        clean = _clean_stories(stories)
        stored_analysis = analysis if isinstance(analysis, dict) else {}

    if aspect not in ("16:9", "9:16", "1:1"):
        aspect = "16:9"
    with _IDEMPOTENCY_LOCK:
        if idempotency_key is not None:
            key = str(idempotency_key).strip()
            if not key:
                raise ToolError("INVALID_ARGUMENT", "idempotency_key 不能为空字符串", False)
            if len(key) > _MAX_IDEMPOTENCY_KEY:
                raise ToolError(
                    "INVALID_ARGUMENT",
                    "idempotency_key 超过 %d 字符" % _MAX_IDEMPOTENCY_KEY,
                    False,
                )
            task_id = _task_id_for_key(key, wanted, fingerprint)
            if load_meta(task_id, wanted) is not None:
                return {
                    "task_id": task_id,
                    "scope": wanted,
                    "idempotent": True,
                    "progress_html_path": config.container_to_host(
                        progress.path_for(task_id, wanted)
                    ),
                }
        else:
            task_id = str(uuid.uuid4())
        meta = {
            "id": task_id,
            "scope": wanted,
            "title": str(title or "PPT 视频演讲").strip()[:80] or "PPT 视频演讲",
            "language": "en" if str(language or "").lower().startswith("en") else "zh",
            "aspect": aspect,
            "slide_count": max(0, int(slide_count or 0)),
            "analysis": stored_analysis,
            "stories": clean,
            "analysis_source": source,
            "analysis_model": model_name,
            "input_fingerprint": fingerprint,
            "quiz": _normalize_quiz_cfg(quiz_enabled, quiz_count, quiz_type),
            "video_ratio": max(0.0, min(1.0, float(video_ratio or 0))),
            "state": "queued",
            "stage": "排队中",
            "story_index": 0,
            "created_at": time.time(),
        }
        if agent_quiz is not None:
            meta["quiz_result"] = agent_quiz
            meta["quiz_source"] = "agent" if source == "agent" else "llm_fallback"
        save_meta(meta)
        ensure_worker()
        TASK_QUEUE.put((task_id, wanted))
        return {
            "task_id": task_id,
            "scope": wanted,
            "idempotent": False,
            "analysis_source": source,
            "input_fingerprint": fingerprint,
            "progress_html_path": config.container_to_host(
                progress.path_for(task_id, wanted)
            ),
        }


def _worker_loop(task_id: str, scope: str):
    try:
        _run_task(task_id, scope)
    except Exception as exc:
        meta = load_meta(task_id, scope)
        if meta:
            meta["state"] = "failed"
            meta["error"] = "worker: %s" % str(exc)[:300]
            save_meta(meta)


def _run_task(task_id: str, scope=None):
    wanted = _scope(scope)
    meta = load_meta(task_id, wanted)
    if not meta:
        return

    def _log(text):
        write_log(task_id, text, scope=wanted)

    meta["state"] = "running"
    meta["stage"] = "准备中"
    save_meta(meta)
    _log("任务开始，故事数 %d（脚本与视频严格逐个串行）" % len(meta.get("stories") or []))
    llm.usage_reset()
    task_usage = {"chat": {}, "images": 0, "videos": 0}

    task_dir = storage_dir(wanted) / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    stories = meta.get("stories") or []
    analysis = meta.get("analysis") or {}
    language = meta.get("language", "zh")
    aspect = meta.get("aspect", "16:9")
    size = {"16:9": "1440x720", "9:16": "720x1280", "1:1": "1024x1024"}.get(aspect, "1440x720")
    key = config.get_key()
    env = os.environ.copy()
    if key:
        env["ZHIPU_API_KEY"] = key

    try:
        for index, story in enumerate(stories, 1):
            meta["story_index"] = index
            meta["stage"] = "故事 %d/%d：生成口播脚本" % (index, len(stories))
            save_meta(meta)
            _log("故事 %d/%d [%s] 生成脚本" % (
                index, len(stories), story.get("title", "")))
            script_data = story_engine.write_story_script(
                story, analysis, point_text_for(analysis, story.get("point_ids")),
                language=language,
            )
            story.update(script_data)
            save_meta(meta)

            meta["stage"] = "故事 %d/%d：生成视频" % (index, len(stories))
            save_meta(meta)
            out = task_dir / ("story_%02d.mp4" % index)
            cmd = [
                str(config.PYTHON), str(config.SCENE_ENGINE),
                "--task-id", task_id,
                "--story-index", str(index),
                "--script", story["script"],
                "--terms", story.get("terms", ""),
                "--aspect", aspect,
                "--size", size,
                "--out", str(out),
                "--ffmpeg", str(config.ffmpeg_path()),
                "--language", language,
                "--voice", config.voice_for(language),
                "--video-ratio", str(meta.get("video_ratio", 0)),
            ]
            with log_path(task_id, wanted).open("a", encoding="utf-8") as handle:
                handle.write("----- scene engine story %d -----\n" % index)
                handle.flush()
                proc = subprocess.Popen(
                    cmd, stdout=handle, stderr=subprocess.STDOUT,
                    env=env, cwd=str(config.ROOT)
                )
                rc = proc.wait()
            if rc != 0 or not out.exists():
                raise RuntimeError("故事 %d 视频生成失败，退出码 %d" % (index, rc))
            story["video_file"] = out.name
            story_usage = llm.read_usage_snapshot(
                out.parent / "usage.json") or {}
            llm.merge_usage(task_usage, story_usage)
            save_meta(meta)
            _log("故事 %d/%d 视频完成：%s" % (index, len(stories), out.name))

        quiz_cfg = meta.get("quiz") or {}
        provided_quiz = meta.get("quiz_result") if meta.get("quiz_source") else None
        if isinstance(provided_quiz, dict) and provided_quiz.get("questions"):
            meta["stage"] = "使用入队前已校验的考核题"
            save_meta(meta)
            _log("使用 %s 提供的考核题：%d 题（入队前已校验，跳过 LLM 出题）" % (
                meta.get("quiz_source"),
                provided_quiz.get("count") or len(provided_quiz["questions"]),
            ))
        elif quiz_cfg.get("enabled", config.QUIZ_ENABLED):
            meta["stage"] = "生成考核题目（串行 LLM）"
            save_meta(meta)
            quiz = quiz_engine.generate_quiz(
                analysis,
                quiz_cfg.get("count", config.QUIZ_COUNT),
                quiz_cfg.get("type", config.QUIZ_TYPE),
                meta.get("slide_count", 0),
                language=language,
            )
            meta["quiz_result"] = quiz
            save_meta(meta)
            _log("考核题生成完成：%d 题（%s）" % (
                quiz.get("count", 0), quiz.get("source", "")))
        else:
            meta["quiz_result"] = {"questions": [], "source": "disabled", "count": 0}
            save_meta(meta)
            _log("考核评价已关闭，跳过出题")

        meta["stage"] = "合成演讲 HTML"
        save_meta(meta)
        html_file = presentation.build_presentation(meta, stories, task_dir)
        bundle_zip(task_dir, stories, meta.get("title", "PPT 视频演讲"))
        llm.merge_usage(task_usage, llm.usage_snapshot())
        meta["usage"] = task_usage
        meta["usage_report"] = llm.usage_report(task_usage)
        meta["presentation"] = html_file.name

        # Route 1 artifact sink: push to user-owned S3-compatible storage so
        # the hosting container stays stateless. Failure degrades to local.
        if artifact_sink.enabled():
            meta["stage"] = "上传产物到对象存储"
            save_meta(meta)
            try:
                uploaded = artifact_sink.upload_task(
                    task_dir, task_id, wanted, stories)
                if uploaded and not uploaded.get("error"):
                    meta["artifact_urls"] = uploaded
                    _log("产物已上传对象存储：%d 个文件（%s）" % (
                        len(uploaded.get("files") or {}),
                        uploaded.get("bucket", "")))
                    if uploaded.get("errors"):
                        _log("部分文件上传失败：%s" % uploaded["errors"])
                else:
                    _log("对象存储上传未完成：%s" % (uploaded or {}))
            except Exception as exc:  # noqa: BLE001 - never fail the task
                _log("对象存储上传异常，保留本地产物：%s" % exc)

        meta["state"] = "done"
        meta["stage"] = "已完成：%d 个故事视频" % len(stories)
        meta["story_index"] = len(stories)
        save_meta(meta)
        _log("任务完成：presentation.html + %d 个 mp4" % len(stories))
        _log(meta["usage_report"])
    except Exception as exc:
        llm.merge_usage(task_usage, llm.usage_snapshot())
        meta["usage"] = task_usage
        meta["usage_report"] = llm.usage_report(task_usage)
        meta["state"] = "failed"
        meta["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:300])
        meta["stage"] = "失败：" + meta["error"][:90]
        save_meta(meta)
        _log("任务失败：" + meta["error"])
        _log(meta["usage_report"])


# ------------------------------------------------------------ status / files

def progress_html(task_id: str, scope=None) -> dict:
    """Refresh and return the self-updating progress page for a task."""
    wanted = _scope(scope)
    meta = load_meta(task_id, wanted)
    if not meta:
        raise ToolError("TASK_NOT_FOUND", "任务不存在：%s" % task_id, False)
    return progress.write_progress(meta)


def get_status(task_id: str, scope=None) -> dict:
    """Return task state, stage, progress, quiz result, videos and log tail."""
    wanted = _scope(scope)
    meta = load_meta(task_id, wanted)
    if not meta:
        raise ToolError("TASK_NOT_FOUND", "任务不存在：%s" % task_id, False)
    task_dir = storage_dir(wanted) / task_id
    videos = []
    for story in meta.get("stories") or []:
        name = story.get("video_file", "")
        path = task_dir / name if name else None
        if path and path.exists():
            videos.append({
                "name": name,
                "title": story.get("title", ""),
                "size": path.stat().st_size,
            })
    return {
        "id": meta["id"],
        "scope": wanted,
        "state": meta.get("state"),
        "stage": meta.get("stage", ""),
        "error": meta.get("error", ""),
        "story_index": meta.get("story_index", 0),
        "story_total": len(meta.get("stories") or []),
        "slide_count": meta.get("slide_count", 0),
        "presentation": meta.get("presentation", ""),
        "artifact_urls": meta.get("artifact_urls") or {},
        "quiz": meta.get("quiz_result") or {},
        "videos": videos,
        "usage": meta.get("usage") or {},
        "usage_report": meta.get("usage_report", ""),
        "queued": TASK_QUEUE.qsize(),
        "created_at": meta.get("created_at", 0),
        "updated_at": meta.get("updated_at", 0),
        "log": tail_log(task_id, scope=wanted),
    }


def list_tasks(scope=None) -> dict:
    """List known tasks of one scope, newest first."""
    wanted = _scope(scope)
    items = []
    for path in sorted(tasks_dir(wanted).glob("*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            meta = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if config.scope_of_meta(meta) != wanted:
            continue
        items.append({
            "id": meta.get("id", path.stem),
            "title": meta.get("title", ""),
            "state": meta.get("state", ""),
            "stage": meta.get("stage", ""),
            "story_count": len(meta.get("stories") or []),
            "created_at": meta.get("created_at", 0),
        })
    return {"scope": wanted, "tasks": items, "queued": TASK_QUEUE.qsize()}


def list_artifacts(state: Optional[str] = None, scope=None) -> dict:
    """List artifacts of one scope with host paths for preview/download.

    Unlike list_tasks (metadata only), this scans the actual storage directory,
    so it answers "which generated files exist and where do I open them".
    Optional state filter: done | failed | interrupted | queued | running.
    """
    wanted = _scope(scope)
    state_filter = (state or "").strip().lower() or None
    tasks = []
    for path in sorted(tasks_dir(wanted).glob("*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            meta = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if config.scope_of_meta(meta) != wanted:
            continue
        task_state = meta.get("state", "")
        if state_filter and task_state != state_filter:
            continue
        task_id = meta.get("id", path.stem)
        task_dir = storage_dir(wanted) / task_id
        artifacts = []
        if task_dir.is_dir():
            for f in sorted(task_dir.rglob("*")):
                if not f.is_file():
                    continue
                artifacts.append({
                    "name": f.name,
                    "size": f.stat().st_size,
                    "path": str(f),
                    "host_path": config.container_to_host(f),
                })
        log_file = log_path(task_id, wanted)
        if log_file.exists():
            artifacts.append({
                "name": log_file.name,
                "size": log_file.stat().st_size,
                "path": str(log_file),
                "host_path": config.container_to_host(log_file),
            })
        tasks.append({
            "id": task_id,
            "title": meta.get("title", ""),
            "state": task_state,
            "created_at": meta.get("created_at", 0),
            "artifact_count": len(artifacts),
            "artifacts": artifacts,
        })
    return {
        "scope": wanted,
        "tasks": tasks,
        "total_artifacts": sum(t["artifact_count"] for t in tasks),
        "host_storage": config.HOST_STORAGE,
    }


def get_artifact(task_id: str, kind: str = "zip", as_base64: bool = False,
                 scope=None) -> dict:
    """Locate a generated artifact. kind: zip|html|quiz|meta|log|mp4|mp4:1."""
    wanted = _scope(scope)
    meta = load_meta(task_id, wanted)
    if not meta:
        raise ToolError("TASK_NOT_FOUND", "任务不存在：%s" % task_id, False)
    task_dir = storage_dir(wanted) / task_id
    kind = (kind or "zip").lower()
    mime = "application/octet-stream"

    if kind == "zip":
        path = task_dir / "presentation_bundle.zip"
        mime = "application/zip"
    elif kind == "html":
        name = meta.get("presentation") or "presentation.html"
        path = task_dir / name
        mime = "text/html; charset=utf-8"
    elif kind == "quiz":
        path = meta_path(task_id, wanted)
        mime = "application/json"
    elif kind == "meta":
        path = meta_path(task_id, wanted)
        mime = "application/json"
    elif kind == "log":
        path = log_path(task_id, wanted)
        mime = "text/plain; charset=utf-8"
    elif kind.startswith("mp4"):
        index = 1
        if ":" in kind:
            try:
                index = int(kind.split(":", 1)[1])
            except ValueError as exc:
                raise ToolError("INVALID_ARGUMENT", "mp4 索引无效", False) from exc
        name = "story_%02d.mp4" % index
        path = task_dir / name
        mime = "video/mp4"
    else:
        raise ToolError("INVALID_ARGUMENT", "未知产物类型：%s" % kind, False)

    if not path.exists():
        raise ToolError("ARTIFACT_NOT_FOUND", "产物不存在：%s" % path.name, False)

    result = {
        "task_id": task_id,
        "scope": wanted,
        "kind": kind,
        "path": str(path),
        "host_path": config.container_to_host(path),
        "url": config.artifact_url(task_id, kind, wanted),
        "size": path.stat().st_size,
        "mime": mime,
    }
    if as_base64:
        if path.stat().st_size > _MAX_BASE64_BYTES:
            raise ToolError(
                "ARTIFACT_TOO_LARGE",
                "文件超过 20MB，未转成 base64；请使用 path 读取",
                False,
            )
        result["content_base64"] = base64.b64encode(path.read_bytes()).decode("ascii")
    return result


def get_quiz(task_id: str, scope=None) -> dict:
    """Return the generated quiz (questions, answers, explanations)."""
    wanted = _scope(scope)
    meta = load_meta(task_id, wanted)
    if not meta:
        raise ToolError("TASK_NOT_FOUND", "任务不存在：%s" % task_id, False)
    return meta.get("quiz_result") or {}


def wait_for_task(task_id: str, timeout: float = 120.0, interval: float = 2.0,
                  scope=None) -> dict:
    """Poll until the task reaches a terminal state or timeout (max 120s)."""
    timeout = max(0.0, min(300.0, float(timeout)))
    interval = max(0.5, min(10.0, float(interval)))
    deadline = time.time() + timeout
    while True:
        status = get_status(task_id, scope=scope)
        if status.get("state") in ("done", "failed", "interrupted"):
            return status
        if time.time() >= deadline:
            status["timed_out"] = True
            return status
        time.sleep(interval)
