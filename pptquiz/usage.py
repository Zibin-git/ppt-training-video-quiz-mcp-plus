# -*- coding: utf-8 -*-
"""Single source of truth for the agent-facing usage checklist.

The MCP exposes this in three places so every host can reach it:
  * ``usage_guide`` tool   - always callable, even on hosts without prompt/resource support
  * ``ppt_quiz_workflow`` prompt - standard MCP prompt for capable hosts
  * ``pptquiz://usage`` resource  - machine-readable JSON capability manifest

Nothing here performs IO or LLM work; values are derived from config/contract
so the checklist cannot drift away from the real tool signature.

Checklist shape (v2):
  * every adjustable item has ``choices`` - a list of candidate values the user
    may tick: one ``default`` (recommended, pre-ticked), zero or more system
    ``option`` entries, and one ``others`` entry meaning "let me type a value".
    The legacy ``checked`` / ``default`` / ``allowed`` / ``effect`` fields stay
    so older agents and tests keep working.
  * the first item is ``language`` - default 中文 / English. Call
    ``usage_guide(language='both')`` to get ``locales.zh`` + ``locales.en`` in
    one shot; the widget embeds both and redraws instantly when English is
    ticked, with no extra tool call. The English prompt comes from
    ``prompt_text(language='en')`` / ``ppt_quiz_workflow(language='en')``.
"""
import json

from . import config, contract

LANGUAGES = {"zh": "中文", "en": "English"}


def normalize_language(value) -> str:
    """Only zh/en are accepted; anything else falls back to zh."""
    lang = str(value or "").strip().lower()
    if lang.startswith("zh") or lang.startswith("cn"):
        return "zh"
    if lang.startswith("en"):
        return "en"
    return "zh"


def _choice(cid, kind, value, label_zh, label_en, checked=False,
            recommended=False, input_required=False):
    return {
        "id": cid,
        "kind": kind,                 # default | option | others
        "value": value,               # None for others (user supplies value)
        "label": label_zh,            # localized by localize()
        "label_zh": label_zh,
        "label_en": label_en,
        "checked": checked,
        "recommended": recommended,
        "input": input_required,      # True for others: ask user to fill a value
    }


