"""``sec.py migrate``: read v1 Markdown data into SQLite (CONTRACTS v2 §3.6, §4.4, §4.5).

Two jobs live here:

* the v1 pending-file conversion (number legacy lines, link pairs from a seed),
  which now runs in memory on the text of ``pendencias.md``;
* ``import_markdown``: every v1 file (pending, accounts, clients, knowledge
  documents, state) into an in-memory database, behind a losslessness gate.
  Nothing is written unless the gate passes.

Stdlib only.
"""
from __future__ import annotations

import contextlib
import difflib
import json
import re
import sqlite3
import unicodedata
from pathlib import Path, PurePosixPath

from . import EXIT_FINDINGS, EXIT_OK, SecError, db, emit, load_context
from . import pending as P
from . import state as S

SEED_NAME = "links-seed.txt"
NO_ACCOUNT = "—"
_LEGACY = re.compile(r"^(?:- \[( |x)\] |- )(\S.*)$")
_STRUCK = re.compile(r"^~~(.+)~~$")
_TAG = re.compile(r"^(feito \d{4}-\d{2}-\d{2}|par #\d+|fonte .*)$")
_NOID = re.compile(r"^- \[( |x)\] (\d{4}-\d{2}-\d{2} \([^)]*\) \| .*)$")
DONE = "done"
_CONTROL = P._CONTROL


def split_lines(text):
    """Lines on ``\\n`` only (``str.splitlines`` also splits on U+2028, U+0085, ...)."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def split_keepends(text):
    return re.findall(r"[^\n]*\n|[^\n]+", text)


_ITEMISH = re.compile(r"^\s*(?:~~)?\s*- \[[ xX]\]\s+#\d+")


# ------------------------------------------------------------------ v1 pending file
class MdDoc:
    """A v1 ``pendencias.md`` read line by line (kept for the migration only)."""

    def __init__(self, lines, items, broken, sections, notes, preamble_end):
        self.lines = lines          # list[str] with line endings
        self.items = items          # list[Item] in file order (``line``/``raw`` set)
        self.broken = broken        # list[(line_no 1-based, text)]
        self.sections = sections
        self.notes = notes          # list[(section title, subsection, text)]
        self.preamble_end = preamble_end  # index of the first level-2 heading, or None

    @classmethod
    def parse(cls, text: str, sections: P.Sections) -> "MdDoc":
        lines = split_keepends(text)
        items, broken, notes = [], [], []
        owner = sub = section = None
        archived = False
        preamble_end = None
        in_comment = False
        for n, line in enumerate(lines):
            body = line.rstrip("\r\n")
            was_comment = in_comment
            if "<!--" in body and "-->" not in body.split("<!--", 1)[1]:
                in_comment = True
            elif in_comment and "-->" in body:
                in_comment = False
            if was_comment or (in_comment and "<!--" in body):
                if preamble_end is not None and body.strip():
                    notes.append((section or "", sub or "", body))
                continue
            h = P._HEAD.match(body)
            if h:
                level, title = len(h.group(1)), h.group(2)
                if level <= 2:
                    owner, sub = sections.owner_of(title), None
                    if level == 2 and preamble_end is None:
                        preamble_end = n
                    if owner is not None:
                        section, archived = title, sections.is_done_section(title)
                        continue
                    if preamble_end is not None:
                        section, archived = title, False
                        notes.append((title, "", body))
                    continue
                if level == 3 and owner is not None:
                    sub = title
                    continue
                if preamble_end is not None:
                    notes.append((section or "", sub or "", body))
                continue
            it = P.parse_item_line(body)
            if it == "broken":
                broken.append((n + 1, body))
                notes.append((section or "", sub or "", body))
            elif it is not None:
                it.owner, it.subsection, it.line, it.raw = owner, sub, n, body
                it.archived = archived
                items.append(it)
            elif _ITEMISH.match(body):  # looks like an item but is not one (indented, odd spacing)
                broken.append((n + 1, body))
                notes.append((section or "", sub or "", body))
            elif body.strip() and preamble_end is not None:
                notes.append((section or "", sub or "", body))
        return cls(lines, items, broken, sections, notes, preamble_end)

    def render(self) -> str:
        out = list(self.lines)
        for it in self.items:
            if it.line >= 0:
                old = out[it.line]
                end = old[len(old.rstrip("\r\n")):]
                out[it.line] = (it.raw if it.raw is not None else it.format()) + end
        return "".join(out)

    def get(self, id_: int) -> P.Item:
        for it in self.items:
            if it.id == id_:
                return it
        raise P.PendingError(f"item #{id_} not found")

    def next_id(self) -> int:
        return max((i.id for i in self.items), default=0) + 1

    def counts(self):
        return P.counts(self.items, self.sections.partners)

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


def _fold(text):
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).casefold()


def _starts_with_word(heading, prefix):
    h, p = _fold(heading), _fold(prefix)
    return h.startswith(p) and not re.match(r"\w", h[len(p):len(p) + 1] or " ")


def legacy_section(heading, sections):
    """Kind of a level-2 heading, whatever its suffix or language.

    Returns ``"user"``, a partner key, ``"done"`` or None. Matches by prefix:
    ``Minhas``/``Mine``, ``Do <display>``/``From <display>``, ``Concluídas``/``Done``.
    """
    for lang in P._TITLES:
        if _starts_with_word(heading, {"pt-BR": "Minhas", "en": "Mine"}[lang]):
            return P.USER
    for key, display in sorted(sections.partners, key=lambda kd: -len(kd[1])):
        for lead in ("Do", "From"):
            if _starts_with_word(heading, f"{lead} {display}"):
                return key
    for t in P._TITLES.values():
        if _starts_with_word(heading, t["done"]):
            return DONE
    return None


def _canonical_title(kind, sections):
    if kind == DONE:
        return P._TITLES.get(sections.language, P._TITLES["pt-BR"])["done"]
    return sections.title(kind)


def _from_pipe_form(body):
    """``- [ ] <date> (<o>) | ...`` (an item that only lacks its id) -> body with ``#<id>`` slot."""
    m = _NOID.match(body)
    return m.groups() if m else None


