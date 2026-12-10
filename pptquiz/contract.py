# -*- coding: utf-8 -*-
"""Strict contract for agent-supplied structured analysis.

The agent's main model owns the *intelligent* part (key points, story chain,
quiz). The MCP server owns everything deterministic: validation, queueing,
script/image/TTS/video production, HTML/zip packaging, scope isolation and
artifact retrieval. This module is the boundary between the two.

Design rules:
- Reject, never silently drop. A dangling ``point_ids`` is an error, not a
  field to be quietly ignored (the old ``_clean_stories`` used to do that).
- Pure functions only: no env, no IO, no LLM. Fully unit-testable.
- ``fingerprint()`` feeds the idempotency key so the same key with different
  content can no longer collide on an existing task.
"""
import hashlib
import json
from typing import Optional

VERSION = 1
MAX_POINTS = 24
MAX_STORIES = 12
MAX_QUESTIONS = 30
MAX_OPTIONS = 6


def _text(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _slide_numbers(value) -> list:
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        number = _int(item, 0)
        if number > 0 and number not in result:
            result.append(number)
    return result[:12]


def _key_points(analysis, errors: list) -> tuple:
    if not isinstance(analysis, dict):
        errors.append("analysis 必须是对象")
        return [], set()
    raw = analysis.get("key_points")
    if not isinstance(raw, list) or not raw:
        errors.append("analysis.key_points 必须是非空数组")
        return [], set()
    if len(raw) > MAX_POINTS:
        errors.append("key_points 超过 %d 条" % MAX_POINTS)
        raw = raw[:MAX_POINTS]

    points = []
    seen = set()
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            errors.append("key_points[%d] 必须是对象" % index)
            continue
        point_id = _int(item.get("id"), 0)
        text = _text(item.get("text"), 200)
        if point_id <= 0:
            errors.append("key_points[%d].id 必须是正整数" % index)
            continue
        if point_id in seen:
            errors.append("key_points id 重复：%d" % point_id)
            continue
        if not text:
            errors.append("key_points[%d].text 不能为空" % index)
            continue
        seen.add(point_id)
        points.append({
            "id": point_id,
            "text": text,
            "slides": _slide_numbers(item.get("slides")),
        })
    if not points:
        errors.append("没有可用的 key_points")
    return points, seen


def _stories(raw, valid_ids: set, errors: list) -> list:
    if not isinstance(raw, list) or not raw:
        errors.append("stories 必须是非空数组")
        return []
    if len(raw) > MAX_STORIES:
        errors.append("stories 超过 %d 个" % MAX_STORIES)
        raw = raw[:MAX_STORIES]

    stories = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            errors.append("stories[%d] 必须是对象" % index)
            continue
        title = _text(item.get("title"), 80) or ("故事 %d" % index)
        synopsis = _text(item.get("synopsis"), 600)
        if not synopsis:
            errors.append("stories[%d].synopsis 不能为空" % index)
            continue

        raw_keywords = item.get("keywords") or []
        if not isinstance(raw_keywords, list):
            raw_keywords = []
        keywords = []
        for keyword in raw_keywords:
            clean = _text(keyword, 80)
            if clean and clean not in keywords:
                keywords.append(clean)
        keywords = keywords[:8]

        raw_ids = item.get("point_ids") or []
        if not isinstance(raw_ids, list):
            raw_ids = []
        point_ids = []
        for value in raw_ids:
            number = _int(value, 0)
            if number <= 0 or number not in valid_ids:
                errors.append(
                    "stories[%d].point_ids 引用了不存在的要点 id：%s" % (index, value)
                )
                continue
            if number not in point_ids:
                point_ids.append(number)
        if not point_ids:
            errors.append("stories[%d].point_ids 不能为空" % index)
            continue

        stories.append({
            "title": title,
            "synopsis": synopsis,
            "keywords": keywords,
            "point_ids": point_ids,
        })
    return stories


def _quiz(raw, valid_ids: set, errors: list) -> Optional[dict]:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        errors.append("quiz 必须是对象")
        return None
    raw_questions = raw.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        errors.append("quiz.questions 必须是非空数组")
        return None
    if len(raw_questions) > MAX_QUESTIONS:
        errors.append("quiz.questions 超过 %d 题" % MAX_QUESTIONS)
        raw_questions = raw_questions[:MAX_QUESTIONS]

    questions = []
    for index, item in enumerate(raw_questions, 1):
        if not isinstance(item, dict):
            errors.append("quiz.questions[%d] 必须是对象" % index)
            continue
        question = _text(item.get("question"), 300)
        if not question:
            errors.append("quiz.questions[%d].question 不能为空" % index)
            continue

        raw_options = item.get("options") or []
        if not isinstance(raw_options, list) or len(raw_options) < 2:
            errors.append("quiz.questions[%d].options 至少需要 2 项" % index)
            continue
        options = []
        option_keys = set()
        for opt_index, opt in enumerate(raw_options[:MAX_OPTIONS], 1):
            if not isinstance(opt, dict):
                errors.append("quiz.questions[%d].options[%d] 必须是对象" % (index, opt_index))
                continue
            key = _text(opt.get("key"), 2).upper()
            text = _text(opt.get("text"), 120)
            if not key or not text:
                errors.append("quiz.questions[%d].options[%d] 缺少 key 或 text" % (index, opt_index))
                continue
            if key in option_keys:
                errors.append("quiz.questions[%d].options key 重复：%s" % (index, key))
                continue
            option_keys.add(key)
            options.append({"key": key, "text": text})
        if len(options) < 2:
            errors.append("quiz.questions[%d] 没有足够的合法选项" % index)
            continue

        raw_answer = item.get("answer") or []
        if not isinstance(raw_answer, list):
            raw_answer = []
        answer = []
        for value in raw_answer:
            key = _text(value, 2).upper()
            if key not in option_keys:
                errors.append(
                    "quiz.questions[%d].answer 含非法选项：%s" % (index, value)
                )
                continue
            if key not in answer:
                answer.append(key)
        if not answer:
            errors.append("quiz.questions[%d].answer 不能为空" % index)
            continue

        kind = str(item.get("type", "single") or "single").strip().lower()
        multiple = kind in ("multiple", "multi", "多选", "多選")
        if multiple and len(answer) < 2:
            errors.append("quiz.questions[%d] 是多选题但只有一个正确答案" % index)
            continue
        if not multiple and len(answer) > 1:
            errors.append("quiz.questions[%d] 是单选题但有多个正确答案" % index)
            continue

        point_id = _int(item.get("point_id"), 0)
        if point_id and point_id not in valid_ids:
            errors.append(
                "quiz.questions[%d].point_id 引用了不存在的要点 id：%s" % (index, point_id)
            )
            continue

        questions.append({
            "id": len(questions) + 1,
            "type": "multiple" if multiple else "single",
            "point_id": point_id,
            "question": question,
            "options": options,
            "answer": answer,
            "explanation": _text(item.get("explanation"), 400)
                           or ("依据要点 #%s。" % point_id),
        })
    if not questions:
        return None
    return {
        "questions": questions,
        "source": "agent",
        "model": _text(raw.get("model"), 80),
        "count": len(questions),
    }


def validate(analysis, stories, quiz=None, slide_count: int = 0) -> tuple:
    """Return ``(normalized, errors)``. Caller decides reject vs fallback."""
    errors = []
    points, valid_ids = _key_points(analysis, errors)
    clean_stories = _stories(stories, valid_ids, errors)
    clean_quiz = _quiz(quiz, valid_ids, errors) if quiz is not None else None
    if quiz is not None and clean_quiz is None and not errors:
        errors.append("quiz 中没有可用的题目")

    normalized_analysis = {
        "logic": _text((analysis or {}).get("logic"), 600) if isinstance(analysis, dict) else "",
        "key_points": points,
    }
    for field in ("source", "model", "focus", "input_fingerprint"):
        if isinstance(analysis, dict) and field in analysis:
            normalized_analysis[field] = analysis[field]
    normalized = {
        "analysis": normalized_analysis,
        "stories": clean_stories,
        "quiz": clean_quiz,
        "slide_count": max(0, _int(slide_count, 0)),
        "contract_version": VERSION,
    }
    return normalized, errors


def fingerprint(analysis, stories, quiz=None) -> str:
    """Stable 16-hex content hash for idempotency key derivation."""
    payload = {"a": analysis or {}, "s": stories or [], "q": quiz or None}
    raw = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
