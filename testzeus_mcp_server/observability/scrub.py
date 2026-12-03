"""Remove tool argument values, paths, tokens and emails from Sentry events."""

import re
from contextvars import ContextVar
from pathlib import Path
from typing import Any

current_arguments: ContextVar[tuple[str, ...]] = ContextVar("current_arguments", default=())

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_JWT = re.compile(r"eyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}")
_BEARER = re.compile(r"(?i)\b(bearer|token|password|secret|api[_-]?key)([\s:=\"']+)\S+")
_LONG_SECRET = re.compile(r"\b[A-Za-z0-9_\-]{32,}\b")
_PATH = re.compile(r"(?:[A-Za-z]:\\|~/|/)(?:[\w.\- ]+[\\/])+[\w.\-]*")
_HOME = str(Path.home())


def argument_values(arguments: Any) -> tuple[str, ...]:
    found: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list | tuple):
            for item in value:
                walk(item)
        elif value is not None and not isinstance(value, bool):
            text = str(value)
            if len(text) >= 3:
                found.append(text)

    walk(arguments)
    return tuple(sorted(set(found), key=len, reverse=True))


def scrub_text(text: str) -> str:
    for value in current_arguments.get():
        text = text.replace(value, "[arg]")
    text = _JWT.sub("[token]", text)
    text = _BEARER.sub(r"\1\2[redacted]", text)
    text = _EMAIL.sub("[email]", text)
    text = _PATH.sub("[path]", text)
    return _LONG_SECRET.sub("[token]", text)


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def _scrub_frames(event: dict[str, Any]) -> None:
    for exc in (event.get("exception") or {}).get("values") or []:
        for frame in (exc.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
            for key in ("abs_path", "filename"):
                if isinstance(frame.get(key), str):
                    frame[key] = frame[key].replace(_HOME, "~")


def before_send(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any]:
    _scrub_frames(event)
    for exc in (event.get("exception") or {}).get("values") or []:
        if isinstance(exc.get("value"), str):
            exc["value"] = scrub_text(exc["value"])
    for key in ("message", "logentry", "extra", "breadcrumbs", "request"):
        if key in event:
            event[key] = _scrub(event[key])
    event.pop("server_name", None)
    return event
