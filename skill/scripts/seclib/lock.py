"""The "never act" lock in the data folder (architecture A5).

The lock is ``<data git root>/.claude/settings.local.json``: a deny list for
every write tool plus a PreToolUse hook (``hooks/slack_guard.py``) on the
Slack tools. It is rendered from ``templates/settings.local.json.tmpl`` with
the absolute path of the guard. Claude Code reads that file for sessions
started anywhere inside the data repo (spike S3).

Fail closed: any file that is missing, unreadable or not equal to the
template in the keys the tool owns counts as not ok.
"""
from __future__ import annotations

import copy
import difflib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import EXIT_FINDINGS, SecError, config, emit

TEMPLATE = config.REPO_DIR / "templates" / "settings.local.json.tmpl"
GUARD_NAME = "slack_guard.py"
SETTINGS_REL = Path(".claude") / "settings.local.json"
_RULE_UNSAFE = re.compile(r"[()*?\[\]{}\n]")
_UNSAFE_SHELL = re.compile(r'[\s"\'`$\\;&|<>(){}*?!#~]')


def _guard_path(repo_dir: Path) -> Path:
    return (Path(repo_dir).resolve() / "hooks" / GUARD_NAME)


def render(data_dir: Path, repo_dir: Path | None = None,
           python: str | None = None) -> dict[str, Any]:
    """The lock as a dict, with this repo's guard path and the data/repo paths filled in.

    Paths are resolved first: a symlinked skill dir would give the link
    location (spike S5) and Claude Code matches file rules on real paths.
    """
    repo = Path(repo_dir).resolve() if repo_dir else config.REPO_DIR
    data = Path(data_dir).resolve()
    guard = str(_guard_path(repo))
    if re.search(r'["`$\\\n]', guard):
        raise SecError("lock-path-unsafe", "repo path has characters unsafe in a hook command")
    for path in (str(repo), str(data)):
        if _RULE_UNSAFE.search(path):
            raise SecError("lock-path-unsafe", "path has characters unsafe in a permission rule")
    py = python or "python3"
    if _UNSAFE_SHELL.search(py):
        raise SecError("lock-path-unsafe", "interpreter path has unsafe characters")
    try:
        text = TEMPLATE.read_text(encoding="utf-8")
        doc = json.loads(text)
    except (OSError, ValueError) as exc:
        raise SecError("lock-template-invalid", "settings template is missing or invalid") from exc
    return _fill(doc, {"{{HOOKS_DIR}}": str(Path(guard).parent), "{{PYTHON}}": py,
                         "{{DATA_DIR}}": str(data), "{{REPO_DIR}}": str(repo)})


def _fill(node: Any, values: dict[str, str]) -> Any:
    if isinstance(node, str):
        for key, value in values.items():
            node = node.replace(key, value)
        return node
    if isinstance(node, list):
        return [_fill(n, values) for n in node]
    if isinstance(node, dict):
        return {k: _fill(v, values) for k, v in node.items()}
    return node


def _is_ours(entry: Any) -> bool:
    return GUARD_NAME in json.dumps(entry)


def merge(existing: dict[str, Any] | None, rendered: dict[str, Any]) -> dict[str, Any]:
    """Merge only ``permissions.deny`` and ``hooks.PreToolUse``; keep the rest.

    Deny entries are a union (existing order first). Earlier guard entries in
    ``PreToolUse`` are replaced by the rendered one, other hooks are kept.
    """
    out = copy.deepcopy(existing) if isinstance(existing, dict) else {}
    perms = out.setdefault("permissions", {})
    deny = list(perms.get("deny", []))
    deny += [d for d in rendered["permissions"]["deny"] if d not in deny]
    perms["deny"] = deny
    hooks = out.setdefault("hooks", {})
    others = [e for e in hooks.get("PreToolUse", []) if not _is_ours(e)]
    hooks["PreToolUse"] = others + copy.deepcopy(rendered["hooks"]["PreToolUse"])
    return out


