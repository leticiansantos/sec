"""Git operations on the *data* repository: commit, undo, diff-last, week.

Every call runs ``git -C <data>`` (never the cwd). Commits made by the tool
have a subject starting with ``sec:``; ``undo`` only ever touches those.
The tracked data file is ``sec.sql``; ``sec.db`` is git-ignored and rebuilt from it.
Stdlib only.
"""
from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from . import SecError, EXIT_OK, db, emit, load_context

PREFIX = "sec:"
MANUAL_SUBJECT = "chore: manual edits before sec"
UNDO_SUBJECT = "sec: undo"
_SEP = "\x1f"
_REC = "\x1e"


class GitOpsError(SecError):
    """The operation was refused (or git failed) and nothing was changed."""

    def __init__(self, message, code="git-error", **details):
        super().__init__(code, message, **details)


class UnsafeDataDir(GitOpsError):
    def __init__(self, message):
        super().__init__(message, "data-dir-unsafe")


class NothingToUndo(GitOpsError):
    def __init__(self, message="no sec: commit to undo"):
        super().__init__(message, "nothing-to-undo")


class ManualEditConflict(GitOpsError):
    """Files touched by the commit to undo were edited by hand afterwards."""

    def __init__(self, files):
        self.files = sorted(files)
        super().__init__("manual edits in files touched by the last sec: commit",
                         "undo-manual-edits", files=self.files)


class RevertConflict(GitOpsError):
    def __init__(self, message):
        super().__init__(message, "undo-conflict")


def _code_root() -> Path:
    # <repo>/skill/scripts/seclib/gitops.py -> <repo>
    return Path(__file__).resolve().parents[3]


_IDENT_CACHE: dict = {}


def _identity_args(data):
    """``-c user.*`` fallbacks when git has no identity; looked up once per data dir."""
    key = str(data)
    if key not in _IDENT_CACHE:
        ident = []
        for name, fallback in (("user.name", "sec"), ("user.email", "sec@localhost")):
            got = subprocess.run(["git", "-C", key, "config", name],
                                 capture_output=True, text=True).stdout.strip()
            if not got:
                ident += ["-c", f"{name}={fallback}"]
        _IDENT_CACHE[key] = ident
    return _IDENT_CACHE[key]


def _git(data, *args, check=True, env=None):
    full_env = {**os.environ, **(env or {})}
    res = subprocess.run(["git", "-C", str(data), *_identity_args(data), *args],
                         capture_output=True, text=True, env=full_env)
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


# Local files that must never reach git: the database, its journals and the tool's temp files.
def _is_local(name: str) -> bool:
    return name.startswith("sec.db") or name.startswith(".sec.")


def _add_all(data) -> None:
    """Stage every change except the local database files (named, so git does not warn about ignores)."""
    tracked = set(_git(data, "ls-files", "-z").stdout.split("\0"))
    # a path that is neither on disk nor in the index is an already staged deletion: nothing to add
    files = [f for f in _dirty(data) if (data / f).exists() or f in tracked]
    if files:
        _git(data, "add", "-A", "--", *files)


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
        if not _is_local(e[3:]):
            files.append(e[3:])
    return files


def commit_manual(data, code_root=None):
    """Commit pending hand edits on their own, before a ``sec:`` write.

    Returns the new sha, or None when the tree was clean.
    """
    data = check_data_dir(data, code_root)
    if not _dirty(data):
        return None
    _add_all(data)
    _git(data, "commit", "-q", "-m", MANUAL_SUBJECT)
    return _git(data, "rev-parse", "HEAD").stdout.strip()


def _db_status(data) -> str:
    """``db.status`` name, or ``"none"`` for a folder that has no database (v1 layout, tests)."""
    status = db.status(Path(data))["status"]
    return "none" if status == "missing" else status


