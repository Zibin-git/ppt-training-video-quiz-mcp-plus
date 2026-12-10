"""Tests for the agent-facing usage checklist (tool/prompt/resource)."""
import asyncio
import json
import unittest

from pptquiz import config, contract, usage
from pptquiz.mcp_server import mcp, usage_guide


class UsageTest(unittest.TestCase):
    def test_guide_structure(self):
        g = usage.guide(scope="usage-test")
        self.assertTrue(g["ok"])
        self.assertEqual(g["scope"], "usage-test")
        self.assertEqual(g["version"], contract.VERSION)
        self.assertIn("checklist", g)
        self.assertIn("adjustable", g["checklist"])
        self.assertIn("fixed", g["checklist"])
        self.assertIn("defaults", g)
        self.assertTrue(g["recommended_flow"])

    def test_adjustable_covers_real_parameters(self):
        params = " ".join(item["param"] for item in usage.ADJUSTABLE)
        for expected in ("scope", "title", "quiz_enabled", "quiz_count",
                         "quiz_type", "aspect", "on_invalid",
                         "idempotency_key", "analysis_model"):
            self.assertIn(expected, params, expected)

    def test_checkbox_defaults_present(self):
        for item in usage.ADJUSTABLE:
            self.assertIn("checked", item)
            self.assertIsInstance(item["checked"], bool)
            self.assertIn("default", item)
            self.assertIn("allowed", item)
            self.assertIn("effect", item)
        self.assertTrue(any(i["checked"] for i in usage.ADJUSTABLE))
        self.assertTrue(any(not i["checked"] for i in usage.ADJUSTABLE))

    def test_fixed_items_are_locked(self):
        g = usage.guide()
        for item in g["checklist"]["fixed"]:
            self.assertTrue(item["checked"])
            self.assertTrue(item["locked"])
            self.assertTrue(item["detail"])

    def test_defaults_match_live_config(self):
        d = usage.defaults()
        self.assertEqual(d["tier"], config.llm_tier())
        self.assertEqual(d["min_call_interval"], config.min_call_interval())
        self.assertEqual(d["quiz_count"], config.QUIZ_COUNT)
        self.assertEqual(d["quiz_type"], config.QUIZ_TYPE)
        self.assertEqual(d["limits"]["stories"], contract.MAX_STORIES)

    def test_prompt_has_checkboxes_and_both_sections(self):
        text = usage.prompt_text()
        self.assertIn("- [x]", text)
        self.assertIn("- [ ]", text)
        self.assertIn("你负责（主模型）", text)
        self.assertIn("MCP 固定提供", text)
        self.assertIn("可调要求", text)
        self.assertIn("执行顺序", text)

    def test_resource_json_roundtrip(self):
        payload = json.loads(usage.resource_json())
        self.assertEqual(payload["version"], contract.VERSION)
        self.assertEqual(len(payload["checklist"]["adjustable"]),
                         len(usage.ADJUSTABLE))
        self.assertEqual(len(payload["checklist"]["fixed"]), len(usage.FIXED))

    def test_usage_guide_tool_envelope(self):
        result = usage_guide(scope="usage-tool")
        self.assertTrue(result["ok"])
        self.assertIsNone(result["error"])
        self.assertEqual(result["data"]["scope"], "usage-tool")

    def test_prompt_and_resource_are_registered(self):
        prompts = asyncio.run(mcp.list_prompts())
        resources = asyncio.run(mcp.list_resources())
        self.assertIn("ppt_quiz_workflow", [p.name for p in prompts])
        self.assertIn("pptquiz://usage", [str(r.uri) for r in resources])
        self.assertIn("pptquiz://usage/en", [str(r.uri) for r in resources])

    # ---- v2 checklist: multi-choice + language ----
    def test_language_is_first_adjustable_item(self):
        first = usage.ADJUSTABLE[0]
        self.assertEqual(first["id"], "language")
        self.assertEqual([c["value"] for c in first["choices"]], ["zh", "en"])
        self.assertTrue(first["choices"][0]["checked"])
        self.assertTrue(first["choices"][0]["recommended"])

    def test_every_item_has_choices_with_default_and_others(self):
        for item in usage.ADJUSTABLE:
            self.assertIn("choices", item)
            kinds = [c["kind"] for c in item["choices"]]
            self.assertEqual(kinds.count("default"), 1, item["id"])
            self.assertTrue(any(c["checked"] for c in item["choices"]))
            if item["id"] == "language":
                continue  # only two fixed language options, no free-fill
            self.assertEqual(kinds.count("others"), 1, item["id"])
            others = [c for c in item["choices"] if c["kind"] == "others"][0]
            self.assertTrue(others["input"])
            self.assertIsNone(others["value"])

    def test_system_options_present_on_enum_items(self):
        by_id = {i["id"]: i for i in usage.ADJUSTABLE}
        for item_id in ("quiz_type", "aspect", "on_invalid"):
            kinds = [c["kind"] for c in by_id[item_id]["choices"]]
            self.assertIn("option", kinds, item_id)

    def test_language_normalization(self):
        self.assertEqual(usage.normalize_language("EN"), "en")
        self.assertEqual(usage.normalize_language("en-US"), "en")
        self.assertEqual(usage.normalize_language("zh-CN"), "zh")
        self.assertEqual(usage.normalize_language("fr"), "zh")

    def test_guide_english_renders_all_text_in_english(self):
        g = usage.guide(scope="en-test", language="en")
        self.assertEqual(g["language"], "en")
        self.assertIn("English", g["how_to_use"])
        self.assertIn("checklist", g)
        first = g["checklist"]["adjustable"][0]
        self.assertEqual(first["label"], "Output language")
        self.assertEqual(first["choices"][1]["label"], "English")
        for item in g["checklist"]["adjustable"]:
            for choice in item["choices"]:
                self.assertNotIn("（", choice["label"])
        self.assertTrue(all("→" in step or "[Your main model]" in step
                            for step in g["recommended_flow"][:1]))

    def test_chinese_guide_stays_default(self):
        g = usage.guide()
        self.assertEqual(g["language"], "zh")
        self.assertEqual(g["checklist"]["adjustable"][0]["label"], "输出语言")

    def test_english_prompt_uses_english_headings(self):
        text = usage.prompt_text(language="en")
        self.assertIn("## Your responsibility (main model)", text)
        self.assertIn("## Adjustable requirements", text)
        self.assertIn("## Execution order", text)
        self.assertNotIn("## 可调要求", text)

    def test_prompt_language_matches_supplied_data(self):
        data = usage.guide(language="en")
        text = usage.prompt_text(data=data)
        self.assertIn("## Adjustable requirements", text)

    def test_english_resource_is_english(self):
        payload = json.loads(usage.resource_json(language="en"))
        self.assertEqual(payload["language"], "en")
        self.assertEqual(payload["checklist"]["adjustable"][0]["label"], "Output language")

    def test_usage_guide_tool_language(self):
        zh = usage_guide(scope="lang-tool", language="zh")
        en = usage_guide(scope="lang-tool", language="en")
        self.assertEqual(zh["data"]["language"], "zh")
        self.assertEqual(en["data"]["language"], "en")
        self.assertEqual(en["data"]["checklist"]["adjustable"][0]["label"], "Output language")

    def test_bundle_has_complete_both_locales(self):
        bundle = usage.guide_bundle(scope="lang-both")
        self.assertEqual(bundle["language"], "zh")
        self.assertEqual(bundle["language_switch"], "client-side")
        self.assertEqual(set(bundle["locales"]), {"zh", "en"})
        zh, en = bundle["locales"]["zh"], bundle["locales"]["en"]
        self.assertEqual(zh["language"], "zh")
        self.assertEqual(en["language"], "en")
        self.assertEqual(len(zh["checklist"]["adjustable"]),
                         len(en["checklist"]["adjustable"]))
        self.assertEqual(len(zh["checklist"]["fixed"]),
                         len(en["checklist"]["fixed"]))
        for key in ("how_to_use", "recommended_flow", "agent_responsibility",
                    "mcp_responsibility", "defaults"):
            self.assertIn(key, zh)
            self.assertIn(key, en)
        self.assertNotEqual(zh["how_to_use"], en["how_to_use"])
        self.assertNotEqual(zh["recommended_flow"][0], en["recommended_flow"][0])

    def test_bundle_every_item_has_bilingual_labels(self):
        bundle = usage.guide_bundle()
        for lang in ("zh", "en"):
            for item in bundle["locales"][lang]["checklist"]["adjustable"]:
                self.assertTrue(item["label"])
                for choice in item["choices"]:
                    self.assertTrue(choice["label"])
            for item in bundle["locales"][lang]["checklist"]["fixed"]:
                self.assertTrue(item["label"])
        zh_labels = [i["label"] for i in bundle["locales"]["zh"]["checklist"]["adjustable"]]
        en_labels = [i["label"] for i in bundle["locales"]["en"]["checklist"]["adjustable"]]
        self.assertNotEqual(zh_labels, en_labels)

    def test_usage_guide_tool_both_returns_locales(self):
        result = usage_guide(scope="lang-both-tool", language="both")
        data = result["data"]
        self.assertTrue(result["ok"])
        self.assertEqual(data["language"], "zh")
        self.assertIn("locales", data)
        self.assertEqual(data["locales"]["en"]["checklist"]["adjustable"][0]["label"],
                         "Output language")
        self.assertIn("language='both'", data["locales"]["zh"]["recommended_flow"][0])

    def test_usage_guide_tool_both_aliases(self):
        for alias in ("bilingual", "all", "BOTH"):
            data = usage_guide(scope="alias", language=alias)["data"]
            self.assertIn("locales", data, alias)

    def test_bundle_prompt_text_inherits_locale(self):
        bundle = usage.guide_bundle()
        zh_text = usage.prompt_text(data=bundle["locales"]["zh"])
        en_text = usage.prompt_text(data=bundle["locales"]["en"])
        self.assertIn("## 可调要求", zh_text)
        self.assertIn("## Adjustable requirements", en_text)
        self.assertNotIn("## 可调要求", en_text)

    def test_widget_controls_documented_in_both_locales(self):
        for lang in ("zh", "en"):
            text = usage.guide(language=lang)["how_to_use"]
            self.assertIn("checkbox", text.lower())
            self.assertIn("disabled", text.lower())

    def test_prompt_documents_checkbox_controls(self):
        for lang in ("zh", "en"):
            text = usage.prompt_text(language=lang)
            self.assertIn("checkbox", text.lower())
            self.assertIn("default", text.lower())


if __name__ == "__main__":
    unittest.main()
