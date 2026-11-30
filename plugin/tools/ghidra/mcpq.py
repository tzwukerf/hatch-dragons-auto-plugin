"""
mcpq.py - Minimal MCP client to drive the headless GhidraMCP server over streamable-http.

    .venv/bin/python plugin/tools/ghidra/mcpq.py list_tools
    .venv/bin/python plugin/tools/ghidra/mcpq.py get_program_info
    .venv/bin/python plugin/tools/ghidra/mcpq.py search_functions_by_name query=Decrypt
    .venv/bin/python plugin/tools/ghidra/mcpq.py decompile_function_by_address address=0x...

Args are key=value (strings; ints auto-detected). Prints the tool's text result.
"""
import asyncio
import json
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

URL = "http://127.0.0.1:8081/mcp"


def _coerce(v: str):
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    try:
        return int(v, 0)
    except ValueError:
        return v


async def main():
    args = sys.argv[1:]
    if not args:
        print("usage: mcpq.py <tool|list_tools> [k=v ...]"); return
    tool = args[0]
    params = {}
    for a in args[1:]:
        k, _, v = a.partition("=")
        params[k] = _coerce(v)
    async with streamablehttp_client(URL) as (read, write, _):
        async with ClientSession(read, write) as s:
            await s.initialize()
            if tool == "list_tools":
                tools = await s.list_tools()
                for t in tools.tools:
                    print(f"{t.name}: {(t.description or '').splitlines()[0][:90]}")
                return
            res = await s.call_tool(tool, params)
            for c in res.content:
                print(getattr(c, "text", c))


if __name__ == "__main__":
    asyncio.run(main())
