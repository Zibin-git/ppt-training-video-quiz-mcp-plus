# -*- coding: utf-8 -*-
"""Scope isolation and tier-aware scheduling tests."""
import json
import os
import time
import unittest
import uuid
from pathlib import Path

from pptquiz import config, llm, scheduler, service
from pptquiz.mcp_server import list_tasks as tool_list_tasks

STORIES = [{"title": "故事", "synopsis": "隔离测试故事", "keywords": [], "point_ids": []}]
TIER_KEYS = (
    "PPTVS_LLM_TIER",
    "PPTVS_MIN_CALL_INTERVAL",
    "PPTVS_MAX_PARALLEL",
    "PPTVS_TENANT_MAX_PARALLEL",
    "PPTVS_SCOPE_PATHS",
)


class ScopeIsolationTest(unittest.TestCase):
    def setUp(self):
        self.scope_a = "test-a-" + uuid.uuid4().hex[:8]
        self.scope_b = "test-b-" + uuid.uuid4().hex[:8]

    def test_scope_directories_are_separate(self):
        a = config.scope_dir(config.TASKS_DIR, self.scope_a)
        b = config.scope_dir(config.TASKS_DIR, self.scope_b)
        self.assertNotEqual(a, b)
        self.assertEqual(
            config.scope_dir(config.TASKS_DIR, config.DEFAULT_SCOPE),
            config.TASKS_DIR,
        )

    def test_invalid_scope_is_rejected(self):
        with self.assertRaises(service.ToolError) as ctx:
            service.list_tasks("../outside")
        self.assertEqual(ctx.exception.code, "INVALID_ARGUMENT")

    def test_tasks_are_invisible_across_scopes(self):
        a = service.start_generation(STORIES, quiz_enabled=False, scope=self.scope_a)
        b = service.start_generation(STORIES, quiz_enabled=False, scope=self.scope_b)
        self.assertNotEqual(a["task_id"], b["task_id"])

        with self.assertRaises(service.ToolError) as ctx:
            service.get_status(a["task_id"], scope=self.scope_b)
        self.assertEqual(ctx.exception.code, "TASK_NOT_FOUND")
        with self.assertRaises(service.ToolError) as ctx:
            service.get_quiz(a["task_id"], scope=self.scope_b)
        self.assertEqual(ctx.exception.code, "TASK_NOT_FOUND")
        with self.assertRaises(service.ToolError) as ctx:
            service.get_artifact(a["task_id"], scope=self.scope_b)
        self.assertEqual(ctx.exception.code, "TASK_NOT_FOUND")

        ids_a = {t["id"] for t in service.list_tasks(scope=self.scope_a)["tasks"]}
        ids_b = {t["id"] for t in service.list_tasks(scope=self.scope_b)["tasks"]}
        self.assertIn(a["task_id"], ids_a)
        self.assertNotIn(b["task_id"], ids_a)
        self.assertIn(b["task_id"], ids_b)
        self.assertNotIn(a["task_id"], ids_b)

    def test_idempotency_key_is_scope_local(self):
        kwargs = dict(stories=STORIES, quiz_enabled=False, idempotency_key="same-key")
        a1 = service.start_generation(scope=self.scope_a, **kwargs)
        a2 = service.start_generation(scope=self.scope_a, **kwargs)
        b1 = service.start_generation(scope=self.scope_b, **kwargs)
        self.assertEqual(a1["task_id"], a2["task_id"])
        self.assertFalse(a1["idempotent"])
        self.assertTrue(a2["idempotent"])
        self.assertNotEqual(a1["task_id"], b1["task_id"])
        self.assertFalse(b1["idempotent"])

    def test_upload_is_invisible_across_scopes(self):
        upload_id = str(uuid.uuid4())
        root = service.uploads_dir(self.scope_a)
        root.mkdir(parents=True, exist_ok=True)
        (root / (upload_id + ".json")).write_text(
            json.dumps({
                "id": upload_id,
                "scope": self.scope_a,
                "slides": [{"index": 1, "title": "T", "bullets": [], "notes": "", "raw": "T"}],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        self.assertTrue(service._slides_from_upload(upload_id, scope=self.scope_a))
        with self.assertRaises(service.ToolError) as ctx:
            service._slides_from_upload(upload_id, scope=self.scope_b)
        self.assertEqual(ctx.exception.code, "UPLOAD_NOT_FOUND")

    def test_scope_paths_are_not_shared(self):
        old = os.environ.get("PPTVS_SCOPE_PATHS")
        os.environ["PPTVS_SCOPE_PATHS"] = (
            self.scope_a + "=D:/allowed-alice|" + self.scope_b + "=D:/allowed-bob"
        )
        try:
            roots_a = [str(r) for r in config.allowed_path_roots(self.scope_a)]
            roots_b = [str(r) for r in config.allowed_path_roots(self.scope_b)]
            self.assertTrue(any("allowed-alice" in r for r in roots_a))
            self.assertFalse(any("allowed-alice" in r for r in roots_b))
            self.assertTrue(any("allowed-bob" in r for r in roots_b))
        finally:
            if old is None:
                os.environ.pop("PPTVS_SCOPE_PATHS", None)
            else:
                os.environ["PPTVS_SCOPE_PATHS"] = old

    def test_bad_scope_envelope(self):
        result = tool_list_tasks(scope="../../etc")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")

    def test_recent_running_task_is_not_clobbered(self):
        task_id = str(uuid.uuid4())
        meta = {
            "id": task_id,
            "scope": self.scope_a,
            "state": "running",
            "stage": "生成中",
            "updated_at": time.time(),
            "created_at": time.time(),
        }
        service.save_meta(meta)
        now = time.time()
        self.assertEqual(
            service.recover_stale_tasks(now=now, threshold=900, scope=self.scope_a),
            [],
        )
        self.assertEqual(service.load_meta(task_id, self.scope_a)["state"], "running")

        meta["updated_at"] = now - 1000
        service.meta_path(task_id, self.scope_a).write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )
        self.assertEqual(
            service.recover_stale_tasks(now=now, threshold=900, scope=self.scope_a),
            [task_id],
        )
        self.assertEqual(
            service.load_meta(task_id, self.scope_a)["state"], "interrupted"
        )


class TierSchedulingTest(unittest.TestCase):
    def setUp(self):
        self.old = {key: os.environ.get(key) for key in TIER_KEYS}

    def tearDown(self):
        for key, value in self.old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _clear_tier_env(self):
        for key in TIER_KEYS:
            os.environ.pop(key, None)

    def test_free_defaults_are_serial(self):
        self._clear_tier_env()
        os.environ["PPTVS_LLM_TIER"] = "free"
        self.assertEqual(config.global_parallel(), 1)
        self.assertEqual(config.tenant_parallel(), 1)
        self.assertEqual(config.min_call_interval(), 1.5)
        self.assertEqual(config.task_gap_seconds(), 1.5)

    def test_paid_defaults_are_parallel(self):
        self._clear_tier_env()
        os.environ["PPTVS_LLM_TIER"] = "paid"
        self.assertEqual(config.global_parallel(), 4)
        self.assertEqual(config.tenant_parallel(), 2)
        self.assertEqual(config.min_call_interval(), 0.0)
        self.assertEqual(config.task_gap_seconds(), 0.0)

    def test_free_gate_is_exclusive_and_released(self):
        self._clear_tier_env()
        os.environ["PPTVS_LLM_TIER"] = "free"
        old_gate = scheduler._GATE_PATH
        test_gate = Path(os.environ.get("TEMP", ".")) / (
            "test-gate-%s.lock" % uuid.uuid4().hex[:8]
        )
        scheduler._GATE_PATH = test_gate
        held = False
        try:
            held = scheduler._acquire_gate(timeout=2)
            self.assertTrue(held)
            self.assertTrue(test_gate.exists())
        finally:
            scheduler._release_gate(held)
            scheduler._GATE_PATH = old_gate
        self.assertFalse(test_gate.exists())

    def test_paid_call_slot_allows_configured_parallelism(self):
        self._clear_tier_env()
        os.environ["PPTVS_LLM_TIER"] = "paid"
        os.environ["PPTVS_MAX_PARALLEL"] = "3"
        gate = llm._call_slot()
        acquired = []
        try:
            for _ in range(3):
                self.assertTrue(gate.acquire(blocking=False))
                acquired.append(True)
            self.assertFalse(gate.acquire(blocking=False))
        finally:
            for _ in acquired:
                gate.release()

    def test_health_reports_isolation_and_tier(self):
        self._clear_tier_env()
        os.environ["PPTVS_LLM_TIER"] = "paid"
        result = service.health(scope="health-user")
        self.assertEqual(result["scope"], "health-user")
        self.assertEqual(result["isolation"], "scope-namespaced")
        self.assertEqual(result["tier"], "paid")
        self.assertFalse(result["sequential"])
        self.assertEqual(result["scheduler"]["tier"], "paid")


if __name__ == "__main__":
    unittest.main()
