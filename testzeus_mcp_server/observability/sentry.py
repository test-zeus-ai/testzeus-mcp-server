"""Sentry setup for the MCP server: errors, one transaction per tool call, and metrics."""

import os
import platform
import sys
from typing import Any

import sentry_sdk
from sentry_sdk.integrations.argv import ArgvIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.mcp import MCPIntegration

from testzeus_mcp_server.observability import config
from testzeus_mcp_server.observability.scrub import before_send

_enabled = False
_mcp_client: str | None = None
_user_id: str | None = None
_tenant_id: str | None = None


def enabled() -> bool:
    return _enabled


def init() -> bool:
    """Start Sentry unless telemetry is off or the base URL is not a TestZeus deployment."""
    global _enabled
    if not config.telemetry_enabled():
        return False
    environment = config.environment_for(os.getenv("TESTZEUS_BASE_URL"))
    if environment is None:
        return False

    mcp_version = config.server_version()
    sentry_sdk.init(
        dsn=os.getenv("TESTZEUS_SENTRY_DSN") or config.DEFAULT_DSN,
        environment=environment,
        release=f"testzeus-mcp-server@{mcp_version}",
        traces_sample_rate=1.0,
        data_collection={"user_info": False, "stack_frame_variables": False},
        before_send=before_send,
        shutdown_timeout=2,
        integrations=[LoggingIntegration(level=None, event_level=None)],
        disabled_integrations=[ArgvIntegration, MCPIntegration],
    )
    sentry_sdk.set_tags(
        {
            "client": "mcp",
            "mcp_version": mcp_version,
            "sdk_version": config.package_version("testzeus-sdk"),
            "os": platform.system().lower(),
            "python": "{}.{}".format(*sys.version_info[:2]),
        }
    )
    sentry_sdk.set_user({"id": config.installation_id()})
    config.show_notice_once()
    _enabled = True
    return True


def set_mcp_client(client_info: Any) -> str | None:
    """Tag events with the connecting MCP client (from initialize clientInfo)."""
    global _mcp_client
    if client_info is None:
        return _mcp_client
    name = getattr(client_info, "name", None) or "unknown"
    version = getattr(client_info, "version", None)
    label = f"{name}/{version}" if version else name
    if label != _mcp_client:
        _mcp_client = label
        if _enabled:
            sentry_sdk.set_tag("mcp_client", label)
    return label


def set_user(client: Any) -> None:
    """Remember the PocketBase user id (never email) and tenant, and apply them now."""
    global _user_id, _tenant_id
    if not _enabled or client is None:
        return
    try:
        _user_id = client.get_user_id() or None
        _tenant_id = client.get_tenant_id() or None
    except Exception:
        return
    apply_identity()


def apply_identity() -> None:
    """Set the signed-in user and tenant on the current scope, e.g. each tool call's scope."""
    if not _enabled:
        return
    if _user_id:
        sentry_sdk.set_user({"id": _user_id})
    if _tenant_id:
        sentry_sdk.set_tag("tenant_id", _tenant_id)


def record_call(tool: str, outcome: str, error_class: str | None, duration_ms: float) -> None:
    if not _enabled:
        return
    attributes = {
        "tool": tool,
        "outcome": outcome,
        "error_class": error_class or "",
        "mcp_client": _mcp_client or "unknown",
    }
    sentry_sdk.metrics.count("mcp.tool.call", 1, attributes=attributes)
    sentry_sdk.metrics.distribution(
        "mcp.tool.duration", duration_ms, unit="millisecond", attributes=attributes
    )


def capture(exc: BaseException) -> None:
    if _enabled:
        sentry_sdk.capture_exception(exc)


def flush(timeout: float = 2.0) -> None:
    if _enabled:
        sentry_sdk.flush(timeout=timeout)
