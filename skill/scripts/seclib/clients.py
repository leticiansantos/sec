"""Clients on SQLite: accounts index, people, stack, projects, free sections, log.

CONTRACTS v2 §3.4 and §4.4. Reads go through ``db.connect``; every write
command is one ``db.write``. ``render_md`` gives the v1 Markdown form of a
client (for ``client --md`` and for the migration's losslessness gate).
Stdlib only.
"""
from __future__ import annotations

import contextlib
import difflib
import json
import re
import sqlite3
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

from . import EXIT_OK, SecError, db, emit, load_context
from . import pending as P
from . import state as S

STRUCTURED = ("people", "stack", "projects", "log")
DEFAULT_SECTIONS = (  # (kind, title, people columns)
    ("people", "People", ("Name", "Role", "Area", "Notes")),
    ("stack", "Stack", None),
    ("projects", "Projects", None),
    ("log", "Log", None),
)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")  # C0, DEL, C1, line/paragraph separators
_BODY_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")  # all but \t and \n
_MAX_SECTION = 64 * 1024


# ---------------------------------------------------------------- names
def _fold(text: str) -> str:
    """Case- and accent-insensitive comparison key."""
    nfkd = unicodedata.normalize("NFKD", text)
    return re.sub(r"\s+", " ", "".join(c for c in nfkd if not unicodedata.combining(c))).strip().casefold()


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _fold(name)).strip("-")


def section_kind(title: str) -> str:
    """Kind of a section by its title (§4.4): people / log / projects / stack, else text."""
    folded = _fold(title)
    first = folded.split(" ")[0] if folded else ""
    if first in ("people", "log", "projects"):
        return first
    return "stack" if "stack" in folded else "text"


def _keys(row: dict) -> set[str]:
    return {_fold(row["name"]), _fold(row["slug"]), *(_fold(a) for a in row["aliases"])}


def load_rows(conn: sqlite3.Connection) -> list[dict]:
    """Index rows ``{"name", "slug", "aliases", "title"}`` ordered by folded name."""
    rows = [{"name": n, "slug": s, "aliases": json.loads(a), "title": t}
            for s, n, a, t in conn.execute("SELECT slug, name, aliases, title FROM clients")]
    rows.sort(key=lambda r: (_fold(r["name"]), r["slug"]))
    return rows


def find_all(name: str, rows: list[dict]) -> list[dict]:
    want = _fold(name)
    return [r for r in rows if want in _keys(r)]


def candidates(name: str, rows: list[dict], cutoff: float = 0.75) -> list[dict]:
    """Similar existing accounts for a name that did not resolve ("Acmee" -> Acme)."""
    want = _fold(name)
    if len(want) < 3:
        return []
    scored = []
    for row in rows:
        keys = _keys(row)
        best = max(difflib.SequenceMatcher(None, want, k).ratio() for k in keys)
        if any(want in k or k in want for k in keys if len(k) >= 3):
            best = max(best, cutoff)
        if best >= cutoff:
            scored.append((best, row))
    scored.sort(key=lambda t: (-t[0], t[1]["name"]))
    return [_brief(r) for _, r in scored]


def _brief(row: dict) -> dict:
    return {"name": row["name"], "slug": row["slug"], "path": None}


def _info(row: dict) -> dict:
    return {"slug": row["slug"], "name": row["name"], "path": None, "exists": True}


def resolve(conn: sqlite3.Connection, name: str) -> dict:
    """The one index row for ``name``; ``invalid-name``, ``unknown-client`` or ``ambiguous-client``."""
    if not slugify(name):
        raise SecError("invalid-name", "client name has no letters or digits")
    rows = load_rows(conn)
    found = find_all(name, rows)
    if len(found) > 1:
        raise SecError("ambiguous-client", "name matches more than one account",
                       candidates=[_brief(r) for r in found])
    if not found:
        raise SecError("unknown-client", "no such client", candidates=candidates(name, rows))
    return found[0]


def _one_line(**fields: str | None) -> None:
    for key, value in fields.items():
        if value is not None and _CONTROL.search(value):
            raise SecError("invalid-field", f"field '{key}' contains a control character or newline")


def _check_alias(alias: str) -> str:
    alias = alias.strip()
    _one_line(alias=alias)
    if not slugify(alias):
        raise SecError("invalid-field", "alias has no letters or digits")
    if "," in alias or ";" in alias:
        raise SecError("invalid-field", "alias cannot contain ',' or ';'")
    return alias


