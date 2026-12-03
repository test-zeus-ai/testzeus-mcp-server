"""Telemetry settings: version, environment, opt-out and the anonymous install id."""

import os
import sys
import uuid
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_DSN = "https://53bce359c24852def8505cb2a9e3dd43@o4508256143540224.ingest.us.sentry.io/4512535024697344"
DEFAULT_BASE_URL = "https://pb.prod.testzeus.app"
_OFF = {"0", "false", "no", "off"}
_ON = {"1", "true", "yes", "on"}

NOTICE = (
    "TestZeus MCP Server sends anonymous error reports and usage metrics to help improve it.\n"
    "No tool arguments, file paths, tokens or emails are sent. "
    "Set TESTZEUS_TELEMETRY=0 to turn this off.\n"
)


def package_version(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:
        return "0.0.0"


def server_version() -> str:
    return package_version("testzeus-mcp-server")


def telemetry_enabled() -> bool:
    explicit = os.getenv("TESTZEUS_TELEMETRY")
    if explicit is not None and explicit.strip():
        return explicit.strip().lower() not in _OFF
    return os.getenv("DO_NOT_TRACK", "").strip().lower() not in _ON


def environment_for(base_url: str | None) -> str | None:
    """Sentry environment for a TestZeus base URL, or None to keep Sentry off."""
    host = (urlparse(base_url or DEFAULT_BASE_URL).hostname or "").lower()
    if host == "pb.prod.testzeus.app":
        return "production"
    if not host.endswith(".testzeus.app"):
        return None
    labels = host.removesuffix(".testzeus.app").split(".")
    if any(label in ("pro", "preprod") for label in labels):
        return "preprod"
    if any(label.startswith("dev") for label in labels):
        return "development"
    return None


def _state_dir() -> Path:
    return Path.home() / ".testzeus"


def installation_id() -> str:
    """The anonymous install id shared with testzeus-cli."""
    path = _state_dir() / "installation_id"
    try:
        existing = path.read_text().strip()
        if existing:
            return existing
    except OSError:
        pass
    new_id = str(uuid.uuid4())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new_id)
    except OSError:
        pass
    return new_id


def show_notice_once() -> None:
    marker = _state_dir() / "mcp_telemetry_notice"
    if marker.exists():
        return
    print(NOTICE, file=sys.stderr, flush=True)
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
    except OSError:
        pass
