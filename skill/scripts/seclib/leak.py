"""Leak guard for the code repo (architecture A4, CONTRACTS §3.2).

Keeps personal data out of the code repository. Rules:

1. Path allow-list: anything outside it fails.
2. Binary files: only ``tests/fixtures/**/synthetic-*`` images; files over
   200 KB fail.
3. Generic patterns: Slack IDs, e-mails outside example.com/.org, long
   Google Doc IDs.
4. The person's own values, built at run time from the resolved data
   folder and never stored: name, Slack IDs, doc id, partners, clients
   (read from ``sec.db``/``sec.sql`` and from any v1 md file still on disk).
5. ``sec.db``, ``sec.sql`` and journals never enter the repo, except a
   synthetic ``tests/fixtures/**/sec.sql``.

A finding never carries a full sensitive value: ``excerpt`` is masked.
There is no ignore option. Anything unexpected raises, which callers treat
as a failure (fail closed).
"""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any

from . import EXIT_FINDINGS, SecError

Finding = dict[str, Any]  # {"path", "line", "rule", "excerpt"}

ALLOWED_DIRS = ("skill", "hooks", "templates", "tests", "docs")
ALLOWED_FILES = frozenset(
    {"README.md", "LICENSE", "install.sh", "pyproject.toml", ".gitignore",
     ".claude/settings.json"}
)
MAX_BYTES = 200 * 1024
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".heic"})
BINARY_EXTS = IMAGE_EXTS | frozenset({".pdf", ".zip", ".gz", ".tar", ".ico", ".xlsx", ".docx",
                                      ".pptx", ".sqlite", ".db"})
MIN_PERSONAL_LEN = 3

_SLACK_ID = re.compile(r"\b[UDCGWB][A-Z0-9]{8,11}\b")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@((?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24})")
_DOC_ID = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{40,}(?![A-Za-z0-9_-])")
_HEX = re.compile(r"^[0-9a-fA-F]+$")
_EXAMPLE_HOSTS = ("example.com", "example.org")
# The repo's own synthetic values (CONTRACTS §0) are allowed in the repo, so
# a demo data folder that uses them must not trip the personal-value rule.
_SYNTHETIC = frozenset({"ana", "exemplo", "fulano", "parceiro", "acme", "globex", "cliente"})
_SYNTHETIC_FILLER = frozenset({"de", "tal", "corp", "inc", "ltd", "sa"})

SKEW_WARNING = ("sec: schema mismatch, personal rules still applied; "
                "run install.sh --update / schema divergente, regras pessoais mantidas")

_skew_warned = False


def warn_skew() -> None:
    """One warning line per process, however many sources are skewed."""
    global _skew_warned
    if not _skew_warned:
        _skew_warned = True
        print(SKEW_WARNING, file=sys.stderr)


NO_DATA_WARNING = ("sec: pasta de dados não encontrada; regras pessoais não executadas / "
                   "data folder not found; personal-value rules skipped")

_PLACEHOLDER = re.compile(r"[<>]")


# ----------------------------------------------------------------- helpers

def mask(value: str) -> str:
    """Show at most two characters and the length: ``ab***(11)``."""
    return "***" if len(value) <= 4 else f"{value[:2]}***({len(value)})"


