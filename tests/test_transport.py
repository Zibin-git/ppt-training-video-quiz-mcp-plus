# -*- coding: utf-8 -*-
"""Tests for dual transport (stdio default, streamable-http for K8s)."""
import os
import unittest
from unittest.mock import patch

from pptquiz import config


class TransportConfigTests(unittest.TestCase):
    def test_default_transport_is_stdio(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(config.transport(), "stdio")
            self.assertFalse(config.is_http())

    def test_invalid_transport_falls_back_to_stdio(self):
        with patch.dict(os.environ, {"PPTVS_TRANSPORT": "websocket"}):
            self.assertEqual(config.transport(), "stdio")

    def test_http_transport_env(self):
        with patch.dict(os.environ, {"PPTVS_TRANSPORT": "streamable-http"}):
            self.assertEqual(config.transport(), "streamable-http")
            self.assertTrue(config.is_http())

    def test_http_host_port_path_defaults_and_overrides(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(config.http_host(), "0.0.0.0")
            self.assertEqual(config.http_port(), 8000)
            self.assertEqual(config.http_path(), "/mcp")
        env = {
            "PPTVS_HTTP_HOST": "127.0.0.1",
            "PPTVS_HTTP_PORT": "9001",
            "PPTVS_HTTP_PATH": "rpc",
        }
        with patch.dict(os.environ, env):
            self.assertEqual(config.http_host(), "127.0.0.1")
            self.assertEqual(config.http_port(), 9001)
            self.assertEqual(config.http_path(), "/rpc")

    def test_public_url_and_allowed_hosts(self):
        env = {
            "PPTVS_PUBLIC_URL": "https://mcp.example.com/",
            "PPTVS_HTTP_ALLOWED_HOSTS": "mcp.example.com:*;backup.example.com",
        }
        with patch.dict(os.environ, env):
            self.assertEqual(config.public_url(), "https://mcp.example.com")
            self.assertEqual(config.http_allowed_hosts(),
                             ["mcp.example.com:*", "backup.example.com"])

    def test_artifact_url_empty_without_public_url(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(config.artifact_url("t1", "zip", "alice"), "")

    def test_artifact_url_contains_scope_and_kind(self):
        env = {"PPTVS_PUBLIC_URL": "https://mcp.example.com"}
        with patch.dict(os.environ, env):
            url = config.artifact_url("task-1", "progress", "alice")
            self.assertEqual(
                url, "https://mcp.example.com/files/task-1/progress?scope=alice"
            )

    def test_describe_paths_reports_cloud_mode(self):
        env = {"PPTVS_TRANSPORT": "streamable-http",
               "PPTVS_PUBLIC_URL": "https://mcp.example.com"}
        with patch.dict(os.environ, env):
            info = config.describe_paths("alice")
            self.assertEqual(info["transport"], "streamable-http")
            self.assertEqual(info["mode"], "cloud-http")
            self.assertEqual(info["public_url"], "https://mcp.example.com")
            self.assertEqual(info["http_path"], "/mcp")
            self.assertIn("parse_ppt_base64", info["hint"])

    def test_describe_paths_local_mode_unchanged(self):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("PPTVS_")}
        with patch.dict(os.environ, clean, clear=True):
            info = config.describe_paths("alice")
            self.assertEqual(info["transport"], "stdio")
            self.assertIn(info["mode"], ("native", "docker"))
            self.assertEqual(info["public_url"], "")


class ServerContractTests(unittest.TestCase):
    def test_health_reports_transport(self):
        from pptquiz import service
        with patch.dict(os.environ, {"PPTVS_TRANSPORT": "streamable-http"}):
            result = service.health("transport-test")
            self.assertEqual(result["transport"], "streamable-http")

    def test_custom_http_routes_registered(self):
        from pptquiz.mcp_server import mcp
        paths = {getattr(route, "path", "") for route in mcp._custom_starlette_routes}
        self.assertIn("/healthz", paths)
        self.assertTrue(any("/files/" in p for p in paths))


if __name__ == "__main__":
    unittest.main()
