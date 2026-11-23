"""Pending items (pendencias.md): byte-stable parse, edit and render.

Line format (generic):
  - [ |x] #<id> <YYYY-MM-DD> (<origin>) | <account[ › project]> | <what> | <context>
      [ | feito YYYY-MM-DD][ | par #<id>][ | fonte <ref>]
The owner of an item is the section it lives in (the user, or one partner).
A whole line wrapped in ``~~...~~`` is a struck item. Lines that are not
items are kept verbatim, so parse -> render is the identity.
Stdlib only.
"""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import EXIT_FINDINGS, EXIT_OK, SecError, emit, load_context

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
    line: int = -1            # 0-based index in Doc.lines
    raw: str | None = None    # original text; rendered as-is until the item is modified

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
                "line": self.line + 1}


def _parse_item(text: str):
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


_CONTROL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")  # every control char except tab


def _validate_fields(**fields):
    """Refuse values that would break the line format: control chars or ' | '."""
    for name, value in fields.items():
        if isinstance(value, str) and (_CONTROL.search(value) or " | " in value):
            raise SecError("invalid-field", f"field '{name}' contains a control character or ' | '")


class Doc:
    def __init__(self, lines, items, broken, sections):
        self.lines = lines        # list[str] with line endings; items' lines are placeholders
        self.items = items        # list[Item] in file order
        self.broken = broken      # list[(line_no 1-based, text)]
        self.sections = sections
        self._ends = next((l[len(l.rstrip("\r\n")):] for l in lines if l.endswith("\n")), "\n")

    # ---- parse / render
    @classmethod
    def parse(cls, text: str, sections: Sections) -> "Doc":
        lines = text.splitlines(keepends=True)
        items, broken, owner, sub = [], [], None, None
        for n, line in enumerate(lines):
            body = line.rstrip("\r\n")
            h = _HEAD.match(body)
            if h:
                if len(h.group(1)) <= 2:
                    owner, sub = sections.owner_of(h.group(2)), None
                elif len(h.group(1)) == 3:
                    sub = h.group(2)
                continue
            it = _parse_item(body)
            if it == "broken":
                broken.append((n + 1, body))
            elif it is not None:
                it.owner, it.subsection, it.line, it.raw = owner, sub, n, body
                items.append(it)
        return cls(lines, items, broken, sections)

    def render(self) -> str:
        out = list(self.lines)
        for it in self.items:
            if it.line >= 0:
                old = out[it.line]
                end = old[len(old.rstrip("\r\n")):]
                out[it.line] = (it.raw if it.raw is not None else it.format()) + end
        return "".join(out)

    def _touch(self, item: Item):
        item.raw = None

    # ---- queries
    def get(self, id_: int) -> Item:
        for it in self.items:
            if it.id == id_:
                return it
        raise PendingError(f"item #{id_} not found")

    def next_id(self) -> int:
        return max((i.id for i in self.items), default=0) + 1

    def list(self, owner=None, state="open"):
        """state: open | done | struck | all. Struck items only appear in struck/all."""
        def keep(i):
            if owner is not None and i.owner != owner:
                return False
            if state == "all":
                return True
            if state == "struck":
                return i.struck
            if i.struck:
                return False
            return i.done == (state == "done")
        return [i for i in self.items if keep(i)]

    def counts(self):
        live = [i for i in self.items if not i.struck]
        return {"open": sum(1 for i in live if i.owner == USER and not i.done),
                "partner_open": {k: sum(1 for i in live if i.owner == k and not i.done)
                                 for k, _ in self.sections.partners},
                "done": sum(1 for i in live if i.done),
                "struck": sum(1 for i in self.items if i.struck)}

    def check(self):
        """Problems as strings; empty list means the file is sound."""
        probs = [f"line {n}: malformed item: {t[:60]}" for n, t in self.broken]
        seen = {}
        for it in self.items:
            if it.id in seen:
                probs.append(f"line {it.line + 1}: duplicate id #{it.id}")
            seen[it.id] = it
            if it.owner is None:
                probs.append(f"line {it.line + 1}: #{it.id} is outside any known section")
            if it.done and not it.done_date and not it.struck:
                probs.append(f"line {it.line + 1}: #{it.id} is done without a 'feito' date")
            if not it.done and it.done_date:
                probs.append(f"line {it.line + 1}: #{it.id} is open but has a 'feito' date")
        for it in self.items:
            if it.pair is not None:
                other = seen.get(it.pair)
                if other is None:
                    probs.append(f"#{it.id}: pair #{it.pair} does not exist")
                elif other.pair != it.id:
                    probs.append(f"#{it.id}: pair #{it.pair} is not linked back")
        return probs

    # ---- edits (each changes exactly one line, except add which inserts one)
    def done(self, id_: int, date: str):
        it = self.get(id_)
        if it.done:
            raise PendingError(f"#{id_} is already done")
        it.done, it.done_date = True, date
        self._touch(it)
        return it

    def reopen(self, id_: int):
        it = self.get(id_)
        if not it.done:
            raise PendingError(f"#{id_} is not done")
        it.done, it.done_date = False, None
        self._touch(it)
        return it

    def edit(self, id_: int, **changes):
        allowed = {"account", "project", "what", "context", "origin", "source", "pair"}
        _validate_fields(**changes)
        bad = set(changes) - allowed
        if bad:
            raise PendingError(f"cannot edit: {', '.join(sorted(bad))}")
        it = self.get(id_)
        for k, v in changes.items():
            setattr(it, k, v)
        self._touch(it)
        return it

    def _title_for(self, owner):
        # the heading actually used in the file (either language), else the configured one
        for lang in _TITLES:
            alt = Sections(self.sections.user_name, self.sections.partners, lang)
            try:
                title = alt.title(owner)
            except KeyError:
                raise PendingError(f"unknown owner '{owner}'") from None
            if any(h.group(2) == title for h in
                   (_HEAD.match(l.rstrip("\r\n")) for l in self.lines) if h and len(h.group(1)) <= 2):
                return title
        return self.sections.title(owner)

    def _section_range(self, owner):
        start = level = None
        for n, line in enumerate(self.lines):
            h = _HEAD.match(line.rstrip("\r\n"))
            if not h:
                continue
            if start is None:
                if len(h.group(1)) <= 2 and h.group(2) == self._title_for(owner):
                    start, level = n, len(h.group(1))
            elif len(h.group(1)) <= level:
                return start, n
        if start is None:
            raise PendingError(f"no section for owner '{owner}'")
        return start, len(self.lines)

    def add(self, owner, date, origin, account, what, context="", project=None, source=None,
            pair=None):
        """Insert a new open item at the end of the owner's section (or of its
        ``### <account>`` subsection when there is one). Returns the Item."""
        _validate_fields(origin=origin, account=account, what=what, context=context,
                         project=project, source=source)
        start, end = self._section_range(owner)
        at = sub_name = None
        for n in range(start + 1, end):
            h = _HEAD.match(self.lines[n].rstrip("\r\n"))
            if h and len(h.group(1)) >= 3 and h.group(2) == account:
                sub_name = account
                end_sub = end
                for m in range(n + 1, end):
                    if _HEAD.match(self.lines[m].rstrip("\r\n")):
                        end_sub = m
                        break
                at = end_sub
                break
        if at is None:
            at = end
        # after the last item line before ``at`` in this region; else right after the heading
        last = max((i.line for i in self.items if start < i.line < at), default=None)
        if last is not None:
            at = last + 1
        else:
            while at > start + 1 and not self.lines[at - 1].strip():
                at -= 1
        it = Item(self.next_id(), False, date, origin, account, what, context, project=project,
                  owner=owner, pair=pair, source=source, subsection=sub_name)
        # make sure the previous line ends with a newline before inserting after it
        if at > 0 and not self.lines[at - 1].endswith("\n"):
            self.lines[at - 1] += self._ends
        self.lines.insert(at, it.format() + self._ends)
        for other in self.items:
            if other.line >= at:
                other.line += 1
        it.line = at
        self.items.append(it)
        self.items.sort(key=lambda i: i.line)
        return it