def _fold(text: str) -> str:
    """Case- and accent-insensitive form used for personal-value matching."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _finding(path: str, line: int, rule: str, value: str) -> Finding:
    return {"path": path, "line": line, "rule": rule, "excerpt": mask(value)}


def path_allowed(rel: str) -> bool:
    p = PurePosixPath(rel)
    if ".." in p.parts or p.is_absolute():
        return False
    return rel in ALLOWED_FILES or (len(p.parts) > 1 and p.parts[0] in ALLOWED_DIRS)


def _is_synthetic_image(rel: str) -> bool:
    p = PurePosixPath(rel)
    return (rel.startswith("tests/fixtures/") and p.name.startswith("synthetic-")
            and p.suffix.lower() in IMAGE_EXTS)


# --------------------------------------------------- personal-value patterns

def _split_list(text: str) -> list[str]:
    return [t.strip() for t in re.split(r"[,;]", text) if t.strip()]


def _table_cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _accounts_names(text: str) -> list[str]:
    """Account names (first column) and aliases from the index table."""
    out: list[str] = []
    alias_col = None
    seen_header = False
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = _table_cells(line)
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if not seen_header:
            seen_header = True
            alias_col = next((i for i, c in enumerate(cells) if "alias" in c.lower()), None)
            continue
        if cells and cells[0]:
            out.append(cells[0])
        if alias_col is not None and alias_col < len(cells):
            out.extend(_split_list(cells[alias_col]))
    return out


_ALIASES_LINE = re.compile(r"^\s*aliases[^:]*:", re.I)   # same rule as migrate's preamble reader


def _client_file_names(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        if line.startswith("# "):
            out.append(line[2:].strip())
        elif _ALIASES_LINE.match(line):
            out.extend(_split_list(line.split(":", 1)[1]))
    return out


def _read_optional(path: Path) -> str | None:
    """File text, or None when the file does not exist. Any other failure
    raises: a source that cannot be read must not silently weaken the rules."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise SecError("personal-source-unreadable",
                       f"cannot read {path.name} for the personal-value rules",
                       exit_code=1, file=path.name) from exc


def _raw_readonly(data_dir: Path) -> sqlite3.Connection:
    """A read-only connection that ignores the schema version (the ``clients``/``kb_docs`` columns used
    here have not changed). Prefers ``sec.db``; else loads ``sec.sql`` into memory. Never writes."""
    from . import db  # noqa: PLC0415

    path = data_dir / db.DB_NAME
    if path.exists():
        return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    mem = sqlite3.connect(":memory:")
    mem.executescript((data_dir / db.SQL_NAME).read_text(encoding="utf-8"))
    return mem


def _db_client_names(data_dir: Path) -> list[str] | None:
    """Client names, titles and aliases from ``sec.db`` / ``sec.sql`` (read mode, never writes).

    ``None`` when the folder has neither file (an un-migrated folder: the caller
    falls back to the md readers). A db that exists but cannot be read raises:
    it must not silently weaken the rules.
    """
    from . import db  # noqa: PLC0415

    if not (data_dir / db.DB_NAME).exists() and not (data_dir / db.SQL_NAME).exists():
        return None
    try:
        try:
            conn = db.connect(data_dir)
        except SecError as err:
            if err.code not in ("upgrade-required", "tool-too-old"):
                raise
            warn_skew()
            conn = _raw_readonly(data_dir)
        try:
            rows = conn.execute("SELECT name, title, aliases, preamble FROM clients").fetchall()
            bodies = [b for (b,) in conn.execute("SELECT body FROM kb_docs WHERE path = 'knowledge/accounts.md'")]
        finally:
            conn.close()
        out: list[str] = []
        for name, title, aliases, preamble in rows:
            out += [name, title or "", *json.loads(aliases)]
            out += _client_file_names(preamble or "")
        for body in bodies:  # a real accounts index is imported verbatim as a kb doc: same rule as v1
            out += _accounts_names(body)
        return out
    except (SecError, sqlite3.Error, ValueError, TypeError, OSError) as exc:
        raise SecError("personal-source-unreadable",
                       "cannot read sec.db/sec.sql for the personal-value rules",
                       exit_code=1, file=db.DB_NAME) from exc