# ---------------------------------------------------------------- adjustable
# ``choices`` is authoritative for rendering; the flat fields are kept for
# backward compatibility. Users tick one choice per item; the agent maps the
# chosen value to ``param`` when calling start_generation / validate_analysis.
ADJUSTABLE = [
    {
        "id": "language",
        "label": "输出语言",
        "label_en": "Output language",
        "checked": True,
        "default": "中文",
        "allowed": "中文 / English",
        "param": "start_generation.language / usage_guide.language / prompt_text.language",
        "param_en": "start_generation.language / usage_guide.language / prompt_text.language",
        "effect": "勾选 English 后：勾选表即时切英文、prompt 取英文版；提交任务传 language='en'，口播稿、TTS 语音、考题与 HTML 页面全部英文",
        "effect_en": "Tick English: checklist switches instantly and prompt is English; pass language='en' to start_generation so narration, TTS voice, quiz and HTML are all English",
        "choices": [
            _choice("default", "default", "zh", "中文（默认，推荐）", "Chinese (default, recommended)",
                    checked=True, recommended=True),
            _choice("en", "option", "en", "English", "English"),
        ],
    },
    {
        "id": "scope",
        "label": "会话隔离 ID（必填）",
        "label_en": "Session scope ID (required)",
        "checked": True,
        "default": config.DEFAULT_SCOPE,
        "allowed": "字母/数字/._@:-，1-128 字符",
        "param": "所有工具的 scope",
        "param_en": "scope (all tools)",
        "effect": "同一会话所有工具传同一个值；不同 scope 的任务、上传、产物互不可见",
        "effect_en": "Pass the same value to every tool in one session; tasks/uploads/artifacts of different scopes stay invisible",
        "choices": [
            _choice("default", "default", config.DEFAULT_SCOPE, "default（推荐）", "default (recommended)",
                    checked=True, recommended=True),
            _choice("others", "others", None, "自定义（我来填）", "Custom (let me type)", input_required=True),
        ],
    },
    {
        "id": "title",
        "label": "演讲标题",
        "label_en": "Presentation title",
        "checked": False,
        "default": "PPT 视频演讲",
        "allowed": "不超过 80 字符",
        "param": "start_generation.title",
        "effect": "封面和 HTML 标题；不勾则用默认值",
        "effect_en": "Cover and HTML title; uses the default if not chosen",
        "choices": [
            _choice("default", "default", "PPT 视频演讲", "PPT 视频演讲（默认，推荐）",
                    "PPT video presentation (default, recommended)", checked=True, recommended=True),
            _choice("others", "others", None, "自定义（我来填）", "Custom (let me type)", input_required=True),
        ],
    },
    {
        "id": "focus",
        "label": "分析重点",
        "label_en": "Analysis focus",
        "checked": False,
        "default": "（空，由主模型按 PPT 自行判断）",
        "allowed": "自由文本",
        "param": "validate/fallback 的 focus",
        "param_en": "focus (validate / fallback)",
        "effect": "引导主模型围绕指定重点组织要点；回退时也会传给默认 LLM",
        "effect_en": "Guides the main model to organize points around a focus; also passed to the fallback LLM",
        "choices": [
            _choice("default", "default", "", "留空（默认，推荐）", "Empty (default, recommended)",
                    checked=True, recommended=True),
            _choice("others", "others", None, "自定义（我来填）", "Custom (let me type)", input_required=True),
        ],
    },
    {
        "id": "story_count",
        "label": "故事数量",
        "label_en": "Number of stories",
        "checked": False,
        "default": "由你的主模型决定（建议 4-6）",
        "allowed": "1-%d" % contract.MAX_STORIES,
        "param": "stories 数组长度",
        "param_en": "length of stories array",
        "effect": "视频切分粒度；不勾则按内容自然分段",
        "effect_en": "Video granularity; without a choice the main model segments by content",
        "choices": [
            _choice("default", "default", 0, "自动决定（默认，推荐，建议 4-6）",
                    "Auto (default, recommended, 4-6 suggested)", checked=True, recommended=True),
            _choice("4", "option", 4, "4 个", "4 stories"),
            _choice("6", "option", 6, "6 个", "6 stories"),
            _choice("12", "option", 12, "12 个（上限）", "12 stories (max)"),
            _choice("others", "others", None, "自定义数字（我来填）", "Custom number (let me type)",
                    input_required=True),
        ],
    },
    {
        "id": "quiz_enabled",
        "label": "生成考核题",
        "label_en": "Generate quiz",
        "checked": True,
        "default": config.QUIZ_ENABLED,
        "allowed": "true / false",
        "param": "start_generation.quiz_enabled",
        "effect": "关闭后不生成 quiz 页与题目",
        "effect_en": "Turn off to skip the quiz page and questions",
        "choices": [
            _choice("default", "default", True, "生成（默认，推荐）", "Yes (default, recommended)",
                    checked=True, recommended=True),
            _choice("off", "option", False, "不生成", "No quiz"),
            _choice("others", "others", None, "自定义（我来填 true/false）",
                    "Custom (let me type true/false)", input_required=True),
        ],
    },
    {
        "id": "quiz_count",
        "label": "题目数量",
        "label_en": "Number of questions",
        "checked": True,
        "default": config.QUIZ_COUNT,
        "allowed": "1-%d（建议 3-10）" % contract.MAX_QUESTIONS,
        "param": "start_generation.quiz_count",
        "effect": "quiz 页数；agent 自带 quiz 时以实际题目数为准",
        "effect_en": "Number of quiz pages; when the agent supplies the quiz, the actual count wins",
        "choices": [
            _choice("default", "default", config.QUIZ_COUNT, "6 题（默认，推荐）",
                    "6 questions (default, recommended)", checked=True, recommended=True),
            _choice("3", "option", 3, "3 题（快速）", "3 questions (quick)"),
            _choice("10", "option", 10, "10 题（详细）", "10 questions (detailed)"),
            _choice("others", "others", None, "自定义数字（我来填）", "Custom number (let me type)",
                    input_required=True),
        ],
    },
    {
        "id": "quiz_type",
        "label": "题型",
        "label_en": "Question type",
        "checked": True,
        "default": config.QUIZ_TYPE,
        "allowed": "mixed / single / multiple",
        "param": "start_generation.quiz_type",
        "effect": "单选、多选或混合；agent 自带 quiz 时由题目自身决定",
        "effect_en": "Single, multiple or mixed; when the agent supplies the quiz, questions decide",
        "choices": [
            _choice("default", "default", "mixed", "混合（默认，推荐）", "Mixed (default, recommended)",
                    checked=True, recommended=True),
            _choice("single", "option", "single", "单选", "Single choice"),
            _choice("multiple", "option", "multiple", "多选", "Multiple choice"),
            _choice("others", "others", None, "自定义（我来填）", "Custom (let me type)", input_required=True),
        ],
    },
    {
        "id": "aspect",
        "label": "画面比例",
        "label_en": "Aspect ratio",
        "checked": False,
        "default": "16:9",
        "allowed": "16:9 / 9:16 / 1:1",
        "param": "start_generation.aspect",
        "effect": "出图尺寸和视频比例；不勾用 16:9",
        "effect_en": "Image and video ratio; defaults to 16:9",
        "choices": [
            _choice("default", "default", "16:9", "16:9（默认，推荐）", "16:9 (default, recommended)",
                    checked=True, recommended=True),
            _choice("9:16", "option", "9:16", "9:16 竖屏", "9:16 portrait"),
            _choice("1:1", "option", "1:1", "1:1 方形", "1:1 square"),
            _choice("others", "others", None, "自定义（我来填）", "Custom (let me type)", input_required=True),
        ],
    },
    {
        "id": "video_ratio",
        "label": "AI 视频比例（拖动条）",
        "label_en": "AI video ratio (slider)",
        "checked": True,
        "default": "0%",
        "allowed": "0% - 100%",
        "param": "start_generation.video_ratio",
        "param_en": "start_generation.video_ratio",
        "effect": "拖动条选择句子中升级为 CogVideoX 图生视频的比例，其余保持静态图推近；0% 全静态，15% ≈ 每故事 1 段（推荐先试），100% 全 AI 视频（最贵最慢）",
        "effect_en": "Slider: fraction of sentences upgraded to CogVideoX image-to-video; the rest stay as zoompan stills. 0% all static, 15% ~ 1 clip per story (recommended first try), 100% all AI video (slowest/costliest)",
        "input_type": "range",
        "range": {"min": 0, "max": 100, "step": 5, "default": 15, "unit": "%"},
        "choices": [
            _choice("default", "default", 0.15, "15%（默认，每故事约 1 段，推荐）",
                    "15% (default, ~1 clip per story, recommended)",
                    checked=True, recommended=True),
            _choice("others", "others", None, "拖动条自定义", "Custom via slider",
                    input_required=True),
        ],
    },
    {
        "id": "on_invalid",
        "label": "校验失败自动回退默认 LLM",
        "label_en": "Fallback to default LLM on validation failure",
        "checked": False,
        "default": "reject",
        "allowed": "reject / fallback",
        "param": "start_generation.on_invalid",
        "effect": "勾选 fallback 会在入队前调用智谱重做分析和出题（产生费用）；默认 reject 直接拒绝且不入队",
        "effect_en": "fallback calls the default LLM before enqueueing (costs money); reject refuses without enqueueing",
        "choices": [
            _choice("default", "default", "reject", "拒绝，不重试（默认，推荐）",
                    "Reject, no retry (default, recommended)", checked=True, recommended=True),
            _choice("fallback", "option", "fallback", "回退默认 LLM（会产生费用）",
                    "Fallback to default LLM (incurs cost)"),
            _choice("others", "others", None, "自定义（我来填）", "Custom (let me type)", input_required=True),
        ],
    },
    {
        "id": "idempotency_key",
        "label": "重试幂等键",
        "label_en": "Idempotency key for retries",
        "checked": True,
        "default": "（留空则每次都是新任务）",
        "allowed": "不超过 128 字符",
        "param": "start_generation.idempotency_key",
        "effect": "同一内容重试务必复用同一个键，避免重复计费；agent 路径会再叠加内容指纹",
        "effect_en": "Reuse the same key for retries of the same content to avoid double billing",
        "choices": [
            _choice("default", "default", "", "留空（默认，推荐）", "Empty (default, recommended)",
                    checked=True, recommended=True),
            _choice("others", "others", None, "自定义（我来填）", "Custom (let me type)", input_required=True),
        ],
    },
    {
        "id": "analysis_model",
        "label": "记录本次分析模型名",
        "label_en": "Record the analysis model name",
        "checked": False,
        "default": "（空）",
        "allowed": "自由文本",
        "param": "start_generation.analysis_model",
        "effect": "写入任务 meta，便于追溯这次分析用的是哪个主模型",
        "effect_en": "Stored in task meta to trace which main model produced the analysis",
        "choices": [
            _choice("default", "default", "", "不记录（默认，推荐）", "Do not record (default, recommended)",
                    checked=True, recommended=True),
            _choice("others", "others", None, "自定义模型名（我来填）", "Custom model name (let me type)",
                    input_required=True),
        ],
    },
]

