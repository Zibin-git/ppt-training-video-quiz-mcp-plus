# -*- coding: utf-8 -*-
"""Verify that artifacts survive a container restart and stay findable."""
import asyncio
import json
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
SHARE = ROOT.parent / "ppt-mcp-share"
TASK_ID = "11111111-2222-3333-4444-555555555555"


def params():
    return StdioServerParameters(
        command="docker",
        args=[
            "run", "-i", "--rm",
            "--env-file", "C:/Users/hezb/.workbuddy/secrets/pptvs.env",
            "-e", "PPTVS_HOST_SHARE=" + SHARE.as_posix(),
            "-e", "PPTVS_HOST_STORAGE=" + (SHARE / "storage").as_posix(),
            "-e", "PPTVS_HOST_TASKS=" + (SHARE / "tasks").as_posix(),
            "-v", SHARE.as_posix() + ":/ppt:ro",
            "-v", (SHARE / "storage").as_posix() + ":/app/storage",
            "-v", (SHARE / "tasks").as_posix() + ":/app/tasks",
            "pptquiz-mcp:latest",
        ],
        cwd=str(ROOT),
    )


async def one_session():
    async with stdio_client(params()) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("list_artifacts", {})
            data = json.loads(result.content[0].text)["data"]
            found = [t for t in data["tasks"] if t["id"] == TASK_ID]
            print("FOUND AFTER RESTART:", bool(found))
            if found:
                for artifact in found[0]["artifacts"]:
                    print("  ", artifact["name"], "->", artifact["host_path"])
            got = await session.call_tool(
                "get_artifact", {"task_id": TASK_ID, "kind": "html"}
            )
            envelope = json.loads(got.content[0].text)
            print("GET ARTIFACT HOST PATH:", envelope.get("data", {}).get("host_path"))
            if not found:
                raise SystemExit("artifact not found after restart")


if __name__ == "__main__":
    asyncio.run(one_session())
