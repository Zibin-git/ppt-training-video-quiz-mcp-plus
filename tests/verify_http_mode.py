# -*- coding: utf-8 -*-
"""Verify streamable-http mode with a real MCP client (host or container).

Run against a server started with:
    python -m pptquiz.mcp_server --transport streamable-http \
        --host 127.0.0.1 --port 18768 --path /mcp
Set PPTQUIZ_HTTP_URL to override the endpoint.
"""
import asyncio
import os

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

URL = os.environ.get("PPTQUIZ_HTTP_URL", "http://127.0.0.1:18768/mcp")


async def main():
    async with streamablehttp_client(URL) as (reader, writer, _):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = [t.name for t in tools.tools]
            assert len(names) == 15, names
            print("tools:", len(names))

            health = await session.call_tool("health", {"scope": "http-verify"})
            assert '"transport": "streamable-http"' in health.content[0].text

            desc = await session.call_tool("describe_paths", {"scope": "http-verify"})
            assert '"mode": "cloud-http"' in desc.content[0].text
            print("cloud mode reported: OK")


if __name__ == "__main__":
    asyncio.run(main())
    print("HTTP MODE VERIFY OK")
