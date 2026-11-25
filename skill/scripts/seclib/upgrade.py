"""``sec.py upgrade``: move the data folder's format to this tool's ``TOOL_SCHEMA``.

Format changes are registered as ``MIGRATIONS[n]``: a function
``fn(data_dir, read) -> {relative_path: new_text | None}`` (``read(rel)`` returns the file's
current text, including earlier steps of the same upgrade; ``None`` means "delete this file")
that takes schema ``n`` to ``n + 1`` (it does not touch ``sec.toml``'s ``schema`` line; this
module does). Step 1→2 moves every Markdown file into ``sec.db`` / ``sec.sql``.
``upgrade --dry-run`` previews the diff and writes nothing. A real run
commits hand edits separately, writes, then commits ``sec: upgrade schema N→M``
through gitops, so ``undo`` reverts it. Reads ``sec.toml`` raw: an older
schema must not stop the upgrade itself. Stdlib only.
"""
from __future__ import annotations

import contextlib
import difflib
import os
import re
import tempfile
import tomllib
from pathlib import Path
from typing import Callable

from . import EXIT_OK, SecError, emit
from . import config, db, gitops
from .pending import read_exact

TOOL_SCHEMA = 2
MIGRATIONS: dict[int, Callable[[Path, Callable[[str], str]], dict[str, str | None]]] = {}
GITIGNORE_LINES = ("sec.db", "sec.db-journal", "sec.db-wal", "sec.db-shm", ".sec.db.*", ".sec.sql.*")
REPORTS: dict[int, dict] = {}  # step -> summary of the last plan (read by ``apply``)
_SCHEMA_LINE = re.compile(r"^(schema\s*=\s*)\d+(\s*(#.*)?)$", re.M)


def read_schema(data_dir: Path) -> int:
    """The ``schema`` value of sec.toml, read without validating the rest."""
    try:
        raw = tomllib.loads((data_dir / config.CONFIG_NAME).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SecError("config-invalid", f"cannot read {config.CONFIG_NAME}") from exc
    value = raw.get("schema")
    if not isinstance(value, int) or isinstance(value, bool):
        raise SecError("config-invalid", "schema: required integer")
    return value


def plan(data_dir: Path, current: int | None = None,
         target: int | None = None) -> dict[str, tuple[str, str | None]]:
    """``{relpath: (old_text, new_text)}`` for every file the upgrade changes (new ``None`` = delete)."""
    current = read_schema(data_dir) if current is None else current
    target = TOOL_SCHEMA if target is None else target
    if current > target:
        raise SecError("tool-too-old", f"data format {current} is newer than this tool ({target}); update the tool")
    changes: dict[str, tuple[str, str | None]] = {}

    def text_of(rel: str) -> str:
        if rel in changes:
            new = changes[rel][1]
            if new is None:
                raise SecError("no-migration", f"{rel} was deleted by an earlier step")
            return new
        return read_exact(data_dir / rel)

    for step in range(current, target):
        migrate = MIGRATIONS.get(step)
        if migrate is None:
            raise SecError("no-migration", f"no migration registered from schema {step} to {step + 1}")
        for rel, new in migrate(data_dir, text_of).items():
            if Path(rel).is_absolute() or ".." in Path(rel).parts:
                raise SecError("no-migration", f"migration {step} returned an unsafe path")
            old = changes[rel][0] if rel in changes else (
                read_exact(data_dir / rel) if (data_dir / rel).exists() else "")
            changes[rel] = (old, new)
    if current != target:
        toml = text_of(config.CONFIG_NAME)
        new_toml, n = _SCHEMA_LINE.subn(lambda m: f"{m.group(1)}{target}{m.group(2)}", toml, count=1)
        if n != 1:
            raise SecError("config-invalid", "cannot find the 'schema = N' line in sec.toml")
        old_toml = changes[config.CONFIG_NAME][0] if config.CONFIG_NAME in changes else toml
        changes[config.CONFIG_NAME] = (old_toml, new_toml)
    return changes


def diff_of(changes) -> str:
    """Unified diff for edited files; one stat line for created and deleted ones."""
    out = []
    for rel, (old, new) in sorted(changes.items()):
        if new is None:
            out.append(f"{rel}: deleted ({len(old.splitlines())} lines)\n")
        elif not old:
            out.append(f"{rel}: created ({len(new.splitlines())} lines)\n")
        else:
            out.append("".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                                    f"a/{rel}", f"b/{rel}")))
    return "".join(out)