def _fill_context(rest):
    """``<date> (<o>) | acct | what`` (no context) -> add the em dash context."""
    head, _, fields = rest.partition(" | ")
    parts = fields.split(" | ")
    if len(parts) == 2 or (len(parts) > 2 and _TAG.match(parts[2])):
        parts.insert(2, P.NO_CONTEXT)
    return head + " | " + " | ".join(parts)


def _convert(text, sections, today, legacy_date=None, legacy_origin=None):
    own_date, own_origin = legacy_date or today, legacy_origin or "A"
    lines = split_keepends(text)
    next_id = MdDoc.parse(text, sections).next_id()
    owner = sub = None
    in_done = False
    converted = skipped = headings = 0
    in_comment = False
    for n, line in enumerate(lines):
        body = line.rstrip("\r\n")
        end = line[len(body):]
        was_comment = in_comment
        if "<!--" in body and "-->" not in body.split("<!--", 1)[1]:
            in_comment = True
        elif in_comment and "-->" in body:
            in_comment = False
        if was_comment or in_comment:
            continue  # inside an HTML comment: never an item
        h = P._HEAD.match(body)
        if h:
            if len(h.group(1)) <= 2:
                kind = legacy_section(h.group(2), sections) if len(h.group(1)) == 2 else None
                if kind is None:
                    owner, in_done = sections.owner_of(h.group(2)), sections.is_done_section(h.group(2))
                else:
                    owner = P.USER if kind == DONE else kind
                    in_done = kind == DONE
                    if sections.owner_of(h.group(2)) is None:  # legacy suffix: rewrite
                        lines[n] = f"## {_canonical_title(kind, sections)}{end}"
                        headings += 1
                sub = None
            elif len(h.group(1)) == 3:
                sub = h.group(2)
            continue
        if isinstance(P.parse_item_line(body), P.Item) or owner is None:
            continue  # already canonical, or outside a known section
        struck = _STRUCK.match(body)
        inner = struck.group(1) if struck else body
        noid = _NOID.match(inner)
        if noid:  # canonical fields, only the id is missing
            box, rest = noid.groups()
            cand = f"- [{box}] #{next_id} {_fill_context(rest)}"
            item = P.parse_item_line(cand)
            if not isinstance(item, P.Item):
                skipped += 1
                continue
            new_line = cand
            if (in_done or struck or box == "x") and not item.done_date:
                item.done, item.done_date = True, own_date
                new_line = item.format()  # re-render so the fields keep the canonical order
            lines[n] = (f"~~{new_line}~~" if struck else new_line) + end
            next_id += 1
            converted += 1
            continue
        m = _LEGACY.match(inner)
        if not m:
            continue
        done = bool(struck) or m.group(1) == "x" or in_done  # old-done section = done
        what = m.group(2).strip()
        if re.match(r"#\d+\b", what):  # a malformed canonical line: leave it for `check`
            continue
        if " | " in what or "\r" in what or _CONTROL.search(what):
            skipped += 1
            continue
        item = P.Item(next_id, done, own_date, own_origin, sub or NO_ACCOUNT, what, "",
                      done_date=own_date if done else None, owner=owner)
        lines[n] = item.format() + end
        next_id += 1
        converted += 1
    return "".join(lines), converted, skipped, headings


