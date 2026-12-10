# -*- coding: utf-8 -*-
"""Offline smoke tests: no network, no real LLM, no FFmpeg."""
import os
import unittest

from pptquiz import quiz_engine, service

SLIDES = [
    {
        "index": 1,
        "title": "项目背景",
        "bullets": ["客户需求变化快", "交付周期长"],
        "notes": "",
        "raw": "项目背景 客户需求变化快 交付周期长",
    },
    {
        "index": 2,
        "title": "解决方案",
        "bullets": ["引入自动化流水线", "统一制品版本"],
        "notes": "",
        "raw": "解决方案 引入自动化流水线 统一制品版本",
    },
]


class SmokeTest(unittest.TestCase):
    def setUp(self):
        self._old_provider = os.environ.get("PPTVS_LLM_PROVIDER")
        self._old_key = os.environ.get("ZHIPU_API_KEY")
        os.environ["PPTVS_LLM_PROVIDER"] = "placeholder"
        os.environ.pop("ZHIPU_API_KEY", None)

    def tearDown(self):
        if self._old_provider is None:
            os.environ.pop("PPTVS_LLM_PROVIDER", None)
        else:
            os.environ["PPTVS_LLM_PROVIDER"] = self._old_provider
        if self._old_key is None:
            os.environ.pop("ZHIPU_API_KEY", None)
        else:
            os.environ["ZHIPU_API_KEY"] = self._old_key

    def test_health_offline(self):
        result = service.health()
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "placeholder")
        self.assertFalse(result["key_present"])

    def test_analyze_fallback(self):
        result = service.analyze(slides=SLIDES, focus="离线测试")
        self.assertTrue(result["stories"])
        self.assertTrue(result["key_points"])
        self.assertEqual(result.get("source"), "local_fallback")

    def test_quiz_fallback(self):
        analysis = service.analyze(slides=SLIDES)
        quiz = quiz_engine.generate_quiz(analysis, count=6, qtype="mixed")
        self.assertEqual(quiz["count"], 6)
        self.assertTrue(all(q["answer"] for q in quiz["questions"]))

    def test_status_unknown_task(self):
        with self.assertRaises(ValueError):
            service.get_status("00000000-0000-0000-0000-000000000000")


if __name__ == "__main__":
    unittest.main()