# -------------------------------------------------------------------- fixed
FIXED = [
    {"id": "parse", "label": "PPT 逐页文本解析", "label_en": "Per-slide PPT text parsing",
     "detail": "标准库 OOXML 解析，按页返回文本；不可替换为 agent 摘要",
     "detail_en": "OOXML parsing with the standard library; cannot be replaced by an agent summary"},
    {"id": "contract", "label": "结构化契约校验", "label_en": "Structured contract validation",
     "detail": "v%d：必填字段、id 唯一、point_ids 可引用、答案合法；入队前拦截" % contract.VERSION,
     "detail_en": "v%d: required fields, unique ids, valid point_ids and answers; checked before enqueue"
                  % contract.VERSION},
    {"id": "media", "label": "出图、TTS 与视频合成", "label_en": "Image, TTS and video rendering",
     "detail": "逐故事配图、字幕语音、ffmpeg 合成；需要字节流落盘和密钥，留在 server",
     "detail_en": "Per-story images, subtitles/voice and ffmpeg; stays on the server with keys and bytes"},
    {"id": "html", "label": "HTML 与 zip 打包", "label_en": "HTML and zip packaging",
     "detail": "统一模板，自包含离线可演示，内置翻页与判分",
     "detail_en": "Unified offline-capable template with paging and scoring"},
    {"id": "state", "label": "任务状态机与日志", "label_en": "Task state machine and logs",
     "detail": "queued/running/done/failed/interrupted，含阶段进度与日志尾部",
     "detail_en": "queued/running/done/failed/interrupted with stage progress and log tail"},
    {"id": "isolation", "label": "scope 隔离与路径白名单", "label_en": "Scope isolation and path allowlist",
     "detail": "任务/上传/产物按 scope 分目录；宿主与容器路径映射",
     "detail_en": "Tasks/uploads/artifacts are namespaced by scope; host-container path mapping"},
    {"id": "idempotency", "label": "幂等与内容指纹", "label_en": "Idempotency and content fingerprint",
     "detail": "uuid5 任务 ID + SHA-256 内容指纹，同 key 不同内容不再误命中",
     "detail_en": "uuid5 task id + SHA-256 fingerprint; same key with different input will not collide"},
    {"id": "scheduling", "label": "免费串行 / 付费并行调度", "label_en": "Free serial / paid parallel scheduling",
     "detail": "免费档全局单 worker + 最小间隔 + 跨进程文件锁；付费档多 worker + 每 scope 配额",
     "detail_en": "Free: one worker + interval + cross-process file lock; paid: multiple workers + per-scope quota"},
    {"id": "persistence", "label": "产物持久化与历史找回", "label_en": "Artifact persistence and retrieval",
     "detail": "list_artifacts 跨会话列出历史产物及宿主路径",
     "detail_en": "list_artifacts shows historical artifacts and host paths across sessions"},
]

