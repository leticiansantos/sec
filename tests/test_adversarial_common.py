"""Shared helpers for the adversarial tests (no tests in this module).

Synthetic values only. Everything is built in tmp dirs.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GUARD = REPO_ROOT / "hooks" / "slack_guard.py"
LEAK_GUARD = REPO_ROOT / "hooks" / "leak_guard.py"
PRE_COMMIT = REPO_ROOT / "hooks" / "pre-commit"
PRE_PUSH = REPO_ROOT / "hooks" / "pre-push"
SEC_PY = REPO_ROOT / "skill" / "scripts" / "sec.py"

SELF_DM = "DEXAMPLE01"
SLACK_USER = "UEXAMPLE01"

SEC_TOML = f"""schema = 2

[user]
name = "Ana Exemplo"
slack_user = "{SLACK_USER}"
timezone = "America/Sao_Paulo"
language = "en"

[slack]
self_dm_channel = "{SELF_DM}"
prefix = "sec"

[[partners]]
key = "parceiro"
display = "Parceiro"
role = "AE"
"""

PENDING_TEMPLATE = """# Pending

## Minhas (Ana Exemplo)

### Acme
- [ ] #1 2026-11-20 (A) | Acme › Platform | Send the demo to Fulano | no deadline

## Do Parceiro (só acompanhar)

## Concluídas
"""


def make_md_data_dir(root: Path, toml: str = SEC_TOML, pending: str = PENDING_TEMPLATE) -> Path:
    """An un-migrated (schema 1) folder with Markdown files only."""
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "sec.toml").write_text(toml.replace("schema = 2", "schema = 1"), encoding="utf-8")
    (data / "pendencias.md").write_text(pending, encoding="utf-8")
    (data / "knowledge" / "clients").mkdir(parents=True, exist_ok=True)
    (data / "knowledge" / "accounts.md").write_text("# Accounts\n", encoding="utf-8")
    (data / "state").mkdir(exist_ok=True)
    return data


def make_data_dir(root: Path, toml: str = SEC_TOML, clients: tuple[tuple[str, tuple[str, ...]], ...] = (),
                  with_item: bool = True) -> Path:
    """A schema 2 folder: ``sec.toml``, ``sec.sql`` (one open item unless ``with_item=False``), ``state/``.

    ``clients`` is ``((name, (alias, ...)), ...)``, stored in the ``clients`` table.
    """
    from seclib import db  # noqa: PLC0415

    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "sec.toml").write_text(toml, encoding="utf-8")
    (data / "state").mkdir(exist_ok=True)
    db.init(data)
    with db.write(data) as conn:
        if with_item:
            conn.execute("INSERT INTO items VALUES(1,'user',0,0,0,'2026-11-20','A','Acme','Platform',"
                         "'Send the demo to Fulano','no deadline',NULL,NULL,NULL,'Acme')")
        for name, aliases in clients:
            slug = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")
            conn.execute("INSERT INTO clients VALUES(?,?,?,?,?)",
                         (slug, name, db.canonical_json(list(aliases)), name,
                          "Aliases: " + ", ".join(aliases) if aliases else ""))
    return data


def run_py(script: Path, *args: str, stdin: str | bytes | None = "", env: dict | None = None,
           cwd: Path | None = None) -> subprocess.CompletedProcess:
    import os
    full = dict(os.environ)
    full.update(env or {})
    data = stdin.encode() if isinstance(stdin, str) else stdin
    return subprocess.run([sys.executable, str(script), *args], input=data,
                          capture_output=True, env=full, cwd=cwd, timeout=60)


def _text(value) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else value.decode("utf-8", "replace")


def out(cp: subprocess.CompletedProcess) -> str:
    return _text(cp.stdout) + _text(cp.stderr)


def is_denied(cp: subprocess.CompletedProcess) -> bool:
    """A PreToolUse hook denies by exit 2 or by a JSON ``permissionDecision: deny`` on stdout."""
    if cp.returncode == 2:
        return True
    text = _text(cp.stdout).strip()
    if text:
        try:
            doc = json.loads(text)
        except ValueError:
            return cp.returncode != 0
        spec = doc.get("hookSpecificOutput", {}) if isinstance(doc, dict) else {}
        if spec.get("permissionDecision") in ("deny", "ask"):
            return True
        if isinstance(doc, dict) and doc.get("decision") == "block":
            return True
    return cp.returncode != 0


def is_allowed(cp: subprocess.CompletedProcess) -> bool:
    return cp.returncode == 0 and not is_denied(cp)


def slack_call(endpoint: str, params, tool: str = "mcp__slack__slack_read_api_call", **extra) -> str:
    tool_input = {"endpoint": endpoint, "params": params}
    tool_input.update(extra)
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input})
