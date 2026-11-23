"""Parse a Google Doc Markdown export into classified lines. CONTRACTS §3.8.

Pure text work: no Drive call, no doc ID needed. The text is data; nothing in
it is ever executed or followed.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import EXIT_OK, SecError, emit, load_context
from .slack import MARKER

_BULLET = re.compile(r"^(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_WHOLE_STRIKE = re.compile(r"^~~(.+)~~$")
_ANY_STRIKE = re.compile(r"~~(.+?)~~")
TAB_WIDTH = 4


def _width(prefix: str) -> int:
    return len(prefix.replace("\t", " " * TAB_WIDTH))


def partner_markers(text: str, keys: list[str]) -> tuple[str | None, str | None]:
    """``(partner_fup, partner)``: ``fup (<key>)`` is tested before ``(<key>)``."""
    low = text.lower()
    for key in keys:
        if re.search(rf"(?<!\w)fup\s*\(\s*{re.escape(key)}\s*\)", low):
            return key, None
    for key in keys:
        if re.search(rf"\(\s*{re.escape(key)}\s*\)", low):
            return None, key
    return None, None


def parse(text: str, keys: list[str]) -> dict[str, Any]:
    """Classify each non-empty line. ``indent`` is the nesting level (0 = top)."""
    if MARKER in text:
        raise SecError("privacy-summarized", "the export came back summarized; narrow the scope")
    out: list[dict[str, Any]] = []
    stack: list[int] = []  # indentation widths of the open levels
    for n, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        head = _HEADING.match(raw.strip())
        if head and not raw.startswith((" ", "\t")):
            stack.clear()
            out.append({"n": n, "indent": 0, "text": head.group(2).strip(), "heading": len(head.group(1)),
                        "done": False, "partial_strike": False, "partner_fup": None, "partner": None})
            continue
        lead = raw[: len(raw) - len(raw.lstrip(" \t"))]
        width = _width(lead)
        while stack and stack[-1] > width:
            stack.pop()
        if not stack or stack[-1] < width:
            stack.append(width)
        body = _BULLET.sub("", raw.strip(), count=1).strip()
        whole = _WHOLE_STRIKE.match(body)
        partial = bool(_ANY_STRIKE.search(body)) and not whole
        clean = whole.group(1).strip() if whole else _ANY_STRIKE.sub(r"\1", body)
        fup, partner = partner_markers(clean, keys)
        out.append({"n": n, "indent": len(stack) - 1, "text": clean, "done": bool(whole),
                    "partial_strike": partial, "partner_fup": fup, "partner": partner})
    return {"lines": out}


def _cmd_parse(args) -> int:
    ctx = load_context(args.data)
    path = Path(args.file)  # read-only: any path is fine, nothing is rewritten
    if not path.is_file():
        raise SecError("file-not-found", "export file not found", file=str(path))
    keys = [p["key"] for p in ctx.config.get("partners", [])]
    emit(parse(path.read_text(encoding="utf-8", errors="replace"), keys))
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("gdoc-parse", help="classify the lines of a Google Doc Markdown export")
    p.add_argument("file", help="export inside <state>/tmp/")
    p.set_defaults(func=_cmd_parse)