# ---------------------------------------------------------------- module API + CLI
def parse(text: str, cfg: dict) -> Doc:
    return Doc.parse(text, Sections.from_config(cfg))


def render(doc: Doc) -> str:
    return doc.render()


def _require_current_schema(cfg):
    try:
        from .upgrade import TOOL_SCHEMA  # noqa: PLC0415  (T16)
    except ImportError:
        TOOL_SCHEMA = 1
    if cfg.get("schema", TOOL_SCHEMA) < TOOL_SCHEMA:
        raise SecError("upgrade-required", "data format is older than the tool; run install.sh --update")


def _load(args, write=False):
    ctx = load_context(args.data)
    if write:
        _require_current_schema(ctx.config)
    path = ctx.path("pending")
    text = read_exact(path) if path.exists() else ""
    return ctx, path, parse(text, ctx.config)


def _save(path: Path, doc: Doc):
    """Atomic write: temp file in the same dir, then os.replace."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(doc.render())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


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


def _cmd_next_id(args):
    emit({"id": _load(args)[2].next_id()})
    return EXIT_OK


def _cmd_add(args):
    ctx, path, doc = _load(args, write=True)
    owners = [USER, *(p["key"] for p in ctx.config.get("partners", []))]
    if args.owner not in owners:
        raise SecError("unknown-owner", f"owner must be one of {owners}")
    if args.pair is not None and not any(i.id == args.pair for i in doc.items):
        raise SecError("pending-error", f"pair #{args.pair} not found")
    date = _date(args.date) if args.date else _today(ctx.config)
    item = _wrap(lambda: doc.add(args.owner, date, args.origin, args.account, args.what,
                                 args.context or NO_CONTEXT, args.project, args.source, args.pair))
    if args.pair is not None:  # keep the pair linked both ways
        other = doc.get(args.pair)
        if other.pair is None:
            other.pair = item.id
            other.raw = None
    _save(path, doc)
    emit({"item": item.to_json()})
    return EXIT_OK


def _cmd_done(args):
    ctx, path, doc = _load(args, write=True)
    item = _wrap(lambda: doc.done(args.id, _date(args.date) if args.date else _today(ctx.config)))
    _save(path, doc)
    emit({"item": item.to_json()})
    return EXIT_OK


def _cmd_reopen(args):
    _, path, doc = _load(args, write=True)
    item = _wrap(lambda: doc.reopen(args.id))
    _save(path, doc)
    emit({"item": item.to_json()})
    return EXIT_OK


def _cmd_edit(args):
    _, path, doc = _load(args, write=True)
    changes = {k: getattr(args, k) for k in ("account", "project", "what", "context", "origin",
                                              "source", "pair") if getattr(args, k) is not None}
    if not changes:
        raise SecError("pending-error", "nothing to edit")
    before = _wrap(lambda: doc.get(args.id)).to_json()
    item = _wrap(lambda: doc.edit(args.id, **changes))
    _save(path, doc)
    emit({"item": item.to_json(), "before": before})
    return EXIT_OK


def _cmd_list(args):
    ctx, _, doc = _load(args)
    state = "done" if args.done else "all" if args.all else "open"
    sections = Sections.from_config(ctx.config)
    out = []
    for owner in [USER, *(k for k, _ in sections.partners)]:
        items = [i for i in doc.list(owner, state)
                 if not args.client or i.account.casefold() == args.client.casefold()]
        if args.owner and args.owner != owner:
            continue
        out.append({"owner": owner, "title": sections.title(owner),
                    "items": [i.to_json() for i in items]})
    emit({"sections": out})
    return EXIT_OK


def _cmd_counts(args):
    emit(_load(args)[2].counts())
    return EXIT_OK


def _cmd_check(args):
    _, _, doc = _load(args)
    problems = doc.check()
    rows = []
    for p in problems:
        m = re.match(r"line (\d+): (.*)", p)
        rows.append({"line": int(m.group(1)), "problem": m.group(2)} if m
                    else {"line": None, "problem": p})
    emit({"ok": not rows, "problems": rows})
    return EXIT_OK if not rows else EXIT_FINDINGS


def activity_since(ctx, since: str):
    """(done, opened) as Item JSON: done on/after ``since``; created on/after ``since``."""
    path = ctx.path("pending")
    doc = parse(read_exact(path) if path.exists() else "", ctx.config)
    live = [i for i in doc.items if not i.struck]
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
    subparsers.add_parser("check", help="validate pendencias.md").set_defaults(func=_cmd_check)
