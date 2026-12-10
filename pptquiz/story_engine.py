# -*- coding: utf-8 -*-
"""LLM stage: PPT key points -> self-consistent story chain -> narration script.

All network calls go through app.llm, which owns one process-wide lock and a
pluggable provider (Zhipu by default). Together with the server's single
worker this guarantees one-by-one LLM calls: analysis, script writing and
video generation never overlap.
"""
import json
import re

try:
    from . import config, llm
except ImportError:  # executed as a standalone script
    import config
    import llm


def get_key():
    return config.get_key()


def llm_chat(system, user, temperature=0.4, timeout=90):
    """Serial LLM call with model fallback and 429 backoff."""
    return llm.llm_chat(system, user, temperature, timeout)


ANALYSIS_SYSTEM = (
    "你是演示文稿到演讲视频的叙事策划。只使用用户给出的PPT内容，不得引入外部事实、数字或案例。\n"
    "任务：\n"
    "1. 抽取能覆盖全篇的 5-12 个 key points，每个 point 标注来源页码。\n"
    "2. 检查这些 point 的整体逻辑是否自洽：按背景→问题/张力→证据或展开→结论/行动的顺序组织，"
    "不允许相互矛盾，不允许把 PPT 没写的因果写死。\n"
    "3. 把若干 point 组织成 2-6 个连续故事，每个故事是能独立讲清楚的小叙事（开场钩子+展开+落点），"
    "故事之间有明确的过渡关系，串起来就是一条完整的演讲主线。\n"
    "4. 每个故事给出标题、80-150字中文梗概、3-6个具体可见的英文画面关键词（用于AI出图，"
    "不要抽象概念词）、以及所覆盖的 point 编号。\n"
    "严格只输出一个 JSON 对象，不要 markdown、不要解释、不要多余文字。格式：\n"
    '{"logic":"整体逻辑主线，120字以内","key_points":[{"id":1,"text":"要点","slides":[1]}],'
    '"stories":[{"title":"故事标题","synopsis":"梗概","keywords":["visual phrase"],"point_ids":[1]}]}'
)


def _strip_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型未返回 JSON 对象")
    return text[start:end + 1]


def _local_points(slides):
    points = []
    for s in slides:
        lines = [s.get("title") or "第%d页内容" % s["index"]] + list(s.get("bullets") or [])
        for line in lines[:3]:
            if len(points) >= 12:
                break
            text = line.strip()
            if len(text) >= 4:
                points.append({"id": len(points) + 1, "text": text[:120],
                               "slides": [s["index"]]})
    return points[:12]


def fallback_analysis(slides, focus=""):
    """Deterministic grouping when the LLM is unavailable or returns bad JSON."""
    points = _local_points(slides)
    stories = []
    group_size = 2 if len(points) <= 8 else 3
    for start in range(0, len(points), group_size):
        chunk = points[start:start + group_size]
        ids = [p["id"] for p in chunk]
        page_nums = sorted({n for p in chunk for n in p["slides"]})
        title = " · ".join(p["text"] for p in chunk[:2])[:28]
        synopsis = (
            "本段围绕「%s」展开：%s。这些内容来自 PPT 第 %s 页，"
            "与上一段共同构成从背景到结论的完整叙述。"
            % (title, "；".join(p["text"] for p in chunk)[:160],
               "、".join(str(n) for n in page_nums) or "若干")
        )
        keywords = []
        for p in chunk:
            words = re.findall(r"[A-Za-z][A-Za-z0-9-]{2,}", p["text"])
            if words:
                keywords.append(" ".join(words[:3]).lower())
        if not keywords:
            keywords = ["presentation stage", "diagram board", "team meeting"]
        stories.append({
            "title": title,
            "synopsis": synopsis[:300],
            "keywords": keywords[:6],
            "point_ids": ids,
        })
    if not stories:
        stories = [{
            "title": "PPT 内容概览",
            "synopsis": "本次演示介绍：%s。" % (slides[0].get("title") or "幻灯片内容"),
            "keywords": ["presentation stage", "slide deck", "speaker"],
            "point_ids": [1],
        }]
    return {
        "logic": "按 PPT 原有页序，从背景与要点逐段推进到结论，各段通过要点衔接形成完整演讲主线。",
        "key_points": points,
        "stories": stories,
        "source": "local_fallback",
        "focus": focus[:200],
    }


