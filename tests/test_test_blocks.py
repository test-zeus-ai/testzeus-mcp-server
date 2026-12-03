"""Unit tests for Test Blocks helpers and the MCP tool surface."""

from types import SimpleNamespace

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from testzeus_mcp_server.test_blocks import (
    SDK_HINT,
    builder_status,
    is_test_blocks_test,
    manager,
    not_ready_run_error,
    summarize_builder,
    validate_step_type,
    verify_summary,
)


class TestHelpers:
    def test_is_test_blocks_test(self):
        assert is_test_blocks_test(SimpleNamespace(is_test_blocks=True))
        assert is_test_blocks_test(SimpleNamespace(executor="test_blocks", data={}))
        assert is_test_blocks_test(
            SimpleNamespace(executor="hercules", authoring_mode="box_graph", data={})
        )
        assert not is_test_blocks_test(
            SimpleNamespace(executor="hercules", authoring_mode="legacy", data={})
        )
        assert not is_test_blocks_test(None)

    def test_not_ready_run_error(self):
        ready = SimpleNamespace(
            id="readyid12345678", is_test_blocks=True, builder_status="ready", data={}
        )
        draft = SimpleNamespace(
            id="draftid12345678", is_test_blocks=True, builder_status="authoring", data={}
        )
        gherkin = SimpleNamespace(
            id="gherkin1234567", is_test_blocks=False, executor="hercules", data={}
        )
        assert not_ready_run_error([ready, gherkin]) is None
        message = not_ready_run_error([draft, gherkin])
        assert message.startswith("Error:")
        assert "draftid12345678" in message
        assert "verify_test_blocks" in message

    def test_builder_status_falls_back_to_data(self):
        assert builder_status(SimpleNamespace(data={"builder_status": "invalid"})) == "invalid"

    def test_manager_requires_sdk_surface(self):
        try:
            manager(None)
            raise AssertionError("expected error")
        except ValueError as exc:
            assert "authenticated" in str(exc)
        try:
            manager(SimpleNamespace())
            raise AssertionError("expected error")
        except ValueError as exc:
            assert SDK_HINT in str(exc)
        tb = object()
        assert manager(SimpleNamespace(test_blocks=tb)) is tb

    def test_validate_step_type(self):
        assert validate_step_type(None) is None
        assert validate_step_type("backend") == "backend"
        assert validate_step_type("mobile") == "mobile"
        try:
            validate_step_type("gherkin")
            raise AssertionError("expected error")
        except ValueError as exc:
            assert "step_type" in str(exc)

    def test_summarize_and_verify(self):
        payload = {
            "id": "t1",
            "name": "n",
            "builder_status": "authoring",
            "block_graph_hash": "h",
            "blocks": [
                {
                    "id": "a",
                    "kind": "intent",
                    "label": "one",
                    "step_type": "backend",
                    "implementation": {"verificationStatus": "verified"},
                    "authoring": {},
                },
                {
                    "id": "b",
                    "kind": "intent",
                    "label": "two",
                    "implementation": {"verificationStatus": "failed"},
                    "authoring": {"isAssert": True},
                },
            ],
            "validation": {"errors": [{"code": "UNVERIFIED", "message": "fix"}]},
        }
        summary = summarize_builder(payload)
        assert summary["id"] == "t1" and len(summary["steps"]) == 2
        assert "UNVERIFIED" in summary["errors"][0]
        assert verify_summary(payload)["status"] == "failed"

    def test_verify_summary_says_why_a_step_failed(self):
        payload = {
            "id": "t1",
            "blocks": [
                {
                    "id": "a",
                    "kind": "intent",
                    "label": "Check the heading",
                    "implementation": {"verificationStatus": "awaiting_authoring_help"},
                    "authoring": {"isAssert": True},
                    "authoring_progress": {
                        "failure": {
                            "headline": "Expected page heading 'Example Domain'",
                            "what_happened": "Tried to check the heading; it is not on the page.",
                            "recommendation": "Compare the expected value with the page.",
                            "cause": {
                                "failed_source": "assert heading.count() > 0",
                                "page_url": "https://example.com/",
                            },
                        }
                    },
                },
                {
                    "id": "b",
                    "kind": "intent",
                    "label": "two",
                    "implementation": {},
                    "authoring": {},
                },
            ],
        }
        failed = verify_summary(payload)["failed_steps"]
        assert failed[0]["failure"] == {
            "headline": "Expected page heading 'Example Domain'",
            "recommendation": "Compare the expected value with the page.",
        }
        assert "failure" not in failed[1]

    def test_a_failure_with_no_words_reads_like_the_builder(self):
        from testzeus_mcp_server.test_blocks import step_failure

        # Customer tokens never get raw_error/cause (gateway-pb#880); if they came, stay unshown.
        failure = {"explained": False, "raw_error": "Timeout 5000ms", "cause": {"kind": "deadline"}}
        assert step_failure({"authoring_progress": {"failure": failure}}) == {
            "headline": "This step did not finish as expected.",
            "explained": False,
        }
        assert step_failure({}) is None
        # Seen live: an edited (stale) step that has not failed carries progress, not a reason.
        progress = {"phase": "running", "message": "Finished this action"}
        assert step_failure({"authoring_progress": progress}) is None
        assert step_failure({"authoring_progress": {"phase": "help", "message": "Total is 0"}}) == {
            "headline": "Total is 0"
        }


