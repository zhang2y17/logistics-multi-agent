"""Confirm route lookup via a read-only tool; the local RDF projection serves offline runs."""

import asyncio
import os
from langchain_core.runnables import RunnableLambda
from .tools import Route


def route_chain(kg):
    url = os.getenv("MCP_URL")

    async def remote(query):
        from fastmcp import Client

        async with Client(url) as client:
            reply = await client.call_tool("route", {"query": query.model_dump()})
            rows = reply.data["rows"]
            return rows[0]["lane_id"] if rows else None

    def lookup(data):
        query = Route.model_validate(data)
        return (
            asyncio.run(remote(query))
            if url
            else kg.lane_id(query.origin, query.destination)
        )

    return RunnableLambda(lookup)
