# -*- coding: utf-8 -*-
"""Tests for host <-> container path mapping used by the Docker stdio mode."""
import importlib
import os
import unittest

from pptquiz import config


class PathMappingTest(unittest.TestCase):
    def setUp(self):
        self._old = {
            k: os.environ.get(k)
            for k in ("PPTVS_HOST_SHARE", "PPTVS_HOST_STORAGE", "PPTVS_HOST_TASKS")
        }

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        importlib.reload(config)

    def _set(self, share, storage, tasks=None):
        for k, v in (("PPTVS_HOST_SHARE", share), ("PPTVS_HOST_STORAGE", storage),
                     ("PPTVS_HOST_TASKS", tasks)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        importlib.reload(config)

    def test_container_artifact_maps_to_host_path(self):
        self._set("D:/ppt-mcp-share", "D:/ppt-mcp-share/storage")
        host = config.container_to_host("/app/storage/abc/presentation.html")
        self.assertEqual(host, "D:/ppt-mcp-share/storage/abc/presentation.html")

    def test_container_ppt_maps_to_host_share(self):
        self._set("D:/ppt-mcp-share", "D:/ppt-mcp-share/storage")
        host = config.container_to_host("/ppt/demo.pptx")
        self.assertEqual(host, "D:/ppt-mcp-share/demo.pptx")

    def test_host_ppt_maps_back_to_container(self):
        self._set("D:/ppt-mcp-share", "D:/ppt-mcp-share/storage")
        container = config.host_to_container("D:\\ppt-mcp-share\\demo.pptx")
        self.assertEqual(container, "/ppt/demo.pptx")

    def test_host_storage_maps_back_to_container(self):
        self._set("D:/ppt-mcp-share", "D:/ppt-mcp-share/storage")
        container = config.host_to_container("D:/ppt-mcp-share/storage/abc/story_01.mp4")
        self.assertEqual(container, "/app/storage/abc/story_01.mp4")

    def test_unrelated_path_unchanged(self):
        self._set("D:/ppt-mcp-share", "D:/ppt-mcp-share/storage")
        self.assertEqual(config.container_to_host("/etc/passwd"), "/etc/passwd")
        self.assertEqual(config.host_to_container("C:/Users/me/x.pptx"), "C:/Users/me/x.pptx")

    def test_native_mode_has_no_mapping(self):
        self._set(None, None)
        info = config.describe_paths()
        self.assertEqual(info["mode"], "native")
        self.assertEqual(config.container_to_host("/app/storage/a/x"), "/app/storage/a/x")

    def test_container_task_meta_maps_to_host_tasks(self):
        self._set("D:/ppt-mcp-share", "D:/ppt-mcp-share/storage",
                  "D:/ppt-mcp-share/tasks")
        host = config.container_to_host("/app/tasks/abc.json")
        self.assertEqual(host, "D:/ppt-mcp-share/tasks/abc.json")

    def test_host_tasks_maps_back_to_container(self):
        self._set("D:/ppt-mcp-share", "D:/ppt-mcp-share/storage",
                  "D:/ppt-mcp-share/tasks")
        container = config.host_to_container("D:/ppt-mcp-share/tasks/abc.log")
        self.assertEqual(container, "/app/tasks/abc.log")

    def test_docker_mode_describes_mount(self):
        self._set("D:/ppt-mcp-share", "D:/ppt-mcp-share/storage",
                  "D:/ppt-mcp-share/tasks")
        info = config.describe_paths()
        self.assertEqual(info["mode"], "docker")
        self.assertEqual(info["host_share"], "D:/ppt-mcp-share")
        self.assertEqual(info["host_tasks"], "D:/ppt-mcp-share/tasks")
        self.assertIn("get_artifact", info["hint"])


if __name__ == "__main__":
    unittest.main()
