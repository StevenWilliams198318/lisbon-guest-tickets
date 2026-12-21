"""Lisbon stranded-guest tools. `uv run lisbon-tickets` prints the six MCP tools the server exposes."""

import asyncio


def main() -> None:
    from fastmcp import Client

    from .server import build_server

    async def show() -> None:
        async with Client(build_server()) as client:
            for tool in await client.list_tools():
                params = ", ".join(tool.input_schema.get("properties", {}))
                print(f"{tool.name}({params})")
                print(f"    {tool.description.splitlines()[0]}")

    asyncio.run(show())