def personal_patterns(ctx) -> list[str]:
    """The person's own values, built from ``ctx`` at call time.

    ``ctx`` is a ``seclib.Context`` or ``None`` (another person who cloned
    the repo has no data folder: only the generic rules apply). Values are
    never written anywhere. Synthetic example values, template placeholders
    and values shorter than 3 characters are dropped.
    """
    if ctx is None:
        return []
    cfg = ctx.config
    raw: list[str] = []
    name = cfg["user"]["name"]
    raw += [name, *(t for t in name.split() if len(t) >= 4)]
    raw += [cfg["user"]["slack_user"], cfg["slack"]["self_dm_channel"],
            cfg["pending_doc"]["google_doc_id"]]
    for p in cfg["partners"]:
        raw += [p["key"], p["display"], *(t for t in p["display"].split() if len(t) >= 4)]
    # Protect from every source that holds client names: the db AND any v1 md file still on disk
    # (an install that was not adopted, a failed migrate, a folder caught mid-install).
    db_names = _db_client_names(ctx.data_dir)
    if db_names is not None:
        raw += db_names
    text = _read_optional(ctx.path("accounts"))
    if text is not None:
        raw += _accounts_names(text)
    clients = ctx.path("clients")
    if clients.is_dir():
        for f in sorted(clients.glob("*.md")):
            text = _read_optional(f)
            if text is not None:
                raw += _client_file_names(text)
    seen: dict[str, str] = {}
    for value in raw:
        value = value.strip()
        folded = _fold(value)
        if (len(value) < MIN_PERSONAL_LEN or _PLACEHOLDER.search(value)
                or "example" in folded or "exemplo" in folded or _is_synthetic(folded)):
            continue
        seen.setdefault(folded, value)
    return list(seen.values())


def _is_synthetic(folded: str) -> bool:
    tokens = folded.split()
    return (bool(tokens) and any(t in _SYNTHETIC for t in tokens)
            and all(t in _SYNTHETIC or t in _SYNTHETIC_FILLER for t in tokens))


def _personal_regex(personal: list[str]) -> re.Pattern[str] | None:
    folded = sorted({_fold(p) for p in personal if p}, key=len, reverse=True)
    if not folded:
        return None
    alt = "|".join(re.escape(f) for f in folded)
    return re.compile(rf"(?<![a-z0-9])(?:{alt})(?![a-z0-9])")


# ---------------------------------------------------------------- scanning

def _display_path(path: str, rx) -> str:
    """Path as printed in a finding.

    A path can itself be the sensitive value (a file named after a client,
    or a file that must not exist in the repo), so such paths are masked.
    """
    if not path_allowed(path):
        top, sep, _ = path.partition("/")
        return f"{top}/***" if sep else mask(path)
    if rx is not None and rx.search(_fold(path)):
        return mask(path)
    return path


def _scan_line(label: str, lineno: int, line: str, rx, *, in_fixtures: bool,
               exempt_personal: bool = False) -> list[Finding]:
    out: list[Finding] = []
    for m in _SLACK_ID.finditer(line):
        v = m.group(0)
        if any(c.isdigit() for c in v) and "EXAMPLE" not in v and "TEST" not in v:
            out.append(_finding(label, lineno, "slack-id", v))
    for m in _EMAIL.finditer(line):
        host = m.group(1).lower()
        if m.group(0).lower() == "git@github.com" or host in _EXAMPLE_HOSTS:
            continue
        out.append(_finding(label, lineno, "email", m.group(0)))
    if not in_fixtures:
        for m in _DOC_ID.finditer(line):
            v = m.group(0)
            if (any(c.isdigit() for c in v) and any(c.isupper() for c in v)
                    and not _HEX.match(v)):
                out.append(_finding(label, lineno, "gdoc-id", v))
    if rx is not None and not exempt_personal:
        for m in rx.finditer(_fold(line)):
            out.append(_finding(label, lineno, "personal-value", m.group(0)))
    return out


def _is_copyright(path: str, line: str) -> bool:
    # The licence names its copyright holder by design.
    return path == "LICENSE" and line.lstrip().lower().startswith("copyright")