FLOW_ZH = [
    "usage_guide(scope, language='both') → 一次取中英两份清单；首项 language 勾 English 时勾选表在前端即时切换英文；start_generation(language='en') 让口播/语音/考题/HTML 全英文",
    "health → 确认密钥、provider、ffmpeg 和当前档位",
    "parse_ppt_from_path（Docker/原生）或 parse_ppt_base64（云端）→ 拿到逐页文本",
    "【你的主模型】按勾选要求产出 analysis / stories / quiz；公式在文本层丢失时用文字描述，不猜测",
    "validate_analysis → valid=false 就按 errors 修正；只有勾选 fallback 才走默认 LLM",
    "start_generation(analysis_source='agent', quiz=..., scope=..., idempotency_key=...) → task_id",
    "wait_for_task → get_artifact(kind='html'/'zip'/'mp4:1') → 给出可演示与可下载链接；任务完成后把 get_task_status.usage_report（LLM token/出图/AI 视频用量）报告给用户",
]

FLOW_EN = [
    "usage_guide(scope, language='both') → fetch both locales in one call; tick English to switch the rendered checklist instantly; start_generation(language='en') makes narration/voice/quiz/HTML all English",
    "health → verify key, provider, ffmpeg and current tier",
    "parse_ppt_from_path (Docker/native) or parse_ppt_base64 (cloud) → get per-slide text",
    "[Your main model] produce analysis / stories / quiz per the choices; describe formulas lost in the text layer, never guess symbols",
    "validate_analysis → if valid=false, fix every error; use the default LLM only when fallback was chosen",
    "start_generation(analysis_source='agent', quiz=..., scope=..., idempotency_key=...) → task_id",
    "wait_for_task → get_artifact(kind='html'/'zip'/'mp4:1') → give preview and download links; after completion report get_task_status.usage_report (LLM tokens / images / AI videos) to the user",
]

