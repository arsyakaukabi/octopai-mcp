"""Real tenant, through a real stdio server process. Run with: pytest --live tests/test_live.py -s"""

import sys
import time

import pytest
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

pytestmark = [pytest.mark.live, pytest.mark.anyio]


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def test_every_tool_against_octopai():
    server = StdioServerParameters(command=sys.executable, args=["-m", "octopai_tools.server"])
    async with Client(stdio_client(server)) as client:
        async def call(name, **arguments):
            started = time.monotonic()
            result = await client.call_tool(name, arguments)
            text = result.content[0].text
            print(f"\n{name}: {time.monotonic() - started:.1f}s, {len(text)} characters", end="")
            assert not result.is_error, text
            return result.structured_content

        connections = (await call("list_connections"))["connections"]
        assert connections and set(connections[0]) == {"id", "name", "tool", "type"}

        first = await call("search_assets", query="fact", asset_kind="table", limit=20)
        second = await call("search_assets", query="fact", asset_kind="table", limit=20, cursor=first["cursor"])
        keys = [a["asset_key"] for a in first["assets"] + second["assets"]]
        assert len(keys) == len(set(keys)) == 40

        details = await call("get_asset", asset_key=keys[0])
        assert details["asset_key"] == keys[0]
        down = await call("get_lineage", asset_key=keys[0], direction="downstream")
        assert down["nodes"][0]["asset_key"] == keys[0]

        reports = (await call("search_assets", query="dashboard", asset_kind="report"))["assets"]
        sources = await call("trace_sources", asset_key=reports[0]["asset_key"])
        impact = await call("analyze_impact", asset_key=keys[0])
        assert sources["source_count"] >= 0 and impact["affected_count"] >= len(down["nodes"]) - 1

        columns = (await call("search_assets", query="branch", asset_kind="column", tool="IMPALA"))["assets"]
        await call("analyze_impact", asset_key=columns[0]["asset_key"], level="column")
        wrong = await client.call_tool("get_asset", {"asset_key": "0" * 32})
        assert wrong.is_error and "Call search_assets" in wrong.content[0].text