def scan_text(path: str, text: str, personal: list[str] | None = None,
              shown: str | None = None) -> list[Finding]:
    """Content rules (3 and 4) on a text file's lines."""
    rx = _personal_regex(personal or [])
    label = shown or path
    in_fixtures = path.startswith("tests/fixtures/")
    out: list[Finding] = []
    # split("\n"), not splitlines(): the latter also splits on \x0b, \x0c, \x1c...
    # and would shift line numbers.
    for i, line in enumerate(text.split("\n"), 1):
        out += _scan_line(label, i, line, rx, in_fixtures=in_fixtures,
                          exempt_personal=_is_copyright(path, line))
    return out


def _is_data_file(path: str) -> bool:
    """sec.db, sec.sql and their journals are the person's data; only synthetic fixtures may hold one."""
    name = PurePosixPath(path).name.lower()
    if not (name.startswith("sec.sql") or name.startswith("sec.db")):    # also sec.sql.bak, sec.db-wal...
        return False
    return not (name == "sec.sql" and path.startswith("tests/fixtures/"))


def _path_findings(path: str, shown: str, rx) -> list[Finding]:
    out: list[Finding] = []
    if not path_allowed(path):
        out.append(_finding(shown, 0, "path-not-allowed", path))
    elif _is_data_file(path):
        out.append(_finding(shown, 0, "data-file-not-allowed", path))
    if rx is not None:
        for m in rx.finditer(_fold(path)):
            out.append(_finding(shown, 0, "personal-value", m.group(0)))
    return out


def scan_blob(path: str, data: bytes, personal: list[str] | None = None) -> list[Finding]:
    """All rules on one file's bytes."""
    rx = _personal_regex(personal or [])
    shown = _display_path(path, rx)
    out = _path_findings(path, shown, rx)
    if len(data) > MAX_BYTES:
        out.append(_finding(shown, 0, "file-too-large", str(len(data))))
    suffix = PurePosixPath(path).suffix.lower()
    if b"\0" in data[:8000] or suffix in BINARY_EXTS:
        if not _is_synthetic_image(path):
            out.append(_finding(shown, 0, "binary-not-allowed", path))
        return out
    return out + scan_text(path, data.decode("utf-8", errors="replace"), personal, shown)


def _git(repo: Path, *args: str) -> bytes:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if proc.returncode != 0:
        raise SecError("git-failed", f"git {args[0]} failed", exit_code=2,
                       stderr=proc.stderr.decode("utf-8", "replace").strip()[:200])
    return proc.stdout


def list_files(repo: Path) -> list[str]:
    """Tracked plus untracked-not-ignored files (what a commit could pick up)."""
    out = _git(repo, "-c", "core.quotepath=false", "ls-files", "-z", "-co", "--exclude-standard")
    return sorted({p for p in out.decode("utf-8", "replace").split("\0") if p})


def staged_files(repo: Path) -> list[str]:
    out = _git(repo, "-c", "core.quotepath=false", "diff", "--cached", "--name-only",
               "--diff-filter=ACMRT", "-z")
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def _index_modes(repo: Path) -> dict[str, str]:
    out = _git(repo, "-c", "core.quotepath=false", "ls-files", "-s", "-z")
    modes: dict[str, str] = {}
    for entry in out.decode("utf-8", "replace").split("\0"):
        meta, _, path = entry.partition("\t")
        if path:
            modes[path] = meta.split(" ", 1)[0]
    return modes


def scan_paths(repo: Path, paths: list[str], personal: list[str] | None = None,
               staged: bool = False) -> list[Finding]:
    """Scan files by repo-relative path: the working tree, or the index with ``staged``."""
    repo = Path(repo)
    rx = _personal_regex(personal or [])
    modes = _index_modes(repo) if staged else {}
    out: list[Finding] = []
    for rel in paths:
        if staged:
            if modes.get(rel) in ("120000", "160000"):   # symlink, submodule
                out.append(_finding(_display_path(rel, rx), 0, "not-a-regular-file", rel))
                continue
            data = _git(repo, "cat-file", "blob", f":{rel}")
        else:
            target = repo / rel
            if target.is_symlink() or not target.is_file():
                if target.exists() or target.is_symlink():
                    out.append(_finding(_display_path(rel, rx), 0, "not-a-regular-file", rel))
                continue
            data = target.read_bytes()
        out += scan_blob(rel, data, personal)
    return out


