# -*- coding: utf-8 -*-
"""Self-refreshing progress page for a generation task.

The MCP server cannot command a host UI to open a panel. It generates a
self-contained HTML page (auto-refresh every 3s) and reports its host path;
the agent opens that path with the host's artifact preview capability.
"""
import html
import time

from . import config

STEPS = [
    ("parse", "解析 PPT", "逐页文本由 MCP 解析"),
    ("analyze", "结构化分析", "agent 主模型产出要点 / 故事 / 题目"),
    ("validate", "契约校验", "入队前 validate_analysis 自检"),
    ("queue", "任务入队", "start_generation 返回 task_id"),
    ("script", "逐故事脚本", ""),
    ("image", "出图", "按故事生成配图"),
    ("voice", "语音合成", "TTS 生成讲解音频"),
    ("video", "视频合成", "字幕 + 音频 + 画面合成 mp4"),
    ("quiz", "生成考核题", "legacy 路径由 LLM 出题；agent 路径跳过"),
    ("package", "HTML / zip 打包", "生成可离线演示页面"),
    ("done", "完成", "可下载与演示"),
]

_STAGE_HINTS = (
    ("解析", 0), ("分析", 1), ("校验", 2), ("入队", 3), ("排队", 3),
    ("脚本", 4), ("出图", 5), ("配图", 5), ("图像", 5),
    ("语音", 6), ("TTS", 6), ("配音", 6),
    ("合成", 7), ("视频", 7),
    ("出题", 8), ("考核", 8), ("题目", 8),
    ("HTML", 9), ("打包", 9), ("zip", 9), ("压缩", 9),
)


def _stage_index(stage):
    text = str(stage or "")
    for needle, index in _STAGE_HINTS:
        if needle in text:
            return index
    return None


def current_index(meta) -> int:
    """Index into STEPS for the current task state."""
    state = str((meta or {}).get("state", ""))
    stage = meta.get("stage", "")
    if state == "done":
        return len(STEPS) - 1
    if state in ("failed", "interrupted"):
        found = _stage_index(stage)
        return found if found is not None else 4
    if state == "queued":
        return 3
    found = _stage_index(stage)
    return found if found is not None else 4


def progress_percent(meta) -> int:
    total = len(STEPS) - 1
    index = current_index(meta)
    state = str((meta or {}).get("state", ""))
    if state == "done":
        return 100
    base = int(100 * index / total)
    if state == "running":
        story_index = int((meta or {}).get("story_index", 0) or 0)
        story_total = max(1, int((meta or {}).get("story_count", 0) or 0))
        if 4 <= index <= 7 and story_total > 0:
            base = int(100 * (4 + min(story_index, story_total) / story_total) / total)
    return min(99, base)


def _log_tail(task_id, scope, lines=12):
    path = config.scope_dir(config.TASKS_DIR, scope) / (task_id + ".log")
    if not path.exists():
        return "（暂无日志）"
    try:
        rows = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(rows[-lines:])
    except OSError:
        return "（日志读取失败）"


def render(meta, log_lines=12) -> str:
    """Render a complete, offline, self-refreshing progress page."""
    meta = meta or {}
    task_id = str(meta.get("id", ""))
    scope = config.scope_of_meta(meta)
    state = str(meta.get("state", ""))
    stage = str(meta.get("stage", "") or "")
    index = current_index(meta)
    percent = progress_percent(meta)
    story_index = int(meta.get("story_index", 0) or 0)
    story_total = int(meta.get("story_count", 0) or len(meta.get("stories") or []))
    updated = meta.get("updated_at", 0)
    stamp = time.strftime("%H:%M:%S", time.localtime(updated)) if updated else "-"

    rows = []
    for i, (_key, label, detail) in enumerate(STEPS):
        if state == "failed" and i == index:
            css, icon = "step failed", "!"
        elif state == "interrupted" and i == index:
            css, icon = "step failed", "!"
        elif i < index or state == "done":
            css, icon = "step done", "v"
        elif i == index:
            css, icon = "step active", ">"
        else:
            css, icon = "step pending", "-"
        note = detail
        if i == 7 and story_total:
            note = "第 %d / %d 个故事" % (min(story_index + 1, story_total), story_total)
        rows.append(
            '<li class="%s"><span class="icon">%s</span>'
            '<span class="label">%s</span><span class="note">%s</span></li>'
            % (css, icon, html.escape(label), html.escape(note))
        )

    badge = {
        "done": "完成", "running": "运行中", "queued": "排队中",
        "failed": "失败", "interrupted": "已中断",
    }.get(state, state or "未知")

    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="3">
