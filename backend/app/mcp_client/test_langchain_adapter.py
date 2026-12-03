"""Live demonstration of discovered MCP tools through LangChain's async tool API."""

from __future__ import annotations

import asyncio
import json

from app.mcp_client.langchain_adapter import MCPToLangChainAdapter
from app.mcp_client.multi_server_client import MultiServerMCPClient


async def main() -> None:
    client = MultiServerMCPClient()
    try:
        statuses = await client.connect_all()
        for server_name, status in statuses.items():
            print(f"{server_name}: {status['status']}")

        adapter = MCPToLangChainAdapter(client)
        tools = await adapter.get_langchain_tools()

        print("\nLangChain tools and argument schemas:")
        for tool in tools:
            print(f"- {tool.name}: {tool.args_schema}")

        log_tool = next(
            (
                tool
                for tool in tools
                if tool.metadata.get("server_name") == "log"
            ),
            None,
        )
        if log_tool is None:
            print("\nLog MCP tool execution skipped: Log server is unavailable.")
            return

        properties = log_tool.args_schema.get("properties", {})
        arguments = {"limit": 1} if "limit" in properties else {}
        result = await log_tool.ainvoke(arguments)
        print(f"\nRead-only LangChain tool result ({log_tool.name}):")
        print(json.dumps(result, indent=2, default=str))
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
