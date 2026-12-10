# -*- coding: utf-8 -*-
"""Assessment engine: turn PPT key points into single/multiple choice questions.

One serial LLM call produces the whole quiz. All calls go through app.llm,
which owns the process-wide lock, so question generation never overlaps with
story-script calls or video jobs. A deterministic local fallback keeps the
quiz usable when no model is configured or the model returns bad JSON.

Question schema (also embedded into presentation.html):
    {
      "id": 1,
      "type": "single" | "multiple",
      "point_id": <source key point id or 0>,
      "question": "题干",
      "options": [{"key": "A", "text": "选项"}, ...],
      "answer": ["A"],          # single = 1 item, multiple = 2+ items
      "explanation": "解析"
    }
"""
import json
import re

try:
    from . import config, llm
except ImportError:  # executed as a standalone script
    import config
    import llm

LETTERS = "ABCDEFGH"


QUIZ_SYSTEM = (
    "你是培训考核出题专家。只使用用户给出的 PPT key points 出题，不得引入外部事实、数字或案例。\n"
    "任务：根据要点出 %d 道题，题型按用户指定（single=单选，multiple=多选，mixed=两者混合）。\n"
    "规则：\n"
    "1. 每题给出 type（single/multiple）、question（清晰题干）、4 个 options（key 为 A/B/C/D，text 为选项内容）、"
    "answer（正确答案的 key 数组；single 必须 1 个，multiple 必须 2 个及以上）、explanation（1-2 句解析，说明依据哪个要点）。\n"
    "2. 干扰项必须明显但合理：不能是另一个要点的原文照搬造成歧义，应与正确答案形成可比但有错的对照。\n"
    "3. 多选题的正确答案数量必须 >=2 且 <=3，其余为干扰项；单选题只有 1 个正确答案。\n"
    "4. point_id 填写该题依据的 key point 的 id；若不确定填 0。\n"
    "5. 题目之间不要重复，尽量覆盖不同要点。\n"
    "严格只输出一个 JSON 对象，不要 markdown、不要解释。格式：\n"
    '{"questions":[{"id":1,"type":"single","point_id":2,"question":"题干",'
    '"options":[{"key":"A","text":"选项一"},{"key":"B","text":"选项二"},'
    '{"key":"C","text":"选项三"},{"key":"D","text":"选项四"}],'
    '    "answer":["A"],"explanation":"解析"}]}'
)

QUIZ_SYSTEM_EN = (
    "You are a training assessment author. Use ONLY the PPT key points supplied "
    "by the user; never introduce outside facts, numbers or examples.\n"
    "Task: write %d questions based on the key points. Question type follows the "
    "user's choice (single = one correct answer, multiple = several, mixed = both).\n"
    "Rules:\n"
    "1. For each question give type (single/multiple), question (clear stem), 4 "
    "options (keys A/B/C/D), answer (array of correct keys; single must have 1, "
    "multiple must have 2 or more), and explanation (1-2 sentences citing the key point).\n"
    "2. Distractors must be plausible but clearly wrong; do not copy another key "
    "point verbatim in a way that creates ambiguity.\n"
    "3. For multiple-choice questions there must be 2-3 correct answers; single "
    "questions exactly 1.\n"
    "4. Set point_id to the id of the key point the question is based on, or 0 if unsure.\n"
    "5. Do not repeat questions; cover different key points where possible.\n"
    "ALL question text, options and explanations MUST be written in English.\n"
    "Output ONLY one JSON object, no markdown and no explanation. Format:\n"
    '{"questions":[{"id":1,"type":"single","point_id":2,"question":"stem",'
    '"options":[{"key":"A","text":"option one"},{"key":"B","text":"option two"},'
    '{"key":"C","text":"option three"},{"key":"D","text":"option four"}],'
    '"answer":["A"],"explanation":"explanation"}]}'
)


def _quiz_system(language="zh", count=6):
    template = QUIZ_SYSTEM_EN if str(language or "").lower().startswith("en") else QUIZ_SYSTEM
    return template % count


def _strip_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型未返回 JSON 对象")
    return text[start:end + 1]


