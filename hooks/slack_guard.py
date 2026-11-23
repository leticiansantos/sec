#!/usr/bin/env python3
"""Claude Code PreToolUse hook: the only Slack call /sec may make.

Reads the tool call as JSON on stdin and allows exactly one thing:
``mcp__slack__slack_read_api_call`` with endpoint ``conversations.history``
on the channel ``slack.self_dm_channel`` from ``sec.toml``, with a short
list of known parameters. Everything else is denied.

Exit codes follow the hook protocol: 0 = no objection, 2 = block (reason on
stderr). The settings template runs it as ``python3 guard || exit 2`` so a
crash, a missing interpreter or an old Python also blocks.

``--deny-all`` (dev sessions in the code repo) denies every call without
reading any config. Fail closed: bad JSON, duplicate keys, unreadable or
invalid config, unknown flags, unknown tool, odd types, any exception.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))

ALLOWED_TOOL = "mcp__slack__slack_read_api_call"
ALLOWED_ENDPOINT = "conversations.history"
TOP_KEYS = {"endpoint", "params", "raw", "use_cache", "analysis_prompt", "bash_query"}
PARAM_KEYS = {"channel", "limit", "oldest", "latest", "inclusive"}
_TS = re.compile(r"^\d{1,12}(\.\d{1,8})?$")

REASONS = {
    "pt-BR": "sec: bloqueado. Só é permitido ler o histórico do seu self-DM ({why}).",
    "en": "sec: blocked. Only reading your self-DM history is allowed ({why}).",
}


class Deny(Exception):
    """Raised with a short, value-free reason."""


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise Deny("duplicate key in JSON")
        out[key] = value
    return out


def _reject_constant(name: str) -> Any:
    raise Deny("non-standard JSON number")


def parse_call(raw: bytes) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8")
        doc = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    except Deny:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise Deny("input is not valid JSON") from exc
    if not isinstance(doc, dict):
        raise Deny("input is not an object")
    return doc


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def check_call(doc: dict[str, Any], self_dm: str) -> None:
    """Raise Deny unless ``doc`` is the one allowed call."""
    if doc.get("tool_name") != ALLOWED_TOOL:
        raise Deny("tool not allowed")
    tool_input = doc.get("tool_input")
    if not isinstance(tool_input, dict):
        raise Deny("tool_input missing")
    if set(tool_input) - TOP_KEYS:
        raise Deny("unknown argument")
    if tool_input.get("endpoint") != ALLOWED_ENDPOINT:
        raise Deny("endpoint not allowed")
    for key in ("analysis_prompt", "bash_query"):      # would run on cached data
        if tool_input.get(key) is not None:
            raise Deny("argument not allowed")
    for key in ("raw", "use_cache"):
        if key in tool_input and not isinstance(tool_input[key], bool):
            raise Deny("bad argument type")
    if tool_input.get("raw") is True:          # changes nothing on history reads
        raise Deny("argument not allowed")
    params = tool_input.get("params")
    if not isinstance(params, dict):
        raise Deny("params missing")
    if set(params) - PARAM_KEYS:
        raise Deny("unknown parameter")
    channel = params.get("channel")
    if not isinstance(channel, str) or not self_dm or channel != self_dm:
        raise Deny("channel not allowed")
    if "limit" in params and (not _is_int(params["limit"]) or not 1 <= params["limit"] <= 200):
        raise Deny("bad limit")
    for key in ("oldest", "latest"):
        if key in params and not (isinstance(params[key], str) and _TS.fullmatch(params[key])):
            raise Deny("bad timestamp")
    if "inclusive" in params and not isinstance(params["inclusive"], bool):
        raise Deny("bad parameter type")


def _load_config() -> dict[str, Any]:
    from seclib import config  # noqa: PLC0415

    return config.load_context(None).config


def decide(raw: bytes, argv: list[str], load_config=_load_config) -> tuple[bool, str]:
    """(allowed, reason). Never raises."""
    lang = "pt-BR"
    try:
        flags = set(argv)
        if flags - {"--deny-all"}:
            raise Deny("unknown flag")
        if "--deny-all" in flags:
            raise Deny("deny-all mode")
        doc = parse_call(raw)
        cfg = load_config()
        lang = cfg["user"]["language"]
        check_call(doc, cfg["slack"]["self_dm_channel"])
        return True, ""
    except Deny as why:
        reason = str(why)
    except Exception as exc:  # noqa: BLE001  fail closed on anything, config errors included
        reason = getattr(exc, "code", None) or type(exc).__name__
    return False, REASONS.get(lang, REASONS["pt-BR"]).format(why=reason)


def main(argv: list[str]) -> int:
    try:
        raw = sys.stdin.buffer.read()
    except Exception:  # noqa: BLE001
        raw = b""
    allowed, reason = decide(raw, argv)
    if allowed:
        return 0
    print(reason, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