def read_seed(path: Path):
    pairs = []
    for n, raw in enumerate(split_lines(P.read_exact(path)), 1):
        line = re.sub(r"(^|\s)#(?!\d).*$", "", raw).strip()  # '#' comment unless it starts an id like #7
        if not line:
            continue
        m = re.fullmatch(r"#?(\d+)\s+#?(\d+)", line)
        if not m or m.group(1) == m.group(2):
            raise SecError("bad-seed", f"{path.name}:{n}: expected '<id> <id>'")
        pairs.append((int(m.group(1)), int(m.group(2))))
    return pairs


def _link(text, sections, pairs):
    doc = MdDoc.parse(text, sections)
    for a, b in pairs:
        for x in (a, b):
            try:
                doc.get(x)
            except P.PendingError:
                raise SecError("bad-seed", f"seed refers to unknown id #{x}") from None
        ia, ib = doc.get(a), doc.get(b)
        for me, other in ((ia, ib), (ib, ia)):
            if me.pair is None:
                me.pair, me.raw = other.id, None
            elif me.pair != other.id:
                raise SecError("bad-seed", f"#{me.id} is already paired with #{me.pair}")
    return doc.render()


def _split_problem(text):
    m = re.match(r"line (\d+): (.*)", text)
    return (int(m.group(1)), m.group(2)) if m else (None, text)


def _expected_titles(sections):
    out = ["Minhas.../Mine...", "Concluídas.../Done..."]
    out += [f"Do {d}.../From {d}..." for _, d in sections.partners]
    return out


def migrate_text(text, cfg, today, pairs=(), legacy_date=None, legacy_origin=None):
    """Return (new_text, info). Pure function; the CLI does the I/O.

    Raises ``migrate-no-items`` (exit 1) when the file has list lines but no
    item can be recognised, so an unreadable file is never a silent no-op.
    """
    sections = P.Sections.from_config(cfg)
    new, converted, skipped, headings = _convert(text, sections, today, legacy_date, legacy_origin)
    doc = MdDoc.parse(new, sections)
    if not doc.items and any(l.startswith("- ") for l in split_lines(new)):
        found = [h.group(2) for h in (P._HEAD.match(l) for l in split_lines(new))
                 if h and len(h.group(1)) == 2]
        raise SecError("migrate-no-items",
                       "found list lines but no pending section; expected level-2 headings starting with "
                       + ", ".join(repr(t) for t in _expected_titles(sections))
                       + "; found: " + (", ".join(repr(f) for f in found) or "none"),
                       exit_code=EXIT_FINDINGS, expected=_expected_titles(sections), found=found)
    if pairs:
        new = _link(new, sections, pairs)
        doc = MdDoc.parse(new, sections)
    problems = doc.check()
    if problems:  # never hand back (or write) a file that `check` would reject
        raise SecError("migrate-check-failed", "the migrated file would not pass check; nothing written",
                       exit_code=EXIT_FINDINGS,
                       problems=[dict(zip(("line", "problem"), _split_problem(q))) for q in problems])
    return new, {"converted": converted, "skipped": skipped, "headings": headings,
                 "counts": doc.counts()}



# ------------------------------------------------------------------ md -> SQLite
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LOG_ROW = re.compile(r"^- (\d{4}-\d{2}-\d{2}): (.*)$")
_SEP_CELL = re.compile(r"^-+$")
_SLUG = re.compile(r"^[a-z0-9-]+$")
_H1 = re.compile(r"^# (.*?)\s*$")
_H2 = re.compile(r"^## (.*?)\s*$")


def _lossy(files, detail):
    raise SecError("migrate-lossy", "an import would lose data; nothing was written",
                   exit_code=EXIT_FINDINGS, files=sorted(files), first_diff=detail)


def _first_diff(a_lines, b_lines, a_name="source", b_name="imported"):
    diff = list(difflib.unified_diff(a_lines, b_lines, a_name, b_name, lineterm="", n=1))
    return "\n".join(diff[:10])


def _strip_blank_edges(lines):
    lines = list(lines)
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def _canon(line):
    """Comparison form of one line: no trailing space; table rows by their cells."""
    line = line.rstrip()
    if line.startswith("|"):
        return "|".join(c.strip() for c in line.split("|"))
    return line


def canon_lines(text):
    """Comparison form N: no BOM or trailing space, table rows by their cells, blank runs
    collapsed to one, blank lines next to a heading and at both ends dropped."""
    text = text[1:] if text.startswith("\ufeff") else text
    out = []
    for line in split_lines(text):
        c = _canon(line)
        if c == "" and (not out or out[-1] == "" or out[-1].startswith("#")):
            continue
        if c.startswith("#") and out and out[-1] == "":
            out.pop()
        out.append(c)
    while out and out[-1] == "":
        out.pop()
    return out


