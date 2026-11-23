"""Shared plumbing for the ``sec`` CLI.

Every module in this package that defines ``register(subparsers)`` is picked
up by ``sec.py`` automatically. See docs/CONTRACTS.md for the rules.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "SecError",
    "Context",
    "EXIT_OK",
    "EXIT_FINDINGS",
    "EXIT_ERROR",
    "emit",
    "load_context",
]

EXIT_OK = 0        # command succeeded
EXIT_FINDINGS = 1  # command ran, but found problems (check, leakcheck, config check)
EXIT_ERROR = 2     # usage, config or environment error; nothing was written


class SecError(Exception):
    """An expected failure. ``sec.py`` prints it as JSON on stderr and exits.

    ``code`` is a stable kebab-case identifier the skill can branch on
    (e.g. ``data-dir-not-found``); ``message`` is a short English sentence
    for logs. The skill renders the user-facing text in ``user.language``.
    """

    def __init__(self, code: str, message: str, exit_code: int = EXIT_ERROR, **details: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
        self.details = details

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"error": self.code, "message": self.message}
        if self.details:
            out["details"] = self.details
        return out


@dataclass(frozen=True)
class Context:
    """Resolved data folder plus its validated config (see CONTRACTS.md §3)."""

    data_dir: Path
    config: dict[str, Any]
    source: str  # which rule resolved data_dir: "--data" | "SEC_DATA_DIR" | "CLAUDE_PROJECT_DIR" | "~/.config/sec/path"

    def path(self, key: str) -> Path:
        """Absolute path for a ``[paths]`` key (``pending``, ``accounts``, ``clients``, ``assets``, ``state``)."""
        return self.data_dir / self.config["paths"][key]


def load_context(data_override: str | None = None) -> Context:
    """Resolve the data folder and load its ``sec.toml``.

    Thin hook: the implementation lives in ``seclib.config.load_context``
    (owned by platform-dev). Commands call this, never ``config`` directly,
    so the resolution rules stay in one place.
    """
    try:
        from . import config  # noqa: PLC0415  (late import: config is optional until T4 lands)
    except ImportError as exc:  # pragma: no cover - only before T4
        raise SecError("config-unavailable", "seclib.config is not implemented yet") from exc
    return config.load_context(data_override)


def emit(obj: Any, stream=None) -> None:
    """Print one JSON document (UTF-8, not ASCII-escaped) and a newline."""
    stream = stream or sys.stdout
    json.dump(obj, stream, ensure_ascii=False, indent=2, sort_keys=False)
    stream.write("\n")