def _normalize_analysis(data, slides, focus=""):
    if not isinstance(data, dict):
        raise ValueError("分析结果不是对象")
    points = data.get("key_points") or []
    stories = data.get("stories") or []
    clean_points = []
    for p in points:
        if not isinstance(p, dict):
            continue
        text = str(p.get("text", "")).strip()
        if not text:
            continue
        clean_points.append({
            "id": int(p.get("id", len(clean_points) + 1)),
            "text": text[:200],
            "slides": [int(n) for n in (p.get("slides") or []) if str(n).isdigit()][:8],
        })
    if not clean_points:
        raise ValueError("结果中没有 key_points")
    valid_ids = {p["id"] for p in clean_points}
    clean_stories = []
    for s in stories:
        if not isinstance(s, dict):
            continue
        synopsis = str(s.get("synopsis", "")).strip()
        if not synopsis:
            continue
        keywords = [str(k).strip() for k in (s.get("keywords") or []) if str(k).strip()]
        if not keywords:
            keywords = ["presentation stage", "diagram board", "team meeting"]
        ids = [int(i) for i in (s.get("point_ids") or []) if str(i).isdigit()]
        ids = [i for i in ids if i in valid_ids]
        if not ids:
            ids = [clean_points[0]["id"]]
        clean_stories.append({
            "title": str(s.get("title", "故事")).strip()[:80],
            "synopsis": synopsis[:600],
            "keywords": keywords[:8],
            "point_ids": ids,
        })
    if not clean_stories:
        raise ValueError("结果中没有 stories")
    return {
        "logic": str(data.get("logic", "")).strip()[:600],
        "key_points": clean_points,
        "stories": clean_stories[:8],
        "source": "llm",
        "focus": focus[:200],
    }


def analyze_slides(slides, focus=""):
    """Return analysis dict; falls back to deterministic grouping on failure."""
    try:
        from .ppt_parser import slides_to_outline as _to_outline
    except ImportError:
        from ppt_parser import slides_to_outline as _to_outline
    outline = _to_outline(slides)
    user = (
        "以下是从用户上传的 PPT 抽取的逐页文本，请严格依据它完成分析与故事编排。\n"
        + ("演讲目标/风格要求：%s\n" % focus[:200] if focus else "")
        + outline
    )
    try:
        content, model = llm_chat(ANALYSIS_SYSTEM, user, temperature=0.25)
        result = _normalize_analysis(json.loads(_strip_json(content)), slides, focus)
        result["model"] = model
        return result
    except Exception as exc:
        result = fallback_analysis(slides, focus)
        result["fallback_reason"] = "%s: %s" % (type(exc).__name__, str(exc)[:160])
        return result


SCRIPT_SYSTEM = (
    "你是演讲视频口播稿编辑。只能使用用户给出的故事梗概和要点，不得编造外部事实、数字或案例。\n"
    "规则：\n"
    "1. 写成 5-10 句口语化中文，每句以句号/问号/叹号结尾，总计 150-300 字。\n"
    "2. 句子之间要有叙事推进：开场引入、展开说明、落点收束；与整体演讲主线保持一致。\n"
    "3. 每一句配一个具体可见的英文画面短语（photographable，例如 sensor chip on a circuit board），"
    "数量必须与句子数完全相等、顺序一一对应；不要抽象概念词。\n"
    "严格只输出下面两段，不要其它内容：\n"
    "<script>\n[口播脚本正文]\n</script>\n"
    "<terms>\n[英文画面短语，用英文逗号分隔]\n</terms>"
)