def _cells(line):
    inner = line.strip()
    if not (inner.startswith("|") and inner.endswith("|")) or "\\|" in inner or len(inner) < 2:
        return None
    return [c.strip() for c in inner[1:-1].split("|")]


# -- accounts index
INDEX_HEADER = ["account", "slug", "aliases", "file"]


def _split_aliases(raw):
    return [a.strip() for a in re.split(r"[,;]", raw) if a.strip() and a.strip() not in ("—", "-")]


def parse_accounts_text(text):
    """``(rows, preamble)`` for an index with the v1 header ``Account | Slug | Aliases | File``;
    ``None`` for any other layout (the caller then keeps the file verbatim as a kb document).
    A table row with a different number of cells is lossy."""
    rows, other, header = [], [], None
    for line in split_lines(text):
        cells = _cells(line)
        if cells is None:
            other.append(line)
            continue
        if header is None:
            header = [_fold(c) for c in cells]
            if header != INDEX_HEADER:
                return None
            continue
        if all(set(c) <= set("-: ") for c in cells):
            continue
        if len(cells) != 4:
            _lossy(["accounts index"], f"index row has {len(cells)} cells, expected 4: {line[:80]}")
        rows.append({"name": cells[0], "slug": cells[1], "file": cells[3],
                     "aliases": _split_aliases(cells[2])})
    if header is None:
        return None if text.strip() else ([], "")
    return rows, "\n".join(_strip_blank_edges(other))


def _aliases_from_preamble(preamble):
    for line in preamble.splitlines():
        m = re.match(r"^\s*Aliases[^:]*:\s*(.*)$", line)
        if m:
            raw = m.group(1).strip()
            if raw in ("", "—", "-"):
                return []
            return _split_aliases(raw)
    return []


# -- one client file
def _table_of(body):
    """(intro lines, columns, rows) when ``body`` is optional intro + one table; else None.
    A blank line ends the table; anything but blank lines after it is not a fit."""
    start = next((i for i, l in enumerate(body) if l.lstrip().startswith("|")), None)
    if start is None:
        return None
    table, ended = [], False
    for line in body[start:]:
        if not line.strip():
            ended = True
        elif ended or not line.lstrip().startswith("|"):
            return None
        else:
            table.append(line)
    if len(table) < 2:
        return None
    header, sep, rows = _cells(table[0]), _cells(table[1]), [_cells(l) for l in table[2:]]
    if header is None or sep is None or len(sep) != len(header) \
            or not all(_SEP_CELL.match(c) for c in sep) or any(r is None or len(r) != len(header) for r in rows):
        return None
    return body[:start], header, rows


def _bullets_of(body):
    """(intro lines, [text]) for intro + ``- `` bullets with indented continuation lines."""
    first = next((i for i, l in enumerate(body) if l.startswith("- ")), None)
    if first is None:
        return body, []
    out = []
    for line in body[first:]:
        if line.startswith("- "):
            out.append([line[2:].rstrip()])
        elif not line.strip():
            continue
        elif line[0] in " \t":
            out[-1].append(line.rstrip())
        else:
            return None
    if any(not b[0].strip() for b in out):
        return None
    return body[:first], ["\n".join(b) for b in out]


def _log_of(body):
    first = next((i for i, l in enumerate(body) if _LOG_ROW.match(l)), None)
    if first is None:
        return body, []
    out = []
    for line in body[first:]:
        if not line.strip():
            continue
        m = _LOG_ROW.match(line)
        if not m:
            return None
        out.append((m.group(1), m.group(2).rstrip()))
    return body[:first], out


def _intro_text(lines, keep_gap):
    """Intro of a structured section. A blank line between the intro and the rows is kept as a
    trailing newline so the section renders back with the same gap."""
    lines = list(lines)
    while lines and not lines[0].strip():
        lines.pop(0)
    gap = bool(lines) and not lines[-1].strip()
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines) + ("\n" if lines and gap and keep_gap else "")


