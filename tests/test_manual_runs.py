"""Manual runs through MCP: the manual option reaches the SDK only when asked for."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from testzeus_mcp_server import server


def _client(monkeypatch):
    groups = SimpleNamespace(create_and_execute=AsyncMock(return_value=SimpleNamespace(name="g", id="group_1")))
    client = SimpleNamespace(test_run_groups=groups, tests=SimpleNamespace(get_one=AsyncMock()))
    monkeypatch.setattr(server, "testzeus_client", client)
    monkeypatch.setattr(server, "ensure_authenticated", AsyncMock(return_value=True))
    monkeypatch.setattr(server, "_tests_for_run", AsyncMock(return_value=[]))
    return groups


def test_run_test_manual_asks_for_manual_runs(monkeypatch):
    groups = _client(monkeypatch)
    asyncio.run(server.run_test(name="regression", test_ids=["t1"], manual=True))
    assert groups.create_and_execute.call_args.kwargs["manual"] is True


def test_run_test_leaves_manual_out_by_default(monkeypatch):
    groups = _client(monkeypatch)
    asyncio.run(server.run_test(name="regression", test_ids=["t1"]))
    assert "manual" not in groups.create_and_execute.call_args.kwargs