HOW_TO_ZH = (
    "先调用 usage_guide(scope, language='both')，一次性拿到 locales.zh 与 locales.en 两份完整清单。"
    "第一项 language：默认中文（推荐）；widget 内嵌两份文案，勾选 English 时由前端 JS 立即重绘整张表（含 fixed、流程），"
    "无需再调用工具；英文 prompt 用 ppt_quiz_workflow(language='en') 或 pptquiz://usage/en 取，后续所有文案都用英文。"
    "提交 start_generation 时必须传 language='en'：口播稿、TTS 语音（en-US）、考核题与 HTML 页面全部为英文；"
    "你作为主模型产出的 analysis/stories/quiz 内容也必须写成英文。"
    "每个可调项先勾行首的小方框 checkbox（item.checked，多项可同时勾）启用该项；启用后从 choices 里用单选勾一项："
    "default（推荐，checked=true）、系统 option、或 others 后请用户填值；未勾选项使用 default。"
    "把用户选中的 choice.value 按 param 映射到工具参数。"
    "video_ratio 是唯一的拖动条项（无勾选框、始终生效）：拖动条显示 0-100%，传给 start_generation.video_ratio 时除以 100，"
    "例如 15% → video_ratio=0.15（约每故事 1 段 CogVideoX 图生视频）；0% → 0.0 全静态；100% → 1.0 全部 AI 视频。"
    "fixed 全部是预勾选且 disabled 的小方框，不可改，只用于告知用户 MCP 固定提供什么。"
)
HOW_TO_EN = (
    "Call usage_guide(scope, language='both') once to get both locales.zh and locales.en manifests. "
    "First item language: Chinese is the default (recommended). The widget embeds both locales and "
    "redraws the whole checklist (including fixed items and flow) in the browser as soon as English "
    "is ticked - no extra tool call. Get the English prompt with ppt_quiz_workflow(language='en') or "
    "pptquiz://usage/en, and use English for all later text. Pass language='en' to "
    "start_generation: narration, TTS voice (en-US), quiz questions and the HTML page "
    "will all be English; your own analysis/stories/quiz content must also be in English. "
    "For each adjustable item first tick the row's checkbox (item.checked; several rows may be "
    "ticked at once) to enable it, then pick one choice with a radio: default (recommended, "
    "checked=true), a system option, or others then ask the user for a value. Unticked rows use "
    "the default. Map the chosen choice.value to the tool parameter named by param. "
    "video_ratio is the only slider item (no checkbox, always active): the slider shows 0-100%; "
    "divide by 100 when passing to start_generation.video_ratio, e.g. 15% -> video_ratio=0.15 "
    "(~1 CogVideoX clip per story); 0% -> 0.0 all static; 100% -> 1.0 all AI video. "
    "Fixed items are pre-ticked, disabled checkboxes; they only tell the user what the MCP always provides."
)