def parse_client_md(text):
    """``{"title", "preamble", "sections": [{"title", "kind", "intro", "columns", "rows"}]}``.

    A structured section whose body does not fit its grammar, or would not render back to the
    same lines, is kept as a ``text`` section with its body verbatim (§4.4).
    """
    from . import clients  # noqa: PLC0415

    lines = [l.rstrip("\r") for l in split_lines(text[1:] if text.startswith("\ufeff") else text)]
    title = None
    first = 0
    for i, line in enumerate(lines):
        m = _H1.match(line)
        if m:
            title, first = m.group(1), i + 1
            break
        if line.strip():
            break
    blocks, current = [], None
    pre = []
    for line in lines[first:]:
        m = _H2.match(line)
        if m:
            current = {"title": m.group(1), "body": []}
            blocks.append(current)
        elif current is None:
            pre.append(line)
        else:
            current["body"].append(line)
    sections, used = [], set()
    for block in blocks:
        body = block["body"]
        kind = clients.section_kind(block["title"])
        sec = {"title": block["title"], "kind": "text", "intro": "\n".join(_strip_blank_edges(body)),
               "columns": None, "rows": []}
        if kind != "text" and kind not in used:
            fit = {"people": _table_of, "stack": _bullets_of, "projects": _bullets_of,
                   "log": _log_of}[kind](body)
            if fit is not None:
                cand = {"title": block["title"], "kind": kind,
                        "intro": _intro_text(fit[0], True),
                        "columns": fit[1] if kind == "people" else None,
                        "rows": fit[2] if kind == "people" else fit[1]}
                same = (_nonblank if kind != "people" else canon_lines)
                if same("\n".join(_section_lines(cand))) == same("\n".join(body)):
                    sec = cand
                    used.add(kind)
        sections.append(sec)
    return {"title": title, "preamble": "\n".join(_strip_blank_edges(pre)), "sections": sections}


def _nonblank(text):
    """Comparison for stack, projects and log: blank lines between rows are cosmetic."""
    return [c for c in canon_lines(text) if c]


def _section_lines(sec):
    out = sec["intro"].split("\n") if sec["intro"] else []
    if sec["kind"] == "people":
        cols = sec["columns"]
        out += ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
        out += ["| " + " | ".join(r) + " |" for r in sec["rows"]]
    elif sec["kind"] in ("stack", "projects"):
        out += [f"- {t}" for t in sec["rows"]]
    elif sec["kind"] == "log":
        out += [f"- {d}: {t}" for d, t in sec["rows"]]
    return out


def _insert_client(mem, ids, slug, name, aliases, parsed):
    mem.execute("INSERT INTO clients(slug, name, aliases, title, preamble) VALUES(?,?,?,?,?)",
                (slug, name, db.canonical_json(aliases), parsed["title"] if parsed else None,
                 parsed["preamble"] if parsed else ""))
    counts = {"people": 0, "stack": 0, "projects": 0, "log": 0, "text": 0}
    for pos, sec in enumerate(parsed["sections"] if parsed else [], 1):
        kind = sec["kind"]
        mem.execute("INSERT INTO client_sections(client, pos, kind, title, intro, columns) "
                    "VALUES(?,?,?,?,?,?)",
                    (slug, pos, kind, sec["title"], sec["intro"],
                     db.canonical_json(sec["columns"]) if kind == "people" else None))
        counts[kind] += len(sec["rows"]) if kind != "text" else 1
        if kind == "people":
            for cells in sec["rows"]:
                ids["people"] += 1
                mem.execute("INSERT INTO people VALUES(?,?,?)", (ids["people"], slug, db.canonical_json(cells)))
        elif kind in ("stack", "projects"):
            for text in sec["rows"]:
                ids[kind] += 1
                mem.execute(f"INSERT INTO {kind} VALUES(?,?,?)", (ids[kind], slug, text))  # noqa: S608
        elif kind == "log":  # file order is newest first: the first line gets the highest id
            ids["log"] += len(sec["rows"])
            for k, (date, text) in enumerate(sec["rows"]):
                mem.execute("INSERT INTO log VALUES(?,?,?,?)", (ids["log"] - k, slug, date, text))
    return counts


def _read_text(path, rel):
    try:
        return P.read_exact(path)
    except (OSError, UnicodeDecodeError) as exc:
        raise SecError("migrate-unreadable", f"cannot read {rel}: {exc}", exit_code=EXIT_FINDINGS,
                       file=rel) from exc


def _safe_rel(rel, what):
    """The File cell is only checked (it is no longer used): no absolute path, no ``..``."""
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts:
        raise SecError("invalid-path", f"{what} path must be relative and stay inside the data folder", file=rel)
    return rel