def _short(text, limit=46):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _wanted_types(count, qtype):
    """Deterministic type sequence for the requested question mix."""
    qtype = (qtype or "mixed").lower()
    if qtype == "single":
        return ["single"] * count
    if qtype == "multiple":
        return ["multiple"] * count
    return ["single" if i % 2 == 0 else "multiple" for i in range(count)]


def _points_of(analysis):
    points = []
    if isinstance(analysis, dict):
        for p in analysis.get("key_points") or []:
            if isinstance(p, dict) and str(p.get("text", "")).strip():
                points.append({
                    "id": int(p.get("id", len(points) + 1)),
                    "text": str(p.get("text", "")).strip()[:200],
                    "slides": list(p.get("slides") or []),
                })
    return points


def fallback_quiz(analysis, count=6, qtype="mixed", language="zh"):
    """Deterministic questions built from key points; no network, always valid."""
    en = str(language or "").lower().startswith("en")
    points = _points_of(analysis)
    if not points:
        points = [{"id": 1, "text": str(analysis.get("logic") or (
            "The core content of this presentation" if en else "本次演讲的核心内容"
        )).strip()[:200], "slides": []}] if isinstance(analysis, dict) else [
            {"id": 1, "text": "The core content of this presentation" if en
             else "本次演讲的核心内容", "slides": []}]
    count = max(1, min(30, int(count or 6)))
    types = _wanted_types(count, qtype)
    questions = []
    for i, qtype_i in enumerate(types, 1):
        point = points[(i - 1) % len(points)]
        others = [p for p in points if p["id"] != point["id"]] or points
        correct = point["text"]
        distractors = [(("Not: " if en else "并非：") + _short(p["text"], 34))
                       for p in others[:3]]
        while len(distractors) < 3:
            distractors.append("None of the above appears in this presentation" if en
                               else "以上均不是本次演讲涉及的内容")
        if qtype_i == "multiple":
            partner = others[0] if others else point
            correct_items = [correct, partner["text"]]
            wrong_items = distractors[:2]
            options = correct_items + wrong_items
            answer_idx = [0, 1]
            question = ("Which of the following are key points of this presentation? (Select all that apply.)"
                        if en else "下列哪些内容属于本次演讲的关键要点？（多选）")
            explanation = (("Based on key point #%d '%s' and key point #%d '%s'; the other options are not in the PPT."
                            % (point["id"], _short(correct, 24), partner["id"], _short(partner["text"], 24)))
                           if en else
                           ("依据要点 #%d「%s」与要点 #%d「%s」，其余选项与 PPT 内容不符。"
                            % (point["id"], _short(correct, 24), partner["id"], _short(partner["text"], 24))))
        else:
            options = [correct] + distractors[:3]
            answer_idx = [0]
            question = (("Regarding key point '%s', which statement is correct?"
                         % _short(correct, 30)) if en else
                        ("关于本次演讲要点「%s」，下列哪项表述正确？" % _short(correct, 30)))
            explanation = (("Based on key point #%d '%s'." % (point["id"], _short(correct, 40)))
                           if en else "依据要点 #%d「%s」。" % (point["id"], _short(correct, 40)))
        # Rotate the correct answer across positions so the answer is not always A.
        order = [0, 1, 2, 3]
        shift = (i - 1) % 4
        order = order[shift:] + order[:shift]
        options = [options[j] for j in order]
        answer = [LETTERS[order.index(j)] for j in answer_idx]
        questions.append({
            "id": i,
            "type": qtype_i,
            "point_id": point["id"],
            "question": question,
            "options": [{"key": LETTERS[k], "text": _short(t, 90)} for k, t in enumerate(options[:4])],
            "answer": answer,
            "explanation": explanation,
        })
    return {
        "questions": questions,
        "source": "local_fallback",
        "model": "",
        "count": len(questions),
    }


