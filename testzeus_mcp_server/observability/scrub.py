"""Remove tool argument values, paths, tokens and emails from Sentry events."""

import re
from contextvars import ContextVar
from typing import Any

current_arguments: ContextVar[tuple[str, ...]] = ContextVar("current_arguments", default=())

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_JWT = re.compile(r"eyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}")
_SECRET_WORD = r"(?:bearer|token|password|passwd|secret|api[_-]?key|authorization|cookie)"
_BEARER = re.compile(rf"(?i)\b([\w-]*{_SECRET_WORD})([\s:=\"']+)(?:(?:bearer|basic|token)\s+)?\S+")
_SECRET_KEY = re.compile(_SECRET_WORD, re.IGNORECASE)
_LONG_SECRET = re.compile(r"\b[A-Za-z0-9_\-]{32,}\b")
_PATH = re.compile(r"(?:[A-Za-z]:\\|~/|/)(?:[\w.\- ]+[\\/])+[\w.\-]*")
_PATH_ANCHORS = ("site-packages/", "testzeus_mcp_server/", "testzeus_sdk/")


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


def scrub_text(text: str, paths: bool = True) -> str:
    for value in current_arguments.get():
        text = text.replace(value, "[arg]")
    text = _JWT.sub("[token]", text)
    text = _BEARER.sub(r"\1\2[redacted]", text)
    text = _EMAIL.sub("[email]", text)
    if paths:
        text = _PATH.sub("[path]", text)
    return _LONG_SECRET.sub("[token]", text)


def frame_path(path: str) -> str:
    """Package-relative path for our code and site-packages, else just the file name."""
    normalized = path.replace("\\", "/")
    for anchor in _PATH_ANCHORS:
        index = normalized.rfind(anchor)
        if index != -1:
            return scrub_text(normalized[index:], paths=False)
    return scrub_text(normalized.rsplit("/", 1)[-1], paths=False)


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {
            key: "[redacted]" if isinstance(key, str) and _SECRET_KEY.search(key) else _scrub(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


def _scrub_frames(event: dict[str, Any]) -> None:
    for key in ("exception", "threads"):
        for item in (event.get(key) or {}).get("values") or []:
            for frame in (item.get("stacktrace") or {}).get("frames") or []:
                frame.pop("vars", None)
                for field in ("abs_path", "filename"):
                    if isinstance(frame.get(field), str):
                        frame[field] = frame_path(frame[field])
                if isinstance(frame.get("module"), str):
                    frame["module"] = scrub_text(frame["module"], paths=False)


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