def _step_1_to_2(data_dir: Path, read) -> dict[str, str | None]:
    """Markdown → SQLite: the dump becomes ``sec.sql``; the imported md files are deleted."""
    import tomllib as _toml  # noqa: PLC0415

    from . import migrate, pending  # noqa: PLC0415

    raw = _toml.loads(read(config.CONFIG_NAME))
    cfg = config.apply_defaults(raw)
    cfg["schema"] = config.SCHEMA  # validated as the target format; the file is bumped by ``plan``
    problems = config.validate(cfg)
    if problems:
        raise SecError("config-invalid", f"{config.CONFIG_NAME} has problems", problems=problems)
    today = pending._today(cfg)
    pairs = migrate.seed_pairs(data_dir)
    mem, report = migrate.import_markdown(data_dir, cfg, today=today, pairs=pairs,
                                          legacy_date=today, legacy_origin="A")
    with contextlib.closing(mem):
        text = db.dump(mem)
    REPORTS[1] = report
    migrate.refuse_ignored(data_dir, report["sources"])
    out: dict[str, str | None] = {db.SQL_NAME: text, **{rel: None for rel in report["sources"]}}
    try:
        ignore = read(".gitignore")
    except OSError:
        ignore = ""
    have = set(ignore.splitlines())
    missing = [l for l in GITIGNORE_LINES if l not in have]
    if missing:
        out[".gitignore"] = ignore + ("" if not ignore or ignore.endswith("\n") else "\n") + "\n".join(missing) + "\n"
    return out


MIGRATIONS[1] = _step_1_to_2


def _write_atomic(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".upgrade-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _restore(data_dir: Path, changes, existed: dict[str, bool], had_db: bool) -> None:
    """Undo a half-done write: put back every file, drop what did not exist before."""
    for rel, (old, _new) in changes.items():
        if existed[rel]:
            _write_atomic(data_dir / rel, old)
        else:
            (data_dir / rel).unlink(missing_ok=True)
    if not had_db:
        db._remove_db_files(data_dir / db.DB_NAME)


def apply(data_dir: Path, dry_run: bool = False) -> dict:
    """Run the upgrade. Returns ``{"from", "to", "diff", "commit", "summary"}``."""
    data_dir = gitops.check_data_dir(data_dir)
    current = read_schema(data_dir)
    REPORTS.pop(1, None)
    changes = plan(data_dir, current)
    result = {"from": current, "to": TOOL_SCHEMA, "diff": diff_of(changes), "commit": None}
    if current < 2 <= TOOL_SCHEMA:
        result["summary"] = REPORTS.get(1)
    if dry_run or not changes:
        return result
    gitops.commit_manual(data_dir)
    existed = {rel: (data_dir / rel).exists() for rel in changes}
    had_db = (data_dir / db.DB_NAME).exists()
    try:
        for rel, (old, new) in changes.items():
            if new is None:
                (data_dir / rel).unlink(missing_ok=True)
            else:
                _write_atomic(data_dir / rel, new)
        if db.SQL_NAME in changes:
            db.rebuild(data_dir)
        result["commit"] = gitops.commit(data_dir, f"sec: upgrade schema {current}→{TOOL_SCHEMA}",
                                         paths=sorted(changes))
    except BaseException:
        _restore(data_dir, changes, existed, had_db)
        gitops._git(data_dir, "reset", "-q", "--", *sorted(changes), check=False)
        raise
    migrate_cleanup(data_dir, changes)
    return result


def migrate_cleanup(data_dir: Path, changes) -> None:
    """Remove folders left empty by deleted files (git does not track them)."""
    for rel, (_, new) in changes.items():
        if new is None:
            parent = (data_dir / rel).parent
            while parent != data_dir and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent


def _cmd_upgrade(args) -> int:
    data_dir, _ = config.resolve_data_dir(args.data)
    emit(apply(data_dir, dry_run=args.dry_run))
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("upgrade", help="migrate the data format to this tool's schema")
    p.add_argument("--dry-run", action="store_true", help="preview the diff, write nothing")
    p.set_defaults(func=_cmd_upgrade)
