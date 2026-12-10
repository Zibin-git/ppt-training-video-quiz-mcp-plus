# -*- coding: utf-8 -*-
"""Verify the MCP server through a real stdio session inside Docker Desktop.

This is a development smoke test, not a unit test: it starts
`docker run -i --rm pptquiz-mcp:latest` as a child process and speaks the MCP
protocol over stdio, exactly like WorkBuddy does.
"""
import asyncio
import copy
import json
import sys
import uuid
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
PPT_DIR = ROOT / "examples"
STORAGE_DIR = ROOT / ".docker-storage"
IMAGE = "pptquiz-mcp:latest"
SCOPE = "docker-smoke-" + uuid.uuid4().hex[:8]
OTHER_SCOPE = "docker-other-" + uuid.uuid4().hex[:8]


async def main():
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    params = StdioServerParameters(
        command="docker",
        args=[
            "run", "-i", "--rm",
            "--env-file", "C:/Users/hezb/.workbuddy/secrets/pptvs.env",
            "-e", "PPTVS_HOST_SHARE=%s" % ROOT.joinpath("..", "ppt-mcp-share").resolve().as_posix(),
            "-e", "PPTVS_HOST_STORAGE=%s" % ROOT.joinpath("..", "ppt-mcp-share", "storage").resolve().as_posix(),
            "-e", "PPTVS_HOST_TASKS=%s" % ROOT.joinpath("..", "ppt-mcp-share", "tasks").resolve().as_posix(),
            "-v", "%s:/ppt:ro" % PPT_DIR.as_posix(),
            "-v", "%s:/app/storage" % STORAGE_DIR.as_posix(),
            "-v", "%s:/app/tasks" % ROOT.joinpath("..", "ppt-mcp-share", "tasks").resolve().as_posix(),
            IMAGE,
        ],
        cwd=str(ROOT),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = [t.name for t in tools.tools]
            print("tools (%d): %s" % (len(names), ", ".join(sorted(names))))
            if "usage_guide" not in names:
                raise SystemExit("usage_guide tool missing")

            usage_result = await session.call_tool("usage_guide", {"scope": SCOPE})
            udata = json.loads(usage_result.content[0].text)
            checklist = udata.get("data", {}).get("checklist", {})
            print("usage checklist:", len(checklist.get("adjustable", [])),
                  "adjustable /", len(checklist.get("fixed", [])), "fixed")
            if not udata.get("ok") or not checklist.get("adjustable"):
                raise SystemExit("usage_guide failed")
            prompts = await session.list_prompts()
            pnames = [p.name for p in prompts.prompts]
            resources = await session.list_resources()
            uris = [str(r.uri) for r in resources.resources]
            print("prompts:", pnames, "resources:", uris)
            if "ppt_quiz_workflow" not in pnames or "pptquiz://usage" not in uris:
                raise SystemExit("standard prompt/resource missing")

            health = await session.call_tool("health", {"scope": SCOPE})
            payload = json.loads(health.content[0].text)
            print("health:", json.dumps(payload, ensure_ascii=False))
            if not payload.get("ok"):
                raise SystemExit("health failed")
            if payload.get("data", {}).get("scope") != SCOPE:
                raise SystemExit("health did not echo scope")
            print("isolation:", payload["data"].get("isolation"),
                  "tier:", payload["data"].get("tier"),
                  "parallel:", payload["data"].get("global_parallel"))

            paths = await session.call_tool("describe_paths", {"scope": SCOPE})
            pdata = json.loads(paths.content[0].text)
            print("paths:", json.dumps(pdata, ensure_ascii=False))
            if pdata.get("data", {}).get("mode") != "docker":
                raise SystemExit("describe_paths did not report docker mode")
            if not pdata.get("data", {}).get("host_tasks"):
                raise SystemExit("describe_paths missing host_tasks")

            artifacts = await session.call_tool(
                "list_artifacts", {"scope": SCOPE}
            )
            adata = json.loads(artifacts.content[0].text)
            print("list_artifacts:", adata.get("ok"), "tasks=",
                  len(adata.get("data", {}).get("tasks", [])))
            if not adata.get("ok"):
                raise SystemExit("list_artifacts failed")
            if adata.get("data", {}).get("scope") != SCOPE:
                raise SystemExit("list_artifacts leaked another scope")

            other = await session.call_tool(
                "list_artifacts", {"scope": OTHER_SCOPE}
            )
            odata = json.loads(other.content[0].text)
            if odata.get("data", {}).get("scope") != OTHER_SCOPE:
                raise SystemExit("second scope was not honored")
            print("scope split:", SCOPE, "vs", OTHER_SCOPE)

            sample = "/ppt/sample_presentation.pptx"
            parsed = await session.call_tool(
                "parse_ppt_from_path", {"path": sample, "scope": SCOPE}
            )
            result = json.loads(parsed.content[0].text)
            print("parse:", json.dumps(result, ensure_ascii=False)[:500])
            if not result.get("ok"):
                raise SystemExit("parse failed inside container")
            upload_id = result["data"]["upload_id"]

            cross = await session.call_tool(
                "analyze_slides", {"upload_id": upload_id, "scope": OTHER_SCOPE}
            )
            cdata = json.loads(cross.content[0].text)
            print("cross-scope upload:", cdata.get("error", {}).get("code"))
            if cdata.get("ok") or cdata.get("error", {}).get("code") != "UPLOAD_NOT_FOUND":
                raise SystemExit("cross-scope upload was not blocked")

            host_ppt = ROOT.joinpath("..", "ppt-mcp-share", "sample_presentation.pptx").resolve()
            host_parsed = await session.call_tool(
                "parse_ppt_from_path", {"path": host_ppt.as_posix(), "scope": SCOPE}
            )
            host_result = json.loads(host_parsed.content[0].text)
            print("host-path parse:", host_result.get("ok"))
            if not host_result.get("ok"):
                raise SystemExit("host path did not map into container")

            blocked = await session.call_tool(
                "parse_ppt_from_path", {"path": "/etc/passwd", "scope": SCOPE}
            )
            denied = json.loads(blocked.content[0].text)
            print("path boundary:", denied.get("error", {}).get("code"))
            if denied.get("ok") or denied.get("error", {}).get("code") != "PATH_NOT_ALLOWED":
                raise SystemExit("path allowlist did not block /etc/passwd")

            if "validate_analysis" not in names:
                raise SystemExit("validate_analysis tool missing")

            agent_payload = {
                "analysis": {
                    "logic": "测试主线",
                    "key_points": [{"id": 1, "text": "要点一：测试内容", "slides": [1]}],
                },
                "stories": [{
                    "title": "故事", "synopsis": "这是一个测试故事。",
                    "keywords": ["test"], "point_ids": [1],
                }],
                "quiz": {"questions": [{
                    "type": "single", "point_id": 1, "question": "测试题？",
                    "options": [{"key": "A", "text": "对"}, {"key": "B", "text": "错"}],
                    "answer": ["A"], "explanation": "依据要点一",
                }]},
                "scope": SCOPE,
            }
            validated = await session.call_tool("validate_analysis", agent_payload)
            vdata = json.loads(validated.content[0].text)
            print("validate_analysis:", vdata.get("ok"),
                  vdata.get("data", {}).get("valid"),
                  vdata.get("data", {}).get("fingerprint"))
            if not vdata.get("ok") or not vdata.get("data", {}).get("valid"):
                raise SystemExit(
                    "valid agent payload rejected: %s"
                    % vdata.get("data", {}).get("errors")
                )

            bad_payload = copy.deepcopy(agent_payload)
            bad_payload["stories"][0]["point_ids"] = [99]
            rejected = await session.call_tool("validate_analysis", bad_payload)
            rdata = json.loads(rejected.content[0].text)
            print("validate bad payload:", rdata.get("data", {}).get("errors"))
            if rdata.get("data", {}).get("valid"):
                raise SystemExit("dangling point_ids were not rejected")

            submitted = await session.call_tool("start_generation", {
                "stories": agent_payload["stories"],
                "analysis": agent_payload["analysis"],
                "quiz": agent_payload["quiz"],
                "analysis_source": "agent",
                "analysis_model": "docker-smoke-main",
                "quiz_enabled": False,
                "idempotency_key": "docker-agent-" + uuid.uuid4().hex[:8],
                "scope": SCOPE,
            })
            sdata = json.loads(submitted.content[0].text)
            print("agent submit:", sdata.get("ok"),
                  sdata.get("data", {}).get("analysis_source"),
                  sdata.get("data", {}).get("input_fingerprint"))
            if not sdata.get("ok") or sdata.get("data", {}).get("analysis_source") != "agent":
                raise SystemExit("agent submission failed: %s" % sdata.get("error"))
            if not sdata["data"].get("progress_html_path"):
                raise SystemExit("start_generation missing progress_html_path")

            task_id = sdata["data"]["task_id"]
            prog = await session.call_tool("progress_html", {
                "task_id": task_id, "scope": SCOPE,
            })
            pdata = json.loads(prog.content[0].text)
            print("progress page:", pdata.get("ok"),
                  pdata.get("data", {}).get("host_path"),
                  "refresh=", pdata.get("data", {}).get("auto_refresh_seconds"))
            if not pdata.get("ok") or not pdata.get("data", {}).get("auto_refresh_seconds"):
                raise SystemExit("progress_html failed")

            print("DOCKER MCP SMOKE OK")


if __name__ == "__main__":
    asyncio.run(main())
