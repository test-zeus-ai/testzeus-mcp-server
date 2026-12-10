"""Manual runs (deprecated) and retired-engine refusals through MCP."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from testzeus_sdk.client import TestZeusRequestError, request_error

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
def test_manual_schema_is_deprecated_and_tells_agents_a_human_must_finish(tool_name):
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    manual = tools[tool_name].inputSchema["properties"]["manual"]
    assert manual["default"] is False
    assert manual["description"].startswith(
        "Deprecated. Manual testing is being retired; convert tests to Test Blocks"
    )
    assert "human tester must complete it" in manual["description"]
    assert "MANUAL_RUNS_RETIRED" in manual["description"]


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


def _retired(code, message, status=403):
    body = {
        "status": status,
        "message": "Forbidden",
        "data": {"code": {"code": code, "message": message}},
    }
    return request_error(f"Request failed with status {status}: Forbidden", status, body)


MANUAL_RETIRED = "Manual runs are no longer available in your workspace."


@pytest.mark.parametrize(
    "code", ["AI_EXPLORATION_RETIRED", "MANUAL_RUNS_RETIRED", "LEGACY_AUTHORING_OFF"]
)
def test_legacy_engine_error_reads_the_gateway_message(code):
    exc = _retired(code, "Convert this test to Test Blocks to run it.")
    assert observability_server._legacy_engine_error(exc) == (
        f"{code}: Convert this test to Test Blocks to run it."
    )


def test_legacy_engine_error_keeps_a_message_the_sdk_already_prefixed():
    exc = TestZeusRequestError("MANUAL_RUNS_RETIRED: gone", 403)
    exc.code = "MANUAL_RUNS_RETIRED"
    assert observability_server._legacy_engine_error(exc) == "MANUAL_RUNS_RETIRED: gone"


def test_legacy_engine_error_falls_back_to_the_exception_text():
    exc = request_error(
        "Request failed with status 403: Forbidden", 403, {"code": "MANUAL_RUNS_RETIRED"}
    )
    assert observability_server._legacy_engine_error(exc) == (
        "MANUAL_RUNS_RETIRED: Request failed with status 403: Forbidden"
    )


@pytest.mark.parametrize(
    "exc",
    [
        request_error("nope", 403, {"data": {"code": {"code": "forbidden"}}}),
        ValueError("plain"),
        SimpleNamespace(code={"not": "hashable"}),
    ],
)
def test_legacy_engine_error_ignores_other_errors(exc):
    assert observability_server._legacy_engine_error(exc) == ""


def test_agent_instructions_say_to_stop_and_offer_test_blocks():
    instructions = server.mcp.instructions
    for code in ("AI_EXPLORATION_RETIRED", "MANUAL_RUNS_RETIRED", "LEGACY_AUTHORING_OFF"):
        assert code in instructions
    assert "offer to rebuild the test in Test Blocks, and do not retry" in instructions


@pytest.mark.parametrize("status", [403, 409])
def test_retired_engine_refusal_is_a_tool_error_not_reported_to_sentry(monkeypatch, status):
    client = _client(monkeypatch)
    client.test_run_groups.create_and_execute.side_effect = _retired(
        "MANUAL_RUNS_RETIRED", MANUAL_RETIRED, status
    )
    captured = []
    monkeypatch.setattr(observability_server.sentry_sdk, "capture_exception", captured.append)
    with pytest.raises(server.ToolError) as raised:
        asyncio.run(
            server.mcp.call_tool(
                "run_test", {"name": "regression", "test_ids": ["t1"], "manual": True}
            )
        )
    assert str(raised.value) == f"run_test failed: MANUAL_RUNS_RETIRED: {MANUAL_RETIRED}"
    assert captured == []


def test_unexpected_errors_are_still_reported_to_sentry(monkeypatch):
    client = _client(monkeypatch)
    client.test_run_groups.create_and_execute.side_effect = RuntimeError("boom")
    captured = []
    monkeypatch.setattr(observability_server.sentry_sdk, "capture_exception", captured.append)
    with pytest.raises(server.ToolError, match="failed unexpectedly"):
        asyncio.run(server.mcp.call_tool("run_test", {"name": "regression", "test_ids": ["t1"]}))
    assert len(captured) == 1


def _group(metadata):
    return SimpleNamespace(
        id="group_1",
        name="g",
        status="completed",
        execution_mode="lenient",
        metadata=metadata,
        created="c",
        updated="u",
    )


def test_get_test_run_group_says_when_tests_need_converting(monkeypatch):
    client = _client(monkeypatch)
    client.test_run_groups.get_one = AsyncMock(return_value=_group({"needs_conversion_count": 2}))
    result = asyncio.run(server.get_test_run_group("group_1"))
    assert result.startswith("2 tests in this group did not run")
    assert "Test Blocks" in result
    assert '"needs_conversion_count": 2' in result


@pytest.mark.parametrize("metadata", [None, {}, {"needs_conversion_count": 0}])
def test_get_test_run_group_without_conversions_only_lists_details(monkeypatch, metadata):
    client = _client(monkeypatch)
    client.test_run_groups.get_one = AsyncMock(return_value=_group(metadata))
    result = asyncio.run(server.get_test_run_group("group_1"))
    assert result.startswith("Test run group details:")
    assert '"needs_conversion_count": 0' in result


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (None, {}),
        (
            "test_blocks",
            {"type": "magic_test_blocks", "metadata": {"generation_target": "test_blocks"}},
        ),
        ("gherkin", {"type": "magic_test", "metadata": {"generation_target": "gherkin"}}),
    ],
)
def test_generate_test_target_sets_type_and_metadata(monkeypatch, target, expected):
    generator = SimpleNamespace(create=AsyncMock(return_value=SimpleNamespace(id="gen_1")))
    monkeypatch.setattr(server, "testzeus_client", SimpleNamespace(tests_ai_generator=generator))
    monkeypatch.setattr(server, "ensure_authenticated", AsyncMock(return_value=True))

    asyncio.run(server.generate_test(user_prompt="Log in", target=target))

    sent = generator.create.call_args.args[0]
    assert {key: sent[key] for key in ("type", "metadata") if key in sent} == expected


def test_agent_instructions_put_test_blocks_first():
    instructions = server.mcp.instructions
    assert instructions.index("create_test_blocks") < instructions.index("create_test,")
    assert "still allows plain-language authoring" in instructions