<title>MCP 生成进度 · %s</title>
<style>
body{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;margin:0;padding:28px;background:#f7f8fa;color:#1f2329}
.wrap{max-width:820px;margin:0 auto}
h1{font-size:20px;margin:0 0 6px;font-weight:600}
.meta{font-size:12px;color:#6b7280;margin-bottom:18px;word-break:break-all}
.badge{display:inline-block;padding:2px 10px;border-radius:12px;background:#e8f0fe;color:#1a56db;font-size:12px;margin-left:8px}
.badge.done{background:#e6f7ee;color:#137333}.badge.failed{background:#fce8e6;color:#c5221f}
.bar{height:8px;background:#e5e7eb;border-radius:6px;overflow:hidden;margin:14px 0 20px}
.bar i{display:block;height:100%%;background:#1a73e8}
ol{list-style:none;padding:0;margin:0}
.step{display:flex;align-items:center;gap:10px;padding:8px 12px;margin-bottom:4px;border-radius:8px;background:#fff;border:1px solid #e5e7eb;font-size:13px}
.step .icon{width:20px;height:20px;border-radius:50%%;display:flex;align-items:center;justify-content:center;font-size:11px;background:#e5e7eb;color:#374151;flex:none}
.step .label{font-weight:500;min-width:120px}
.step .note{color:#6b7280;font-size:12px}
.step.done .icon{background:#e6f7ee;color:#137333}
.step.active{background:#e8f0fe;border-color:#1a73e8}
.step.active .icon{background:#1a73e8;color:#fff}
.step.failed{background:#fce8e6;border-color:#c5221f}
.step.failed .icon{background:#c5221f;color:#fff}
pre{background:#111827;color:#e5e7eb;padding:12px;border-radius:8px;font-size:11px;line-height:1.5;overflow:auto;max-height:220px}
.foot{margin-top:16px;font-size:11px;color:#9ca3af}
</style></head><body><div class="wrap">
<h1>MCP 生成进度<span class="badge %s">%s</span></h1>
<div class="meta">任务 %s · scope %s · 阶段 %s · 更新于 %s</div>
<div class="bar"><i style="width:%d%%"></i></div>
<ol>%s</ol>
<h3>日志尾部</h3><pre>%s</pre>
<div class="foot">本页每 3 秒自动刷新 · 由 ppt-training-video-quiz-mcp 生成</div>
</div><script>setTimeout(function(){location.reload()},3000)</script></body></html>""" % (
        html.escape(task_id[:8]), "done" if state == "done" else
        ("failed" if state in ("failed", "interrupted") else ""),
        html.escape(badge), html.escape(task_id), html.escape(scope),
        html.escape(stage or "-"), stamp, percent, "".join(rows),
        html.escape(_log_tail(task_id, scope, log_lines)),
    )


def path_for(task_id, scope=None) -> "config.Path":
    """Container-side path of the progress page for a task."""
    wanted = config.normalize_scope(scope or config.DEFAULT_SCOPE)
    return config.scope_dir(config.STORAGE, wanted) / task_id / "progress.html"


def write_progress(meta) -> dict:
    """Write/refress the progress page and return both container/host paths."""
    task_id = str((meta or {}).get("id", ""))
    if not task_id:
        raise ValueError("meta.id is required")
    scope = config.scope_of_meta(meta)
    path = path_for(task_id, scope)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(meta), encoding="utf-8")
    return {
        "task_id": task_id,
        "scope": scope,
        "path": str(path),
        "host_path": config.container_to_host(path),
        "url": config.artifact_url(task_id, "progress", scope),
        "size": path.stat().st_size,
        "auto_refresh_seconds": 3,
    }
