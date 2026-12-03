"""Verify six read-only tools via an actual in-process FastMCP client/server exchange."""

import asyncio
import json
from importlib.metadata import version
from fastmcp import Client
from logistics_ma.tools import create_mcp


async def check():
    async with Client(create_mcp()) as client:
        tools = await client.list_tools()
        assert {t.name for t in tools} == {
            "sku",
            "route",
            "inventory",
            "bin",
            "capacity",
            "contract",
        }
        assert all(t.annotations.readOnlyHint for t in tools)
        response = await client.call_tool("sku", {"query": {"sku_id": "SKU0024"}})
        assert "SKU0024" in str(response.content)
        try:
            await client.call_tool("sku", {"query": {"sku_id": "BAD"}})
        except Exception:
            rejected = True
        else:
            rejected = False
        assert rejected
        return dict(
            version=version("fastmcp"),
            tools=sorted(t.name for t in tools),
            transport="in_process_mcp",
            valid_lookup=True,
            invalid_id_rejected=True,
        )


if __name__ == "__main__":
    print(json.dumps(asyncio.run(check()), ensure_ascii=False))
