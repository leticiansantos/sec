"""Knowledge documents stored in the ``kb_docs`` table (CONTRACTS v2 section 3.7).

Library functions take an open ``sqlite3.Connection`` and return plain data;
the CLI wrappers open the database through ``seclib.db`` (the only module that
does). This module never touches the client or pending tables. Stdlib only.
"""
from __future__ import annotations

import difflib
import re
import sqlite3
import unicodedata
from pathlib import Path

from . import EXIT_OK, SecError, emit, load_context

PATH_RE = re.compile(r"^knowledge/[a-z0-9][a-z0-9._/-]*\.md$")
MAX_BODY = 256 * 1024
DEFAULT_LIMIT, MAX_LIMIT = 50, 500
EXCERPT = 200
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")  # everything but \n and \t


def _fold(text: str) -> str:
    """Case- and accent-insensitive key (same rule as ``clients._fold``)."""
    nfkd = unicodedata.normalize("NFKD", text)
    return re.sub(r"\s+", " ", "".join(c for c in nfkd if not unicodedata.combining(c))).strip().casefold()


def normalize_path(raw: str) -> str:
    """``sources/slack`` -> ``knowledge/sources/slack.md``; raises ``invalid-path``."""
    path = raw.strip()
    if not path.startswith("knowledge/"):
        path = "knowledge/" + path.lstrip("/")
    if not path.endswith(".md"):
        path += ".md"
    if ".." in path.split("/") or "//" in path or not PATH_RE.match(path):
        raise SecError("invalid-path", "kb path must match knowledge/<lowercase-path>.md", path=raw)
    return path


def title_of(body: str, path: str) -> str:
    """First ``# `` line of the body, else the file stem."""
    for line in body.splitlines():
        if line.startswith("# ") and line[2:].strip():
            return line[2:].strip()
    return Path(path).stem


def list_docs(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT path, title, body FROM kb_docs ORDER BY path").fetchall()
    return [{"path": p, "title": t, "bytes": len(b.encode("utf-8")), "lines": len(b.splitlines())}
            for p, t, b in rows]


def get_doc(conn: sqlite3.Connection, raw_path: str) -> dict:
    path = normalize_path(raw_path)
    row = conn.execute("SELECT path, title, body FROM kb_docs WHERE path = ?", (path,)).fetchone()
    if row is None:
        paths = [r[0] for r in conn.execute("SELECT path FROM kb_docs ORDER BY path")]
        near = difflib.get_close_matches(path, paths, n=5, cutoff=0.5)
        raise SecError("kb-not-found", "no such knowledge document", path=path, candidates=near)
    return {"path": row[0], "title": row[1], "body": row[2]}


def search(conn: sqlite3.Connection, query: str, prefix: str | None = None,
           limit: int = DEFAULT_LIMIT) -> dict:
    want = _fold(query)
    if not want:
        raise SecError("invalid-query", "search query is empty")
    if not 1 <= limit <= MAX_LIMIT:
        raise SecError("invalid-limit", f"limit must be between 1 and {MAX_LIMIT}", limit=limit)
    pre = normalize_prefix(prefix) if prefix else None
    matches: list[dict] = []
    truncated = False
    for path, title, body in conn.execute("SELECT path, title, body FROM kb_docs ORDER BY path"):
        if pre and not path.startswith(pre):
            continue
        for n, line in enumerate(body.splitlines(), 1):
            if want in _fold(line):
                if len(matches) >= limit:
                    truncated = True
                    break
                matches.append({"path": path, "title": title, "line": n, "text": line.strip()[:EXCERPT]})
        if truncated:
            break
    return {"query": query, "matches": matches, "truncated": truncated}


def normalize_prefix(raw: str) -> str:
    pre = raw.strip()
    if not pre.startswith("knowledge/"):
        pre = "knowledge/" + pre.lstrip("/")
    if ".." in pre.split("/"):
        raise SecError("invalid-path", "kb path prefix must not contain '..'", path=raw)
    return pre


def validate_body(body: str) -> None:
    if len(body.encode("utf-8")) > MAX_BODY:
        raise SecError("body-too-large", f"body is over {MAX_BODY // 1024} KiB")
    if _CONTROL.search(body):
        raise SecError("invalid-field", "body has control characters other than newline and tab")


def put(conn: sqlite3.Connection, raw_path: str, body: str) -> dict:
    """Insert or replace a document. Call inside ``db.write``."""
    path = normalize_path(raw_path)
    validate_body(body)
    old = conn.execute("SELECT body FROM kb_docs WHERE path = ?", (path,)).fetchone()
    title = title_of(body, path)
    conn.execute(
        "INSERT INTO kb_docs(path, title, body) VALUES (?, ?, ?) "
        "ON CONFLICT(path) DO UPDATE SET title = excluded.title, body = excluded.body",
        (path, title, body),
    )
    diff = "".join(difflib.unified_diff(
        (old[0] if old else "").splitlines(keepends=True), body.splitlines(keepends=True),
        fromfile=f"a/{path}", tofile=f"b/{path}"))
    return {"doc": {"path": path, "title": title, "bytes": len(body.encode("utf-8"))},
            "created": old is None, "diff": diff}


# --- CLI -------------------------------------------------------------------

def _connect(args):
    from . import db  # noqa: PLC0415  (db.py is the only module that opens sec.db)
    ctx = load_context(args.data)
    return ctx, db


def _cmd_list(args) -> int:
    ctx, db = _connect(args)
    emit({"docs": list_docs(db.connect(ctx.data_dir))})
    return EXIT_OK


def _cmd_show(args) -> int:
    ctx, db = _connect(args)
    emit({"doc": get_doc(db.connect(ctx.data_dir), args.path)})
    return EXIT_OK


def _cmd_search(args) -> int:
    ctx, db = _connect(args)
    emit(search(db.connect(ctx.data_dir), args.query, args.path, args.limit))
    return EXIT_OK


def _cmd_put(args) -> int:
    from . import state  # noqa: PLC0415
    ctx, db = _connect(args)
    src = state.require_in_tmp(ctx.path("state"), args.file)
    try:
        body = src.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SecError("invalid-field", "file is not valid UTF-8") from exc
    with db.write(ctx.data_dir) as conn:
        out = put(conn, args.path, body)
    emit(out)
    return EXIT_OK


def register(subparsers) -> None:
    kb = subparsers.add_parser("kb", help="knowledge documents (list, show, search, put)")
    sub = kb.add_subparsers(dest="kb_command", metavar="<kb-command>", required=True)
    sub.add_parser("list", help="documents with size").set_defaults(func=_cmd_list)
    p = sub.add_parser("show", help="one document; 'knowledge/' and '.md' may be omitted")
    p.add_argument("path")
    p.set_defaults(func=_cmd_show)
    p = sub.add_parser("search", help="case- and accent-insensitive line search")
    p.add_argument("query")
    p.add_argument("--path", metavar="PREFIX", help="only documents under this path prefix")
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    p.set_defaults(func=_cmd_search)
    p = sub.add_parser("put", help="create or replace a document from a file in <state>/tmp/")
    p.add_argument("path")
    p.add_argument("--from", dest="file", required=True, metavar="FILE")
    p.set_defaults(func=_cmd_put)