def _cell(key: str, value: str) -> None:
    _one_line(**{key: value})
    if "|" in value:
        raise SecError("invalid-field", f"field '{key}' contains '|' (not allowed in a table cell)")


# ---------------------------------------------------------------- creating
def create_client(conn: sqlite3.Connection, name: str, aliases=()) -> str:
    """Insert a client with the default sections (§4.4); returns its slug."""
    name = name.strip()
    slug = slugify(name)
    if not slug:
        raise SecError("invalid-name", "client name has no letters or digits")
    aliases = [_check_alias(a) for a in aliases if a.strip()]
    if len({_fold(a) for a in aliases}) != len(aliases):
        raise SecError("invalid-field", "aliases repeat (ignoring case and accents)")
    rows = load_rows(conn)
    for want in (name, slug, *aliases):
        hit = find_all(want, rows)
        if hit:
            raise SecError("client-exists", f"'{want}' already resolves to {hit[0]['name']}",
                           candidates=[_brief(r) for r in hit])
    preamble = "Aliases: " + (", ".join(aliases) if aliases else "—")
    conn.execute("INSERT INTO clients(slug, name, aliases, title, preamble) VALUES(?,?,?,?,?)",
                 (slug, name, db.canonical_json(aliases), name, preamble))
    for pos, (kind, title, columns) in enumerate(DEFAULT_SECTIONS, 1):
        conn.execute(
            "INSERT INTO client_sections(client, pos, kind, title, intro, columns) VALUES(?,?,?,?,?,?)",
            (slug, pos, kind, title, "", db.canonical_json(list(columns)) if columns else None))
    return slug


def _ensure_section(conn: sqlite3.Connection, slug: str, kind: str) -> None:
    if conn.execute("SELECT 1 FROM client_sections WHERE client=? AND kind=?", (slug, kind)).fetchone():
        return
    pos = conn.execute("SELECT coalesce(max(pos),0)+1 FROM client_sections WHERE client=?",
                       (slug,)).fetchone()[0]
    for t, in conn.execute("SELECT title FROM client_sections WHERE client=? AND kind='text' ORDER BY pos", (slug,)):
        if section_kind(t) == kind:  # a free-text section already holds this kind: never add a twin
            raise SecError("section-is-text", f"the '{t}' section is free text, so it cannot take {kind} rows",
                           title=t, kind=kind)
    title, columns = next((t, c) for k, t, c in DEFAULT_SECTIONS if k == kind)
    conn.execute(
        "INSERT INTO client_sections(client, pos, kind, title, intro, columns) VALUES(?,?,?,?,?,?)",
        (slug, pos, kind, title, "", db.canonical_json(list(columns)) if columns else None))
    head = conn.execute("SELECT name, aliases, title FROM clients WHERE slug=?", (slug,)).fetchone()
    if head and head[2] is None:  # a name-only client gets its heading and Aliases line on first write
        aliases = json.loads(head[1])
        conn.execute("UPDATE clients SET title=?, preamble=? WHERE slug=?",
                     (head[0], "Aliases: " + (", ".join(aliases) if aliases else "—"), slug))


def _next_id(conn: sqlite3.Connection, table: str) -> int:
    return conn.execute(f"SELECT coalesce(max(id),0)+1 FROM {table}").fetchone()[0]  # noqa: S608


# ---------------------------------------------------------------- reading / rendering
def _columns(conn: sqlite3.Connection, slug: str) -> list[str]:
    row = conn.execute("SELECT columns FROM client_sections WHERE client=? AND kind='people'",
                       (slug,)).fetchone()
    return json.loads(row[0]) if row and row[0] else []


def _people(conn, slug):
    return [{"id": i, "cells": json.loads(c)} for i, c in
            conn.execute("SELECT id, cells FROM people WHERE client=? ORDER BY id", (slug,))]


def _texts(conn, table, slug):
    return [{"id": i, "text": t} for i, t in
            conn.execute(f"SELECT id, text FROM {table} WHERE client=? ORDER BY id", (slug,))]  # noqa: S608


def _log(conn, slug):
    return [{"id": i, "date": d, "text": t} for i, d, t in
            conn.execute("SELECT id, date, text FROM log WHERE client=? ORDER BY id DESC", (slug,))]


def _table_row(cells) -> str:
    return "| " + " | ".join(cells) + " |"


