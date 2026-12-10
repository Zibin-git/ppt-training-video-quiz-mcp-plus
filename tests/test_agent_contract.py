# -*- coding: utf-8 -*-
"""Agent-main-model path: strict contract, pre-queue fallback, content-aware idempotency."""
import copy
import queue
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from pptquiz import contract, service

ANALYSIS = {
    "logic": "从中心力场回顾推进到氢原子能级。",
    "key_points": [
        {"id": 1, "text": "要点一：中心力场的径向方程", "slides": [3]},
        {"id": 2, "text": "要点二：氢原子的离散能级与 Bohr 半径", "slides": [11, 12]},
    ],
    "model": "agent-main",
}
STORIES = [
    {"title": "背景", "synopsis": "从中心力场问题开始讲起。",
     "keywords": ["physics lab"], "point_ids": [1]},
    {"title": "展开", "synopsis": "进入氢原子能级的求解过程。",
     "keywords": ["energy level diagram"], "point_ids": [2]},
]
QUIZ = {
    "model": "agent-main",
    "questions": [
        {"type": "single", "point_id": 1, "question": "关于要点一，哪项正确？",
         "options": [{"key": "A", "text": "正确表述"}, {"key": "B", "text": "错误表述"}],
         "answer": ["A"], "explanation": "依据要点 #1"},
        {"type": "multiple", "point_id": 2, "question": "哪些属于氢原子内容？",
         "options": [{"key": "A", "text": "离散能级"},
                     {"key": "B", "text": "Bohr 半径"},
                     {"key": "C", "text": "无关内容"}],
         "answer": ["A", "B"], "explanation": "依据要点 #2"},
    ],
}
SLIDES = [
    {"index": 1, "title": "中心力场", "bullets": ["要点一"], "notes": "", "raw": "中心力场"},
    {"index": 2, "title": "氢原子", "bullets": ["要点二"], "notes": "", "raw": "氢原子"},
]


