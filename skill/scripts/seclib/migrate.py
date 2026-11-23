"""``sec.py migrate``: number a legacy pending file and link pairs from a seed.

A legacy item is a plain checkbox or bullet line (``- [ ] text``, ``- [x] text``,
``- text``, or a whole-line ``~~text~~`` meaning done) inside a known section.
It becomes a canonical line with the next free id, origin ``A``, the account of
its ``###`` subsection, and the migration date. Canonical lines, headings and
every other line stay byte for byte. A second run changes nothing.
Stdlib only.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from pathlib import Path

from . import EXIT_FINDINGS, EXIT_OK, SecError, emit, load_context
from . import pending as P

SEED_NAME = "links-seed.txt"
NO_ACCOUNT = "—"
_LEGACY = re.compile(r"^(?:- \[( |x)\] |- )(\S.*)$")
_STRUCK = re.compile(r"^~~(.+)~~$")
_TAG = re.compile(r"^(feito \d{4}-\d{2}-\d{2}|par #\d+|fonte .*)$")
_NOID = re.compile(r"^- \[( |x)\] (\d{4}-\d{2}-\d{2} \([^)]*\) \| .*)$")
DONE = "done"
_CONTROL = P._CONTROL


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
    lines = text.splitlines(keepends=True)
    next_id = P.Doc.parse(text, sections).next_id()
    owner = sub = None
    in_done = False
    converted = skipped = headings = 0
    for n, line in enumerate(lines):
        body = line.rstrip("\r\n")
        end = line[len(body):]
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
        if isinstance(P._parse_item(body), P.Item) or owner is None:
            continue  # already canonical, or outside a known section
        struck = _STRUCK.match(body)
        inner = struck.group(1) if struck else body
        noid = _NOID.match(inner)
        if noid:  # canonical fields, only the id is missing
            box, rest = noid.groups()
            cand = f"- [{box}] #{next_id} {_fill_context(rest)}"
            item = P._parse_item(cand)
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
    for n, raw in enumerate(P.read_exact(path).splitlines(), 1):
        line = re.sub(r"(^|\s)#(?!\d).*$", "", raw).strip()  # '#' comment unless it starts an id like #7
        if not line:
            continue
        m = re.fullmatch(r"#?(\d+)\s+#?(\d+)", line)
        if not m or m.group(1) == m.group(2):
            raise SecError("bad-seed", f"{path.name}:{n}: expected '<id> <id>'")
        pairs.append((int(m.group(1)), int(m.group(2))))
    return pairs


def _link(text, sections, pairs):
    doc = P.Doc.parse(text, sections)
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
    doc = P.Doc.parse(new, sections)
    if not doc.items and any(l.startswith("- ") for l in new.splitlines()):
        found = [h.group(2) for h in (P._HEAD.match(l) for l in new.splitlines())
                 if h and len(h.group(1)) == 2]
        raise SecError("migrate-no-items",
                       "found list lines but no pending section; expected level-2 headings starting with "
                       + ", ".join(repr(t) for t in _expected_titles(sections))
                       + "; found: " + (", ".join(repr(f) for f in found) or "none"),
                       exit_code=EXIT_FINDINGS, expected=_expected_titles(sections), found=found)
    if pairs:
        new = _link(new, sections, pairs)
        doc = P.Doc.parse(new, sections)
    problems = doc.check() if new != text else []
    if problems:  # never hand back (or write) a file that `check` would reject
        raise SecError("migrate-check-failed", "the migrated file would not pass check; nothing written",
                       exit_code=EXIT_FINDINGS,
                       problems=[dict(zip(("line", "problem"), _split_problem(q))) for q in problems])
    return new, {"converted": converted, "skipped": skipped, "headings": headings,
                 "counts": doc.counts()}


def _cmd_migrate(args) -> int:
    ctx = load_context(args.data)
    path = ctx.path("pending")
    if not path.exists():
        raise SecError("pending-not-found", "pending file does not exist; nothing to migrate")
    seed = Path(args.seed) if args.seed else ctx.data_dir / SEED_NAME
    if args.seed and not seed.is_absolute():
        seed = ctx.data_dir / seed
    if args.seed and not seed.is_file():
        raise SecError("seed-not-found", f"seed file {seed.name} not found")
    pairs = read_seed(seed) if seed.is_file() else []
    old = P.read_exact(path)
    today = P._date(args.date) if args.date else P._today(ctx.config)
    legacy_date = P._date(args.legacy_date) if args.legacy_date else None
    new, info = migrate_text(old, ctx.config, today, pairs, legacy_date, args.legacy_origin)
    diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        "a/" + path.name, "b/" + path.name))
    changed = new != old
    if changed and not args.dry_run:
        P._require_current_schema(ctx.config)
        P._save(path, P.Doc.parse(new, P.Sections.from_config(ctx.config)))
    emit({"changed": changed, "diff": diff, "counts": info["counts"],
          "converted": info["converted"], "skipped": info["skipped"],
          "headings_rewritten": info["headings"]})
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("migrate", help="number a legacy pending file and link pairs")
    p.add_argument("--seed", metavar="FILE", help=f"pairs file (default <data>/{SEED_NAME})")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--date", help="date for converted items (default: today)")
    p.add_argument("--legacy-date", metavar="YYYY-MM-DD",
                   help="date for items that carry none of their own (default: --date)")
    p.add_argument("--legacy-origin", choices=["A", "D", "S", "P"],
                   help="origin for items that carry none of their own (default: A)")
    p.set_defaults(func=_cmd_migrate)
