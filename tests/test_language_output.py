# -*- coding: utf-8 -*-
"""Tests that output language propagates to voice, quiz and HTML."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pptquiz import config, presentation, quiz_engine, scene_engine, service, story_engine


class LanguageOutputTest(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("PPTVS_VOICE")
        os.environ.pop("PPTVS_VOICE", None)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("PPTVS_VOICE", None)
        else:
            os.environ["PPTVS_VOICE"] = self._old

    def test_voice_for_language(self):
        self.assertEqual(config.voice_for("zh"), "zh-CN-XiaoxiaoNeural")
        self.assertEqual(config.voice_for("en"), "en-US-JennyNeural")
        self.assertEqual(config.voice_for("en-US"), "en-US-JennyNeural")
        os.environ["PPTVS_VOICE"] = "fr-FR-DeniseNeural"
        self.assertEqual(config.voice_for("en"), "fr-FR-DeniseNeural")

    def test_scene_sentence_split_en(self):
        zh = scene_engine.split_sentences("第一句。第二句！")
        en = scene_engine.split_sentences("First sentence. Second sentence!", language="en")
        self.assertEqual(len(zh), 2)
        self.assertEqual(len(en), 2)

    def test_story_script_en_prompt(self):
        with patch.object(story_engine, "llm_chat", return_value=(
            "<script>Hello there. This is a test.</script>\n<terms>stage, desk</terms>", "m"
        )) as mock:
            result = story_engine.write_story_script(
                {"title": "T", "synopsis": "S", "keywords": ["k"]},
                {"logic": "L"}, language="en",
            )
        system = mock.call_args[0][0]
        self.assertIn("conversational English", system)
        self.assertIn("Hello there", result["script"])

    def test_quiz_system_en(self):
        system = quiz_engine._quiz_system("en", 5)
        self.assertIn("MUST be written in English", system)
        zh = quiz_engine._quiz_system("zh", 5)
        self.assertIn("培训考核出题专家", zh)

    def test_fallback_quiz_en(self):
        analysis = {"key_points": [
            {"id": 1, "text": "Photosynthesis converts light into energy.", "slides": [1]},
            {"id": 2, "text": "Chlorophyll absorbs sunlight.", "slides": [2]},
        ], "logic": "Plant biology"}
        quiz = quiz_engine.fallback_quiz(analysis, count=4, qtype="mixed", language="en")
        self.assertTrue(quiz["questions"])
        for q in quiz["questions"]:
            self.assertTrue(q["question"])
            self.assertNotIn("下列", q["question"])
            for opt in q["options"]:
                self.assertTrue(opt["text"])
                self.assertNotIn("并非", opt["text"])

    def test_presentation_en(self):
        meta = {
            "title": "Test", "language": "en", "slide_count": 2,
            "analysis": {"logic": "Logic line", "key_points": [{"id": 1, "text": "Point one"}]},
            "quiz": {"enabled": True},
            "quiz_result": {"questions": [{
                "id": 1, "type": "single", "point_id": 1, "question": "What is correct?",
                "options": [{"key": "A", "text": "Answer A"}], "answer": ["A"],
                "explanation": "See point one.",
            }]},
        }
        stories = [{"title": "Story 1", "synopsis": "A story", "keywords": ["k"],
                    "video_file": "story_01.mp4"}]
        with tempfile.TemporaryDirectory() as td:
            p = presentation.build_presentation(meta, stories, Path(td))
            text = p.read_text(encoding="utf-8")
        self.assertIn('<html lang="en">', text)
        for expected in ("Start presentation", "Assessment result", "Correct!", "Try again",
                         "Your answer:", "key points"):
            self.assertIn(expected, text)
        self.assertNotIn("开始演讲", text)
        self.assertNotIn("考核成绩", text)

    def test_presentation_zh_default(self):
        meta = {"title": "测试", "slide_count": 2,
                "analysis": {"logic": "主线", "key_points": [{"id": 1, "text": "要点"}]},
                "quiz": {"enabled": False}}
        with tempfile.TemporaryDirectory() as td:
            p = presentation.build_presentation(meta, [], Path(td))
            text = p.read_text(encoding="utf-8")
        self.assertIn('<html lang="zh-CN">', text)
        self.assertIn("开始演讲", text)

    def test_start_generation_stores_language(self):
        with patch.object(service, "save_meta") as save, \
             patch.object(service, "ensure_worker"), \
             patch.object(service, "TASK_QUEUE") as queue:
            result = service.start_generation(
                [{"title": "T", "synopsis": "S", "keywords": [], "point_ids": []}],
                quiz_enabled=False, language="en", scope="lang-meta",
            )
        meta = save.call_args[0][0]
        self.assertEqual(meta["language"], "en")
        self.assertTrue(result["task_id"])

    def test_envelope_accepts_language(self):
        from pptquiz.mcp_server import start_generation as tool_start
        with patch.object(service, "start_generation", return_value={"task_id": "t"}) as mock:
            tool_start([], language="en", scope="lang-tool")
        self.assertEqual(mock.call_args[1]["language"], "en")


if __name__ == "__main__":
    unittest.main()
