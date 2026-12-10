# -*- coding: utf-8 -*-
"""Tests for the deterministic checklist widget HTML."""
import re
import unittest

from pptquiz import widget
from pptquiz.mcp_server import checklist_widget_html


class WidgetTest(unittest.TestCase):
    def test_fragment_shape(self):
        h = widget.checklist_html("widget-test")
        self.assertTrue(h.startswith('<h2 class="sr-only"'))
        self.assertIn("<style>", h)
        self.assertIn("<script>", h)
        self.assertIn("</script>", h)
        self.assertNotIn("<!DOCTYPE", h)
        self.assertNotIn("<html", h)
        self.assertNotIn("__PAYLOAD__", h)

    def test_both_locales_embedded(self):
        h = widget.checklist_html("widget-test")
        for text in ("输出语言", "Output language", "MCP 固定提供", "Provided by MCP"):
            self.assertIn(text, h)

    def test_language_switch_is_client_side(self):
        h = widget.checklist_html()
        self.assertIn("qlang_en", h)
        self.assertIn("qlang_zh", h)
        self.assertIn("lang='en';render()", h)
        self.assertIn("lang='zh';render()", h)
        script_code = h.split("const L = ")[1].split(";\n", 1)[1]
        for banned in ("fetch(", "call_tool", "await ", "mcp__", "DeferExecuteTool"):
            self.assertNotIn(banned, script_code)

    def test_checkbox_and_confirm_controls(self):
        h = widget.checklist_html()
        self.assertIn('type="checkbox"', h)
        self.assertIn('type="radio"', h)
        self.assertIn("disabled checked", h)
        self.assertIn("qconfirm", h)
        self.assertIn("sendPrompt", h)
        self.assertIn("&#8599;", h)

    def test_no_raw_lt_in_payload(self):
        h = widget.checklist_html()
        payload = h.split("const L = ")[1].split(";")[0]
        self.assertNotIn("<", payload)

    def test_tool_returns_envelope(self):
        result = checklist_widget_html(scope="widget-tool")
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["scope"], "widget-tool")
        self.assertIn("<script>", result["data"]["html"])

    def test_js_syntax_if_node_available(self):
        import shutil
        import subprocess
        import tempfile
        import os
        if not shutil.which("node"):
            self.skipTest("node not installed")
        h = widget.checklist_html()
        script = re.search(r"<script>(.*?)</script>", h, re.S).group(1)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                         encoding="utf-8") as fh:
            fh.write(script)
            path = fh.name
        try:
            proc = subprocess.run(["node", "--check", path],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