AGENT_ZH = "读逐页文本后产出 analysis/stories/quiz，用 validate_analysis 自检，再用 analysis_source='agent' 提交。"
AGENT_EN = "Read per-slide text, produce analysis/stories/quiz, self-check with validate_analysis, then submit with analysis_source='agent'."
MCP_ZH = "校验、出图、TTS、视频合成、HTML/zip、任务状态、scope 隔离、幂等、调度与产物找回。"
MCP_EN = "Validation, images, TTS, video, HTML/zip, task state, scope isolation, idempotency, scheduling and artifact retrieval."


def defaults() -> dict:
    """Current deployment defaults, read from the live config/contract."""
    return {
        "language": "zh",
        "video_ratio": 0.15,
        "video_ratio_note": "15% ≈ 每故事 1 段 CogVideoX 图生视频；拖动条 0-100%",
        "scope": config.DEFAULT_SCOPE,
        "tier": config.llm_tier(),
        "global_parallel": config.global_parallel(),
        "tenant_parallel": config.tenant_parallel(),
        "min_call_interval": config.min_call_interval(),
        "quiz_enabled": config.QUIZ_ENABLED,
        "quiz_count": config.QUIZ_COUNT,
        "quiz_type": config.QUIZ_TYPE,
        "contract_version": contract.VERSION,
        "limits": {
            "key_points": contract.MAX_POINTS,
            "stories": contract.MAX_STORIES,
            "questions": contract.MAX_QUESTIONS,
            "options": contract.MAX_OPTIONS,
        },
    }


def _localize_item(item, lang):
    """Return a copy with display fields rendered in *lang*."""
    result = dict(item)
    result["label"] = item.get("label_en", item["label"]) if lang == "en" else item["label"]
    if lang == "en" and item.get("param_en"):
        result["param"] = item["param_en"]
    for key in ("effect", "detail"):
        if key in item:
            alt = item.get(key + "_en")
            result[key] = alt if (lang == "en" and alt) else item[key]
    result["choices"] = [
        dict(choice, label=choice.get("label_en", choice["label"])
             if lang == "en" else choice["label"])
        for choice in item.get("choices", [])
    ]
    return result


def guide(scope=None, language="zh") -> dict:
    """Full capability manifest with checkbox lists, ready for an agent to render."""
    lang = normalize_language(language)
    return {
        "ok": True,
        "scope": scope or config.DEFAULT_SCOPE,
        "language": lang,
        "version": contract.VERSION,
        "how_to_use": HOW_TO_EN if lang == "en" else HOW_TO_ZH,
        "checklist": {
            "adjustable": [_localize_item(item, lang) for item in ADJUSTABLE],
            "fixed": [dict(_localize_item(item, lang), checked=True, locked=True)
                      for item in FIXED],
        },
        "defaults": defaults(),
        "recommended_flow": FLOW_EN if lang == "en" else FLOW_ZH,
        "agent_responsibility": AGENT_EN if lang == "en" else AGENT_ZH,
        "mcp_responsibility": MCP_EN if lang == "en" else MCP_ZH,
    }


def guide_bundle(scope=None) -> dict:
    """One-call bilingual package for the inline checklist widget.

    Top-level fields remain the Chinese guide so older agents keep working;
    ``locales`` carries complete zh/en manifests, letting the widget switch
    language on the client without another MCP round-trip.
    """
    zh = guide(scope=scope, language="zh")
    en = guide(scope=scope, language="en")
    bundle = dict(zh)
    bundle["language"] = "zh"
    bundle["language_switch"] = "client-side"
    bundle["locales"] = {"zh": zh, "en": en}
    return bundle