def _import_pending(data_dir, cfg, mem, report, today, pairs, legacy_date, legacy_origin):
    path = data_dir / cfg["paths"]["pending"]
    if not path.is_file():
        return
    rel = path.relative_to(data_dir).as_posix()
    report["sources"].append(rel)
    text = _read_text(path, rel)
    new, info = migrate_text(text, cfg, today, pairs, legacy_date, legacy_origin)
    report.update(converted=info["converted"], skipped=info["skipped"],
                  headings_rewritten=info["headings"])
    sections = P.Sections.from_config(cfg)
    doc = MdDoc.parse(new, sections)
    seen, bad = set(), []
    for it in doc.items:
        if it.owner is None:
            bad.append(f"#{it.id} is outside any known section (line {it.line + 1})")
        elif it.id in seen:
            bad.append(f"#{it.id} is duplicated (line {it.line + 1})")
        seen.add(it.id)
    if bad:
        _lossy([rel], "\n".join(bad[:10]))
    for it in doc.items:
        mem.execute("INSERT INTO items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (it.id, it.owner, int(it.done), int(it.struck), int(it.archived), it.date,
                     it.origin, it.account, it.project, it.what, it.context, it.done_date, it.pair,
                     it.source, it.subsection))
    pre = "".join(doc.lines if doc.preamble_end is None else doc.lines[:doc.preamble_end])
    if pre.strip():
        mem.execute("INSERT INTO meta VALUES('pending.preamble', ?)", (pre,))
    if doc.notes:
        mem.execute("INSERT INTO meta VALUES('pending.notes', ?)",
                    ("\n".join(f"{s} / {sub}: {t}" for s, sub, t in doc.notes),))
        report["notes"].append(f"{rel}: {len(doc.notes)} free-text line(s) kept in meta")
    stored = {i.id: i for i in P.fetch_items(mem)}
    diffs = [f"{it.raw!r} != {stored[it.id].format()!r}" for it in doc.items
             if stored[it.id].format() != it.raw]
    if diffs:
        _lossy([rel], "\n".join(diffs[:10]))
    report["items"] = len(doc.items)


def _client_files(data_dir, cfg):
    cdir = data_dir / cfg["paths"]["clients"]
    if not cdir.is_dir():
        return []
    return sorted(p for p in cdir.glob("*.md") if p.is_file() and not p.name.startswith("_"))


