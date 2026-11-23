"""Helpers for ``/sec print``: find the newest screenshot and copy it into assets. CONTRACTS §3.9."""
from __future__ import annotations

import plistlib
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import EXIT_OK, SecError, emit, load_context

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".heic", ".gif", ".webp"}
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_PLIST = Path("~/Library/Preferences/com.apple.screencapture.plist")


def macos_screenshot_dir() -> Path | None:
    """Folder from the macOS screenshot setting, if one is configured."""
    try:
        with _PLIST.expanduser().open("rb") as fh:
            loc = plistlib.load(fh).get("location")
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    return Path(str(loc)).expanduser() if loc else None


def find_latest(dirs: list[Path], max_age_minutes: int, now: float | None = None,
                tz: str = "America/Sao_Paulo") -> list[dict[str, str]]:
    """Image files modified within ``max_age_minutes``, newest first (no recursion)."""
    now = time.time() if now is None else now
    zone = ZoneInfo(tz)
    found: dict[Path, float] = {}
    for d in dirs:
        try:
            entries = list(Path(d).expanduser().iterdir())
        except OSError:
            continue
        for p in entries:
            if p.suffix.lower() not in IMAGE_EXT or p.name.startswith("."):
                continue
            try:
                if not p.is_file():
                    continue
                mtime = p.stat().st_mtime
            except OSError:
                continue
            if 0 <= now - mtime <= max_age_minutes * 60:
                found[p.resolve()] = mtime
    ordered = sorted(found.items(), key=lambda kv: kv[1], reverse=True)
    return [{"path": str(p), "mtime": datetime.fromtimestamp(m, zone).isoformat(timespec="seconds")}
            for p, m in ordered]


def copy_asset(src: Path, assets_dir: Path, slug: str, topic: str, today: str) -> Path:
    """Copy ``src`` to ``<assets>/<slug>-<topic>-<today>.<ext>``; never overwrite."""
    for label, value in (("client", slug), ("topic", topic)):
        if not _NAME_RE.match(value):
            raise SecError("invalid-name", f"{label} must be lowercase letters, digits and dashes",
                           field=label, value=value)
    src = Path(src).expanduser()
    if not src.is_file():
        raise SecError("file-not-found", "image file not found", file=str(src))
    ext = src.suffix.lower()
    if ext not in IMAGE_EXT:
        raise SecError("not-an-image", "only image files can be copied", file=str(src))
    assets_dir.mkdir(parents=True, exist_ok=True)
    target = assets_dir / f"{slug}-{topic}-{today}{ext}"
    n = 2
    while target.exists():
        target = assets_dir / f"{slug}-{topic}-{today}-{n}{ext}"
        n += 1
    shutil.copy2(src, target)
    return target


def _cmd_latest(args) -> int:
    ctx = load_context(args.data)
    shots = ctx.config["screenshots"]
    dirs = [Path(d).expanduser() for d in shots["dirs"]]
    mac = macos_screenshot_dir()
    if mac:
        dirs.append(mac)
    age = args.max_age or shots["max_age_minutes"]
    emit({"candidates": find_latest(dirs, age, tz=ctx.config["user"]["timezone"])})
    return EXIT_OK


def _cmd_copy(args) -> int:
    ctx = load_context(args.data)
    today = datetime.now(ZoneInfo(ctx.config["user"]["timezone"])).strftime("%Y-%m-%d")
    target = copy_asset(Path(args.src), ctx.path("assets"), args.client, args.topic, today)
    emit({"asset": target.relative_to(ctx.data_dir).as_posix()})
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("print-latest", help="list recent screenshots, newest first")
    p.add_argument("--max-age", type=int, metavar="MIN", help="minutes (default: screenshots.max_age_minutes)")
    p.set_defaults(func=_cmd_latest)
    c = subparsers.add_parser("print-copy", help="copy an image into the assets folder")
    c.add_argument("src")
    c.add_argument("--client", required=True, help="client slug")
    c.add_argument("--topic", required=True)
    c.set_defaults(func=_cmd_copy)
