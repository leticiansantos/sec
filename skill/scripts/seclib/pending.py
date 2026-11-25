"""Pending items on table ``items`` (CONTRACTS v2 §3.2).

The v1 one-line form is still how an item is shown (``Item.format``) and how
the migration reads ``pendencias.md`` (``parse_item_line``)::
  - [ |x] #<id> <YYYY-MM-DD> (<origin>) | <account[ › project]> | <what> | <context>
      [ | feito YYYY-MM-DD][ | par #<id>][ | fonte <ref>]
The owner of an item is the section it lives in (the user, or one partner).
A whole line wrapped in ``~~...~~`` is a struck item. Stdlib only.
"""
from __future__ import annotations

import contextlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from . import EXIT_FINDINGS, EXIT_OK, SecError, db, emit, load_context

USER = "user"
_HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_ITEM = re.compile(r"^- \[( |x)\] #(\d+) (\d{4}-\d{2}-\d{2}) \(([^)]*)\) \| (.*)$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def read_exact(path) -> str:
    """UTF-8 text with line endings untouched (no universal-newline translation)."""
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


class PendingError(Exception):
    pass


NO_CONTEXT = "\u2014"  # em dash: "no context"
_TITLES = {
    "pt-BR": {"user": "Minhas ({name})", "partner": "Do {display} (só acompanhar)", "done": "Concluídas"},
    "en": {"user": "Mine ({name})", "partner": "From {display} (track only)", "done": "Done"},
}


@dataclass(frozen=True)
class Sections:
    """Section titles built from config. Either language is recognised on parse."""
    user_name: str
    partners: tuple = ()          # ((key, display), ...) in config order
    language: str = "pt-BR"

    @classmethod
    def from_config(cls, cfg):
        return cls(cfg["user"]["name"],
                   tuple((p["key"], p["display"]) for p in cfg.get("partners", [])),
                   cfg["user"].get("language", "pt-BR"))

    def title(self, owner):
        t = _TITLES.get(self.language, _TITLES["pt-BR"])
        if owner == USER:
            return t["user"].format(name=self.user_name)
        return t["partner"].format(display=dict(self.partners)[owner])

    def is_done_section(self, heading_text: str) -> bool:
        return any(heading_text == t["done"] for t in _TITLES.values())

    def owner_of(self, heading_text: str):
        for lang in _TITLES.values():
            if heading_text == lang["user"].format(name=self.user_name) or heading_text == lang["done"]:
                return USER
            for key, display in self.partners:
                if heading_text == lang["partner"].format(display=display):
                    return key
        return None


@dataclass
class Item:
    id: int
    done: bool
    date: str
    origin: str
    account: str
    what: str
    context: str
    project: str | None = None
    owner: str | None = None
    done_date: str | None = None
    pair: int | None = None
    source: str | None = None
    subsection: str | None = None
    struck: bool = False
    archived: bool = False    # was under "## Concluídas" in the v1 file
    line: int = -1            # 0-based line in the v1 md file (migration only, never stored)
    raw: str | None = None    # original md text of the line (migration only)

    def format(self) -> str:
        acct = f"{self.account} › {self.project}" if self.project else self.account
        parts = [acct, self.what, self.context or NO_CONTEXT]
        if self.done_date:
            parts.append(f"feito {self.done_date}")
        if self.pair is not None:
            parts.append(f"par #{self.pair}")
        if self.source:
            parts.append(f"fonte {self.source}")
        text = (f"- [{'x' if self.done else ' '}] #{self.id} {self.date} "
                f"({self.origin}) | " + " | ".join(parts))
        return f"~~{text}~~" if self.struck else text

    def to_json(self) -> dict:
        return {"id": self.id, "done": self.done, "date": self.date, "origin": self.origin,
                "account": self.account, "project": self.project, "what": self.what,
                "context": self.context, "done_date": self.done_date, "pair": self.pair,
                "source": self.source, "owner": self.owner, "subsection": self.subsection,
                "line": None}


def parse_item_line(text: str):
    """Return Item, 'broken', or None (not an item line)."""
    struck = text.startswith("~~") and text.endswith("~~") and len(text) > 4
    body = text[2:-2] if struck else text
    if not body.startswith("- ["):
        return None
    m = _ITEM.match(body)
    if not m:
        return "broken"
    done, id_, date, origin, rest = m.groups()
    if rest.endswith(" |"):  # empty last field, trailing space stripped by an editor
        rest += " "
    parts = rest.split(" | ")
    if len(parts) < 3:
        return "broken"
    acct, _, project = parts[0].partition(" › ")
    item = Item(int(id_), done == "x", date, origin, acct, parts[1], parts[2],
                project=project or None, struck=struck)
    for tail in parts[3:]:
        if tail.startswith("feito ") and _DATE.match(tail[6:]):
            item.done_date = tail[6:]
        elif re.fullmatch(r"par #\d+", tail):
            item.pair = int(tail[5:])
        elif tail.startswith("fonte "):
            item.source = tail[6:]
        else:
            return "broken"
    return item


_CONTROL = re.compile("[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")  # control chars (C0, C1, separators) except tab


def _validate_fields(**fields):
    """Refuse values that would break the line format: control chars or ' | '."""
    for name, value in fields.items():
        if isinstance(value, str) and (_CONTROL.search(value) or " | " in value):
            raise SecError("invalid-field", f"field '{name}' contains a control character or ' | '")


# ---------------------------------------------------------------- rows <-> Item
_COLS = ("id, owner, done, struck, archived, date, origin, account, project, what, context, "
         "done_date, pair, source, subsection")


def _item(row) -> Item:
    (id_, owner, done, struck, archived, date, origin, account, project, what, context,
     done_date, pair, source, subsection) = row
    return Item(id_, bool(done), date, origin, account, what, context, project=project,
                owner=owner, done_date=done_date, pair=pair, source=source,
                subsection=subsection, struck=bool(struck), archived=bool(archived))


def fetch_items(conn: sqlite3.Connection) -> list[Item]:
    """Every item, by id ascending."""
    return [_item(r) for r in conn.execute(f"SELECT {_COLS} FROM items ORDER BY id")]  # noqa: S608


def get_item(conn: sqlite3.Connection, id_: int) -> Item:
    row = conn.execute(f"SELECT {_COLS} FROM items WHERE id = ?", (id_,)).fetchone()  # noqa: S608
    if row is None:
        raise PendingError(f"item #{id_} not found")
    return _item(row)


def next_id(conn: sqlite3.Connection) -> int:
    return (conn.execute("SELECT max(id) FROM items").fetchone()[0] or 0) + 1


def select(items: list[Item], owner=None, state="open", account=None) -> list[Item]:
    """state: open | done | struck | all. Struck items only appear in struck/all."""
    def keep(i: Item) -> bool:
        if owner is not None and i.owner != owner:
            return False
        if account is not None and i.account.casefold() != account.casefold():
            return False
        if state == "all":
            return True
        if state == "struck":
            return i.struck
        if i.struck:
            return False
        return i.done == (state == "done")
    return [i for i in items if keep(i)]


def list_items(conn: sqlite3.Connection, owner=None, state="open", account=None) -> list[dict]:
    """Item JSON objects (``line`` is null), by id ascending."""
    return [i.to_json() for i in select(fetch_items(conn), owner, state, account)]


def counts(items: list[Item], partners) -> dict:
    live = [i for i in items if not i.struck]
    return {"open": sum(1 for i in live if i.owner == USER and not i.done),
            "partner_open": {k: sum(1 for i in live if i.owner == k and not i.done)
                             for k, _ in partners},
            "done": sum(1 for i in live if i.done),
            "struck": sum(1 for i in items if i.struck)}


def check_items(items: list[Item], owners: set[str]) -> list[str]:
    """Problems as strings (``#id: ...``); empty means the items are sound."""
    probs: list[str] = []
    by_id = {i.id: i for i in items}
    for it in items:
        if it.owner not in owners:
            probs.append(f"#{it.id}: owner '{it.owner}' is not the user or a configured partner")
        if it.done and not it.done_date and not it.struck:
            probs.append(f"#{it.id}: is done without a 'feito' date")
        if not it.done and it.done_date:
            probs.append(f"#{it.id}: is open but has a 'feito' date")
        if it.done_date and not _DATE.match(it.done_date):
            probs.append(f"#{it.id}: bad 'feito' date {it.done_date!r}")
        if not _DATE.match(it.date):
            probs.append(f"#{it.id}: bad date {it.date!r}")
        if it.pair is not None:
            other = by_id.get(it.pair)
            if other is None:
                probs.append(f"#{it.id}: pair #{it.pair} does not exist")
            elif other.pair != it.id:
                probs.append(f"#{it.id}: pair #{it.pair} is not linked back")
    return probs


# ---------------------------------------------------------------- edits (inside db.write)
def add_item(conn: sqlite3.Connection, owner, date, origin, account, what, context="",
             project=None, source=None, pair=None) -> Item:
    """Insert an open item; ``subsection`` = account when this owner already groups by it."""
    _validate_fields(origin=origin, account=account, what=what, context=context,
                     project=project, source=source)
    sub = account if conn.execute(
        "SELECT 1 FROM items WHERE owner = ? AND subsection = ? LIMIT 1", (owner, account)
    ).fetchone() else None
    id_ = next_id(conn)
    conn.execute(
        "INSERT INTO items(id, owner, date, origin, account, project, what, context, pair, "
        "source, subsection) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (id_, owner, date, origin, account, project or None, what, context or NO_CONTEXT, pair,
         source or None, sub))
    if pair is not None:  # keep the pair linked both ways
        conn.execute("UPDATE items SET pair = ? WHERE id = ? AND pair IS NULL", (id_, pair))
    return get_item(conn, id_)


