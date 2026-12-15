"""Real child-process MCP discovery with no network or credentials."""

import asyncio, sys
from fastmcp import Client
from fastmcp.client.transports import StdioTransport


def test_readonly_process():
    async def run():
        transport = StdioTransport(
            command=sys.executable,
            args=["-m", "ads_mcp.launch"],
            env={"GOOGLE_ADS_ALLOW_WRITES": "false"},
        )
        async with Client(transport) as client:
            tools = await client.list_tools()
            assert len(tools) == 48
            assert all(t.annotations.read_only_hint for t in tools)
            blocked = await client.call_tool(
                "google_ads_update_campaign_budget",
                {"campaign_budget_id": "123", "new_daily_budget_micros": 1},
                raise_on_error=False,
            )
            assert blocked.is_error

    asyncio.run(run())