_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_OCTAL = re.compile(r"[0-7]{3}")
_ESCAPES = {"a": 7, "b": 8, "f": 12, "n": 10, "r": 13, "t": 9, "v": 11, "\\": 92, '"': 34}


def _unquote_c(token: str) -> str | None:
    """Undo git's C-style quoting of a path (``"a/x\\ty"``); None if malformed."""
    if len(token) < 2 or token[0] != '"' or token[-1] != '"':
        return None
    body, out, i = token[1:-1], bytearray(), 0
    while i < len(body):
        c = body[i]
        if c != "\\":
            out += c.encode("utf-8")
            i += 1
        elif body[i + 1:i + 2] in _ESCAPES:
            out.append(_ESCAPES[body[i + 1]])
            i += 2
        elif _OCTAL.fullmatch(body[i + 1:i + 4]):
            out.append(int(body[i + 1:i + 4], 8))
            i += 4
        else:
            return None
    return out.decode("utf-8", "replace")


def parse_diff_header(rest: str) -> str | None:
    """Path of a ``diff --git`` header (``--no-renames``: both sides are the same).

    None when the header cannot be parsed, which callers report as a finding.
    """
    m = re.fullmatch(r"a/(.+) b/\1", rest)
    if m and '"' not in rest:
        return m.group(1)
    m = re.fullmatch(r'("(?:[^"\\]|\\.)*") ("(?:[^"\\]|\\.)*")', rest)
    if not m:
        return None
    a, b = _unquote_c(m.group(1)), _unquote_c(m.group(2))
    if a is None or b is None or not a.startswith("a/") or not b.startswith("b/") \
            or a[2:] != b[2:]:
        return None
    return a[2:]


def _commit_message(repo: Path, sha: str) -> str:
    raw = _git(repo, "cat-file", "commit", sha)
    return raw.partition(b"\n\n")[2].decode("utf-8", "replace")