def done_item(conn: sqlite3.Connection, id_: int, date: str) -> Item:
    it = get_item(conn, id_)
    if it.done:
        raise PendingError(f"#{id_} is already done")
    conn.execute("UPDATE items SET done = 1, done_date = ? WHERE id = ?", (date, id_))
    return get_item(conn, id_)


def reopen_item(conn: sqlite3.Connection, id_: int) -> Item:
    it = get_item(conn, id_)
    if not it.done:
        raise PendingError(f"#{id_} is not done")
    conn.execute("UPDATE items SET done = 0, done_date = NULL WHERE id = ?", (id_,))
    return get_item(conn, id_)


_EDITABLE = ("account", "project", "what", "context", "origin", "source", "pair")


def edit_item(conn: sqlite3.Connection, id_: int, **changes) -> Item:
    bad = set(changes) - set(_EDITABLE)
    if bad:
        raise PendingError(f"cannot edit: {', '.join(sorted(bad))}")
    _validate_fields(**changes)
    get_item(conn, id_)
    for k in ("project", "source"):
        if k in changes and not changes[k]:
            changes[k] = None
    if "context" in changes and not changes["context"]:
        changes["context"] = NO_CONTEXT
    sets = ", ".join(f"{k} = ?" for k in changes)
    conn.execute(f"UPDATE items SET {sets} WHERE id = ?", (*changes.values(), id_))  # noqa: S608
    return get_item(conn, id_)