def _normalize(data, count, qtype, points, model=""):
    if not isinstance(data, dict):
        raise ValueError("出题结果不是对象")
    raw = data.get("questions") or []
    if not isinstance(raw, list) or not raw:
        raise ValueError("结果中没有 questions")
    valid_point_ids = {p["id"] for p in points}
    wanted = _wanted_types(count, qtype)
    questions = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict) or len(questions) >= count:
            continue
        question = str(item.get("question", "")).strip()
        opts = item.get("options") or []
        if not question or not isinstance(opts, list) or len(opts) < 2:
            continue
        options = []
        seen = set()
        for j, opt in enumerate(opts[:4]):
            if not isinstance(opt, dict):
                continue
            key = str(opt.get("key", LETTERS[len(options)])).strip().upper()[:1]
            if key not in LETTERS or key in seen:
                key = LETTERS[len(options)]
            seen.add(key)
            text = str(opt.get("text", "")).strip()
            if not text:
                continue
            options.append({"key": key, "text": text[:120]})
        if len(options) < 2:
            continue
        raw_type = str(item.get("type", wanted[len(questions)] if len(questions) < len(wanted) else "single")).lower()
        qtype_i = "multiple" if raw_type in ("multiple", "multi", "多选", "多選") else "single"
        answer = [str(a).strip().upper()[:1] for a in (item.get("answer") or [])]
        answer = [a for a in answer if a in {o["key"] for o in options}]
        answer = list(dict.fromkeys(answer))
        if qtype_i == "single":
            if not answer:
                answer = [options[0]["key"]]
            answer = answer[:1]
        else:
            if len(answer) < 2:
                # Keep it a valid multiple-choice question by promoting one more option.
                extra = next((o["key"] for o in options if o["key"] not in answer), None)
                if extra:
                    answer.append(extra)
            if len(answer) < 2:
                qtype_i = "single"
                answer = answer[:1]
        point_id = 0
        try:
            point_id = int(item.get("point_id", 0) or 0)
        except (TypeError, ValueError):
            point_id = 0
        if point_id not in valid_point_ids:
            point_id = points[len(questions) % len(points)]["id"] if points else 0
        questions.append({
            "id": len(questions) + 1,
            "type": qtype_i,
            "point_id": point_id,
            "question": question[:300],
            "options": options,
            "answer": answer,
            "explanation": str(item.get("explanation", "")).strip()[:400]
                           or ("依据要点 #%s。" % point_id),
        })
    if not questions:
        raise ValueError("没有可用的题目")
    return {
        "questions": questions,
        "source": "llm",
        "model": model,
        "count": len(questions),
    }


def generate_quiz(analysis, count=None, qtype=None, slide_count=0, language="zh"):
    """Return a quiz dict. One serial LLM call; deterministic fallback on failure.

    language='en' writes stems, options and explanations in English.
    """
    count = int(count or config.QUIZ_COUNT)
    count = max(1, min(30, count))
    qtype = (qtype or config.QUIZ_TYPE).lower()
    if qtype not in ("single", "multiple", "mixed"):
        qtype = "mixed"
    points = _points_of(analysis)
    if not points:
        return fallback_quiz(analysis, count, qtype, language=language)

    logic = ""
    if isinstance(analysis, dict):
        logic = str(analysis.get("logic") or "")[:400]
    outline = "\n".join(
        "- #%d %s%s" % (p["id"], p["text"],
                        "（第 %s 页）" % ",".join(str(n) for n in p["slides"]) if p["slides"] else "")
        for p in points
    )
    en = str(language or "").lower().startswith("en")
    if en:
        user = (
            "Write a quiz based on the following PPT key points.\n"
            "Presentation logic: %s\n"
            "Number of questions: %d\n"
            "Question type: %s\n\n"
            "Key points:\n%s\n"
            % (logic or "(not provided)", count, qtype, outline)
        )
    else:
        user = (
            "请依据以下 PPT key points 出题。\n"
            "演讲主线：%s\n"
            "题目数量：%d\n"
            "题型：%s\n\n"
            "key points：\n%s\n"
            % (logic or "（未提供）", count, qtype, outline)
        )
    try:
        content, model = llm.llm_chat(_quiz_system(language, count), user,
                                      temperature=0.3, timeout=90)
        result = _normalize(json.loads(_strip_json(content)), count, qtype, points, model)
        return result
    except Exception as exc:
        result = fallback_quiz(analysis, count, qtype, language=language)
        result["fallback_reason"] = "%s: %s" % (type(exc).__name__, str(exc)[:160])
        return result
