"""Test Blocks helpers for the MCP server.

A Test Blocks test (``executor == "test_blocks"``) is an ordered list of steps.
Steps cannot be written through the tests collection: every change goes through
``client.test_blocks`` (SDK >= 0.0.28). A test only becomes ``ready`` after
verify then save.
"""

from typing import Any

SDK_HINT = "Test Blocks tools need testzeus-sdk>=0.0.28. Upgrade with: pip install -U testzeus-sdk"
STEP_TYPES = ("browser", "mobile", "backend", "soql", "apex", "http")
RUNNABLE_VERIFICATION = ("verified", "inferred", "transcribed")


def manager(client: Any) -> Any:
    if client is None:
        raise ValueError("Not authenticated")
    tb = getattr(client, "test_blocks", None)
    if tb is None:
        raise ValueError(SDK_HINT)
    return tb


def is_test_blocks_test(test: Any) -> bool:
    if test is None:
        return False
    if getattr(test, "is_test_blocks", None) is True:
        return True
    data = getattr(test, "data", None) or {}
    executor = str(getattr(test, "executor", None) or data.get("executor") or "").strip().lower()
    mode = (
        str(getattr(test, "authoring_mode", None) or data.get("authoring_mode") or "")
        .strip()
        .lower()
    )
    return executor in ("test_blocks", "test_builder") or mode == "box_graph"


def builder_status(test: Any) -> str:
    data = getattr(test, "data", None) or {}
    return str(getattr(test, "builder_status", None) or data.get("builder_status") or "")


def not_ready_run_error(tests: list[Any]) -> str | None:
    """Error when run_test / create_test_run_group would queue an unverified Test Blocks test."""
    blocked = [
        test for test in tests if is_test_blocks_test(test) and builder_status(test) != "ready"
    ]
    if not blocked:
        return None
    ids = ", ".join(str(getattr(test, "id", "?")) for test in blocked)
    return (
        f"Error: Test Blocks test(s) {ids} are not ready to run. "
        "Verify every step, then save (verify_test_blocks + save_test_blocks), "
        "or use live_run_test_blocks which enforces readiness."
    )


def test_identity(test: Any) -> dict[str, Any]:
    return {
        "id": getattr(test, "id", None),
        "name": getattr(test, "name", None),
        "executor": getattr(test, "executor", None),
        "origin": getattr(test, "origin", None),
        "authoring_mode": getattr(test, "authoring_mode", None),
        "builder_status": getattr(test, "builder_status", None),
        "testing_type": getattr(test, "testing_type", None),
        "execution_mode": getattr(test, "execution_mode", None),
        "test_feature": getattr(test, "test_feature", None),
        "environment": getattr(test, "environment", None),
        "test_data": getattr(test, "test_data", None),
        "tags": getattr(test, "tags", None),
    }


def assert_mode_of(block: dict[str, Any]) -> str | None:
    """hard or soft for a check (hard when unset, as the builder reads it); None for an action."""
    authoring = block.get("authoring") or {}
    if authoring.get("isAssert") is not True:
        return None
    return "soft" if authoring.get("assertMode") == "soft" else "hard"


def summarize_builder(payload: dict[str, Any]) -> dict[str, Any]:
    """Compact mutation response: ids, status, steps in run order, validation errors."""
    from testzeus_sdk.managers.test_blocks_manager import ordered_steps

    # Run order comes from the graph; blocks are in record order (a split's new steps land last).
    blocks = ordered_steps(payload) if payload.get("block_graph") else payload.get("blocks") or []
    steps = []
    for block in blocks:
        if str(block.get("kind") or "intent") not in ("", "intent"):
            continue
        steps.append(
            {
                "id": block.get("id"),
                "label": block.get("label"),
                "step_type": block.get("step_type") or "browser",
                "verification": (block.get("implementation") or {}).get("verificationStatus")
                or "unverified",
                "assert": bool((block.get("authoring") or {}).get("isAssert")),
                "assert_mode": assert_mode_of(block),
            }
        )
    validation = payload.get("validation") or {}
    return {
        "id": payload.get("id"),
        "name": payload.get("name"),
        "builder_status": payload.get("builder_status"),
        "block_graph_hash": payload.get("block_graph_hash"),
        "environment": payload.get("environment"),
        "environment_url_key": payload.get("environment_url_key"),
        "steps": steps,
        "errors": [
            f"{issue.get('code')}: {issue.get('message')}"
            for issue in validation.get("errors") or []
        ],
    }


# What the builder shows for a failure with no words for it (testzeus-hercules-uix stepFailureCopy).
UNEXPLAINED = "This step did not finish as expected."


def step_failure(block: dict[str, Any]) -> dict[str, Any] | None:
    """Why a step failed to verify, as the builder shows it, or None when it has no failure.

    headline is what went wrong and recommendation how to fix it, both written by the model.
    How the step was run (raw error, cause, trace) is internal and not passed on.
    """
    progress = block.get("authoring_progress") or {}
    failure = progress.get("failure") or {}
    # A step's message is its reason only while it waits for help; otherwise it is
    # progress ("Finished this action").
    message = progress.get("message") if progress.get("phase") == "help" else None
    headline = failure.get("headline") or failure.get("what_happened") or message
    if not failure and not headline:
        return None
    found = {
        "headline": headline or UNEXPLAINED,
        "recommendation": failure.get("recommendation"),
        "explained": failure.get("explained"),
    }
    return {key: value for key, value in found.items() if value is not None and value != ""}


def verify_summary(payload: dict[str, Any]) -> dict[str, Any]:
    summary = summarize_builder(payload)
    by_id = {block.get("id"): block for block in payload.get("blocks") or []}
    failed = []
    for step in summary["steps"]:
        if step["verification"] in RUNNABLE_VERIFICATION:
            continue
        failure = step_failure(by_id.get(step["id"]) or {})
        failed.append({**step, "failure": failure} if failure else step)
    summary["status"] = "failed" if failed else "verified"
    summary["failed_steps"] = failed
    return summary


def split_review_result(held: list[dict[str, Any]]) -> dict[str, Any]:
    """Verify held: these browser steps are more than one action each, so nothing ran."""
    return {
        "status": "split_review",
        "message": (
            "Each browser step must be one action, so verify did not start. For each held step, "
            "apply its split (apply_test_blocks_split), reword it as one action, or keep it "
            "(dismiss_test_blocks_split); then verify again."
        ),
        "held_steps": held,
    }


def validate_step_type(step_type: str | None) -> str | None:
    if step_type is None:
        return None
    if step_type not in STEP_TYPES:
        raise ValueError(
            f"Invalid step_type '{step_type}'. Must be one of: {', '.join(STEP_TYPES)}"
        )
    return step_type
