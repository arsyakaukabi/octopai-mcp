import json
import logging

import pytest
from fakes import FakeClient, item, key
from mcp import Client

from octopai_tools import server
from octopai_tools.service import OctopaiService

NAMES = {"search_assets", "get_asset", "get_lineage", "analyze_impact", "trace_sources", "list_connections"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(monkeypatch):
    fake = FakeClient([item("a"), item("b")], [("a", "b")])
    monkeypatch.setattr(server, "_service", OctopaiService(fake))
    async with Client(server.mcp) as connected:
        yield connected


@pytest.mark.anyio
async def test_tools_are_read_only_and_described(client):
    tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == NAMES
    assert all(t.annotations.read_only_hint and t.description and t.output_schema for t in tools)


@pytest.mark.anyio
async def test_every_tool_works_through_mcp(client, caplog):
    caplog.set_level(logging.INFO, "octopai_tools")
    calls = {
        "search_assets": {"query": "a_none"}, "get_asset": {"asset_key": key("a")},
        "get_lineage": {"asset_key": key("a"), "direction": "downstream"}, "analyze_impact": {"asset_key": key("a")},
        "trace_sources": {"asset_key": key("b")}, "list_connections": {},
    }
    for name, arguments in calls.items():
        result = await client.call_tool(name, arguments)
        assert not result.is_error, result.content
        assert json.loads(result.content[0].text) == result.structured_content
        assert f"tool={name} status=ok" in caplog.text
    assert "demo.a" not in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize("name,arguments,message", [
    ("get_asset", {"asset_key": key("zz")}, "Call search_assets"),
    ("get_asset", {"asset_key": "sales"}, "pattern"),
    ("get_lineage", {"asset_key": key("a"), "direction": "downstream", "depth": 6}, "less than or equal to 5"),
    ("get_lineage", {"asset_key": key("a"), "direction": "downstream", "max_nodes": 301}, "300"),
    ("search_assets", {"query": "ab", "limit": 101}, "100"),
])
async def test_errors_reach_the_agent(client, name, arguments, message):
    result = await client.call_tool(name, arguments)
    assert result.is_error and message in result.content[0].text
