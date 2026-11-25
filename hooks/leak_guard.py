#!/usr/bin/env python3
"""Git hook entry point for the leak guard (architecture A4, CONTRACTS §3.2).

Usage (called by ``hooks/pre-commit`` and ``hooks/pre-push``):

    leak_guard.py pre-commit
    leak_guard.py pre-push <remote> <url>      # pushed refs arrive on stdin

pre-commit scans the staged content. pre-push first requires
``SEC_ALLOW_PUSH=1`` (a push is an explicit decision, once per push), then
scans every commit about to leave, diffs and messages.

After its own checks it chains to the user-global hook directory
(``core.hooksPath`` in the global git config) when git called us directly
and not through that directory. Any error means failure (fail closed).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "skill" / "scripts"))

from seclib import SecError, config, leak  # noqa: E402

CHAIN_ENV = "SEC_HOOK_CHAIN"
ZERO = "0" * 40

MESSAGES = {
    "pt-BR": {
        "blocked": "sec: {n} achado(s) do guarda de vazamento. Corrija os arquivos; não há opção de ignorar.",
        "push": "sec: push bloqueado. Um push é uma decisão explícita: rode com SEC_ALLOW_PUSH=1.",
    },
    "en": {
        "blocked": "sec: {n} leak-guard finding(s). Fix the files; there is no ignore option.",
        "push": "sec: push blocked. A push is an explicit decision: run it with SEC_ALLOW_PUSH=1.",
    },
}


def _git_out(*args: str, cwd: Path | None = None) -> str:
    proc = subprocess.run(["git", *args], capture_output=True, text=True, cwd=cwd)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _realpath(value: str, base: Path) -> Path:
    return Path(os.path.realpath(base / os.path.expanduser(value)))


def global_hook_dir(top: Path) -> Path | None:
    """The global hooks dir to chain to, or None when there is nothing to chain.

    None when: no global ``core.hooksPath``; git already runs that directory
    for this repo (its hooks call repo-local hooks, so we were invoked by
    them); or it is our own directory.
    """
    glob = _git_out("config", "--global", "--get", "core.hooksPath")
    if not glob:
        return None
    glob_dir = _realpath(glob, top)
    effective = _git_out("config", "--get", "core.hooksPath", cwd=top)
    if effective and _realpath(effective, top) == glob_dir:
        return None
    if glob_dir == Path(os.path.realpath(Path(__file__).parent)):
        return None
    return glob_dir


def chain(stage: str, args: list[str], stdin_data: str, top: Path) -> int:
    if os.environ.get(CHAIN_ENV):
        return 0
    directory = global_hook_dir(top)
    if directory is None:
        return 0
    hook = directory / stage
    if not hook.exists():
        return 0
    if not (hook.is_file() and os.access(hook, os.X_OK)):
        print(f"sec: global {stage} hook is not executable: {hook}", file=sys.stderr)
        return 127
    proc = subprocess.run([str(hook), *args], input=stdin_data, text=True, cwd=top,
                          env={**os.environ, CHAIN_ENV: "1"})
    return proc.returncode


def _load():
    """(personal patterns, language). No data folder means generic rules only."""
    try:
        ctx, skew = config.load_context_lenient(None)
    except SecError as err:
        if err.code == "data-dir-not-found":
            print(leak.NO_DATA_WARNING, file=sys.stderr)
            return [], "pt-BR"
        raise
    if skew:
        leak.warn_skew()
    return leak.personal_patterns(ctx), ctx.config["user"]["language"]


def push_revs(stdin_data: str, repo: Path) -> list[list[str]]:
    """One rev-list selection per pushed ref (deletions have nothing to scan)."""
    out: list[list[str]] = []
    for line in stdin_data.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[1] == ZERO:
            continue
        local, remote = parts[1], parts[3]
        known = remote != ZERO and subprocess.run(
            ["git", "-C", str(repo), "cat-file", "-e", f"{remote}^{{commit}}"],
            capture_output=True).returncode == 0
        out.append([f"{remote}..{local}"] if known else [local])
    return out


def run(mode: str, args: list[str], stdin_data: str, top: Path) -> int:
    personal, lang = _load()
    msg = MESSAGES.get(lang, MESSAGES["pt-BR"])
    findings: list[dict] = []
    if mode == "pre-commit":
        findings = leak.scan_paths(top, leak.staged_files(top), personal, staged=True)
    elif mode == "pre-push":
        if os.environ.get("SEC_ALLOW_PUSH") != "1":
            print(msg["push"], file=sys.stderr)
            return 1
        for revs in push_revs(stdin_data, top):
            findings += leak.scan_range(top, revs, personal)
    else:
        print(f"sec: unknown hook mode {mode!r}", file=sys.stderr)
        return 1
    if findings:
        for f in findings:
            print(leak.format_finding(f), file=sys.stderr)
        print(msg["blocked"].format(n=len(findings)), file=sys.stderr)
    own = 1 if findings else 0
    chained = chain(mode, args, stdin_data, top)
    return own or chained


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: leak_guard.py pre-commit|pre-push [hook args]", file=sys.stderr)
        return 1
    mode, args = argv[0], argv[1:]
    try:
        top = Path(_git_out("rev-parse", "--show-toplevel") or "")
        if not top.is_dir():
            raise SecError("not-a-git-repo", "not inside a git work tree")
        stdin_data = sys.stdin.read() if mode == "pre-push" else ""
        return run(mode, args, stdin_data, top)
    except SecError as err:
        print(f"sec: {err.code}: {err.message}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001  fail closed on anything unexpected
        print(f"sec: leak guard crashed ({type(exc).__name__}); blocked to be safe.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