SCRIPT_SYSTEM_EN = (
    "You are a narration editor for a training video. Use only the story "
    "synopsis and key points supplied by the user; never invent outside facts, "
    "numbers or examples.\n"
    "Rules:\n"
    "1. Write 5-10 conversational English sentences, each ending with a period, "
    "question mark or exclamation mark, 120-220 words in total.\n"
    "2. The sentences must progress narratively: opening hook, development, "
    "closing takeaway, consistent with the overall presentation logic.\n"
    "3. Pair EVERY sentence with one concrete, photographable image phrase in "
    "English (e.g. 'sensor chip on a circuit board'); the count must exactly "
    "match the number of sentences and stay in the same order. No abstract concepts.\n"
    "Output ONLY the two blocks below, nothing else:\n"
    "<script>\n[English narration script]\n</script>\n"
    "<terms>\n[English image phrases, comma separated]\n</terms>"
)


def _script_system(language="zh"):
    return SCRIPT_SYSTEM_EN if str(language or "").lower().startswith("en") else SCRIPT_SYSTEM


def _local_terms(script, count=10, language="zh"):
    pattern = r"[.!?;\n]" if str(language or "").lower().startswith("en") else r"[。！？；!?;\n]"
    parts = [p for p in re.split(pattern, script) if len(p.strip()) >= 4]
    terms = []
    for p in parts:
        words = re.findall(r"[A-Za-z][A-Za-z0-9-]{2,}", p)
        term = " ".join(words[:4]).lower() if words else "presentation scene"
        if term not in terms:
            terms.append(term)
        if len(terms) >= count:
            break
    while len(terms) < min(count, len(parts)):
        terms.append("speaker on stage")
    return ",".join(terms)


def parse_script(content, fallback_text="", language="zh"):
    script = content.strip()
    terms = ""
    sm = re.search(r"<script>(.*?)</script>", content, re.S | re.I)
    tm = re.search(r"<terms>(.*?)</terms>", content, re.S | re.I)
    if sm:
        script = sm.group(1).strip()
    if tm:
        terms = tm.group(1).strip()
        terms = ",".join(x.strip() for x in re.split(r"[,，\n]", terms) if x.strip())
    script = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", script).strip()
    if not script:
        script = fallback_text.strip()
    split_re = r"(?<=[.!?;])" if str(language or "").lower().startswith("en") \
        else r"(?<=[。！？!?；;])"
    n = len([s for s in re.split(split_re, script) if s.strip()])
    if not terms:
        terms = _local_terms(script, max(1, n), language=language)
    parts = [t.strip() for t in terms.split(",") if t.strip()]
    if len(parts) < n:
        parts += ["speaker on stage"] * (n - len(parts))
    return script, ",".join(parts[:max(n, 1)]), n


def write_story_script(story, analysis, point_text="", language="zh"):
    """Serial LLM call for one story's narration + per-sentence visual terms.

    language='en' produces an English narration script (and en voice upstream).
    """
    lang = str(language or "zh").lower()
    labels = ("Overall presentation logic", "Story title", "Story synopsis",
              "Key points covered", "Suggested image keywords") if lang.startswith("en") \
        else ("整体演讲主线", "本故事标题", "本故事梗概", "本故事覆盖的要点", "建议画面关键词")
    user = "%s：%s\n\n%s：%s\n%s：%s\n%s：%s\n%s：%s\n\n请按系统要求输出口播脚本和逐句画面词。" % (
        labels[0], str(analysis.get("logic", ""))[:1200],
        labels[1], story.get("title", ""),
        labels[2], story.get("synopsis", ""),
        labels[3], point_text[:1200],
        labels[4], ", ".join(story.get("keywords") or [])[:400],
    )
    content, model = llm_chat(_script_system(lang), user, temperature=0.5)
    script, terms, n = parse_script(content, story.get("synopsis", ""), language=lang)
    return {"script": script, "terms": terms, "sentences": n, "model": model}