def commit(data, message, paths=None, code_root=None):
    """Commit the tool's write as ``sec: <message>``. Returns sha or None if no change.

    Refuses (``snapshot-required``) while ``sec.db`` has edits that ``sec.sql`` lacks
    (``db-changed``, ``conflict``, ``missing-sql``).
    """
    data = check_data_dir(data, code_root)
    state = _db_status(data)
    if state in ("db-changed", "conflict", "missing-sql"):
        raise GitOpsError("sec.db has edits that are not in sec.sql; run snapshot first",
                          "snapshot-required", status=state)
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
        _add_all(data)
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
        reverts = [l.split()[1] for l in body.splitlines()
                   if l.startswith("Reverts ") and len(l.split()) > 1]
        if (subject == UNDO_SUBJECT or subject.startswith(UNDO_SUBJECT + " ")) and reverts:
            reverted.update(reverts)
            continue
        if sha not in reverted:
            return sha, subject
    return None


def _files_of(data, sha):
    out = _git(data, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z",
               "--root", sha).stdout
    return [f for f in out.split("\0") if f]


def _hand_committed(data, sha, touched):
    """Files in ``touched`` changed by non-``sec:`` commits made after ``sha``."""
    out = _git(data, "log", f"{sha}..HEAD", f"--format={_REC}%s", "--name-only", "-z").stdout
    hit = set()
    for rec in out.split(_REC):
        subject, _, files = rec.partition("\n")
        subject = subject.strip("\0")
        if not rec.strip("\0\n") or subject.startswith(PREFIX):
            continue
        hit |= touched & {f for f in files.replace("\0", "\n").splitlines() if f}
    return hit


def refresh_db(data) -> str:
    """After a revert: rebuild ``sec.db`` from ``sec.sql``, or drop it when the revert removed
    ``sec.sql``. Returns ``"rebuilt"``, ``"removed"`` or ``"none"``."""
    data = Path(data)
    if (data / db.SQL_NAME).exists():
        db.rebuild(data)
        return "rebuilt"
    if (data / db.DB_NAME).exists():
        db._remove_db_files(data / db.DB_NAME)
        return "removed"
    return "none"


def undo(data, force=False, code_root=None, info=None):
    """Revert the newest un-reverted ``sec:`` commit. Returns (undo_sha, reverted_subject).

    Refuses with ManualEditConflict if files of that commit have uncommitted
    edits (with ``force`` they are committed first, so history keeps them), and with RevertConflict if git cannot revert it.
    Edits made directly in ``sec.db`` count as edits of ``sec.sql``. ``info``, when given,
    receives ``{"db": "rebuilt" | "removed" | "none"}``.
    """
    data = check_data_dir(data, code_root)
    target = last_undoable(data)
    if target is None:
        raise NothingToUndo("no sec: commit to undo")
    sha, subject = target
    touched = set(_files_of(data, sha))
    dirty = set(_dirty(data))
    drift = _db_status(data) in ("db-changed", "conflict", "missing-sql")
    overlap = (touched & dirty) | _hand_committed(data, sha, touched)
    if drift:  # unsaved db edits would be thrown away by the rebuild, whatever the commit touched
        overlap.add(db.SQL_NAME)
    if overlap and not force:
        raise ManualEditConflict(overlap)
    if overlap:  # user confirmed: keep their hand edits in history, then revert
        snapshot(data, code_root=code_root)
    if _git(data, "diff", "--cached", "--quiet", check=False).returncode != 0:
        raise GitOpsError("index has staged changes; refusing to undo")
    res = _git(data, "revert", "--no-commit", sha, check=False)
    if res.returncode != 0:
        _git(data, "revert", "--abort", check=False)
        kept = " Your hand edits stay committed as a chore commit." if overlap else ""
        raise RevertConflict(f"cannot revert {sha[:7]}: {res.stderr.strip() or res.stdout.strip()}.{kept}")
    detail = subject[len(PREFIX):].strip()
    _git(data, "commit", "-q", "-m", f"{UNDO_SUBJECT} {detail}", "-m", f"Reverts {sha}")
    action = refresh_db(data)
    if info is not None:
        info["db"] = action
    return _git(data, "rev-parse", "HEAD").stdout.strip(), subject


