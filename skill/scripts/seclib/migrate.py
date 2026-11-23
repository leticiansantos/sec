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
from pathlib import Path

from . import EXIT_OK, SecError, emit, load_context
from . import pending as P

SEED_NAME = "links-seed.txt"
NO_ACCOUNT = "—"
_LEGACY = re.compile(r"^(?:- \[( |x)\] |- )(\S.*)$")
_STRUCK = re.compile(r"^~~(.+)~~$")


def _convert(text, sections, today):
    lines = text.splitlines(keepends=True)
    doc = P.Doc.parse(text, sections)
    next_id = doc.next_id()
    owner = sub = None
    in_done = False
    converted = skipped = 0
    for n, line in enumerate(lines):
        body = line.rstrip("\r\n")
        end = line[len(body):]
        h = P._HEAD.match(body)
        if h:
            if len(h.group(1)) <= 2:
                owner, sub = sections.owner_of(h.group(2)), None
                in_done = sections.is_done_section(h.group(2))
            elif len(h.group(1)) == 3:
                sub = h.group(2)
            continue
        if isinstance(P._parse_item(body), P.Item) or owner is None:
            continue  # already canonical, or outside a known section
        struck = _STRUCK.match(body)
        m = _LEGACY.match(struck.group(1) if struck else body)
        if not m:
            continue
        done = bool(struck) or m.group(1) == "x" or in_done  # old-done section = done
        what = m.group(2).strip()
        if re.match(r"#\d+\b", what):  # a malformed canonical line: leave it for `check`
            continue
        if " | " in what or "\r" in what:
            skipped += 1
            continue
        item = P.Item(next_id, done, today, "A", sub or NO_ACCOUNT, what, "",
                      done_date=today if done else None, owner=owner)
        lines[n] = item.format() + end
        next_id += 1
        converted += 1
    return "".join(lines), converted, skipped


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


def migrate_text(text, cfg, today, pairs=()):
    """Return (new_text, info). Pure function; the CLI does the I/O."""
    sections = P.Sections.from_config(cfg)
    new, converted, skipped = _convert(text, sections, today)
    new = _link(new, sections, pairs) if pairs else new
    doc = P.Doc.parse(new, sections)
    return new, {"converted": converted, "skipped": skipped, "counts": doc.counts()}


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
    new, info = migrate_text(old, ctx.config, today, pairs)
    diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                        "a/" + path.name, "b/" + path.name))
    changed = new != old
    if changed and not args.dry_run:
        P._require_current_schema(ctx.config)
        P._save(path, P.Doc.parse(new, P.Sections.from_config(ctx.config)))
    emit({"changed": changed, "diff": diff, "counts": info["counts"],
          "converted": info["converted"], "skipped": info["skipped"]})
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("migrate", help="number a legacy pending file and link pairs")
    p.add_argument("--seed", metavar="FILE", help=f"pairs file (default <data>/{SEED_NAME})")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--date", help="date for converted items (default: today)")
    p.set_defaults(func=_cmd_migrate)