def scan_range(repo: Path, revs: list[str], personal: list[str] | None = None) -> list[Finding]:
    """Scan diffs and commit messages of the commits selected by ``revs``.

    Added lines only, but every commit (merges against each parent): content
    removed later is still in history. ``Co-authored-by:`` trailer lines in
    messages are skipped (the org's commit policy requires them).
    """
    repo = Path(repo)
    rx = _personal_regex(personal or [])
    shas = _git(repo, "rev-list", "--reverse", *revs).decode("ascii", "replace").split()
    out: list[Finding] = []
    for sha in shas:
        tag = sha[:7]
        for i, line in enumerate(_commit_message(repo, sha).split("\n"), 1):
            if line.lower().startswith("co-authored-by:"):
                continue
            out += _scan_line(f"{tag}:message", i, line, rx, in_fixtures=False)
        patch = _git(repo, "-c", "core.quotepath=false", "show", "-m", "--format=", "-p",
                     "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", sha)
        out += _scan_patch(tag, patch.decode("utf-8", "replace"), rx)
    seen: set[tuple] = set()
    unique = []
    for f in out:
        key = (f["path"], f["line"], f["rule"], f["excerpt"])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def _scan_patch(tag: str, patch: str, rx) -> list[Finding]:
    """Added lines of one commit's ``-U0`` patch.

    Hunk bodies are consumed by the line counts in their ``@@`` header, so an
    added line that looks like a file header (``+++ x``) is still content.
    Anything that does not parse is a finding (fail closed).
    """
    out: list[Finding] = []
    path: str | None = None
    deleted = False
    old_left = new_left = new_line = 0

    def finish() -> None:
        if path is not None and not deleted:
            out.extend(_path_findings(path, f"{tag}:{_display_path(path, rx)}", rx))

    for line in patch.split("\n"):
        if old_left > 0 or new_left > 0:
            if line.startswith("+") and new_left > 0 and path is not None:
                out += _scan_line(f"{tag}:{_display_path(path, rx)}", new_line, line[1:], rx,
                                  in_fixtures=path.startswith("tests/fixtures/"),
                                  exempt_personal=_is_copyright(path, line[1:]))
                new_left -= 1
                new_line += 1
                continue
            if line.startswith("-") and old_left > 0:
                old_left -= 1
                continue
            if line.startswith("\\"):
                continue
            out.append(_finding(f"{tag}:(diff)", 0, "unparseable-diff", "hunk"))
            old_left = new_left = 0
        if line.startswith("diff --git "):
            finish()
            path = parse_diff_header(line[len("diff --git "):])
            deleted = False
            if path is None:
                out.append(_finding(f"{tag}:(diff)", 0, "unparseable-diff", "header"))
            continue
        if path is None:
            continue
        if line.startswith("deleted file mode"):
            deleted = True
        elif line.startswith(("new file mode 120000", "new mode 120000",
                              "new file mode 160000", "new mode 160000")):
            out.append(_finding(f"{tag}:{_display_path(path, rx)}", 0,
                                "not-a-regular-file", path))
        elif line.startswith(("Binary files ", "GIT binary patch")):
            if not deleted and not _is_synthetic_image(path):
                out.append(_finding(f"{tag}:{_display_path(path, rx)}", 0,
                                    "binary-not-allowed", path))
        else:
            h = _HUNK.match(line)
            if h:
                old_left = int(h.group(1)) if h.group(1) is not None else 1
                new_line = int(h.group(2))
                new_left = int(h.group(3)) if h.group(3) is not None else 1
    finish()
    return out


def scan_history(repo: Path, personal: list[str] | None = None) -> list[Finding]:
    """Every commit reachable from any branch or tag."""
    return scan_range(repo, ["--branches", "--tags"], personal)



# --------------------------------------------------------------------- CLI

def load_personal(data_override: str | None = None) -> list[str]:
    """Personal patterns for the resolved data folder.

    No data folder at all (someone else cloned the repo) means generic rules
    only, with one warning line on stderr (AC-14.2). A data folder that exists but cannot be used is an error: running
    with weaker rules than the owner expects would fail open.
    """
    from . import config  # noqa: PLC0415

    try:
        ctx, skew = config.load_context_lenient(data_override)
    except SecError as err:
        if err.code == "data-dir-not-found":
            print(NO_DATA_WARNING, file=sys.stderr)
            return []
        raise
    if skew:
        warn_skew()
    return personal_patterns(ctx)


def format_finding(f: Finding) -> str:
    return f"{f['path']}:{f['line']}: {f['rule']} [{f['excerpt']}]"


def _cmd_leakcheck(args) -> int:
    from . import config  # noqa: PLC0415

    repo = Path(args.repo) if args.repo else config.REPO_DIR
    personal = load_personal(args.data)
    if args.history:
        findings = scan_history(repo, personal)
    elif args.staged:
        findings = scan_paths(repo, staged_files(repo), personal, staged=True)
    else:
        findings = scan_paths(repo, args.paths or list_files(repo), personal)
    for f in findings:
        print(format_finding(f))
    return EXIT_FINDINGS if findings else 0


def register(subparsers) -> None:
    p = subparsers.add_parser("leakcheck", help="scan the code repo for personal data")
    p.add_argument("--history", action="store_true", help="scan every commit (diffs and messages)")
    p.add_argument("--staged", action="store_true", help="scan the index only")
    p.add_argument("--paths", nargs="+", metavar="PATH", help="repo-relative files to scan")
    p.add_argument("--repo", metavar="DIR", help="repo to scan (default: this code repo)")
    p.set_defaults(func=_cmd_leakcheck)
