"""Pending items (pendencias.md): byte-stable parse, edit and render.

Line format (generic):
  - [ |x] #<id> <YYYY-MM-DD> (<origin>) | <account > project> | <what> | <due/context>
      [ | feito YYYY-MM-DD][ | par #<id>][ | fonte <ref>]
The owner of an item is the section it lives in (the user, or one partner).
A whole line wrapped in ``~~...~~`` is a struck item. Lines that are not
items are kept verbatim, so parse -> render is the identity.
Stdlib only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

USER = "user"
_HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_ITEM = re.compile(r"^- \[( |x)\] #(\d+) (\d{4}-\d{2}-\d{2}) \(([^)]*)\) \| (.*)$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class PendingError(Exception):
    pass


@dataclass(frozen=True)
class Sections:
    """Section titles, from config: the user's own and 0..N partners (key -> title)."""
    user_title: str
    partners: dict = field(default_factory=dict)

    def owner_of(self, heading_text: str):
        if heading_text.startswith(self.user_title):
            return USER
        for key, title in self.partners.items():
            if heading_text.startswith(title):
                return key
        return None


@dataclass
class Item:
    id: int
    done: bool
    created: str
    origin: str
    account: str
    what: str
    due: str
    owner: str | None = None
    done_date: str | None = None
    pair: int | None = None
    source: str | None = None
    struck: bool = False
    line: int = -1
    raw: str | None = None  # original text; rendered as-is until the item is modified

    def format(self) -> str:
        parts = [self.account, self.what, self.due]
        if self.done_date:
            parts.append(f"feito {self.done_date}")
        if self.pair is not None:
            parts.append(f"par #{self.pair}")
        if self.source:
            parts.append(f"fonte {self.source}")
        text = (f"- [{'x' if self.done else ' '}] #{self.id} {self.created} "
                f"({self.origin}) | " + " | ".join(parts))
        return f"~~{text}~~" if self.struck else text


def _parse_item(text: str):
    """Return Item, 'broken', or None (not an item line)."""
    struck = text.startswith("~~") and text.endswith("~~") and len(text) > 4
    body = text[2:-2] if struck else text
    if not body.startswith("- ["):
        return None
    m = _ITEM.match(body)
    if not m:
        return "broken"
    done, id_, created, origin, rest = m.groups()
    if rest.endswith(" |"):  # empty last field, trailing space stripped by an editor
        rest += " "
    parts = rest.split(" | ")
    if len(parts) < 3:
        return "broken"
    item = Item(int(id_), done == "x", created, origin, parts[0], parts[1], parts[2],
                struck=struck)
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
        items, broken, owner = [], [], None
        for n, line in enumerate(lines):
            body = line.rstrip("\r\n")
            h = _HEAD.match(body)
            if h:
                if len(h.group(1)) <= 2:
                    owner = sections.owner_of(h.group(2))
                continue
            it = _parse_item(body)
            if it == "broken":
                broken.append((n + 1, body))
            elif it is not None:
                it.owner, it.line, it.raw = owner, n, body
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
        owners = [USER, *self.sections.partners]
        res = {o: {"open": len(self.list(o, "open")), "done": len(self.list(o, "done")),
                   "struck": len(self.list(o, "struck"))} for o in owners}
        res["total"] = {k: sum(res[o][k] for o in owners) for k in ("open", "done", "struck")}
        return res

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
        allowed = {"account", "what", "due", "origin", "source", "pair"}
        bad = set(changes) - allowed
        if bad:
            raise PendingError(f"cannot edit: {', '.join(sorted(bad))}")
        it = self.get(id_)
        for k, v in changes.items():
            setattr(it, k, v)
        self._touch(it)
        return it

    def _section_range(self, owner):
        start = level = None
        for n, line in enumerate(self.lines):
            h = _HEAD.match(line.rstrip("\r\n"))
            if not h:
                continue
            if start is None:
                if len(h.group(1)) <= 2 and self.sections.owner_of(h.group(2)) == owner:
                    start, level = n, len(h.group(1))
            elif len(h.group(1)) <= level:
                return start, n
        if start is None:
            raise PendingError(f"no section for owner '{owner}'")
        return start, len(self.lines)

    def add(self, owner, created, origin, account, what, due="", source=None, pair=None):
        """Insert a new open item at the end of the owner's section (or of its
        ``### <account>`` subsection when there is one). Returns the Item."""
        start, end = self._section_range(owner)
        at = None
        for n in range(start + 1, end):
            h = _HEAD.match(self.lines[n].rstrip("\r\n"))
            if h and len(h.group(1)) >= 3 and h.group(2) == account.split(" › ")[0]:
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
        it = Item(self.next_id(), False, created, origin, account, what, due,
                  owner=owner, pair=pair, source=source)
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
