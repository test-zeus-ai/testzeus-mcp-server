"""Manual runs through MCP: the manual option is always passed to the SDK."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from testzeus_mcp_server import server
from testzeus_mcp_server.observability import server as observability_server

UNVERIFIED_TEST_BLOCKS = SimpleNamespace(id="t1", executor="test_blocks", builder_status="draft")


def _client(monkeypatch, loaded=None):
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
    monkeypatch.setattr(server, "_tests_for_run", AsyncMock(return_value=loaded or []))
    return client


def test_run_test_manual_asks_for_manual_runs(monkeypatch):
    client = _client(monkeypatch)
    result = asyncio.run(server.run_test(name="regression", test_ids=["t1"], manual=True))
    assert client.test_run_groups.create_and_execute.call_args.kwargs["manual"] is True
    assert server.MANUAL_RUN_NOTE in result


def test_run_test_default_is_an_automated_run(monkeypatch):
    client = _client(monkeypatch)
    result = asyncio.run(server.run_test(name="regression", test_ids=["t1"]))
    assert client.test_run_groups.create_and_execute.call_args.kwargs["manual"] is False
    assert result == "Successfully started test run 'g' with ID: group_1"


def test_create_test_suite_run_manual_asks_for_manual_runs(monkeypatch):
    client = _client(monkeypatch)
    result = asyncio.run(server.create_test_suite_run(name="nightly", test_suite="s1", manual=True))
    assert client.test_suite_runs.run.call_args.kwargs["manual"] is True
    assert server.MANUAL_RUN_NOTE in result

    result = asyncio.run(server.create_test_suite_run(name="nightly", test_suite="s1"))
    assert client.test_suite_runs.run.call_args.kwargs["manual"] is False
    assert result == "Successfully created test suite run 'nightly' with ID: suite_run_1"


def test_create_test_run_group_manual_asks_for_manual_runs(monkeypatch):
    client = _client(monkeypatch)
    result = asyncio.run(
        server.create_test_run_group(name="regression", test_ids=["t1"], manual=True)
    )
    assert client.test_run_groups.create_and_execute.call_args.kwargs["manual"] is True
    assert server.MANUAL_RUN_NOTE in result

    result = asyncio.run(server.create_test_run_group(name="regression", test_ids=["t1"]))
    assert client.test_run_groups.create_and_execute.call_args.kwargs["manual"] is False
    assert result == "Successfully created test run group 'regression' with ID: group_1"


@pytest.mark.parametrize("tool_name", ["run_test", "create_test_run_group"])
def test_manual_run_skips_the_test_blocks_readiness_check(monkeypatch, tool_name):
    client = _client(monkeypatch, loaded=[UNVERIFIED_TEST_BLOCKS])
    tool = getattr(server, tool_name)

    blocked = asyncio.run(tool(name="regression", test_ids=["t1"]))
    assert "not ready to run" in blocked
    client.test_run_groups.create_and_execute.assert_not_awaited()

    started = asyncio.run(tool(name="regression", test_ids=["t1"], manual=True))
    assert server.MANUAL_RUN_NOTE in started
    client.test_run_groups.create_and_execute.assert_awaited_once()


@pytest.mark.parametrize(
    "tool_name", ["run_test", "create_test_suite_run", "create_test_run_group"]
)
def test_manual_schema_tells_agents_a_human_must_finish(tool_name):
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    manual = tools[tool_name].inputSchema["properties"]["manual"]
    assert manual["default"] is False
    assert "human tester must complete it" in manual["description"]


def test_manual_wording_speaks_of_the_signed_in_user_not_the_agent():
    assert "(the signed-in user was emailed)" in server.MANUAL_RUN_NOTE
    assert "you were emailed" not in server.MANUAL_RUN_NOTE
    description = server.ManualRun.__metadata__[0].description
    assert "assigned to the authenticated user, who is emailed" in description


def test_unsupported_manual_runs_are_an_expected_tool_error(monkeypatch):
    client = _client(monkeypatch)
    unsupported = (
        "This TestZeus server does not support manual runs yet; test run group g1 was cancelled."
    )
    client.test_run_groups.create_and_execute.side_effect = ValueError(unsupported)
    with pytest.raises(server.ToolError, match="does not support manual runs") as raised:
        asyncio.run(server.run_test(name="regression", test_ids=["t1"], manual=True))
    assert raised.value.__cause__ is None

    client.test_suite_runs.run.side_effect = ValueError(
        "This TestZeus server does not support manual suite runs yet; suite run s1 was cancelled."
    )
    with pytest.raises(server.ToolError):
        asyncio.run(server.create_test_suite_run(name="nightly", test_suite="s1", manual=True))


def test_other_value_errors_are_not_turned_into_tool_errors(monkeypatch):
    client = _client(monkeypatch)
    client.test_run_groups.create_and_execute.side_effect = ValueError("bad environment")
    with pytest.raises(ValueError, match="bad environment"):
        asyncio.run(server.create_test_run_group(name="regression", test_ids=["t1"], manual=True))


def test_unsupported_manual_runs_are_not_reported_to_sentry(monkeypatch):
    client = _client(monkeypatch)
    client.test_run_groups.create_and_execute.side_effect = ValueError(
        "This TestZeus server does not support manual runs yet; test run group g1 was cancelled."
    )
    captured = []
    monkeypatch.setattr(observability_server.sentry_sdk, "capture_exception", captured.append)
    with pytest.raises(server.ToolError, match="does not support manual runs"):
        asyncio.run(
            server.mcp.call_tool(
                "run_test", {"name": "regression", "test_ids": ["t1"], "manual": True}
            )
        )
    assert captured == []
