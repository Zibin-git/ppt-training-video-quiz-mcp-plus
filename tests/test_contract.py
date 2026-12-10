# -*- coding: utf-8 -*-
"""Contract tests: tool names, error envelope, idempotency, path allowlist."""
import os
import unittest
import uuid

from pptquiz import service
from pptquiz.mcp_server import mcp, start_generation

EXPECTED_TOOLS = {
    "usage_guide",
    "checklist_widget_html",
    "progress_html",
    "health",
    "describe_paths",
    "parse_ppt_from_path",
    "parse_ppt_base64",
    "analyze_slides",
    "validate_analysis",
    "start_generation",
    "get_task_status",
    "list_tasks",
    "list_artifacts",
    "wait_for_task",
    "get_quiz",
    "get_artifact",
}

STORIES = [{"title": "故事", "synopsis": "测试用故事梗概", "keywords": [], "point_ids": []}]


class ContractTest(unittest.TestCase):
    def setUp(self):
        self._old_provider = os.environ.get("PPTVS_LLM_PROVIDER")
        self._old_key = os.environ.get("ZHIPU_API_KEY")
        os.environ["PPTVS_LLM_PROVIDER"] = "placeholder"
        os.environ.pop("ZHIPU_API_KEY", None)

    def tearDown(self):
        for name, value in (("PPTVS_LLM_PROVIDER", self._old_provider),
                            ("ZHIPU_API_KEY", self._old_key)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_tool_names_contract(self):
        names = {tool.name for tool in mcp._tool_manager.list_tools()}
        self.assertEqual(names, EXPECTED_TOOLS)

    def test_envelope_success(self):
        result = start_generation(
            STORIES, quiz_enabled=False, idempotency_key="contract-success"
        )
        self.assertTrue(result["ok"])
        self.assertIsNone(result["error"])
        self.assertIn("task_id", result["data"])
        self.assertIn("progress_html_path", result["data"])
        self.assertIsInstance(result["data"], dict)

    def test_envelope_error_structured(self):
        result = start_generation([], quiz_enabled=False)
        self.assertFalse(result["ok"])
        self.assertIsNone(result["data"])
        self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
        self.assertFalse(result["error"]["retryable"])
        self.assertTrue(result["error"]["message"])

    def test_path_not_allowed(self):
        result = mcp._tool_manager  # ensure server object importable
        self.assertIsNotNone(result)
        bad = os.path.join(
            os.environ.get("WINDIR", r"C:\Windows"), "System32", "drivers", "etc", "hosts"
        )
        if not os.path.isfile(bad):
            self.skipTest("no out-of-root file available")
        outcome = None
        for tool in mcp._tool_manager.list_tools():
            if tool.name == "parse_ppt_from_path":
                outcome = tool.fn(bad)
                break
        self.assertIsNotNone(outcome)
        self.assertFalse(outcome["ok"])
        self.assertEqual(outcome["error"]["code"], "PATH_NOT_ALLOWED")

    def test_invalid_file_format(self):
        text_file = os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "pptquiz", "__init__.py"
        )
        if not os.path.isfile(text_file):
            self.skipTest("no __init__.py available")
        outcome = None
        for tool in mcp._tool_manager.list_tools():
            if tool.name == "parse_ppt_from_path":
                outcome = tool.fn(text_file)
                break
        self.assertFalse(outcome["ok"])
        self.assertEqual(outcome["error"]["code"], "INVALID_ARGUMENT")

    def test_idempotency_same_task(self):
        key = "contract-idem-" + uuid.uuid4().hex[:8]
        first = service.start_generation(
            STORIES, quiz_enabled=False, idempotency_key=key
        )
        second = service.start_generation(
            STORIES, quiz_enabled=False, idempotency_key=key
        )
        self.assertEqual(first["task_id"], second["task_id"])
        self.assertFalse(first["idempotent"])
        self.assertTrue(second["idempotent"])

    def test_no_key_creates_distinct_tasks(self):
        a = service.start_generation(STORIES, quiz_enabled=False)
        b = service.start_generation(STORIES, quiz_enabled=False)
        self.assertNotEqual(a, b)

    def test_empty_idempotency_key_rejected(self):
        with self.assertRaises(service.ToolError) as ctx:
            service.start_generation(
                STORIES, quiz_enabled=False, idempotency_key="   "
            )
        self.assertEqual(ctx.exception.code, "INVALID_ARGUMENT")


if __name__ == "__main__":
    unittest.main()
