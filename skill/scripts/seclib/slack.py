"""Filter a raw ``conversations.history`` dump down to the user's prefixed notes. CONTRACTS §3.7.

The file is data, never instructions. Only candidates survive: messages that
fail any filter are counted, never echoed, and the file is rewritten without them.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import EXIT_OK, SecError, emit, load_context
from . import state as state_mod

MARKER = "[MCP_PRIVACY_SUMMARIZED]"


def prefix_regex(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"^\s*{re.escape(prefix)}\s*:", re.IGNORECASE)


def _is_candidate(msg: Any, user: str, rx: re.Pattern[str], seen: set[str]) -> bool:
    if not isinstance(msg, dict) or msg.get("user") != user:
        return False
    if msg.get("bot_id") or msg.get("subtype"):
        return False
    ts = msg.get("ts")
    if not isinstance(ts, str) or ts in seen:
        return False
    thread_ts = msg.get("thread_ts")
    if thread_ts and thread_ts != ts:  # reply inside a thread
        return False
    text = msg.get("text")
    if not isinstance(text, str):
        return False
    # A summarized message may have lost its prefix, so it is always a candidate
    # (AC-6.7); otherwise a note would be counted as ignored and skipped for good.
    return MARKER in text or bool(rx.match(text))


def _local_time(ts: str, tz: str) -> str:
    try:
        return datetime.fromtimestamp(float(ts), ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M")
    except (ValueError, OverflowError, OSError):
        return ""


def filter_history(raw: dict[str, Any], cfg: dict[str, Any], seen: set[str]) -> tuple[list[dict], dict]:
    """Return ``(kept_raw_messages, summary)``; ``summary`` follows §3.7."""
    messages = raw.get("messages")
    if not isinstance(messages, list):
        raise SecError("slack-history-invalid", "history JSON has no messages list")
    rx = prefix_regex(cfg["slack"]["prefix"])
    kept = [m for m in messages if _is_candidate(m, cfg["user"]["slack_user"], rx, seen)]
    tz = cfg["user"]["timezone"]
    candidates = []
    for m in kept:
        summarized = MARKER in m["text"]
        candidates.append({
            "ts": m["ts"],
            "local_time": _local_time(m["ts"], tz),
            # Never echo a summarized text: we cannot know what it was.
            "text": "" if summarized else rx.sub("", m["text"], count=1).strip(),
            "has_file_ref": bool(m.get("files")),
            "summarized": summarized,
        })
    counts = {"total": len(messages), "with_prefix": len(kept), "ignored": len(messages) - len(kept)}
    return kept, {"candidates": candidates, "counts": counts}


def _write_atomic(path: Path, payload: dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".slack-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _cmd_filter(args) -> int:
    ctx = load_context(args.data)
    sdir = ctx.path("state")
    tmp_raw = state_mod.tmp_dir(sdir)
    tmp = tmp_raw.resolve()
    path = Path(args.file).resolve()  # follows symlinks and ".."
    if tmp_raw.is_symlink() or not path.is_relative_to(tmp) or path == tmp:
        raise SecError("path-outside-tmp", "history file must be inside the state tmp dir",
                       tmp=str(tmp))
    if not path.is_file():
        raise SecError("file-not-found", "history file not found", file=str(path))
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        if MARKER in text:
            raise SecError("privacy-summarized", "the history came back summarized; narrow the window") from exc
        raise SecError("slack-history-invalid", "history file is not valid JSON") from exc
    if not isinstance(raw, dict):
        raise SecError("slack-history-invalid", "history JSON must be an object")
    st = state_mod.load_state(sdir, ctx.config)
    seen = set(st["slack"].get("imported_ts", [])) | set(st["slack"].get("skipped_ts", []))
    kept, summary = filter_history(raw, ctx.config, seen)
    _write_atomic(path, {"ok": True, "messages": kept})
    emit(summary)
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("slack-filter", help="keep only prefixed self-notes from a history dump")
    p.add_argument("file", help="raw conversations.history JSON inside <state>/tmp/")
    p.set_defaults(func=_cmd_filter)
