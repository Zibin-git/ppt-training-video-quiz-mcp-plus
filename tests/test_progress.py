"""Tests for the self-refreshing progress page."""
import unittest
import uuid

from pptquiz import progress, service

SCOPE = "test-progress-" + uuid.uuid4().hex[:8]


class ProgressTest(unittest.TestCase):
    def test_render_contains_full_timeline_and_autorefresh(self):
        page = progress.render({
            "id": "12345678", "scope": SCOPE, "state": "running",
            "stage": "正在出图", "story_index": 1, "story_count": 3,
        })
        for _key, label, _detail in progress.STEPS:
            self.assertIn(label, page)
        self.assertIn('http-equiv="refresh"', page)
        self.assertIn("location.reload", page)
        self.assertIn("第 2 / 3 个故事", page)

    def test_stage_mapping(self):
        self.assertEqual(progress.current_index({"state": "queued"}), 3)
        self.assertEqual(
            progress.current_index({"state": "running", "stage": "正在出图"}), 5
        )
        self.assertEqual(
            progress.current_index({"state": "done"}), len(progress.STEPS) - 1
        )
        self.assertEqual(progress.progress_percent({"state": "done"}), 100)

    def test_write_progress_returns_host_path(self):
        task_id = str(uuid.uuid4())
        meta = {"id": task_id, "scope": SCOPE, "state": "queued", "stage": "排队中"}
        info = progress.write_progress(meta)
        self.assertEqual(info["task_id"], task_id)
        self.assertTrue(info["host_path"])
        self.assertGreater(info["size"], 0)
        self.assertTrue(progress.path_for(task_id, SCOPE).exists())

    def test_service_progress_html_respects_scope(self):
        task_id = str(uuid.uuid4())
        service.save_meta({
            "id": task_id, "scope": SCOPE, "state": "queued", "stage": "排队中"
        })
        info = service.progress_html(task_id, scope=SCOPE)
        self.assertEqual(info["task_id"], task_id)
        with self.assertRaises(service.ToolError) as ctx:
            service.progress_html(task_id, scope="other-" + uuid.uuid4().hex[:8])
        self.assertEqual(ctx.exception.code, "TASK_NOT_FOUND")

    def test_save_meta_refreshes_page(self):
        task_id = str(uuid.uuid4())
        meta = {"id": task_id, "scope": SCOPE, "state": "queued", "stage": "排队中"}
        service.save_meta(meta)
        path = progress.path_for(task_id, SCOPE)
        self.assertTrue(path.exists())
        meta["state"] = "done"
        meta["stage"] = "完成"
        service.save_meta(meta)
        self.assertIn("完成", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
