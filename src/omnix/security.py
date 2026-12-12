"""Security utilities for filesystem hardening and secret handling."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Iterable, Mapping, Optional
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)

_POSIX = os.name != "nt"


def ensure_private_dir(path: Path) -> None:
    """Create a directory with owner-only permissions when possible."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if _POSIX:
        _set_mode(path, 0o700, is_dir=True)


def ensure_private_file(path: Path) -> None:
    """Restrict a file to owner-only access when possible."""
    if not path.exists() or not _POSIX:
        return
    _set_mode(path, 0o600, is_dir=False)


def _set_mode(path: Path, mode: int, *, is_dir: bool) -> None:
    try:
        os.chmod(path, mode)
        actual_mode = path.stat().st_mode & 0o777
    except OSError as exc:  # pragma: no cover - defensive guard
        logger.warning("Unable to set secure permissions on %s: %s", path, exc)
        return

    if actual_mode & 0o077:
        logger.warning(
            "Insecure permissions on %s (%o); expected owner-only %s (0%o)",
            path,
            actual_mode,
            "directory" if is_dir else "file",
            mode,
        )


def enforce_private_paths(paths: Iterable[Path], *, is_dir: bool = False) -> None:
    """Apply owner-only permissions to a batch of files or directories."""
    for path in paths:
        if is_dir:
            ensure_private_dir(path)
        else:
            ensure_private_file(path)


def _redact_value(value: object, targets: set[str]) -> object:
    if isinstance(value, Mapping):
        return {
            key: (
                "***redacted***"
                if str(key).lower() in targets and val
                else _redact_value(val, targets)
            )
            for key, val in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(item, targets) for item in value]
    return value


def redact_sensitive_values(
    data: Mapping[str, object], sensitive_keys: Iterable[str]
) -> dict[str, object]:
    """Return a copy of ``data`` with sensitive keys redacted (including nested dicts/lists)."""
    targets = {key.lower() for key in sensitive_keys}
    redacted: dict[str, object] = {}
    for key, value in data.items():
        if key.lower() in targets and value:
            redacted[key] = "***redacted***"
        else:
            redacted[key] = _redact_value(value, targets)
    return redacted


def redact_url(url: Optional[str]) -> str:
    """Return ``url`` safe to log: userinfo and query string are masked.

    ``http://user:token@host:11434/api?key=x`` becomes
    ``http://***@host:11434/api?***``. Users attach logs to bug reports, so a
    host typed with embedded credentials must not reach them verbatim.

    When an ``@`` comes after the first ``/``, ``?`` or ``#``, the URL is
    ambiguous: either the password contains that delimiter, or the ``@`` sits
    in the path, query or fragment (``/api?token=abc@def&key=x``). Neither
    split is safe to log, so everything after the scheme becomes ``***``.
    Over-redacting is the safe direction for a log line.
    """
    if not url:
        return ""
    text = str(url)
    scheme, sep, rest = text.partition("://")
    if not sep:
        scheme, rest = "", text
    if "@" in rest:
        first_delimiter = min((i for i in map(rest.find, "/?#") if i != -1), default=len(rest))
        if rest.rfind("@") > first_delimiter:
            return f"{scheme}{sep}***"
        rest = "***@" + rest.rsplit("@", 1)[1]
    try:
        parts = urlsplit("//" + rest)
        query = "***" if parts.query else ""
        redacted = urlunsplit(("", parts.netloc, parts.path, query, "")).removeprefix("//")
    except ValueError:
        return "<unparseable url>"
    return f"{scheme}{sep}{redacted}"