def render_md(conn: sqlite3.Connection, slug: str) -> str:
    """The client as v1 Markdown (§4.4). Intro text is rendered as stored; rows follow it."""
    head = conn.execute("SELECT name, title, preamble FROM clients WHERE slug=?", (slug,)).fetchone()
    if head is None:
        raise SecError("unknown-client", "no such client", candidates=[])
    name, title, preamble = head
    out = [f"# {title or name}", ""]
    if preamble.strip("\n"):
        out += preamble.strip("\n").split("\n") + [""]
    for _pos, kind, stitle, intro, columns in conn.execute(
            "SELECT pos, kind, title, intro, columns FROM client_sections WHERE client=? ORDER BY pos",
            (slug,)).fetchall():
        out += [f"## {stitle}", ""]
        if kind == "text":
            body = intro.strip("\n")
            out += (body.split("\n") + [""]) if body else []
            continue
        intro = intro.lstrip("\n")
        if intro:
            out += intro.split("\n")
        rows: list[str] = []
        if kind == "people":
            cols = json.loads(columns) if columns else []
            rows = [_table_row(cols), "|" + "|".join("---" for _ in cols) + "|"]
            rows += [_table_row(p["cells"]) for p in _people(conn, slug)]
        elif kind in ("stack", "projects"):
            rows = [f"- {r['text']}" for r in _texts(conn, kind, slug)]
        else:
            rows = [f"- {r['date']}: {r['text']}" for r in _log(conn, slug)]
        out += rows
        if intro or rows:
            out.append("")
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def normalize_md(text: str) -> str:
    """Comparison form for the losslessness gate: trailing blanks off each line, no blank
    line next to a heading or at the ends, other blank runs collapsed to one."""
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out: list[str] = []
    for ln in lines:
        if ln == "" and (not out or out[-1] == "" or out[-1].startswith("#")):
            continue
        if ln.startswith("#") and out and out[-1] == "":
            out.pop()
        out.append(ln)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n" if out else ""


def _client_json(conn: sqlite3.Connection, row: dict) -> dict:
    slug = row["slug"]
    sections = [{"pos": p, "kind": k, "title": t, "intro": i} for p, k, t, i in conn.execute(
        "SELECT pos, kind, title, intro FROM client_sections WHERE client=? ORDER BY pos", (slug,))]
    log = _log(conn, slug)
    keys = _keys(row)
    pending = [i.to_json() for i in P.fetch_items(conn)
               if not i.struck and not i.done and _fold(i.account) in keys]
    return {
        "client": {**_info(row), "exists": True},
        "pending": pending,
        "log_head": [f"- {e['date']}: {e['text']}" for e in log[:5]],
        "aliases": row["aliases"],
        "people": {"columns": _columns(conn, slug), "rows": _people(conn, slug)},
        "stack": _texts(conn, "stack", slug),
        "projects": _texts(conn, "projects", slug),
        "sections": sections,
        "log": log,
    }


def _cmd_client(args) -> int:
    ctx = load_context(args.data)
    if not slugify(args.name):
        raise SecError("invalid-name", "client name has no letters or digits")
    with contextlib.closing(db.connect(ctx.data_dir)) as conn:
        rows = load_rows(conn)
        found = find_all(args.name, rows)
        if len(found) != 1:  # unknown, or an alias shared by several accounts
            emit({"client": None,
                  "candidates": [_brief(r) for r in found] or candidates(args.name, rows)})
            return EXIT_OK
        out = _client_json(conn, found[0])
        if args.md:
            emit({"client": out["client"], "markdown": render_md(conn, found[0]["slug"])})
        else:
            emit(out)
    return EXIT_OK


def _cmd_accounts(args) -> int:
    ctx = load_context(args.data)
    with contextlib.closing(db.connect(ctx.data_dir)) as conn:
        emit({"accounts": [{"name": r["name"], "slug": r["slug"], "aliases": r["aliases"]}
                           for r in load_rows(conn)]})
    return EXIT_OK


# ---------------------------------------------------------------- write commands
def _cmd_new(args) -> int:
    ctx = load_context(args.data)
    _one_line(name=args.name, **{f"alias{i}": a for i, a in enumerate(args.alias)})
    with db.write(ctx.data_dir) as conn:
        slug = create_client(conn, args.name, args.alias)
        row = next(r for r in load_rows(conn) if r["slug"] == slug)
    emit({"client": _info(row)})
    return EXIT_OK


