"""Run a local demonstration of the multi-server MCP client."""

from __future__ import annotations

import asyncio
import json

from app.mcp_client.multi_server_client import MultiServerMCPClient


async def main() -> None:
    client = MultiServerMCPClient()
    try:
        statuses = await client.connect_all()
        print("MCP server connections:")
        for server_name, status in statuses.items():
            print(f"- {server_name}: {status['status']}")
            if status.get("error"):
                print(f"  {status['error']}")

        tools = await client.discover_all_tools()
        print("\nDiscovered tools:")
        for server_name in client.server_configs:
            names = [
                qualified_name
                for qualified_name, item in tools.items()
                if item["server_name"] == server_name
            ]
            print(f"- {server_name}: {', '.join(names) if names else '(none)'}")

        sample = next(
            (
                qualified_name
                for qualified_name, item in tools.items()
                if item["server_name"] == "log"
            ),
            None,
        )
        if sample:
            result = await client.call_qualified_tool(sample, {"limit": 1})
            print("\nRead-only Log MCP sample:")
            print(json.dumps(result, indent=2, default=str))
        else:
            print("\nLog MCP sample skipped: the Log server is unavailable.")
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
