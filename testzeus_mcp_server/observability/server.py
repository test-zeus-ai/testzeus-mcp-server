"""FastMCP server that turns every tool failure into an MCP error result and reports it."""

import functools
import inspect
import sys
import time
from collections.abc import Callable, Sequence
from io import TextIOWrapper
from typing import Any

import anyio
import pydantic
import sentry_sdk
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ResourceError, ToolError
from mcp.server.stdio import stdio_server
from mcp.types import AnyFunction, ContentBlock
from testzeus_sdk.client import (
    TestZeusAuthError,
    TestZeusNotFoundError,
    TestZeusValidationError,
)

from testzeus_mcp_server.observability import sentry
from testzeus_mcp_server.observability.scrub import argument_values, current_arguments

EXPECTED_ERRORS = (
    ToolError,
    ResourceError,
    TestZeusAuthError,
    TestZeusNotFoundError,
    TestZeusValidationError,
    pydantic.ValidationError,
)


def _root_cause(exc: BaseException) -> BaseException:
    """Undo FastMCP's single ToolError wrap; a ToolError the tool raised itself stays expected."""
    if type(exc) is ToolError and exc.__cause__ is not None:
        return exc.__cause__
    return exc


def _describe(exc: BaseException) -> str:
    return (str(exc) or type(exc).__name__)[:1000]


# 403 codes for a workspace that retired AI Exploration, Manual runs or plain-language authoring.
LEGACY_ENGINE_ERROR_CODES = frozenset(
    {"AI_EXPLORATION_RETIRED", "MANUAL_RUNS_RETIRED", "LEGACY_AUTHORING_OFF"}
)


def _legacy_engine_code(exc: BaseException) -> str:
    code = getattr(exc, "code", "")
    return code if isinstance(code, str) and code in LEGACY_ENGINE_ERROR_CODES else ""


def _legacy_engine_error(exc: BaseException) -> str:
    """``CODE: message`` for a refusal on a retired engine, else ``""``."""
    code = _legacy_engine_code(exc)
    if not code:
        return ""
    text = str(exc)
    if text.startswith(f"{code}:"):
        return text
    body = getattr(exc, "body", None)
    message = ""
    if isinstance(body, dict):
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        nested = data.get("code") if isinstance(data.get("code"), dict) else {}
        message = str(nested.get("message") or body.get("message") or "").strip()
    return f"{code}: {message or text}"


def _is_expected(exc: BaseException) -> bool:
    return isinstance(exc, EXPECTED_ERRORS) or bool(_legacy_engine_code(exc))


class InstrumentedFastMCP(FastMCP):
    def _client_info(self) -> Any:
        try:
            params = self.get_context().session.client_params
        except Exception:
            return None
        return params.clientInfo if params else None

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> Sequence[ContentBlock] | dict[str, Any]:
        sentry.set_mcp_client(self._client_info())
        token = current_arguments.set(argument_values(arguments))
        started = time.perf_counter()
        outcome, error_class = "ok", None
        try:
            with sentry_sdk.isolation_scope() as scope:
                sentry_sdk.new_trace()
                scope.set_tag("tool", name)
                sentry.apply_identity()
                with sentry_sdk.start_span(
                    name=name, attributes={"sentry.op": "mcp.tool", "mcp.tool.name": name}
                ) as span:
                    try:
                        return await super().call_tool(name, arguments)
                    except Exception as exc:
                        root = _root_cause(exc)
                        error_class = type(root).__name__
                        span.status = "error"
                        if _is_expected(root):
                            outcome = "expected_error"
                            message = _legacy_engine_error(root) or _describe(root)
                            if not isinstance(root, ToolError):
                                message = f"{name} failed: {message}"
                            raise ToolError(message) from root
                        outcome = "error"
                        sentry_sdk.capture_exception(root)
                        raise ToolError(f"{name} failed unexpectedly: {_describe(root)}") from root
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            sentry.record_call(name, outcome, error_class, duration_ms)
            current_arguments.reset(token)

    def resource(self, uri: str, **kwargs: Any) -> Callable[[AnyFunction], AnyFunction]:
        register = super().resource(uri, **kwargs)
        kind = uri.split("://", 1)[0]

        def decorator(fn: AnyFunction) -> AnyFunction:
            @functools.wraps(fn)
            async def wrapper(*args: Any, **kw: Any) -> Any:
                sentry.set_mcp_client(self._client_info())
                with sentry_sdk.isolation_scope() as scope:
                    sentry_sdk.new_trace()
                    scope.set_tag("resource", kind)
                    sentry.apply_identity()
                    with sentry_sdk.start_span(
                        name=f"{kind}://", attributes={"sentry.op": "mcp.resource"}
                    ) as span:
                        try:
                            result = fn(*args, **kw)
                            return await result if inspect.isawaitable(result) else result
                        except Exception as exc:
                            span.status = "error"
                            if not _is_expected(exc):
                                sentry_sdk.capture_exception(exc)
                            raise

            return register(wrapper)

        return decorator

    async def run_stdio_async(self) -> None:
        """Serve over stdio, keeping stdout for JSON-RPC only: stray prints go to stderr."""
        protocol_out = anyio.wrap_file(TextIOWrapper(sys.stdout.buffer, encoding="utf-8"))
        sys.stdout = sys.stderr
        async with stdio_server(stdout=protocol_out) as (read_stream, write_stream):
            await self._mcp_server.run(
                read_stream,
                write_stream,
                self._mcp_server.create_initialization_options(),
            )