def _cmd_alias(args) -> int:
    ctx = load_context(args.data)
    alias = _check_alias(args.add)
    with db.write(ctx.data_dir) as conn:
        row = resolve(conn, args.client)
        other = [r for r in find_all(alias, load_rows(conn)) if r["slug"] != row["slug"]]
        if other:
            raise SecError("alias-taken", f"'{alias}' already belongs to {other[0]['name']}",
                           candidates=[_brief(r) for r in other])
        aliases = list(row["aliases"])
        if _fold(alias) not in {_fold(a) for a in aliases}:
            aliases.append(alias)
            preamble = conn.execute("SELECT preamble FROM clients WHERE slug=?", (row["slug"],)).fetchone()[0]
            lines = preamble.split("\n")
            for n, line in enumerate(lines):  # append to the file's own line; never rewrite it
                if re.match(r"^Aliases[^:]*:", line):
                    head, value = line.split(":", 1)
                    value = value.strip()
                    lines[n] = f"{head}: " + (alias if value in ("", "—", "-") else f"{value}, {alias}")
                    break
            conn.execute("UPDATE clients SET aliases=?, preamble=? WHERE slug=?",
                         (db.canonical_json(aliases), "\n".join(lines), row["slug"]))
        row = next(r for r in load_rows(conn) if r["slug"] == row["slug"])
    emit({"client": _info(row), "aliases": aliases})
    return EXIT_OK


def _column_for(columns: list[str], key: str, exact: bool) -> int:
    folded = [_fold(c) for c in columns]
    for n, c in enumerate(folded):
        if (c == _fold(key)) if exact else c.startswith(key):
            return n
    raise SecError("unknown-column", f"no people column for '{key}'", columns=columns)


def _split_cell(spec: str) -> tuple[str, str]:
    if "=" not in spec:
        raise SecError("invalid-field", "--cell expects COLUMN=VALUE")
    col, value = spec.split("=", 1)
    return col, value


def _apply_cells(cells: list[str], columns: list[str], named: dict[str, str | None], specs) -> None:
    for key, value in named.items():
        if value is not None:
            _cell(key, value)
            cells[_column_for(columns, key, exact=False)] = value.strip()
    for spec in specs:
        col, value = _split_cell(spec)
        _cell("cell", value)
        cells[_column_for(columns, col, exact=True)] = value.strip()


def _cmd_person(args) -> int:
    ctx = load_context(args.data)
    named = {k: getattr(args, k) for k in ("name", "role", "area", "notes", "added")}
    with db.write(ctx.data_dir) as conn:
        row = resolve(conn, args.client)
        _ensure_section(conn, row["slug"], "people")
        columns = _columns(conn, row["slug"])
        cells = [""] * len(columns)
        _apply_cells(cells, columns, named, args.cell)
        if not cells or not cells[0].strip():
            raise SecError("invalid-field", "a person needs a name (--name or a cell for the first column)")
        id_ = _next_id(conn, "people")
        conn.execute("INSERT INTO people(id, client, cells) VALUES(?,?,?)",
                     (id_, row["slug"], db.canonical_json(cells)))
    emit({"person": {"id": id_, "cells": cells}, "columns": columns})
    return EXIT_OK


def _cmd_add(args) -> int:
    ctx = load_context(args.data)
    _one_line(text=args.text)
    if not args.text.strip():
        raise SecError("invalid-field", "text is empty")
    with db.write(ctx.data_dir) as conn:
        row = resolve(conn, args.client)
        _ensure_section(conn, row["slug"], args.kind)
        id_ = _next_id(conn, args.kind)
        conn.execute(f"INSERT INTO {args.kind}(id, client, text) VALUES(?,?,?)",  # noqa: S608
                     (id_, row["slug"], args.text))
    emit({"entry": {"id": id_, "kind": args.kind, "text": args.text}})
    return EXIT_OK


def _cmd_log(args) -> int:
    ctx = load_context(args.data)
    _one_line(summary=args.summary, source=args.source)
    if not args.summary.strip() or not args.source.strip():
        raise SecError("invalid-field", "summary and source cannot be empty")
    date = args.date or datetime.now(ZoneInfo(ctx.config["user"]["timezone"])).date().isoformat()
    try:
        if not _DATE.match(date):
            raise ValueError(date)
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise SecError("bad-date", f"expected a real date YYYY-MM-DD, got {date!r}") from None
    text = f"{args.summary} _(fonte: {args.source})_"
    with db.write(ctx.data_dir) as conn:
        row = resolve(conn, args.client)
        _ensure_section(conn, row["slug"], "log")
        id_ = _next_id(conn, "log")
        conn.execute("INSERT INTO log(id, client, date, text) VALUES(?,?,?,?)",
                     (id_, row["slug"], date, text))
    emit({"entry": {"id": id_, "kind": "log", "date": date, "text": text}})
    return EXIT_OK


