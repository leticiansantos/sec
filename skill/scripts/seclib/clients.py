"""Client helpers: slugs, alias resolution, similar names, client-file checks.

The index is ``accounts.md`` (a table: Account | Slug | Aliases | File); each
client has ``<clients>/<slug>.md`` (see CONTRACTS.md 4.2). Read-only: writing
client notes is the skill's job, this module only looks things up. Stdlib only.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from pathlib import Path, PurePosixPath

from . import EXIT_OK, SecError, emit, load_context
from . import pending as P

_ROW = re.compile(r"^\|(.+)\|\s*$")
_LOG_ITEM = re.compile(r"^- \d{4}-\d{2}-\d{2}: ")


def _fold(text: str) -> str:
    """Case- and accent-insensitive comparison key."""
    nfkd = unicodedata.normalize("NFKD", text)
    return re.sub(r"\s+", " ", "".join(c for c in nfkd if not unicodedata.combining(c))).strip().casefold()


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _fold(name)).strip("-")
    return slug


def _cells(line: str):
    m = _ROW.match(line.strip())
    return [c.strip() for c in m.group(1).split("|")] if m else None


def parse_accounts(text: str):
    """Rows of the index table: [{"name", "slug", "aliases", "file"}]."""
    rows = []
    for line in text.splitlines():
        cells = _cells(line)
        if not cells or len(cells) < 4 or set(cells[0]) <= set("-: ") or cells[0].lower() == "account":
            continue
        aliases = [a.strip() for a in cells[2].split(",") if a.strip()]
        rows.append({"name": cells[0], "slug": cells[1], "aliases": aliases, "file": cells[3]})
    return rows


def _keys(row):
    return {_fold(row["name"]), _fold(row["slug"]), *(_fold(a) for a in row["aliases"])}


def find_all(name: str, accounts_text: str):
    """Every index row whose name, slug or alias equals ``name`` (folded)."""
    want = _fold(name)
    return [r for r in parse_accounts(accounts_text) if want in _keys(r)]


def find(name: str, accounts_text: str):
    """The single matching row; None if there is none or the name is ambiguous."""
    rows = find_all(name, accounts_text)
    return rows[0] if len(rows) == 1 else None


def safe_path(file: str, clients_dir: str = "knowledge/clients") -> str:
    """The index path, if it stays inside the clients dir (no ``..``, not absolute)."""
    p = PurePosixPath(file)
    base = PurePosixPath(clients_dir)
    if p.is_absolute() or ".." in p.parts or not p.parts[: len(base.parts)] == base.parts:
        raise SecError("invalid-path", "client file path in the index is outside the clients folder")
    return file


def resolve(name: str, accounts_text: str, clients_dir: str = "knowledge/clients") -> dict:
    """``{"slug", "name", "path", "exists"}``; ``exists`` = listed in the index.

    An unknown name gets the slug and path it would have, with ``exists`` False.
    Raises ``invalid-name`` (name without letters or digits), ``ambiguous-client``
    (an alias shared by 2+ accounts) or ``invalid-path`` (index path escapes the folder).
    """
    if not slugify(name):
        raise SecError("invalid-name", "client name has no letters or digits")
    rows = find_all(name, accounts_text)
    if len(rows) > 1:
        raise SecError("ambiguous-client", "name matches more than one account",
                       candidates=[r["name"] for r in rows])
    if rows:
        row = rows[0]
        return {"slug": row["slug"], "name": row["name"],
                "path": safe_path(row["file"], clients_dir), "exists": True}
    slug = slugify(name)
    return {"slug": slug, "name": name.strip(), "path": f"{clients_dir}/{slug}.md", "exists": False}


def candidates(name: str, accounts_text: str, cutoff: float = 0.75):
    """Similar existing accounts for a name that did not resolve ("Acmee" -> Acme)."""
    want = _fold(name)
    if len(want) < 3:
        return []
    scored = []
    for row in parse_accounts(accounts_text):
        best = max(difflib.SequenceMatcher(None, want, k).ratio() for k in _keys(row))
        if want and any(want in k or k in want for k in _keys(row) if len(k) >= 3):
            best = max(best, cutoff)
        if best >= cutoff:
            scored.append((best, row))
    scored.sort(key=lambda t: (-t[0], t[1]["name"]))
    return [{"name": r["name"], "slug": r["slug"], "path": r["file"]} for _, r in scored]


def _section(text: str, title: str):
    lines, out, inside = text.splitlines(), [], False
    for line in lines:
        if line.startswith("## "):
            inside = line[3:].strip() == title
            continue
        if inside:
            out.append(line)
    return out if any(l.startswith("## ") and l[3:].strip() == title for l in lines) else None


def log_head(text: str, n: int = 5):
    """Newest ``n`` Log lines (the Log is newest first)."""
    return [l for l in (_section(text, "Log") or []) if _LOG_ITEM.match(l)][:n]


def check_client(text: str):
    """Problems in a client file; empty list = valid (CONTRACTS 4.2)."""
    probs = []
    lines = text.splitlines()
    if not lines or not re.match(r"^# \S", lines[0]):
        probs.append("missing '# <Name>' title on the first line")
    if not any(l.startswith("Aliases:") for l in lines):
        probs.append("missing 'Aliases:' line")
    people = _section(text, "People")
    if people is None:
        probs.append("missing '## People' section")
    else:
        rows = [c for c in map(_cells, people) if c]
        if not rows:
            probs.append("'## People' has no table")
        elif any(len(r) != 4 for r in rows):
            probs.append("'## People' table must have 4 columns")
    if _section(text, "Log") is None:
        probs.append("missing '## Log' section")
    return probs


def _cmd_client(args) -> int:
    ctx = load_context(args.data)
    acc_path = ctx.path("accounts")
    accounts = P.read_exact(acc_path) if acc_path.exists() else ""
    clients_rel = ctx.config["paths"]["clients"]
    if not slugify(args.name):
        raise SecError("invalid-name", "client name has no letters or digits")
    rows = find_all(args.name, accounts)
    if len(rows) != 1:  # unknown, or an alias shared by several accounts
        emit({"client": None, "candidates": ([{"name": r["name"], "slug": r["slug"], "path": r["file"]}
                                              for r in rows] or candidates(args.name, accounts))})
        return EXIT_OK
    info = resolve(args.name, accounts, clients_rel)
    path = Path(ctx.data_dir / info["path"])
    info["exists"] = path.is_file()
    text = P.read_exact(path) if info["exists"] else ""
    pend = ctx.path("pending")
    doc = P.parse(P.read_exact(pend) if pend.exists() else "", ctx.config)
    keys = _keys(rows[0])
    mine = [i.to_json() for i in doc.items
            if not i.struck and not i.done and _fold(i.account) in keys]
    emit({"client": info, "pending": mine, "log_head": log_head(text)})
    return EXIT_OK


def register(subparsers) -> None:
    p = subparsers.add_parser("client", help="what is known about a client")
    p.add_argument("name")
    p.set_defaults(func=_cmd_client)
