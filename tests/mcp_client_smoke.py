# -*- coding: utf-8 -*-
"""Local stdio MCP client harness: list tools and call health()."""
import asyncio
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv" / "Scripts" / ("python.exe" if sys.platform == "win32" else "python")


async def main():
    params = StdioServerParameters(
        command=str(PYTHON),
        args=["-m", "pptquiz.mcp_server"],
        cwd=str(ROOT),
        env={"PPTVS_LLM_PROVIDER": "placeholder", "ZHIPU_API_KEY": ""},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = [tool.name for tool in tools.tools]
            print("tools:", names)
            import json
            result = await session.call_tool("health", {})
            health = json.loads(result.content[0].text)
            print("health:", health["ok"], health["data"]["provider"])

            bad = await session.call_tool("get_task_status", {"task_id": "not-a-uuid"})
            bad_result = json.loads(bad.content[0].text)
            print("error shape:", bad_result["ok"], bad_result["error"]["code"])

            sample = ROOT / "examples" / "sample_presentation.pptx"
            if sample.exists():
                parsed = await session.call_tool(
                    "parse_ppt_from_path", {"path": str(sample)}
                )
                parsed_result = json.loads(parsed.content[0].text)
                print("parse:", parsed_result["ok"], parsed_result["data"]["upload_id"])
                upload_id = parsed_result["data"]["upload_id"]
                analysis = await session.call_tool(
                    "analyze_slides", {"upload_id": upload_id}
                )
                analysis_result = json.loads(analysis.content[0].text)
                print("analyze:", analysis_result["ok"], len(analysis_result["data"]["stories"]), "stories")

                analysis_data = analysis_result["data"]
                started = await session.call_tool("start_generation", {
                    "stories": analysis_data["stories"][:1],
                    "analysis": analysis_data,
                    "title": "MCP 离线冒烟",
                    "quiz_enabled": False,
                    "idempotency_key": "mcp-client-smoke-1",
                })
                start_result = json.loads(started.content[0].text)
                task_id = start_result["data"]["task_id"]
                print("task_id:", task_id, "| idempotent:", start_result["data"]["idempotent"])

                retried = await session.call_tool("start_generation", {
                    "stories": analysis_data["stories"][:1],
                    "analysis": analysis_data,
                    "title": "MCP 离线冒烟",
                    "quiz_enabled": False,
                    "idempotency_key": "mcp-client-smoke-1",
                })
                retry_result = json.loads(retried.content[0].text)
                print("idempotent retry:", retry_result["data"]["idempotent"])

                final = await session.call_tool("wait_for_task", {
                    "task_id": task_id, "timeout": 15, "interval": 1
                })
                status_env = json.loads(final.content[0].text)
                status = status_env["data"]
                print("task state:", status["state"], "| stage:", status["stage"])


if __name__ == "__main__":
    asyncio.run(main())
