# -*- coding: utf-8 -*-
"""Tests for the artifact sink (route 1: push to user-owned S3 storage)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pptquiz import artifact_sink


class _FakeS3Client:
    """Records put_object calls and fabricates presigned URLs."""

    def __init__(self):
        self.puts = []
        self.presigns = []

    def put_object(self, Bucket, Key, Body, ContentType):
        data = Body.read()
        self.puts.append({"Bucket": Bucket, "Key": Key,
                          "size": len(data), "ContentType": ContentType})

    def generate_presigned_url(self, Operation, Params, ExpiresIn):
        self.presigns.append({"op": Operation, "key": Params["Key"],
                              "expires": ExpiresIn})
        return "https://signed.example/%s?sig=abc" % Params["Key"]


def _make_task_dir(story_count=2):
    tmp = Path(tempfile.mkdtemp(prefix="pptquiz-sink-"))
    (tmp / "presentation.html").write_text("<html></html>", encoding="utf-8")
    (tmp / "presentation_bundle.zip").write_bytes(b"PK\x03\x04zip")
    for i in range(1, story_count + 1):
        (tmp / ("story_%02d.mp4" % i)).write_bytes(b"\x00mp4" * 10)
    stories = [{"video_file": "story_%02d.mp4" % i}
               for i in range(1, story_count + 1)]
    return tmp, stories


class SinkDisabledTest(unittest.TestCase):
    def tearDown(self):
        for var in ("PPTVS_S3_ENDPOINT", "PPTVS_S3_BUCKET",
                    "PPTVS_S3_ACCESS_KEY", "PPTVS_S3_SECRET_KEY",
                    "PPTVS_S3_REGION", "PPTVS_S3_PREFIX",
                    "PPTVS_S3_PRESIGN_EXPIRES"):
            os.environ.pop(var, None)

    def test_disabled_without_env(self):
        self.assertFalse(artifact_sink.enabled())
        tmp, stories = _make_task_dir()
        self.assertIsNone(artifact_sink.upload_task(tmp, "t1", "s", stories))

    def test_partial_env_is_disabled(self):
        os.environ["PPTVS_S3_ENDPOINT"] = "https://r2.example"
        os.environ["PPTVS_S3_BUCKET"] = "bucket"
        # no keys -> disabled
        self.assertFalse(artifact_sink.enabled())

    def test_presign_expires_clamped(self):
        os.environ["PPTVS_S3_PRESIGN_EXPIRES"] = "999999999"
        self.assertEqual(artifact_sink.presign_expires(), 7 * 24 * 3600)
        os.environ["PPTVS_S3_PRESIGN_EXPIRES"] = "1"
        self.assertEqual(artifact_sink.presign_expires(), 60)
        os.environ["PPTVS_S3_PRESIGN_EXPIRES"] = "junk"
        self.assertEqual(artifact_sink.presign_expires(), 604800)


class SinkEnabledTest(unittest.TestCase):
    def setUp(self):
        self._old = {v: os.environ.get(v) for v in
                     ("PPTVS_S3_ENDPOINT", "PPTVS_S3_BUCKET",
                      "PPTVS_S3_ACCESS_KEY", "PPTVS_S3_SECRET_KEY",
                      "PPTVS_S3_REGION", "PPTVS_S3_PREFIX")}
        os.environ["PPTVS_S3_ENDPOINT"] = "https://r2.example/"
        os.environ["PPTVS_S3_BUCKET"] = "artifacts"
        os.environ["PPTVS_S3_ACCESS_KEY"] = "ak"
        os.environ["PPTVS_S3_SECRET_KEY"] = "sk"
        os.environ["PPTVS_S3_PREFIX"] = "pptquiz"

    def tearDown(self):
        for v, old in self._old.items():
            if old is None:
                os.environ.pop(v, None)
            else:
                os.environ[v] = old

    def test_upload_uploads_and_signs_all_artifacts(self):
        fake = _FakeS3Client()
        with mock.patch.object(artifact_sink, "_client", return_value=fake):
            tmp, stories = _make_task_dir()
            result = artifact_sink.upload_task(tmp, "task-1", "scope-a", stories)
        self.assertIsNotNone(result)
        self.assertEqual(result["bucket"], "artifacts")
        self.assertEqual(result["provider"], "s3")
        # html + zip + 2 mp4 = 4 files, no errors
        self.assertEqual(len(result["files"]), 4)
        self.assertEqual(result["errors"], {})
        keys = [p["Key"] for p in fake.puts]
        self.assertIn("pptquiz/scope-a/task-1/presentation.html", keys)
        self.assertIn("pptquiz/scope-a/task-1/presentation_bundle.zip", keys)
        self.assertIn("pptquiz/scope-a/task-1/story_01.mp4", keys)
        # presigned URL per file with the configured lifetime
        self.assertEqual(len(fake.presigns), 4)
        self.assertTrue(all(p["expires"] == 604800 for p in fake.presigns))
        for name, info in result["files"].items():
            self.assertIn("https://signed.example/", info["url"])

    def test_content_types(self):
        fake = _FakeS3Client()
        with mock.patch.object(artifact_sink, "_client", return_value=fake):
            tmp, stories = _make_task_dir()
            artifact_sink.upload_task(tmp, "t", "s", stories)
        types = {p["Key"].split("/")[-1]: p["ContentType"] for p in fake.puts}
        self.assertEqual(types["presentation.html"], "text/html; charset=utf-8")
        self.assertEqual(types["presentation_bundle.zip"], "application/zip")
        self.assertEqual(types["story_01.mp4"], "video/mp4")

    def test_missing_files_are_skipped_not_errors(self):
        tmp, stories = _make_task_dir(story_count=1)
        (tmp / "story_01.mp4").unlink()  # story claims a file that's absent
        fake = _FakeS3Client()
        with mock.patch.object(artifact_sink, "_client", return_value=fake):
            result = artifact_sink.upload_task(tmp, "t", "s", stories)
        # html + zip only; the vanished mp4 is not an error
        self.assertEqual(len(result["files"]), 2)
        self.assertEqual(result["errors"], {})

    def test_per_file_failure_recorded(self):
        fake = _FakeS3Client()
        calls = {"n": 0}

        def flaky_put(Bucket, Key, Body, ContentType):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("boom")

        fake.put_object = flaky_put
        with mock.patch.object(artifact_sink, "_client", return_value=fake):
            tmp, stories = _make_task_dir()
            result = artifact_sink.upload_task(tmp, "t", "s", stories)
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("RuntimeError", result["errors"]["presentation.html"])
        self.assertGreaterEqual(len(result["files"]), 2)


class ServiceIntegrationTest(unittest.TestCase):
    """_run_task tail stores artifact_urls in meta when the sink is on."""

    def test_status_includes_artifact_urls(self):
        from pptquiz import config, service
        import tempfile, shutil, json
        tmp = Path(tempfile.mkdtemp(prefix="pptquiz-status-"))
        old_tasks, old_storage = config.TASKS_DIR, config.STORAGE
        config.TASKS_DIR = tmp / "tasks"
        config.STORAGE = tmp / "storage"
        try:
            task_id = "11111111-2222-3333-4444-555555555555"
            tasks_sub = service.tasks_dir("test-sink")
            tasks_sub.mkdir(parents=True, exist_ok=True)
            meta = {
                "id": task_id, "scope": "test-sink", "state": "done",
                "stage": "x", "stories": [], "slide_count": 0,
                "artifact_urls": {"provider": "s3", "files": {}},
            }
            (tasks_sub / (task_id + ".json")).write_text(
                json.dumps(meta), encoding="utf-8")
            st = service.get_status(task_id, scope="test-sink")
            self.assertEqual(st["artifact_urls"]["provider"], "s3")
        finally:
            config.TASKS_DIR, config.STORAGE = old_tasks, old_storage
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
