#!/usr/bin/env python3
"""Live smoke test: spawns the server over stdio and exercises every tool
against the real help.ui.com API. Requires network access."""

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
SERVER = str(HERE / "server.py")
PYTHON = sys.executable


async def text(session, tool, args):
    res = await session.call_tool(tool, args)
    return res.content[0].text


async def main():
    params = StdioServerParameters(command=PYTHON, args=[SERVER])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = await s.list_tools()
            names = [t.name for t in tools.tools]
            print("TOOLS:", names)
            assert len(names) == 5, "expected 5 tools"

            t = await text(s, "search_articles", {"query": "recovery mode", "limit": 3})
            print("search_articles ok:", t[:120].replace("\n", " "))
            assert "Recovery" in t

            t = await text(s, "get_article", {"article_id": 360043360253})
            print(f"get_article ok: {len(t)} chars")
            assert "Recovery Mode" in t and len(t) > 2000

            t = await text(s, "list_categories", {})
            print("list_categories ok:", t[:100].replace("\n", " "))
            assert "UniFi" in t

            t = await text(s, "list_sections", {"category_id": 6583256751383})
            print("list_sections ok:", t[:100].replace("\n", " "))

            first = json.loads(t.strip().split("\n\n")[0])
            t = await text(s, "list_section_articles", {"section_id": first["id"], "limit": 3})
            print("list_section_articles ok:", t[:120].replace("\n", " "))

            t = await text(s, "get_article", {"article_id": 99999999999999})
            print("error handling ok:", t[:80].replace("\n", " "))
            assert "error" in t

    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