def _checkbox_rows(items) -> list:
    """Legacy flat rendering, kept for callers that still use it."""
    rows = []
    for item in items:
        mark = "x" if item.get("checked") else " "
        suffix = "（不可改）" if item.get("locked") else ""
        rows.append("- [%s] **%s**%s：%s" % (
            mark, item["label"], suffix, item.get("effect") or item.get("detail", "")
        ))
    return rows


def _choice_rows(items, lang) -> list:
    """Render each adjustable item as a group of tickable choices."""
    others_hint = "（请填写具体值）" if lang == "zh" else "(please fill in a value)"
    rows = []
    for item in items:
        param = item.get("param", "")
        rows.append("**%s**%s" % (item["label"], (" — `%s`" % param) if param else ""))
        for choice in item.get("choices", []):
            mark = "x" if choice.get("checked") else " "
            hint = others_hint if choice.get("input") else ""
            tag = " [recommended]" if choice.get("recommended") and lang == "en" else (
                "（推荐）" if choice.get("recommended") else "")
            rows.append("  - [%s] %s%s%s" % (mark, choice["label"], tag, hint))
        detail = item.get("effect") or item.get("detail", "")
        if detail:
            rows.append("    - %s" % detail)
        rows.append("")
    return rows


def prompt_text(data=None, language="zh") -> str:
    """Render the checklist as a ready-to-use prompt for an agent.

    When *data* is supplied (e.g. an English guide returned by usage_guide),
    its language wins so a passed-in English manifest cannot render Chinese.
    """
    lang = normalize_language((data or {}).get("language") or language)
    d = data or guide(language=lang)
    if lang == "en":
        lines = [
            "You are a WorkBuddy agent. Use ppt-training-video-quiz-mcp to turn my PPT into a narrated slide deck with a quiz.",
            "",
            "## Your responsibility (main model)",
            d["agent_responsibility"],
            "",
            "## Provided by MCP (no need to implement or choose)",
        ]
        lines += _choice_rows(d["checklist"]["fixed"], lang)
        lines += ["", "## Adjustable requirements (tick the row checkbox to enable - several rows can be ticked - then pick one choice; unticked rows use default)"]
        lines += _choice_rows(d["checklist"]["adjustable"], lang)
        lines += ["", "## Execution order"]
        lines += ["%d. %s" % (i, step) for i, step in enumerate(d["recommended_flow"], 1)]
        lines += [
            "",
            "Note: when formulas are largely missing from the PPT text layer, describe them in words and mark that fact - never guess. "
            "Every tool in one session must use the same scope. Reuse the same idempotency_key when retrying the same content.",
        ]
        return "\n".join(lines)

    lines = [
        "你是 WorkBuddy agent，请用 ppt-training-video-quiz-mcp 把我的 PPT 做成带考核题的演讲页面。",
        "",
        "## 你负责（主模型）",
        d["agent_responsibility"],
        "",
        "## MCP 固定提供，不需要你实现，也不需要我选择",
    ]
    lines += _choice_rows(d["checklist"]["fixed"], lang)
    lines += ["", "## 可调要求（先勾行首小方框 checkbox 启用，可多项同勾；启用后每项勾一个选项，未勾启用框的用 default）"]
    lines += _choice_rows(d["checklist"]["adjustable"], lang)
    lines += ["", "## 执行顺序"]
    lines += ["%d. %s" % (i, step) for i, step in enumerate(d["recommended_flow"], 1)]
    lines += [
        "",
        "注意：公式在 PPT 文本层大量丢失时用文字描述并标注，不要猜测；"
        "同一会话所有工具必须传同一个 scope；重试同一内容必须复用同一个 idempotency_key。",
    ]
    return "\n".join(lines)


def resource_json(data=None, language="zh") -> str:
    """Machine-readable manifest for the pptquiz://usage resource."""
    return json.dumps(data or guide(language=language), ensure_ascii=False, indent=2)
