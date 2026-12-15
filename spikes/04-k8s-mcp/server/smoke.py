"""List the tools each profile exposes (stdio + --config)."""

import asyncio
import sys

from mcp import ClientSession
from mcp.client.stdio import stdio_client
from mcp_env import server_params


async def main(profile: str) -> None:
    async with stdio_client(server_params(profile)) as (r, w), ClientSession(r, w) as s:
        init = await s.initialize()
        tools = (await s.list_tools()).tools
        print(profile, init.server_info.name, init.server_info.version, len(tools), "tools")
        for t in tools:
            a = t.annotations
            props = list((t.input_schema or {}).get("properties", {}))
            print(
                f"  {t.name:28} ro={a.read_only_hint if a else None} "
                f"out={t.output_schema is not None} {props}"
            )


asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "reader"))