def lock_file(data_dir: Path) -> Path:
    """Where the lock lives: the data folder's git root (``data_dir`` itself if none)."""
    data_dir = Path(data_dir)
    for candidate in (data_dir, *data_dir.resolve().parents):
        if (candidate / ".git").exists():
            return candidate / SETTINGS_REL
    return data_dir / SETTINGS_REL


def status(data_dir: Path, repo_dir: Path | None = None) -> dict[str, str]:
    """``ok`` | ``missing`` | ``diverged`` for the lock of ``data_dir``."""
    path = lock_file(data_dir)
    result = {"path": str(path)}
    if not path.is_file():
        return {"status": "missing", **result}
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
        expected = render(data_dir, repo_dir)
        _check_other_settings(data_dir)
        ok = _matches(current, expected) and _guard_path(repo_dir or config.REPO_DIR).is_file()
    except (OSError, ValueError, TypeError, AttributeError, SecError):
        ok = False
    return {"status": "ok" if ok else "diverged", **result}


def _check_other_settings(data_dir: Path) -> None:
    """Raise if another settings file switches all hooks off (read-only look)."""
    root = lock_file(data_dir).parent.parent
    for path in (root / ".claude" / "settings.json", Path.home() / ".claude" / "settings.json",
                 Path.home() / ".claude" / "settings.local.json"):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        if isinstance(doc, dict) and doc.get("disableAllHooks"):
            raise ValueError(f"disableAllHooks in {path.name}")


def _matches(current: Any, expected: dict[str, Any]) -> bool:
    if not isinstance(current, dict) or current.get("disableAllHooks"):
        return False
    deny = current.get("permissions", {}).get("deny", [])
    if not isinstance(deny, list) or not set(expected["permissions"]["deny"]) <= set(deny):
        return False
    hooks = current.get("hooks", {}).get("PreToolUse", [])
    if not isinstance(hooks, list):
        return False
    ours = [e for e in hooks if _is_ours(e)]
    return ours == expected["hooks"]["PreToolUse"]


def diff_text(old: dict[str, Any] | None, new: dict[str, Any], name: str) -> str:
    a = json.dumps(old, indent=2, sort_keys=True).splitlines() if old is not None else []
    b = json.dumps(new, indent=2, sort_keys=True).splitlines()
    return "\n".join(difflib.unified_diff(a, b, f"a/{name}", f"b/{name}", lineterm=""))


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".lock-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def apply(data_dir: Path, repo_dir: Path | None = None, write: bool = False) -> dict[str, Any]:
    """Compute (and with ``write`` store) the merged lock for ``data_dir``."""
    path = lock_file(data_dir)
    rendered = render(data_dir, repo_dir)
    existing = None
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SecError("lock-unreadable", "existing settings.local.json is not valid JSON",
                           path=str(path)) from exc
        if not isinstance(existing, dict):
            raise SecError("lock-unreadable", "existing settings.local.json is not an object",
                           path=str(path))
    merged = merge(existing, rendered)
    changed = merged != existing
    if write and changed:
        _atomic_write(path, json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
    return {"path": str(path), "changed": changed, "written": bool(write and changed),
            "diff": diff_text(existing, merged, SETTINGS_REL.as_posix())}


# --------------------------------------------------------------------- CLI

def _cmd_check(args) -> int:
    data_dir, _ = config.resolve_data_dir(args.data)
    result = status(data_dir)
    emit(result)
    return 0 if result["status"] == "ok" else EXIT_FINDINGS


def _cmd_render(args) -> int:
    data_dir, _ = config.resolve_data_dir(args.data)
    emit(render(data_dir))
    return 0


def _cmd_apply(args) -> int:
    data_dir, _ = config.resolve_data_dir(args.data)
    emit(apply(data_dir, write=args.write))
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("lock", help="the write lock in the data folder")
    sub = p.add_subparsers(dest="lock_command", required=True)
    sub.add_parser("check", help="compare the lock with the template").set_defaults(func=_cmd_check)
    sub.add_parser("render", help="print the lock for this repo").set_defaults(func=_cmd_render)
    a = sub.add_parser("apply", help="merge the lock into the data folder (dry run by default)")
    a.add_argument("--write", action="store_true", help="write the file (default: only show the diff)")
    a.set_defaults(func=_cmd_apply)