class AgentContractTest(unittest.TestCase):
    def setUp(self):
        self.scope = "agent-contract-" + uuid.uuid4().hex[:8]
        self._old_queue = service.TASK_QUEUE
        service.TASK_QUEUE = queue.Queue()
        self._patcher = patch.object(service, "ensure_worker")
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        service.TASK_QUEUE = self._old_queue

    def _submit(self, **overrides):
        kwargs = dict(
            stories=copy.deepcopy(STORIES),
            analysis=copy.deepcopy(ANALYSIS),
            quiz=copy.deepcopy(QUIZ),
            analysis_source="agent",
            slide_count=12,
            scope=self.scope,
            quiz_enabled=False,
        )
        kwargs.update(overrides)
        return service.start_generation(**kwargs)

    def test_valid_payload_passes_contract(self):
        result = service.validate_analysis(
            ANALYSIS, STORIES, QUIZ, slide_count=12, scope=self.scope
        )
        self.assertTrue(result["valid"])
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["fingerprint"]), 16)
        self.assertEqual(len(result["normalized"]["stories"]), 2)
        self.assertEqual(result["normalized"]["quiz"]["source"], "agent")

    def test_dangling_point_ids_are_rejected(self):
        stories = copy.deepcopy(STORIES)
        stories[0]["point_ids"] = [99]
        result = service.validate_analysis(ANALYSIS, stories, QUIZ, scope=self.scope)
        self.assertFalse(result["valid"])
        self.assertTrue(any("不存在" in e for e in result["errors"]))

    def test_duplicate_point_ids_are_rejected(self):
        analysis = copy.deepcopy(ANALYSIS)
        analysis["key_points"][1]["id"] = 1
        result = service.validate_analysis(analysis, STORIES, scope=self.scope)
        self.assertFalse(result["valid"])
        self.assertTrue(any("重复" in e for e in result["errors"]))

    def test_illegal_answer_is_rejected(self):
        quiz = copy.deepcopy(QUIZ)
        quiz["questions"][0]["answer"] = ["Z"]
        result = service.validate_analysis(ANALYSIS, STORIES, quiz, scope=self.scope)
        self.assertFalse(result["valid"])
        self.assertTrue(any("非法选项" in e for e in result["errors"]))

    def test_single_and_multiple_answer_counts_are_checked(self):
        single = copy.deepcopy(QUIZ)
        single["questions"][0]["answer"] = ["A", "B"]
        multi = copy.deepcopy(QUIZ)
        multi["questions"][1]["answer"] = ["A"]
        for quiz in (single, multi):
            result = service.validate_analysis(ANALYSIS, STORIES, quiz, scope=self.scope)
            self.assertFalse(result["valid"])

    def test_fingerprint_is_content_aware_and_order_stable(self):
        reordered = {"model": QUIZ["model"], "questions": QUIZ["questions"]}
        a = contract.fingerprint(ANALYSIS, STORIES, QUIZ)
        b = contract.fingerprint(ANALYSIS, STORIES, reordered)
        changed = copy.deepcopy(STORIES)
        changed[0]["synopsis"] += "补充一句。"
        c = contract.fingerprint(ANALYSIS, changed, QUIZ)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_agent_submission_records_provenance(self):
        result = self._submit(idempotency_key="agent-provenance")
        meta = service.load_meta(result["task_id"], self.scope)
        self.assertEqual(meta["analysis_source"], "agent")
        self.assertEqual(meta["analysis_model"], "agent-main")
        self.assertEqual(meta["quiz_source"], "agent")
        self.assertEqual(len(meta["quiz_result"]["questions"]), 2)
        self.assertEqual(meta["input_fingerprint"], result["input_fingerprint"])
        self.assertEqual(len(meta["stories"]), 2)

    def test_invalid_payload_is_rejected_before_queue(self):
        stories = copy.deepcopy(STORIES)
        stories[0]["point_ids"] = [99]
        with self.assertRaises(service.ToolError) as ctx:
            self._submit(stories=stories, idempotency_key="agent-bad")
        self.assertEqual(ctx.exception.code, "INVALID_ARGUMENT")
        self.assertEqual(service.list_tasks(scope=self.scope)["tasks"], [])

    def test_idempotency_includes_content_fingerprint(self):
        first = self._submit(idempotency_key="agent-same-key")
        second = self._submit(idempotency_key="agent-same-key")
        changed = copy.deepcopy(STORIES)
        changed[0]["synopsis"] += "新增细节。"
        third = self._submit(stories=changed, idempotency_key="agent-same-key")
        self.assertEqual(first["task_id"], second["task_id"])
        self.assertTrue(second["idempotent"])
        self.assertNotEqual(first["task_id"], third["task_id"])
        self.assertFalse(third["idempotent"])

    def test_same_key_is_isolated_across_scopes(self):
        other = "agent-other-" + uuid.uuid4().hex[:8]
        a = self._submit(idempotency_key="agent-cross-scope")
        b = service.start_generation(
            stories=copy.deepcopy(STORIES),
            analysis=copy.deepcopy(ANALYSIS),
            quiz=copy.deepcopy(QUIZ),
            analysis_source="agent",
            quiz_enabled=False,
            idempotency_key="agent-cross-scope",
            scope=other,
        )
        self.assertNotEqual(a["task_id"], b["task_id"])

    def test_fallback_rebuilds_before_queue(self):
        rebuilt = copy.deepcopy(ANALYSIS)
        rebuilt.pop("model", None)
        rebuilt["stories"] = copy.deepcopy(STORIES)
        rebuilt["source"] = "llm"
        rebuilt["model"] = "glm-4.7-flash"
        fake_quiz = {"questions": [QUIZ["questions"][0]], "source": "llm", "count": 1}
        bad_stories = copy.deepcopy(STORIES)
        bad_stories[0]["point_ids"] = [99]

        with patch.object(service.story_engine, "analyze_slides", return_value=rebuilt) as analysis_mock, \
             patch.object(service.quiz_engine, "generate_quiz", return_value=fake_quiz) as quiz_mock:
            result = self._submit(
                stories=bad_stories, quiz=None, quiz_enabled=True,
                on_invalid="fallback", slides=SLIDES,
                idempotency_key="agent-fallback",
            )
            analysis_mock.assert_called_once()
            quiz_mock.assert_called_once()

        meta = service.load_meta(result["task_id"], self.scope)
        self.assertEqual(meta["analysis_source"], "llm_fallback")
        self.assertEqual(meta["quiz_source"], "llm_fallback")
        self.assertEqual(meta["quiz_result"]["source"], "llm")
        self.assertEqual(len(meta["stories"]), 2)

    def test_fallback_without_slides_fails_closed(self):
        bad_stories = copy.deepcopy(STORIES)
        bad_stories[0]["point_ids"] = [99]
        with self.assertRaises(service.ToolError) as ctx:
            self._submit(stories=bad_stories, on_invalid="fallback")
        self.assertEqual(ctx.exception.code, "FALLBACK_UNAVAILABLE")
        self.assertEqual(service.list_tasks(scope=self.scope)["tasks"], [])

    def test_legacy_path_is_unchanged(self):
        result = service.start_generation(
            [{"title": "故事", "synopsis": "旧调用", "keywords": [], "point_ids": []}],
            quiz_enabled=False, scope=self.scope,
            idempotency_key="legacy-" + uuid.uuid4().hex[:8],
        )
        meta = service.load_meta(result["task_id"], self.scope)
        self.assertEqual(meta["analysis_source"], "legacy")
        self.assertEqual(meta["input_fingerprint"], "")
        self.assertNotIn("quiz_source", meta)

    def test_worker_keeps_agent_quiz(self):
        result = self._submit(idempotency_key="agent-worker-quiz")

        def fake_popen(cmd, **kwargs):
            out = Path(cmd[cmd.index("--out") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"fake-video")
            return type("Proc", (), {"wait": lambda self: 0})()

        with patch.object(service.story_engine, "write_story_script",
                          return_value={"script": "口播", "terms": "light", "sentences": 1}), \
             patch.object(service.subprocess, "Popen", side_effect=fake_popen), \
             patch.object(service.presentation, "build_presentation",
                          return_value=Path("presentation.html")), \
             patch.object(service, "bundle_zip", return_value=Path("presentation_bundle.zip")), \
             patch.object(service.quiz_engine, "generate_quiz") as quiz_mock:
            service._run_task(result["task_id"], scope=self.scope)
            quiz_mock.assert_not_called()

        meta = service.load_meta(result["task_id"], self.scope)
        self.assertEqual(meta["state"], "done")
        self.assertEqual(meta["quiz_result"]["source"], "agent")


if __name__ == "__main__":
    unittest.main()
