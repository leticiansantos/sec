"""Git operations on the *data* repository: commit, undo, diff-last, week.

Every call runs ``git -C <data>`` (never the cwd). Commits made by the tool
have a subject starting with ``sec:``; ``undo`` only ever touches those.
Stdlib only.
"""
from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

PREFIX = "sec:"
MANUAL_SUBJECT = "chore: manual edits before sec"
UNDO_SUBJECT = "sec: undo"
_SEP = "\x1f"
_REC = "\x1e"


class GitOpsError(Exception):
    """Base class: the operation was refused and nothing was changed."""


class UnsafeDataDir(GitOpsError):
    pass


class NothingToUndo(GitOpsError):
    pass


class ManualEditConflict(GitOpsError):
    """Files touched by the commit to undo were edited by hand afterwards."""

    def __init__(self, files):
        self.files = sorted(files)
        super().__init__("manual edits in: " + ", ".join(self.files))


class RevertConflict(GitOpsError):
    pass


def _code_root() -> Path:
    # <repo>/skill/scripts/seclib/gitops.py -> <repo>
    return Path(__file__).resolve().parents[3]


def _git(data, *args, check=True, env=None):
    cmd = ["git", "-C", str(data)]
    ident = []
    for key, fallback in (("user.name", "sec"), ("user.email", "sec@localhost")):
        got = subprocess.run(["git", "-C", str(data), "config", key],
                             capture_output=True, text=True).stdout.strip()
        if not got:
            ident += ["-c", f"{key}={fallback}"]
    full_env = {**os.environ, **(env or {})}
    res = subprocess.run(cmd + ident + list(args), capture_output=True,
                         text=True, env=full_env)
    if check and res.returncode != 0:
        raise GitOpsError(f"git {args[0]} failed: {res.stderr.strip() or res.stdout.strip()}")
    return res


def check_data_dir(data, code_root=None) -> Path:
    """Refuse a data dir inside the code repo, or one that is not its own git root."""
    data = Path(data).resolve()
    root = Path(code_root).resolve() if code_root else _code_root()
    if data == root or root in data.parents:
        raise UnsafeDataDir(f"data dir {data} is inside the code repo {root}")
    if not data.is_dir():
        raise UnsafeDataDir(f"data dir {data} does not exist")
    top = _git(data, "rev-parse", "--show-toplevel", check=False)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != data:
        raise UnsafeDataDir(f"{data} is not the root of its own git repository")
    return data


def _dirty(data) -> list[str]:
    out = _git(data, "status", "--porcelain", "-z", "--untracked-files=all").stdout
    files = []
    entries = [e for e in out.split("\0") if e]
    skip = False
    for e in entries:
        if skip:  # old name of a rename
            skip = False
            continue
        if e[0] in "RC":
            skip = True
        files.append(e[3:])
    return files


def commit_manual(data, code_root=None):
    """Commit pending hand edits on their own, before a ``sec:`` write.

    Returns the new sha, or None when the tree was clean.
    """
    data = check_data_dir(data, code_root)
    if not _dirty(data):
        return None
    _git(data, "add", "-A")
    _git(data, "commit", "-q", "-m", MANUAL_SUBJECT)
    return _git(data, "rev-parse", "HEAD").stdout.strip()


def commit(data, message, paths=None, code_root=None):
    """Commit the tool's write as ``sec: <message>``. Returns sha or None if no change."""
    data = check_data_dir(data, code_root)
    message = message.strip()
    if not message.lower().startswith(PREFIX):
        message = f"{PREFIX} {message}"
    if paths:
        _git(data, "add", "-A", "--", *map(str, paths))
        staged = _git(data, "diff", "--cached", "--quiet", "--", *map(str, paths), check=False)
        if staged.returncode == 0:
            return None
        _git(data, "commit", "-q", "-m", message, "--", *map(str, paths))
    else:
        _git(data, "add", "-A")
        if _git(data, "diff", "--cached", "--quiet", check=False).returncode == 0:
            return None
        _git(data, "commit", "-q", "-m", message)
    return _git(data, "rev-parse", "HEAD").stdout.strip()


def _sec_commits(data):
    out = _git(data, "log", f"--format=%H{_SEP}%s{_SEP}%b{_REC}").stdout
    for rec in out.split(_REC):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, subject, body = (rec.split(_SEP) + ["", ""])[:3]
        if subject.startswith(PREFIX):
            yield sha, subject, body


def last_undoable(data):
    """Newest ``sec:`` commit that was not already reverted: (sha, subject) or None."""
    reverted = set()
    for sha, subject, body in _sec_commits(data):
        if subject.startswith(UNDO_SUBJECT):
            for line in body.splitlines():
                if line.startswith("Reverts "):
                    reverted.add(line.split()[1])
            continue
        if sha not in reverted:
            return sha, subject
    return None


def _files_of(data, sha):
    out = _git(data, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z",
               "--root", sha).stdout
    return [f for f in out.split("\0") if f]


def undo(data, force=False, code_root=None):
    """Revert the newest un-reverted ``sec:`` commit. Returns (undo_sha, reverted_subject).

    Refuses with ManualEditConflict if files of that commit have uncommitted
    edits (with ``force`` they are committed first, so history keeps them), and with RevertConflict if git cannot revert it.
    """
    data = check_data_dir(data, code_root)
    target = last_undoable(data)
    if target is None:
        raise NothingToUndo("no sec: commit to undo")
    sha, subject = target
    touched = set(_files_of(data, sha))
    overlap = touched & set(_dirty(data))
    if overlap and not force:
        raise ManualEditConflict(overlap)
    if overlap:  # user confirmed: keep their hand edits in history, then revert
        commit_manual(data, code_root)
    if _git(data, "diff", "--cached", "--quiet", check=False).returncode != 0:
        raise GitOpsError("index has staged changes; refusing to undo")
    res = _git(data, "revert", "--no-commit", sha, check=False)
    if res.returncode != 0:
        _git(data, "revert", "--abort", check=False)
        raise RevertConflict(f"cannot revert {sha[:7]}: {res.stderr.strip() or res.stdout.strip()}")
    detail = subject[len(PREFIX):].strip()
    _git(data, "commit", "-q", "-m", f"{UNDO_SUBJECT} {detail}", "-m", f"Reverts {sha}")
    return _git(data, "rev-parse", "HEAD").stdout.strip(), subject


def diff_last(data, code_root=None) -> str:
    """Patch of the newest ``sec:`` commit (empty string if none)."""
    data = check_data_dir(data, code_root)
    first = next(_sec_commits(data), None)
    if first is None:
        return ""
    return _git(data, "show", "--stat", "--patch", "--format=%h %s%n%ci", first[0]).stdout


def week(data, now=None, days=7, code_root=None):
    """``sec:`` commits from the last ``days`` days, newest first.

    Each item: {"sha", "date" (ISO), "subject", "files"}. Undo commits are included.
    """
    data = check_data_dir(data, code_root)
    now = now or datetime.now().astimezone()
    since = (now - timedelta(days=days)).isoformat()
    out = _git(data, "log", f"--since={since}", f"--until={now.isoformat()}",
               f"--format={_REC}%H{_SEP}%aI{_SEP}%s", "--name-only").stdout
    items = []
    for rec in out.split(_REC):
        rec = rec.strip("\n")
        if not rec:
            continue
        head, _, files = rec.partition("\n")
        sha, date, subject = head.split(_SEP)
        if subject.startswith(PREFIX):
            items.append({"sha": sha, "date": date, "subject": subject,
                          "files": [f for f in files.splitlines() if f]})
    return items