def _plain_name(cell):
    """First cell without markdown emphasis, code ticks or link syntax."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", cell.strip())
    text = text.replace("**", "").replace("`", "").strip()
    return text.strip("*_ ").strip() if text.startswith(("*", "_")) or text.endswith(("*", "_")) else text


def index_names(text):
    """Names (first cells) of the data rows of the FIRST markdown table of an index, any layout."""
    names, seen_header, started = [], False, False
    for line in split_lines(text):
        cells = _cells(line)
        if cells is None:
            if started:
                break  # the first table ended
            continue
        started = True
        if not seen_header:
            seen_header = True
            continue
        if all(set(c) <= set("-: ") for c in cells):
            continue
        names.append(_plain_name(cells[0]))
    return names


def _name_only_entries(index_text, entries, taken, cbase, report):
    """Name-only client records for index rows that match no client yet (CONTRACTS §3.6, T15).

    Nothing but the name is recorded. A row that matches a client by name, slug or alias is linked
    to it (the index name becomes an alias); a new record gets ``clients.slugify(name)``.
    """
    from . import clients  # noqa: PLC0415

    def keys(e):
        return {_fold(e[0]), _fold(e[1]), *(_fold(a) for a in e[2])}

    for name in index_names(index_text):
        slug = clients.slugify(name)
        if not slug or name in ("—", "-"):
            report["index_skipped"] += 1
            continue
        hit = next((e for e in entries if _fold(name) in keys(e) or slug == e[0]), None)
        if hit is not None:
            if _fold(name) not in keys(hit):
                hit[2].append(name)
            report["index_linked"] += 1
            continue
        taken.add(slug)
        entries.append([slug, name, [], f"{cbase}/{slug}.md"])
        report["index_added"] += 1
        report["name_only"].append(slug)


def _import_clients(data_dir, cfg, mem, report):
    from . import clients  # noqa: PLC0415

    cbase = cfg["paths"]["clients"]
    index_path = data_dir / cfg["paths"]["accounts"]
    rows, preamble, index_text = [], "", None
    if index_path.is_file():
        irel = index_path.relative_to(data_dir).as_posix()
        report["sources"].append(irel)
        index_text = _read_text(index_path, irel)
        parsed_index = parse_accounts_text(index_text)
        if parsed_index is None:
            report["accounts_index"] = "kb"  # another layout: the file is kept verbatim as a kb doc
        else:
            rows, preamble = parsed_index
            report["accounts_index"] = "table"
            if preamble:
                mem.execute("INSERT INTO meta VALUES('accounts.preamble', ?)", (preamble,))
    taken, entries, claimed = set(), [], set()
    for row in rows:
        slug = row["slug"]
        if not _SLUG.match(slug) or slug in taken:
            _lossy([cfg["paths"]["accounts"]], f"index slug {slug!r} is invalid or repeated")
        taken.add(slug)
        _safe_rel(row["file"], "client file")
        rel = f"{cbase}/{slug}.md"  # rows are linked to their file by slug
        claimed.add(rel)
        entries.append((slug, row["name"], row["aliases"], rel))
    for path in _client_files(data_dir, cfg):
        rel = path.relative_to(data_dir).as_posix()
        if rel in claimed:
            continue
        parsed = parse_client_md(_read_text(path, rel))
        name = parsed["title"] or path.stem
        slug = path.stem if _SLUG.match(path.stem) else clients.slugify(name)
        if not slug or slug in taken:
            _lossy([rel], f"cannot give this unindexed client file a unique slug ({slug!r})")
        taken.add(slug)
        entries.append([slug, name, _aliases_from_preamble(parsed["preamble"]), rel])
        report["unindexed"].append(rel)
    if report.get("accounts_index") == "kb":
        _name_only_entries(index_text, entries, taken, cbase, report)
    ids = {"people": 0, "stack": 0, "projects": 0, "log": 0}
    bad = []
    for slug, name, aliases, rel in sorted(entries, key=lambda e: e[0]):
        path = data_dir / rel
        parsed, source = None, None
        if path.is_file():
            source = _read_text(path, rel)
            if rel not in report["sources"]:
                report["sources"].append(rel)
            parsed = parse_client_md(source)
        counts = _insert_client(mem, ids, slug, name, aliases, parsed)
        report["clients"] += 1
        for k in ("people", "stack", "projects", "log"):
            report[k] += counts[k]
        report["sections_text"] += counts["text"]
        if source is not None:
            want, got = _nonblank(source), _nonblank(clients.render_md(mem, slug))
            if want != got:
                bad.append((rel, _first_diff(want, got)))
    if bad:
        _lossy([b[0] for b in bad], bad[0][1])


def _import_kb(data_dir, cfg, mem, report):
    kdir = data_dir / "knowledge"
    if not kdir.is_dir():
        return
    skip = set() if report.get("accounts_index") == "kb" else {(data_dir / cfg["paths"]["accounts"]).resolve()}
    assets = (data_dir / cfg["paths"]["assets"]).resolve()
    cdir = (data_dir / cfg["paths"]["clients"]).resolve()
    for path in sorted(kdir.rglob("*.md")):
        res = path.resolve()
        if (path.is_symlink() or not path.is_file() or res in skip or assets in res.parents
                or (res.parent == cdir and not path.name.startswith("_"))):
            if path.is_symlink():
                report["notes"].append(f"{path.relative_to(data_dir).as_posix()}: symlink not imported")
            continue
        rel = path.relative_to(data_dir).as_posix()
        body = _read_text(path, rel)
        m = next((_H1.match(l) for l in split_lines(body.lstrip("\ufeff")) if _H1.match(l)), None)
        title = m.group(1) if m else path.stem
        mem.execute("INSERT INTO kb_docs VALUES(?,?,?)", (rel, title, body))
        report["sources"].append(rel)
        report["kb_docs"] += 1
        if not re.fullmatch(r"knowledge/[a-z0-9][a-z0-9._/-]*\.md", rel):
            report["notes"].append(f"{rel}: path is not addressable by `kb show` (use lowercase)")
    stored = dict(mem.execute("SELECT path, body FROM kb_docs"))
    for rel in [r for r in stored if stored[r] != _read_text(data_dir / r, r)]:
        _lossy([rel], "stored body differs from the file")


def _import_state(data_dir, cfg, mem, report):
    path = data_dir / cfg["paths"]["state"] / S.STATE_FILE
    if not path.is_file():
        return
    rel = path.relative_to(data_dir).as_posix()
    report["sources"].append(rel)
    data = S.parse_state_json(_read_text(path, rel))
    for key, value in data.items():
        mem.execute("INSERT INTO state VALUES(?,?)", (key, db.canonical_json(value)))
    stored = {k: json.loads(v) for k, v in mem.execute("SELECT key, value FROM state")}
    if stored != data:
        _lossy([rel], "state JSON does not round-trip")
    report["state_keys"] = len(data)


def import_markdown(data_dir, cfg, *, today, pairs=(), legacy_date=None, legacy_origin=None):
    """Read every v1 file into a new in-memory database. Writes nothing.

    Returns ``(conn, report)``. Raises ``migrate-lossy`` (exit 1) when something would not
    survive, and the v1 migration errors for the pending file.
    """
    data_dir = Path(data_dir)
    mem = sqlite3.connect(":memory:", isolation_level=None)
    mem.executescript(db.SCHEMA_SQL)
    mem.execute("PRAGMA foreign_keys=ON")
    report = {"items": 0, "clients": 0, "people": 0, "stack": 0, "projects": 0, "log": 0,
              "sections_text": 0, "kb_docs": 0, "state_keys": 0, "notes": [], "converted": 0,
              "skipped": 0, "headings_rewritten": 0, "unindexed": [], "name_only": [], "index_added": 0, "index_linked": 0, "index_skipped": 0, "sources": [], "accounts_index": None}
    try:
        _import_pending(data_dir, cfg, mem, report, today, pairs, legacy_date, legacy_origin)
        _import_clients(data_dir, cfg, mem, report)
        _import_kb(data_dir, cfg, mem, report)
        _import_state(data_dir, cfg, mem, report)
    except BaseException:
        mem.close()
        raise
    report["sources"] = sorted(dict.fromkeys(report["sources"]))
    return mem, report


# ------------------------------------------------------------------ writing the result
def seed_pairs(data_dir, seed=None):
    path = Path(seed) if seed else data_dir / SEED_NAME
    if seed and not path.is_absolute():
        path = data_dir / path
    if seed and not path.is_file():
        raise SecError("seed-not-found", f"seed file {path.name} not found")
    return read_seed(path) if path.is_file() else []


def _has_data(data_dir):
    """True when any table except ``state`` already holds rows (nothing is ever deleted)."""
    rows = db.status(data_dir)["rows"]
    return any(n for table, n in rows.items() if table != "state")


def copy_into(data_dir, mem):
    """Insert the contents of ``mem`` into an empty ``sec.db`` (state rows are merged)."""
    db.init(data_dir)
    with db.write(data_dir) as conn:
        for table in db.TABLES:
            rows = mem.execute(f"SELECT * FROM {table}").fetchall()  # noqa: S608
            if rows:
                marks = ",".join("?" * len(rows[0]))
                verb = "INSERT OR REPLACE" if table == "state" else "INSERT"
                conn.executemany(f"{verb} INTO {table} VALUES({marks})", rows)  # noqa: S608


def refuse_ignored(data_dir, rels):
    """A git-ignored source would be deleted and could not be committed back: refuse."""
    from . import gitops  # noqa: PLC0415

    if gitops._git(data_dir, "rev-parse", "--git-dir", check=False).returncode != 0:
        return
    bad = [r for r in rels
           if gitops._git(data_dir, "check-ignore", "-q", "--", r, check=False).returncode == 0]
    if bad:
        raise SecError("migrate-ignored-source",
                       "these files are ignored by git, so deleting them could not be undone; "
                       "un-ignore or move them first", exit_code=EXIT_FINDINGS, files=sorted(bad))


def remove_sources(data_dir, rels):
    """Delete imported md files (``git rm`` when tracked), then empty parent folders."""
    from . import gitops  # noqa: PLC0415

    for rel in rels:
        tracked = gitops._git(data_dir, "ls-files", "--error-unmatch", "--", rel, check=False).returncode == 0
        if tracked:
            gitops._git(data_dir, "rm", "-q", "-f", "--", rel)
        else:
            (data_dir / rel).unlink(missing_ok=True)
        parent = (data_dir / rel).parent
        while parent != data_dir and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent


def _cmd_migrate(args) -> int:
    ctx = load_context(args.data)
    data_dir = ctx.data_dir
    pairs = seed_pairs(data_dir, args.seed)
    today = P._date(args.date) if args.date else P._today(ctx.config)
    legacy_date = P._date(args.legacy_date) if args.legacy_date else None
    mem, report = import_markdown(data_dir, ctx.config, today=today, pairs=pairs,
                                  legacy_date=legacy_date, legacy_origin=args.legacy_origin)
    with contextlib.closing(mem):
        counts = P.counts(P.fetch_items(mem), P.Sections.from_config(ctx.config).partners)
        sources = report["sources"]
        out = {"changed": bool(sources), "diff": "", "counts": counts,
               "converted": report["converted"], "skipped": report["skipped"],
               "headings_rewritten": report["headings_rewritten"], "imported": report, "removed": []}
        if not sources:
            emit(out)
            return EXIT_OK
        refuse_ignored(data_dir, sources)
        lines = db.dump(mem).count("\n")
        out["diff"] = f"{db.SQL_NAME}: +{lines} lines; removed: {len(sources)} files"
        if not args.dry_run:
            if _has_data(data_dir):
                raise SecError("db-exists", f"{db.DB_NAME} already holds items or clients; "
                               "refusing to import over it")
            copy_into(data_dir, mem)
            remove_sources(data_dir, sources)
            out["removed"] = sources
    emit(out)
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("migrate", help="import v1 Markdown data into SQLite")
    p.add_argument("--seed", metavar="FILE", help=f"pairs file (default <data>/{SEED_NAME})")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--date", help="date for converted items (default: today)")
    p.add_argument("--legacy-date", metavar="YYYY-MM-DD",
                   help="date for items that carry none of their own (default: --date)")
    p.add_argument("--legacy-origin", choices=["A", "D", "S", "P"],
                   help="origin for items that carry none of their own (default: A)")
    p.set_defaults(func=_cmd_migrate)
