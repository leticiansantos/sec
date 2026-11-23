"""Helpers behind ``install.sh``: scaffold the data folder and self-test it.

``scaffold`` creates the files a new data folder needs, only if missing, and
never overwrites anything. ``selftest`` runs a synthetic capture, list,
done and undo cycle on a throw-away branch of the data repo (A8 step 7b)
and leaves the repo exactly as it found it.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from . import EXIT_FINDINGS, SecError, config, emit

TEMPLATES = config.REPO_DIR / "templates"
SEC_PY = config.REPO_DIR / "skill" / "scripts" / "sec.py"


# ----------------------------------------------------------------- scaffold

def render_pending(cfg: dict[str, Any]) -> str:
    """``pendencias.md`` from the template, with section titles from the config."""
    from . import pending  # noqa: PLC0415

    sections = pending.Sections.from_config(cfg)
    out: list[str] = []
    for line in (TEMPLATES / "pendencias.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## Minhas"):
            out.append(f"## {sections.title(pending.USER)}")
        elif line.startswith("## Do <partner"):
            blocks = [f"## {sections.title(key)}\n" for key, _ in sections.partners]
            out.extend("\n".join(blocks).splitlines())
        elif line.startswith("## Concluídas"):
            out.append("## Concluídas" if cfg["user"]["language"] == "pt-BR" else "## Done")
        else:
            out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)) + "\n"


def scaffold(data_dir: Path, cfg: dict[str, Any]) -> list[str]:
    """Create the missing starter files; return the relative paths created."""
    from . import state  # noqa: PLC0415

    created: list[str] = []
    paths = cfg["paths"]
    pend = data_dir / paths["pending"]
    if not pend.exists():
        pend.parent.mkdir(parents=True, exist_ok=True)
        pend.write_text(render_pending(cfg), encoding="utf-8")
        created.append(paths["pending"])
    acc = data_dir / paths["accounts"]
    if not acc.exists():
        acc.parent.mkdir(parents=True, exist_ok=True)
        acc.write_text((TEMPLATES / "accounts.md").read_text(encoding="utf-8"), encoding="utf-8")
        created.append(paths["accounts"])
    state_dir = data_dir / paths["state"]
    if not state.state_path(state_dir).exists():
        data = state.default_state(cfg)
        data["installed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        state.save_state(state_dir, data)
        created.append(f"{paths['state']}/{state.STATE_FILE}")
    return created


# ----------------------------------------------------------------- selftest

def _git(data: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(data), *args], capture_output=True, text=True)


def _sec(data: Path, *args: str) -> dict[str, Any]:
    proc = subprocess.run([sys.executable, str(SEC_PY), "--data", str(data), *args],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"{args[0]} failed")
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def selftest(data_dir: Path) -> dict[str, Any]:
    """Capture, list, done, undo on a temporary branch; the repo ends untouched."""
    if _git(data_dir, "status", "--porcelain").stdout.strip():
        return {"ok": True, "skipped": "the data repo has uncommitted changes"}
    head = _git(data_dir, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if _git(data_dir, "rev-parse", "--verify", "HEAD").returncode != 0 or head in ("", "HEAD"):
        return {"ok": True, "skipped": "the data repo has no commit or a detached HEAD"}
    branch = f"sec-install-check-{os.getpid()}"
    if _git(data_dir, "switch", "-q", "-c", branch).returncode != 0:
        return {"ok": False, "failed": "branch"}
    steps: list[str] = []
    failed = None
    try:
        before = _sec(data_dir, "counts")
        item = _sec(data_dir, "add", "--owner", "user", "--origin", "A", "--account", "Acme",
                    "--what", "install check")["item"]
        steps.append("add")
        listed = _sec(data_dir, "list", "--open")
        if not any(i["id"] == item["id"] for s in listed["sections"] for i in s["items"]):
            raise RuntimeError("list")
        steps.append("list")
        _sec(data_dir, "commit", "sec: install check add")
        _sec(data_dir, "done", str(item["id"]))
        _sec(data_dir, "commit", "sec: install check done")
        steps.append("done")
        _sec(data_dir, "undo")
        after = _sec(data_dir, "counts")
        if after["done"] != before["done"] or after["open"] != before["open"] + 1:
            raise RuntimeError("undo")
        steps.append("undo")
    except (RuntimeError, KeyError, ValueError) as exc:
        failed = str(exc)
    finally:
        _git(data_dir, "reset", "-q", "--hard")
        _git(data_dir, "clean", "-q", "-fd")
        _git(data_dir, "switch", "-q", head)
        _git(data_dir, "branch", "-q", "-D", branch)
    back = _git(data_dir, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == head
    clean = back and not _git(data_dir, "status", "--porcelain").stdout.strip()
    if not back:
        failed = failed or "branch-not-restored"
    ok = failed is None and clean
    return {"ok": ok, "steps": steps, **({"failed": failed or "tree-not-clean"} if not ok else {})}


# ---------------------------------------------------------------------- CLI

def _cmd_scaffold(args) -> int:
    ctx = config.load_context(args.data)
    emit({"created": scaffold(ctx.data_dir, ctx.config)})
    return 0


def _cmd_selftest(args) -> int:
    ctx = config.load_context(args.data)
    result = selftest(ctx.data_dir)
    emit(result)
    return 0 if result["ok"] else EXIT_FINDINGS


def register(subparsers) -> None:
    p = subparsers.add_parser("scaffold", help="create the missing starter files in the data folder")
    p.set_defaults(func=_cmd_scaffold)
    p = subparsers.add_parser("selftest", help="synthetic capture/list/done/undo on a temp branch")
    p.set_defaults(func=_cmd_selftest)


__all__ = ["scaffold", "selftest", "render_pending", "SecError"]