def snapshot(data, keep_db=False, code_root=None):
    """Bring ``sec.db`` and ``sec.sql`` in line, then commit hand edits on their own.

    Returns ``(pre_commit_sha | None, db_status_before)``. Raises ``db-conflict`` when both
    sides changed, unless ``keep_db`` (the database wins).
    """
    data = check_data_dir(data, code_root)
    if _db_status(data) == "none":
        return commit_manual(data, code_root), "none"
    result = db.sync(data, keep_db=keep_db)
    return commit_manual(data, code_root), result["status"]


def last_commit(data, code_root=None):
    """(sha, subject) of the newest ``sec:`` commit, or None."""
    data = check_data_dir(data, code_root)
    first = next(_sec_commits(data), None)
    return (first[0], first[1]) if first else None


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


# ---------------------------------------------------------------- CLI
def _parse_day(text):
    try:
        return datetime.strptime(text, "%Y-%m-%d").astimezone()
    except ValueError as exc:
        raise SecError("bad-date", f"expected YYYY-MM-DD, got {text!r}") from exc


def _cmd_commit(args) -> int:
    data = load_context(args.data).data_dir
    # Hand edits are separated by `snapshot` BEFORE the write; at this point the
    # tree already holds the tool's change, so a snapshot here would swallow it.
    sha = commit(data, args.message)
    files = _files_of(data, sha) if sha else []
    emit({"commit": sha, "files": files, "pre_commit": None})
    return EXIT_OK


def _cmd_snapshot(args) -> int:
    sha, status = snapshot(load_context(args.data).data_dir, keep_db=args.keep_db)
    emit({"pre_commit": sha, "db": status})
    return EXIT_OK


def _cmd_undo(args) -> int:
    data = load_context(args.data).data_dir
    info: dict = {}
    sha, subject = undo(data, force=args.force, info=info)
    emit({"reverted": sha, "subject": subject, "db": info.get("db", "none")})
    return EXIT_OK


def _cmd_diff_last(args) -> int:
    data = load_context(args.data).data_dir
    first = last_commit(data)
    emit({"commit": first[0] if first else None, "subject": first[1] if first else None,
          "diff": diff_last(data)})
    return EXIT_OK


def _cmd_week(args) -> int:
    ctx = load_context(args.data)
    now = datetime.now().astimezone()
    since = _parse_day(args.since) if args.since else now - timedelta(days=7)
    commits = week(ctx.data_dir, now=now, days=(now - since).total_seconds() / 86400)
    from . import pending  # noqa: PLC0415  (T7)
    done, opened = pending.activity_since(ctx, since.date().isoformat())
    emit({"since": since.date().isoformat(), "until": now.date().isoformat(),
          "commits": [{k: c[k] for k in ("sha", "date", "subject")} for c in commits],
          "done": done, "opened": opened})
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("commit", help="commit a tool write in the data repo as 'sec: ...'")
    p.add_argument("message")
    p.set_defaults(func=_cmd_commit)
    p = subparsers.add_parser("snapshot", help="commit pending hand edits before a sec: write")
    p.add_argument("--keep-db", action="store_true",
                   help="when sec.db and sec.sql both changed, keep the database")
    p.set_defaults(func=_cmd_snapshot)
    p = subparsers.add_parser("undo", help="revert the last sec: commit")
    p.add_argument("--force", action="store_true",
                   help="commit hand edits first, then revert (after the person confirmed)")
    p.set_defaults(func=_cmd_undo)
    p = subparsers.add_parser("diff-last", help="show the last sec: commit")
    p.set_defaults(func=_cmd_diff_last)
    p = subparsers.add_parser("week", help="what sec: did and what changed this week")
    p.add_argument("--since", metavar="YYYY-MM-DD")
    p.set_defaults(func=_cmd_week)