def _entry(conn, kind: str, slug: str, id_: int) -> dict:
    if kind == "people":
        r = conn.execute("SELECT cells FROM people WHERE id=? AND client=?", (id_, slug)).fetchone()
        return {"id": id_, "kind": kind, "cells": json.loads(r[0])} if r else {}
    if kind == "log":
        r = conn.execute("SELECT date, text FROM log WHERE id=? AND client=?", (id_, slug)).fetchone()
        return {"id": id_, "kind": kind, "date": r[0], "text": r[1]} if r else {}
    r = conn.execute(f"SELECT text FROM {kind} WHERE id=? AND client=?", (id_, slug)).fetchone()  # noqa: S608
    return {"id": id_, "kind": kind, "text": r[0]} if r else {}


def _need(conn, kind, slug, id_) -> dict:
    entry = _entry(conn, kind, slug, id_)
    if not entry:
        raise SecError("entry-not-found", f"no {kind} entry #{id_} for this client")
    return entry


def _cmd_edit(args) -> int:
    ctx = load_context(args.data)
    if args.kind == "people":
        if args.text is not None or not args.cell:
            raise SecError("invalid-field", "people entries are edited with --cell COLUMN=VALUE")
    elif args.text is None or args.cell:
        raise SecError("invalid-field", f"{args.kind} entries are edited with --text")
    if args.text is not None:
        _one_line(text=args.text)
        if not args.text.strip():
            raise SecError("invalid-field", "text cannot be empty")
    with db.write(ctx.data_dir) as conn:
        row = resolve(conn, args.client)
        before = _need(conn, args.kind, row["slug"], args.id)
        if args.kind == "people":
            cells = list(before["cells"])
            columns = _columns(conn, row["slug"])
            _apply_cells(cells, columns, {}, args.cell)
            if not cells[0].strip():
                raise SecError("invalid-field", "a person needs a name")
            conn.execute("UPDATE people SET cells=? WHERE id=?", (db.canonical_json(cells), args.id))
        else:
            conn.execute(f"UPDATE {args.kind} SET text=? WHERE id=?", (args.text, args.id))  # noqa: S608
        entry = _entry(conn, args.kind, row["slug"], args.id)
    emit({"entry": entry, "before": before})
    return EXIT_OK


def _cmd_move(args) -> int:
    ctx = load_context(args.data)
    table = args.kind
    with db.write(ctx.data_dir) as conn:
        target = resolve(conn, args.to)
        src = conn.execute(f"SELECT client FROM {table} WHERE id=?", (args.id,)).fetchone()  # noqa: S608
        if src is None:
            raise SecError("entry-not-found", f"no {table} entry #{args.id}")
        if src[0] == target["slug"]:
            raise SecError("invalid-field", "the entry already belongs to that client")
        _ensure_section(conn, target["slug"], table)
        if table == "people":
            old = _columns(conn, src[0])
            new = _columns(conn, target["slug"])
            cells = json.loads(conn.execute("SELECT cells FROM people WHERE id=?", (args.id,)).fetchone()[0])
            by_head = {_fold(h): c for h, c in zip(old, cells)}
            folded_new = {_fold(h) for h in new}
            lost = [h for h, c in zip(old, cells) if c and _fold(h) not in folded_new]
            if lost:
                raise SecError("unknown-column", "the target client has no column for: " + ", ".join(lost),
                               columns=new)
            conn.execute("UPDATE people SET client=?, cells=? WHERE id=?",
                         (target["slug"], db.canonical_json([by_head.get(_fold(h), "") for h in new]), args.id))
        else:
            conn.execute(f"UPDATE {table} SET client=? WHERE id=?", (target["slug"], args.id))  # noqa: S608
        entry = _entry(conn, table, target["slug"], args.id)
    emit({"entry": entry, "from": src[0], "to": target["slug"]})
    return EXIT_OK