# ---------------------------------------------------------------- CLI
def _today(cfg):
    return datetime.now(ZoneInfo(cfg["user"]["timezone"])).date().isoformat()


def _wrap(fn):
    try:
        return fn()
    except PendingError as exc:
        raise SecError("pending-error", str(exc)) from exc


def _date(value):
    if not _DATE.match(value or ""):
        raise SecError("bad-date", f"expected YYYY-MM-DD, got {value!r}")
    return value


def _read(args):
    ctx = load_context(args.data)
    return ctx, contextlib.closing(db.connect(ctx.data_dir))


def _cmd_next_id(args):
    _, conn = _read(args)
    with conn as c:
        emit({"id": next_id(c)})
    return EXIT_OK


def _cmd_add(args):
    ctx = load_context(args.data)
    owners = [USER, *(p["key"] for p in ctx.config.get("partners", []))]
    if args.owner not in owners:
        raise SecError("unknown-owner", f"owner must be one of {owners}")
    date = _date(args.date) if args.date else _today(ctx.config)
    with db.write(ctx.data_dir) as conn:
        if args.pair is not None:
            _wrap(lambda: get_item(conn, args.pair))
        item = _wrap(lambda: add_item(conn, args.owner, date, args.origin, args.account,
                                      args.what, args.context or NO_CONTEXT, args.project,
                                      args.source, args.pair))
    emit({"item": item.to_json()})
    return EXIT_OK


def _cmd_done(args):
    ctx = load_context(args.data)
    date = _date(args.date) if args.date else _today(ctx.config)
    with db.write(ctx.data_dir) as conn:
        item = _wrap(lambda: done_item(conn, args.id, date))
    emit({"item": item.to_json()})
    return EXIT_OK


def _cmd_reopen(args):
    ctx = load_context(args.data)
    with db.write(ctx.data_dir) as conn:
        item = _wrap(lambda: reopen_item(conn, args.id))
    emit({"item": item.to_json()})
    return EXIT_OK


def _cmd_edit(args):
    ctx = load_context(args.data)
    changes = {k: getattr(args, k) for k in _EDITABLE if getattr(args, k) is not None}
    if not changes:
        raise SecError("pending-error", "nothing to edit")
    with db.write(ctx.data_dir) as conn:
        before = _wrap(lambda: get_item(conn, args.id)).to_json()
        item = _wrap(lambda: edit_item(conn, args.id, **changes))
    emit({"item": item.to_json(), "before": before})
    return EXIT_OK


