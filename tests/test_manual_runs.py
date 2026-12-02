"""Manual runs through MCP: the manual option reaches the SDK only when asked for."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from testzeus_mcp_server import server


def _client(monkeypatch):
    groups = SimpleNamespace(
        create_and_execute=AsyncMock(return_value=SimpleNamespace(name="g", id="group_1"))
    )
    suite_runs = SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(id="suite_run_1")))
    client = SimpleNamespace(
        test_run_groups=groups,
        test_suite_runs=suite_runs,
        tests=SimpleNamespace(get_one=AsyncMock()),
    )
    monkeypatch.setattr(server, "testzeus_client", client)
    monkeypatch.setattr(server, "ensure_authenticated", AsyncMock(return_value=True))
    monkeypatch.setattr(server, "_tests_for_run", AsyncMock(return_value=[]))
    return client


def test_run_test_manual_asks_for_manual_runs(monkeypatch):
    client = _client(monkeypatch)
    result = asyncio.run(server.run_test(name="regression", test_ids=["t1"], manual=True))
    assert client.test_run_groups.create_and_execute.call_args.kwargs["manual"] is True
    assert server.MANUAL_RUN_NOTE in result


def test_run_test_default_is_an_automated_run(monkeypatch):
    client = _client(monkeypatch)
    result = asyncio.run(server.run_test(name="regression", test_ids=["t1"]))
    assert "manual" not in client.test_run_groups.create_and_execute.call_args.kwargs
    assert result == "Successfully started test run 'g' with ID: group_1"


def test_create_test_suite_run_manual_asks_for_manual_runs(monkeypatch):
    client = _client(monkeypatch)
    result = asyncio.run(server.create_test_suite_run(name="nightly", test_suite="s1", manual=True))
    assert client.test_suite_runs.run.call_args.kwargs["manual"] is True
    assert server.MANUAL_RUN_NOTE in result

    result = asyncio.run(server.create_test_suite_run(name="nightly", test_suite="s1"))
    assert "manual" not in client.test_suite_runs.run.call_args.kwargs
    assert result == "Successfully created test suite run 'nightly' with ID: suite_run_1"


@pytest.mark.parametrize("tool_name", ["run_test", "create_test_suite_run"])
def test_manual_schema_tells_agents_a_human_must_finish(tool_name):
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    manual = tools[tool_name].inputSchema["properties"]["manual"]
    assert manual["default"] is False
    assert "human tester must complete it" in manual["description"]