def _cmd_section(args) -> int:
    ctx = load_context(args.data)
    _one_line(title=args.title)
    title = args.title.strip()
    if not title:
        raise SecError("invalid-field", "title is empty")
    if section_kind(title) != "text":
        raise SecError("section-is-structured", f"'{title}' names a structured section",
                       kind=section_kind(title))
    path = S.require_in_tmp(ctx.path("state"), args.file)
    data = path.read_bytes()
    if len(data) > _MAX_SECTION:
        raise SecError("invalid-field", "section body is larger than 64 KiB")
    try:
        body = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SecError("invalid-field", "section body is not UTF-8") from exc
    if _BODY_CONTROL.search(body):
        raise SecError("invalid-field", "section body contains control characters")
    if re.search(r"(?m)^#{1,2} ", body):
        raise SecError("invalid-field", "section body cannot contain lines starting with '# ' or '## '")
    body = body.strip("\n")
    with db.write(ctx.data_dir) as conn:
        row = resolve(conn, args.client)
        slug = row["slug"]
        hit = next(((p, k) for p, k, t in conn.execute(
            "SELECT pos, kind, title FROM client_sections WHERE client=? ORDER BY pos", (slug,))
            if _fold(t) == _fold(title)), None)
        if hit and hit[1] != "text":
            raise SecError("section-is-structured", f"'{title}' is a structured section", kind=hit[1])
        if hit:
            pos, created = hit[0], False
            title = next(t for p_, _k, t in conn.execute(
                "SELECT pos, kind, title FROM client_sections WHERE client=? AND pos=?", (slug, pos)))
            conn.execute("UPDATE client_sections SET intro=? WHERE client=? AND pos=?", (body, slug, pos))
        else:
            pos = conn.execute("SELECT coalesce(max(pos),0)+1 FROM client_sections WHERE client=?",
                               (slug,)).fetchone()[0]
            created = True
            conn.execute("INSERT INTO client_sections(client, pos, kind, title, intro) VALUES(?,?,?,?,?)",
                         (slug, pos, "text", title, body))
    emit({"section": {"pos": pos, "kind": "text", "title": title}, "created": created})
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("client", help="what is known about a client")
    p.add_argument("name")
    p.add_argument("--md", action="store_true", help="also print the client as Markdown")
    p.set_defaults(func=_cmd_client)
    subparsers.add_parser("accounts", help="list the accounts index").set_defaults(func=_cmd_accounts)

    p = subparsers.add_parser("client-new", help="create a client with the default sections")
    p.add_argument("name")
    p.add_argument("--alias", action="append", default=[])
    p.set_defaults(func=_cmd_new)

    p = subparsers.add_parser("client-alias", help="add an alias to a client")
    p.add_argument("client")
    p.add_argument("--add", required=True)
    p.set_defaults(func=_cmd_alias)

    p = subparsers.add_parser("client-person", help="add a person to a client")
    p.add_argument("client")
    for f in ("name", "role", "area", "notes", "added"):
        p.add_argument(f"--{f}")
    p.add_argument("--cell", action="append", default=[], metavar="COL=VAL")
    p.set_defaults(func=_cmd_person)

    p = subparsers.add_parser("client-add", help="add a stack or projects entry")
    p.add_argument("client")
    p.add_argument("--kind", required=True, choices=["stack", "projects"])
    p.add_argument("--text", required=True)
    p.set_defaults(func=_cmd_add)

    p = subparsers.add_parser("client-log", help="add a dated Log entry")
    p.add_argument("client")
    p.add_argument("--summary", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--date")
    p.set_defaults(func=_cmd_log)

    p = subparsers.add_parser("client-edit", help="edit an entry of a client")
    p.add_argument("client")
    p.add_argument("--kind", required=True, choices=["people", "stack", "projects", "log"])
    p.add_argument("--id", required=True, type=int)
    p.add_argument("--text")
    p.add_argument("--cell", action="append", default=[], metavar="COL=VAL")
    p.set_defaults(func=_cmd_edit)

    p = subparsers.add_parser("client-move", help="move an entry to another client")
    p.add_argument("--kind", required=True, choices=["people", "stack", "projects", "log"])
    p.add_argument("--id", required=True, type=int)
    p.add_argument("--to", required=True)
    p.set_defaults(func=_cmd_move)

    p = subparsers.add_parser("client-section", help="set a free text section from a file")
    p.add_argument("client")
    p.add_argument("--title", required=True)
    p.add_argument("--from", dest="file", required=True)
    p.set_defaults(func=_cmd_section)