def _fold_key(text: str) -> str:
    from .clients import _fold  # noqa: PLC0415  (clients imports this module)
    return _fold(text)


def _client_keys(conn, name: str):
    """Folded name, slug and aliases of the client ``name`` resolves to; None when it resolves to none
    (the literal account match is then used, as before)."""
    from . import clients  # noqa: PLC0415

    found = clients.find_all(name, clients.load_rows(conn))
    if len(found) != 1:
        return None
    return clients._keys(found[0])


def _cmd_list(args):
    ctx, conn = _read(args)
    state = "done" if args.done else "all" if args.all else "open"
    sections = Sections.from_config(ctx.config)
    with conn as c:
        items = fetch_items(c)
        keys = _client_keys(c, args.client) if args.client else None
    out = []
    for owner in [USER, *(k for k, _ in sections.partners)]:
        if args.owner and args.owner != owner:
            continue
        chosen = select(items, owner, state, None if keys else args.client)
        if keys:
            chosen = [i for i in chosen if _fold_key(i.account) in keys]
        out.append({"owner": owner, "title": sections.title(owner),
                    "items": [i.to_json() for i in chosen]})
    emit({"sections": out})
    return EXIT_OK


def _cmd_counts(args):
    ctx, conn = _read(args)
    with conn as c:
        emit(counts(fetch_items(c), Sections.from_config(ctx.config).partners))
    return EXIT_OK


def _cmd_check(args):
    ctx, conn = _read(args)
    owners = {USER, *(p["key"] for p in ctx.config.get("partners", []))}
    with conn as c:
        problems = check_items(fetch_items(c), owners)
        integrity = [r[0] for r in c.execute("PRAGMA integrity_check")]
        if integrity != ["ok"]:
            problems += [f"integrity_check: {m}" for m in integrity]
    if db.status(ctx.data_dir)["status"] == "conflict":
        problems.append(f"{db.DB_NAME} and {db.SQL_NAME} were both changed since the last sync")
    rows = [{"line": None, "problem": p} for p in problems]
    emit({"ok": not rows, "problems": rows})
    return EXIT_OK if not rows else EXIT_FINDINGS


def activity_since(ctx, since: str):
    """(done, opened) as Item JSON: done on/after ``since``; created on/after ``since``."""
    with contextlib.closing(db.connect(ctx.data_dir)) as conn:
        live = [i for i in fetch_items(conn) if not i.struck]
    return ([i.to_json() for i in live if i.done_date and i.done_date >= since],
            [i.to_json() for i in live if i.date >= since])


def register(subparsers) -> None:
    subparsers.add_parser("next-id", help="next free pending id").set_defaults(func=_cmd_next_id)
    p = subparsers.add_parser("add", help="add a pending item")
    p.add_argument("--owner", default=USER)
    p.add_argument("--origin", required=True, choices=["A", "D", "S", "P"])
    p.add_argument("--account", required=True)
    p.add_argument("--project")
    p.add_argument("--what", required=True)
    p.add_argument("--context")
    p.add_argument("--pair", type=int)
    p.add_argument("--source")
    p.add_argument("--date")
    p.set_defaults(func=_cmd_add)
    p = subparsers.add_parser("done", help="mark an item done")
    p.add_argument("id", type=int)
    p.add_argument("--date")
    p.set_defaults(func=_cmd_done)
    p = subparsers.add_parser("reopen", help="reopen a done item")
    p.add_argument("id", type=int)
    p.set_defaults(func=_cmd_reopen)
    p = subparsers.add_parser("edit", help="edit fields of an item")
    p.add_argument("id", type=int)
    for f in ("account", "project", "what", "context", "origin", "source"):
        p.add_argument(f"--{f}")
    p.add_argument("--pair", type=int)
    p.set_defaults(func=_cmd_edit)
    p = subparsers.add_parser("list", help="list items by section")
    p.add_argument("--owner")
    p.add_argument("--client")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--open", action="store_true")
    g.add_argument("--done", action="store_true")
    g.add_argument("--all", action="store_true")
    p.set_defaults(func=_cmd_list)
    subparsers.add_parser("counts", help="open/done counts").set_defaults(func=_cmd_counts)
    subparsers.add_parser("check", help="validate the items").set_defaults(func=_cmd_check)