class TestServerSurface:
    def test_create_test_points_at_test_blocks(self):
        with open("testzeus_mcp_server/server.py") as f:
            content = f.read()
        assert "create_test_blocks instead" in content
        assert "Test Blocks is the default" in content
        assert "async def create_test_blocks" in content
        assert "async def add_test_blocks_step" in content
        assert "async def verify_test_blocks" in content
        assert "async def save_test_blocks" in content
        assert "async def live_run_test_blocks" in content
        assert "async def get_test_blocks_run_status" in content
        assert "builder_status" in content


class TestSplitReview:
    """verify_test_blocks holds steps that are more than one browser action, as the builder does."""

    HELD = [
        {
            "step_id": "a",
            "label": "Create an account and save it",
            "status": "pending",
            "reason": "Two actions",
            "candidates": [{"id": "c1", "label": "Create", "instruction": "Click New"}],
        }
    ]

    def _call(self, tool, tb, **kwargs):
        import asyncio
        from unittest.mock import AsyncMock, patch

        from testzeus_mcp_server import server

        with (
            patch.object(server, "ensure_authenticated", AsyncMock(return_value=True)),
            patch.object(server, "_tb", lambda: tb),
        ):
            return asyncio.run(getattr(server, tool)(**kwargs))

    def test_verify_returns_split_review(self):
        import json
        from unittest.mock import AsyncMock

        class Held(ValueError):
            held = self.HELD

        tb = SimpleNamespace(
            verify=AsyncMock(side_effect=Held("held")), wait_for_verify=AsyncMock()
        )
        result = json.loads(self._call("verify_test_blocks", tb, test_id="t1"))
        assert result["status"] == "split_review"
        assert result["held_steps"] == self.HELD
        assert "apply_test_blocks_split" in result["message"]
        tb.wait_for_verify.assert_not_awaited()

    def test_verify_other_errors_stay_errors(self):
        from unittest.mock import AsyncMock

        tb = SimpleNamespace(verify=AsyncMock(side_effect=ValueError("boom")))
        with pytest.raises(ValueError, match="boom"):
            self._call("verify_test_blocks", tb, test_id="t1")

    def test_apply_and_dismiss(self):
        from unittest.mock import AsyncMock

        payload = {"id": "t1", "blocks": [], "block_graph": {}}
        tb = SimpleNamespace(
            apply_split=AsyncMock(), dismiss_split=AsyncMock(), get=AsyncMock(return_value=payload)
        )
        self._call("apply_test_blocks_split", tb, test_id="t1", step_id="a", candidate_ids=["c1"])
        tb.apply_split.assert_awaited_once_with("t1", "a", ["c1"])
        self._call("dismiss_test_blocks_split", tb, test_id="t1", step_id="a")
        tb.dismiss_split.assert_awaited_once_with("t1", "a")


def test_summarize_builder_lists_steps_in_run_order():
    graph = {
        "scope": {
            "entryBoxId": "a",
            "boxes": [{"id": "a"}, {"id": "b"}],
            "connections": [{"id": "e", "from": "a", "to": "b"}],
        }
    }
    blocks = [{"id": "b", "label": "B"}, {"id": "a", "label": "A"}]
    payload = {"block_graph": graph, "blocks": blocks}
    assert [step["id"] for step in summarize_builder(payload)["steps"]] == ["a", "b"]


def test_summarize_builder_shows_assert_mode():
    blocks = [
        {"id": "a", "authoring": {"isAssert": True, "assertMode": "soft"}},
        {"id": "b", "authoring": {"isAssert": True}},
        {"id": "c", "authoring": {}},
    ]
    steps = summarize_builder({"blocks": blocks})["steps"]
    assert [step["assert_mode"] for step in steps] == ["soft", "hard", None]


def test_assert_mode_reaches_the_sdk():
    import asyncio
    from unittest.mock import AsyncMock, patch

    from testzeus_mcp_server import server

    tb = SimpleNamespace(
        add_step=AsyncMock(return_value={}), update_step=AsyncMock(return_value={})
    )
    with (
        patch.object(server, "ensure_authenticated", AsyncMock(return_value=True)),
        patch.object(server, "_tb", lambda: tb),
    ):
        asyncio.run(server.add_test_blocks_step(test_id="t1", instruction="x", assert_mode="soft"))
        asyncio.run(server.add_test_blocks_step(test_id="t1", instruction="y"))
        asyncio.run(server.update_test_blocks_step(test_id="t1", step_id="a", assert_mode="hard"))
        with pytest.raises(ToolError, match="assert_mode is only for checks"):
            asyncio.run(
                server.update_test_blocks_step(
                    test_id="t1", step_id="a", assert_mode="soft", is_assert=False
                )
            )
    assert tb.add_step.await_args_list[0].kwargs["assert_mode"] == "soft"
    assert "assert_mode" not in tb.add_step.await_args_list[1].kwargs
    assert tb.update_step.await_args.kwargs["assert_mode"] == "hard"
