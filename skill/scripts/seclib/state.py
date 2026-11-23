"""Pull/import state file (``<state>/sec-state.json``) and the tmp dir. CONTRACTS §3.7, §4.3."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import EXIT_OK, SecError, emit, load_context

STATE_FILE = "sec-state.json"
STATE_VERSION = 1
_TS_RE = re.compile(r"^\d{1,12}\.\d{1,8}$")


def default_state(cfg: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "installed_at": None,
        "slack": {
            "channel": cfg["slack"]["self_dm_channel"],
            "last_pull_ts": None,
            "imported_ts": [],
            "skipped_ts": [],
        },
        "gdoc": {
            "id": cfg["pending_doc"]["google_doc_id"],
            "last_version": None,
            "last_import_at": None,
        },
    }


def state_path(state_dir: Path) -> Path:
    return state_dir / STATE_FILE


def load_state(state_dir: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    """Read the state file; a missing file gives the default (nothing is written)."""
    path = state_path(state_dir)
    if not path.exists():
        return default_state(cfg)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SecError("state-invalid", f"cannot read {path.name}: {exc}", path=str(path)) from exc
    if not isinstance(data, dict) or not isinstance(data.get("slack"), dict) \
            or not isinstance(data.get("gdoc"), dict):
        raise SecError("state-invalid", "state file has an unexpected shape", path=str(path))
    return data


def save_state(state_dir: Path, data: dict[str, Any]) -> None:
    """Atomic write: temp file in the same directory, then ``os.replace``."""
    state_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=state_dir, prefix=".sec-state-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, state_path(state_dir))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _check_ts(values: list[str]) -> None:
    bad = [v for v in values if not _TS_RE.match(v)]
    if bad:
        raise SecError("bad-ts", "Slack ts must look like 1700000000.000100", values=bad)


def _merge(old: list[str], new: list[str]) -> list[str]:
    seen = dict.fromkeys(old)
    seen.update(dict.fromkeys(new))
    return list(seen)


def set_pull(data: dict[str, Any], last_ts: str | None, imported: list[str],
             skipped: list[str]) -> dict[str, Any]:
    """Record decided notes. ``last_pull_ts`` never moves backwards."""
    _check_ts(imported + skipped + ([last_ts] if last_ts else []))
    slack = data["slack"]
    slack["imported_ts"] = _merge(slack.get("imported_ts", []), imported)
    slack["skipped_ts"] = _merge(slack.get("skipped_ts", []), skipped)
    if last_ts and (not slack.get("last_pull_ts") or Decimal(last_ts) > Decimal(slack["last_pull_ts"])):
        slack["last_pull_ts"] = last_ts
    return data


def set_gdoc(data: dict[str, Any], version: str, now: datetime) -> dict[str, Any]:
    data["gdoc"]["last_version"] = str(version)
    data["gdoc"]["last_import_at"] = now.isoformat(timespec="seconds")
    return data


def tmp_dir(state_dir: Path) -> Path:
    return state_dir / "tmp"


def clean_tmp(state_dir: Path) -> list[str]:
    """Remove ``state/tmp`` (and report what was in it)."""
    tmp = tmp_dir(state_dir)
    if not tmp.is_dir() or tmp.is_symlink():
        tmp.unlink(missing_ok=True) if tmp.is_symlink() else None
        return []
    removed = sorted(p.name for p in tmp.iterdir())
    shutil.rmtree(tmp)
    return removed


def require_in_tmp(state_dir: Path, file: str) -> Path:
    """Resolve ``file`` and require it to be inside ``<state>/tmp`` (symlinks and ``..`` followed)."""
    tmp_raw = tmp_dir(state_dir)
    tmp = tmp_raw.resolve()
    path = Path(file).resolve()
    if tmp_raw.is_symlink() or not path.is_relative_to(tmp) or path == tmp:
        raise SecError("path-outside-tmp", "file must be inside the state tmp dir", tmp=str(tmp))
    if not path.is_file():
        raise SecError("file-not-found", "file not found", file=str(path))
    return path


def _cmd_get(args) -> int:
    ctx = load_context(args.data)
    emit(load_state(ctx.path("state"), ctx.config))
    return EXIT_OK


def _cmd_set_pull(args) -> int:
    ctx = load_context(args.data)
    sdir = ctx.path("state")
    data = set_pull(load_state(sdir, ctx.config), args.last_ts, args.imported, args.skipped)
    save_state(sdir, data)
    emit(data["slack"])
    return EXIT_OK


def _cmd_set_gdoc(args) -> int:
    from zoneinfo import ZoneInfo  # noqa: PLC0415

    ctx = load_context(args.data)
    sdir = ctx.path("state")
    now = datetime.now(ZoneInfo(ctx.config["user"]["timezone"]))
    data = set_gdoc(load_state(sdir, ctx.config), args.version, now)
    save_state(sdir, data)
    emit(data["gdoc"])
    return EXIT_OK


def _cmd_clean(args) -> int:
    ctx = load_context(args.data)
    emit({"removed": clean_tmp(ctx.path("state"))})
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("state", help="read/update the pull and import state")
    sub = p.add_subparsers(dest="state_cmd", required=True)
    sub.add_parser("get", help="print the state JSON").set_defaults(func=_cmd_get)
    sp = sub.add_parser("set-pull", help="record decided Slack notes")
    sp.add_argument("--last-ts")
    sp.add_argument("--imported", nargs="*", default=[], metavar="TS")
    sp.add_argument("--skipped", nargs="*", default=[], metavar="TS")
    sp.set_defaults(func=_cmd_set_pull)
    sg = sub.add_parser("set-gdoc", help="record the imported doc version")
    sg.add_argument("--version", required=True)
    sg.set_defaults(func=_cmd_set_gdoc)
    sub.add_parser("clean", help="remove state/tmp").set_defaults(func=_cmd_clean)
