# Contracts v2: SQLite storage

Owner of this file: tech lead. Change it only through the tech lead (send the proposed diff).
v1 (Markdown storage) is in git history (`git show 6d67eac:docs/CONTRACTS.md`). Everything in v1 that this file does not change still holds; the sections below say where v2 differs.
Design record (why, alternatives, spike): [`architecture.md`](architecture.md) A12.

## 0. Ground rules (all roles)

- **Synthetic data only.** Use Acme, Globex, Fulano, Ana Exemplo, `UEXAMPLE01`, `DEXAMPLE01`, partner key `parceiro`, and e-mails under `example.com`. Never copy a value from a real data folder. The real data folder is never written by this run; experiments use a copy in `/tmp`.
- Python ≥ 3.11, **stdlib only** (`sqlite3`, `json`, `hashlib`). `pytest` is the only dev dependency. Use only SQLite features present in 3.37+ (JSON1 is built in; do not rely on `STRICT` tables or `RETURNING`-only flows that older system SQLite lacks).
- Code identifiers, docstrings, commit messages and `SKILL.md` are in English. User-facing text follows `user.language`.
- Every git operation on the data folder uses `git -C <data_dir>`.
- Touch only the files your task owns (§2). Need a change in someone else's file? Send the owner (or the TL) the diff.

## 1. CLI architecture (unchanged from v1)

Dispatcher, `register(subparsers)`, JSON on stdout via `seclib.emit`, `SecError(code, message, exit_code, **details)` on stderr, exit codes `0` / `1` findings / `2` error, nothing written. **Every existing subcommand keeps its name, flags and JSON shape** unless §3 says otherwise. New subcommands register from the module that owns them; `sec.py` stays unchanged except for what T6 needs.

## 2. File ownership (run sqlite1)

| Owner | Task | Files |
|---|---|---|
| tech-lead | T1, T11, T12 | `docs/CONTRACTS.md`, `docs/architecture.md`; merges into `main` |
| core-dev | T2 | `seclib/db.py`, `tests/test_db.py` |
| core-dev | T3 | `seclib/pending.py`, `seclib/state.py`, `tests/test_pending*.py`, `tests/test_state*.py` |
| core-dev | T4 | `seclib/clients.py`, `tests/test_clients.py` |
| core-dev | T5 | `seclib/gitops.py`, `seclib/migrate.py`, `seclib/upgrade.py`, `tests/test_gitops.py`, `tests/test_migrate.py`, `tests/test_upgrade.py` |
| skill-dev | T6 | `skill/scripts/sec.py`, `seclib/__init__.py`, `seclib/kb.py`, `tests/test_dispatcher.py`, `tests/test_kb.py` |
| skill-dev | T7 | `seclib/gdoc.py`, `seclib/slack.py`, `seclib/printcmd.py`, `tests/test_gdoc_parse.py`, `tests/test_slack_filter.py`, `tests/test_print.py` |
| skill-dev | T8 | `skill/SKILL.md`, `README.md`, `tests/acceptance/**` |
| platform-dev | T9 | `install.sh`, `templates/**`, `seclib/install.py`, `seclib/lock.py`, `seclib/config.py`, `tests/test_install.py`, `tests/test_config.py`, `tests/test_settings.py` |
| platform-dev | T10 | `seclib/leak.py`, `hooks/**`, `tests/test_leak_guard.py`, `tests/test_adversarial_*.py`, `tests/test_guard.py`, `tests/fixtures/**`, `tests/conftest.py` |

`seclib/` means `skill/scripts/seclib/`. `config.py` and `tests/test_upgrade.py`, `test_slack_filter.py`, `test_print.py`, `test_config.py`, `test_settings.py` were not in tasks.md; this table assigns them.

## 3. Modules and public interfaces (v2)

### 3.1 `db.py` (core-dev, T2): the only module that opens `sec.db`

Constants: `DB_NAME = "sec.db"`, `SQL_NAME = "sec.sql"` (both at the data-folder root, not configurable), `DB_SCHEMA = 2`, `SCHEMA_SQL: str` (§4.1, verbatim), `TABLES: tuple[str, ...]` (dump order, §4.1 order).

```python
def connect(data_dir: Path, *, write: bool = False) -> sqlite3.Connection
def write(data_dir: Path) -> ContextManager[sqlite3.Connection]   # the only way to change data
def dump(conn) -> str                                             # §4.2, deterministic
def load(sql_text: str, target: Path | None = None) -> sqlite3.Connection  # None = :memory:
def status(data_dir: Path) -> dict                                # §4.3
def sync(data_dir: Path) -> dict                                  # snapshot's db step, §4.3
def rebuild(data_dir: Path) -> None                               # sec.db from sec.sql (atomic)
def init(data_dir: Path) -> bool                                  # empty schema db + sec.sql; False if they exist
def literal(value) -> str                                         # SQL literal used by dump
```

- `connect` runs the sync rules of §4.3 first. Read mode (`write=False`) **never writes a file**: if `sec.db` is missing or stale it loads `sec.sql` into `:memory:` and returns that. `write=True` rebuilds `sec.db` from `sec.sql` when only `sec.sql` changed, and raises `snapshot-required` when the db has edits that are not in `sec.sql` yet (§4.3).
- No `sec.sql` and no `sec.db` → `SecError("db-missing", "run install.sh")` (exit 2). Schema checks: `PRAGMA user_version` < `DB_SCHEMA` → `upgrade-required`; > → `tool-too-old` (same codes and details as `config.py`).
- `with db.write(data_dir) as conn:` = `connect(write=True)`, `BEGIN IMMEDIATE`, the caller's changes, then **inside the same transaction** `dump(conn)` → write `sec.sql` atomically (temp file in the data dir + `os.replace`) → update `_sync` → `COMMIT`. On any exception before `os.replace`: rollback, `sec.sql` untouched. An exception after `os.replace` (in `_sync` update or `COMMIT`) is treated like a crash: the write is kept, because the next `connect` rebuilds from `sec.sql`; the exception still propagates. Crash after `os.replace` but before `COMMIT` leaves `sec.sql` ahead of the db; the next `connect` rebuilds from it, so no write is lost.
- The read-only open uses `Path.resolve().as_uri() + "?mode=ro"` (paths may contain `#`, `?`, `%`). Only `SQLITE_NOTADB`/`SQLITE_CORRUPT` count as "db missing, rebuild from sec.sql"; busy/locked is re-raised as `db-busy` (exit 2) and any other error is `db-unreadable`. Never delete `sec.db` on a transient error.
- `rebuild` writes a temp db and `os.replace`s it over `sec.db` (delete only `-journal`/`-wal`/`-shm` first), so readers never see a missing db. Temp files are named `.sec.db.*` / `.sec.sql.*` and are git-ignored.
- Connection settings: `PRAGMA foreign_keys=ON`, `busy_timeout=5000`, journal mode `DELETE` (no `-wal`/`-shm` files), `isolation_level=None` (explicit transactions).
- CLI (registered by `db.py`): `db status` → §4.3 JSON · `db rebuild` → `{"rebuilt": true, "rows": {table: n}}` (sec.db from sec.sql, refuses with `db-conflict` when the db has unsaved edits unless `--force`).

### 3.2 `pending.py` (core-dev, T3) on table `items`

- Same subcommands, flags and JSON as v1 §3.3: `next-id`, `add`, `done`, `reopen`, `edit`, `list`, `counts`, `check`, plus `activity_since(ctx, since)` for `week`.
- `Item` JSON keeps every key. Changes: **`line` is always `null`** (there are no lines). `subsection` is the stored value. `title` in `list` sections comes from config as before.
- **Order:** `list` returns items by `id` ascending inside each owner section; sections in v1 order (user, then partners in config order). Items with `archived = 1` have owner `user` and appear in the user section, as they did under `## Concluídas`.
- `add`: `subsection` = the account name when some item of the same owner already has `subsection = account` (v1 put the item under `### <account>`); else `NULL`. `next-id` = `max(id)+1` over **all** items (ids never reused, also after a delete by `undo`, because undo restores the previous max).
- `check` validates the rows: duplicate ids are impossible (PK), so it checks pair links both ways, `done` without `done_date`, open with `done_date`, owner not `user` and not a configured partner key, date/done_date format, `PRAGMA integrity_check`, and `db status` not `conflict`. Output shape unchanged: `{"ok", "problems": [{"line": null, "problem": "#12: ..."}]}`.
- Field validation unchanged (v1 §5.1: no control chars, no ` | `), so v2 data can still be shown in the old one-line form.
- Every write goes through `db.write`. The `upgrade-required` check is `db.connect`'s.

### 3.3 `state.py` (core-dev, T3) on table `state`

- Same CLI and JSON: `state get` returns exactly the v1 object (`version`, `installed_at`, `slack`, `gdoc`, plus any extra top-level keys stored). `state set-pull`, `state set-gdoc`, `state clean` unchanged.
- Storage: one row per top-level key, value = canonical JSON (§4.2). Missing rows → defaults from config, as v1 did for a missing file.
- Library: `load_state(conn, cfg) -> dict`, `save_state(conn, data)` (called inside `db.write`). `require_in_tmp`, `clean_tmp`, `tmp_dir` stay file-based (`<paths.state>/tmp/`).

### 3.4 `clients.py` (core-dev, T4): accounts index + client records

Read commands (v1 shape kept, fields added):
- `client <name>` → `{"client": {"slug", "name", "path": null, "exists": true}, "pending": [Item], "log_head": ["- 2026-11-15: ... _(fonte: chat)_", ...], "aliases": [...], "people": {"columns": [...], "rows": [{"id", "cells": [...]}]}, "stack": [{"id", "text"}], "projects": [{"id", "text"}], "sections": [{"pos", "kind", "title", "intro"}], "log": [{"id", "date", "text"}]}`. Unknown or ambiguous → `{"client": null, "candidates": [{"name", "slug", "path": null}]}` (as v1). `log_head` is the newest 5, rendered `- <date>: <text>`. `log` is the full log, newest first.
- `client <name> --md` → `{"client": {...}, "markdown": "<the client rendered as v1 Markdown>"}` (§4.4). Used to read a client as one text and by parity checks.
- `accounts` → `{"accounts": [{"name", "slug", "aliases": [...]}]}` ordered by name (folded).
- `slugify`, `resolve`, `candidates`, alias matching: same rules as v1, over the `clients` table.

Write commands (new; each one is a single `db.write`, adds **no** Log line by itself; the skill adds the Log line with `client-log`, so one capture = several commands then one `commit`):

| Command | JSON |
|---|---|
| `client-new <name> [--alias A]...` | `{"client": {...}}`; creates the default sections of §4.4. `client-exists` if the name, slug or an alias already resolves |
| `client-alias <client> --add A` | `{"client": {...}, "aliases": [...]}`; `alias-taken` if A resolves to another client |
| `client-person <client> [--name N] [--role R] [--area A] [--notes T] [--added D] [--cell COL=VAL]...` | `{"person": {"id", "cells"}, "columns": [...]}`. Named flags map to the column whose folded header starts with `name` / `role` / `area` / `notes` / `added`; `--cell` matches a header exactly (folded). A flag with no column → `unknown-column` (details: `columns`). Missing cells are `""`. `--name` (or a cell for column 0) is required |
| `client-add <client> --kind stack\|projects --text T` | `{"entry": {"id", "kind", "text"}}` |
| `client-log <client> --summary S --source SRC [--date D]` | `{"entry": {"id", "kind": "log", "date", "text"}}`; `text` = `S _(fonte: SRC)_`; date defaults to today in `user.timezone` |
| `client-edit <client> --kind people\|stack\|projects\|log --id N (--text T \| --cell COL=VAL...)` | `{"entry": {...}, "before": {...}}` |
| `client-move --kind people\|stack\|projects\|log --id N --to <client>` | `{"entry": {...}, "from": slug, "to": slug}` (the skill logs both sides) |
| `client-section <client> --title T --from FILE` | `{"section": {"pos", "kind": "text", "title"}, "created": bool}`. Body = the file text (UTF-8, ≤ 64 KiB); FILE must be inside `<state>/tmp/` (`state.require_in_tmp`). Replaces the body of an existing `text` section with that title (folded), else appends a new one. A title that names a structured section → `section-is-structured` |

- `<client>` is resolved like `client <name>`. Not found → `unknown-client` (details: `candidates`); ambiguous → `ambiguous-client` (details: `candidates`). Both exit 2, nothing written.
- "Control character" everywhere in v2 (pending, clients, kb titles) also includes the C1 range U+0080–U+009F and U+2028/U+2029, because `str.splitlines()` treats them as line breaks.
- `client-alias --add` adds the alias to the index **and** appends it to the preamble's `Aliases…:` line (never rewrites the existing values); when the preamble has no such line, only the index changes. `client-new` aliases get the same validation as `client-alias` (letters or digits required, folded duplicates refused, no `,`/`;` inside one alias).
- `client-section` bodies may not contain a line starting with `# ` or `## ` (it would read as a new section in `--md`): `invalid-field`. Cells are stripped; `client-edit` refuses empty text like `client-add`; dates are checked with `date.fromisoformat`.
- One-line fields (`name`, alias, cells, `text`, `summary`, `source`, `title`) refuse control characters and newlines: `invalid-field`. ` | ` is allowed in client fields **except** table cells (a cell may not contain `|`: `invalid-field`). Section bodies may hold newlines and tabs, no other control characters.
- `--id` that does not exist under that client and kind → `entry-not-found`.

### 3.5 `gitops.py` (core-dev, T5): git over `sec.sql`

Same subcommands and JSON as v1 §3.5 and §5.1. What changes:
- `snapshot` = `db.sync(data_dir)` (db edits → `sec.sql`; `sec.sql` edits → rebuild db; both → `db-conflict`, nothing committed) **then** the v1 behaviour (commit any dirty tracked or untracked non-ignored file as `chore: manual edits before sec`). Output `{"pre_commit": sha|null, "db": "<status before sync>"}`.
- `commit "sec: ..."` stages with `git add -A` as v1 (so `sec.sql`, `sec.toml` on upgrade, and new assets) but **never stages `sec.db*` or `.sec.*` temp files**, even when `.gitignore` lacks them (`snapshot` too). How is an implementation choice; it must also work after `migrate` has `git rm`ed sources (staged deletions), which `test_commit_after_migrate_git_rm_stages_deletions_and_sec_sql` covers. It refuses with `snapshot-required` when `db.status` is `db-changed`, `conflict` or `missing-sql`. It never snapshots by itself and has no `--pre-snapshot` flag.
- `undo [--force]`: hand-edit detection of v1. **Any** db drift (`db-changed`, `conflict`, `missing-sql`) refuses with `undo-manual-edits` (files include `sec.sql`) whatever files the target commit touched, because the rebuild after the revert would overwrite the db. `--force` snapshots first. If `--force` committed the chore and the revert then conflicts, the chore stays (v1 AC-8.5) and the error says so. Undo commits are recognised by the exact subject `sec: undo <subject>` plus a `Reverts <sha>` line in the body, not by prefix. `--force` runs `snapshot` first. After `git revert`, it calls `db.rebuild` when `sec.sql` exists and **deletes `sec.db` when the revert removed `sec.sql`** (undo of the migration commit). Output adds `"db": "rebuilt" | "removed"`.
- `diff-last` and `week` unchanged; `week`'s `done`/`opened` come from `pending.activity_since` (db). The diff is a diff of `sec.sql`, one row per line (§4.2), so a `done` is a one-line change.

### 3.6 `migrate.py` + `upgrade.py` (core-dev, T5): md → SQLite

- `migrate.import_markdown(data_dir, cfg, *, today, pairs, legacy_date, legacy_origin) -> (conn, report)`: reads the v1 files, numbers legacy pending lines in memory with the v1 rules (`migrate_text`), parses everything into a `:memory:` db with `SCHEMA_SQL`. Pure: writes nothing. `report = {"items", "clients", "people", "stack", "projects", "log", "sections_text", "kb_docs", "state_keys", "notes", "converted", "skipped", "headings_rewritten", "sources": [relpaths read]}`.
- **What is imported (all of it, §4.5):** `paths.pending`, `paths.accounts`, every `*.md` under `paths.clients` (non-recursive, `_*.md` excluded), every other `*.md` under `knowledge/` (recursive, excluding `paths.assets`) as `kb_docs`, `<paths.state>/sec-state.json` as `state` rows. Files in `assets/` stay as files.
- **Losslessness gate (must pass or nothing is written):** for each client file, `clients.render_md(conn, slug)` must equal the source text after normalization N (strip trailing whitespace per line, collapse runs of blank lines into one, drop leading/trailing blank lines). For `pendencias.md`, every source item line must reproduce from its row with `Item.format()` (struck lines wrapped in `~~`), and every non-item, non-heading, non-blank line must land in `meta['pending.notes']`. For every kb doc, `body` is byte-identical. Failure → `SecError("migrate-lossy", details={"files": [relpath], "first_diff": "<10 lines>"})`, exit 1.
- **Gate additions (review of M2, all `migrate-lossy` unless said):**
  - `knowledge/accounts.md`: when its first table header is exactly `Account | Slug | Aliases | File` (folded), every row must have 4 cells and every other non-blank line goes to `meta['accounts.preamble']`; a row with another cell count is lossy (`details.files` may name `accounts index`). **When the header is anything else** (real files use other columns), the whole file is imported verbatim as `kb_docs` row `knowledge/accounts.md`, `clients` rows come from the client files only, and `report["accounts_index"] = "kb"` (else `"table"`). Index aliases: `—` = none; split on `,` and `;`.
  - **Name-only clients from a non-template index (T15, decided by the user 2026-11-25).** When `accounts_index = "kb"`, also read the **first markdown table** of `knowledge/accounts.md` (the kb doc stays byte-identical; nothing else changes in it). For each data row (skip the header and the `|---|` row), take the first cell, strip surrounding whitespace and markdown emphasis/link syntax (`**x**`, `*x*`, `` `x` ``, `[x](url)` → `x`); that is the **name**. Then, in row order:
    1. No letters or digits, or `—`/`-` → skip, count in `report["index_skipped"]`.
    2. The folded name equals the folded name, title, slug or any alias of a client already imported (client files first) → **link**: add the index name as an alias of that client when it is not already one (folded); count `index_linked`.
    3. Else `slug = clients.slugify(name)`. If that slug is already taken (an earlier row or a client file with a different name), link to it as in 2. Else insert `clients(slug, name, aliases='[]', title=NULL, preamble='')` with no sections; count `index_added`.
    Other cells of the row are ignored (they remain in the kb doc). `report` gains `index_added`, `index_linked`, `index_skipped`. Leak patterns pick these names up through the `clients` table.
  - A client with `title = NULL` (name-only): `client <name>` returns it with `exists: true`, empty people/stack/projects/sections/log, and its pending items; `--md` renders just `# <name>`. `client-add`, `client-person`, `client-log` on a client that has **no** section of that kind (and no `text` section with that kind's title) **append** the default section of §4.4 (`People` with columns Name/Role/Area/Notes, `Stack`, `Projects`, `Log`) and set `title = name` and preamble `Aliases: …` (or `Aliases: —`) if `title` was NULL. `client-new` on a name-only client → `client-exists` (use the write commands instead).
  - `pendencias.md`: every line that starts with `- [` / `~~- [` after optional indentation must become an item, whether or not legacy lines exist (`doc.check()` always runs); a broken item line refuses the import (`migrate-check-failed`, details: `problems`), never a note. Lines inside `<!-- … -->` are notes, never items.
  - Lines are split on `\n` only (after normalising `\r\n` for the gate); never `str.splitlines()`, so U+2028, NEL, FF, VT stay inside their line.
  - Normalisation N collapses runs of blank lines to **one**; it never drops a single blank line. A blank line ends a People table; anything after it in the section is not table rows (the section falls back to `text` if that breaks the grammar).
  - A source file that `git check-ignore` reports as ignored → `SecError("migrate-ignored-source", details={"files"})`, exit 1 (like the other migrate refusals), nothing written (deleting it would lose it for good). Untracked non-ignored sources are committed by the `chore:` snapshot first, as today.
- **Upgrade/migrate atomicity:** the `sec:` commit is inside the rollback. If `gitops.commit` fails, restore every deleted source (from the in-memory text), remove `sec.sql`/`sec.db`, restore `sec.toml`, unstage (`git reset -q -- <paths>`), and re-raise. The folder is then exactly as before the command.
- **`migrate` never deletes rows.** It refuses with `db-exists` when **any** table except `state` has rows (not only items/clients).
- Stored notes are readable: `db meta` → `{"meta": {key: value}}` (registered by `db.py`), so `pending.preamble`, `pending.notes`, `accounts.preamble` are never write-only.
- CLI `migrate [--seed F] [--dry-run] [--date D] [--legacy-date D] [--legacy-origin X]` (v1 flags kept; used by install's adopt flow on a fresh install): imports, writes `sec.sql` + `sec.db`, then `git rm`s the imported source files (not commits; install commits `sec: migração`). JSON: v1 keys `{"changed", "diff", "counts", "converted", "skipped", "headings_rewritten"}` plus `"imported": report`, `"removed": [relpaths]`. `diff` is a stat (`"sec.sql: +N lines; removed: <k> files"`), not the full dump. Refuses with `db-exists` when `sec.db`/`sec.sql` already hold rows in any table except `state` (a second run is a no-op only when there are no md sources: `changed: false`). Seed errors as v1.
- `upgrade.py`: `TOOL_SCHEMA = 2`. `MIGRATIONS[1]` = step 1→2. **The step signature changes** to `step(data_dir: Path, read) -> dict[str, str | None]`, where `None` means "delete this file". Step 1→2 returns `{"sec.sql": dump, <each imported source>: None}` using `import_markdown` with defaults (`legacy_*` = today / `A`, seed = `links-seed.txt` if present). `apply` writes `sec.sql`, deletes sources, bumps `schema = 2` in `sec.toml`, runs `db.rebuild`, commits `sec: upgrade schema 1→2` with every touched path (deleted ones included). Rollback on error restores deleted files and removes `sec.sql`/`sec.db`. The step also appends the `sec.db*` / `.sec.*` lines of §3.9 to `<data>/.gitignore` when missing (an existing v1 folder never ran the new `ensure_gitignore`), and `install.sh --update` runs `ensure_gitignore` as well.
- `upgrade --dry-run` JSON: `{"from", "to", "diff", "commit": null, "summary": report}`; for created or deleted files `diff` holds one stat line per file, not the content, so install's preview stays short.
- Undo of `sec: upgrade schema 1→2` (a normal `sec:` commit) brings back the md files and `schema = 1`; `undo` removes `sec.db` (§3.5). The tool then says `upgrade-required` again.

### 3.7 `kb.py` (skill-dev, T6): knowledge documents

| Command | JSON |
|---|---|
| `kb list` | `{"docs": [{"path", "title", "bytes", "lines"}]}` ordered by `path` |
| `kb show <path>` | `{"doc": {"path", "title", "body"}}`; `<path>` may omit `knowledge/` and `.md` (`sources/slack` = `knowledge/sources/slack.md`); unknown → `kb-not-found` (details: `candidates` by path similarity) |
| `kb search <query> [--path PREFIX] [--limit N]` | `{"query", "matches": [{"path", "title", "line", "text"}], "truncated": bool}`; case- and accent-insensitive substring per line (same fold as `clients._fold`); `line` is 1-based in `body`; `text` ≤ 200 chars; default limit 50, max 500 |
| `kb put <path> --from FILE` | `{"doc": {"path", "title", "bytes"}, "created": bool, "diff": "<unified diff of body>"}`; FILE inside `<state>/tmp/`; body UTF-8, ≤ 256 KiB, no control chars but `\n`/`\t` |

- `path` must match `^knowledge/[a-z0-9][a-z0-9._/-]*\.md$` (lowercase, no `..`, no `//`): `invalid-path`. `title` = first `# ` line of the body, else the file stem.
- `kb put` is a write (`db.write`); the skill runs it inside snapshot → write → commit. There is no `kb rm` in v2 (out of scope; the person can delete by hand in `sec.db` and `snapshot`).
- `kb.py` does not touch the client or pending tables.

### 3.8 `slack.py`, `gdoc.py`, `printcmd.py` (skill-dev, T7)

- CLI and JSON unchanged. `slack-filter` reads seen ts from `state.load_state(db.connect(data_dir), cfg)`. `gdoc-parse` and `print-*` do not touch the db. The Print flow stores content with `client-section` / `client-add` / `client-log` (T8 describes it in `SKILL.md`).

### 3.9 `install.sh`, `install.py`, `config.py`, `lock.py`, templates (platform-dev, T9)

- `config.SCHEMA = 2`; import it from `upgrade.TOOL_SCHEMA`'s value by keeping both at 2 (a test asserts `config.SCHEMA == upgrade.TOOL_SCHEMA == db.DB_SCHEMA`). `[paths]` keys stay accepted (`pending`, `accounts`, `clients` are now read only by the md importer; `assets`, `state` still used). `templates/sec.toml.example`: `schema = 2`.
- Fresh install `scaffold`: `db.init(data_dir)` (empty schema, `state` rows from `state.default_state(cfg)` + `installed_at`) instead of copying `pendencias.md` / `accounts.md` / state json. `created` lists `sec.sql`. First commit as v1.
- Adopt flow (fresh install, `pendencias.md` or `knowledge/` already there): `migrate --dry-run` (show the stat and `imported` counts), `snapshot`, `migrate [--legacy-date ...]`, `commit "sec: migração"`.
- `--update`: unchanged flow (`upgrade --dry-run` → confirm → `upgrade`). Shows `summary` counts with the stat diff.
- `templates/gitignore-data` adds `sec.db`, `sec.db-journal`, `sec.db-wal`, `sec.db-shm`, `.sec.db.*`, `.sec.sql.*`. `sec.sql` stays tracked.
- `templates/pendencias.md`, `templates/accounts.md`, `templates/client.md` are deleted (the default client layout lives in `clients.py`, §4.4).
- `templates/settings.local.json.tmpl` adds deny `Edit(/{{DATA_DIR}}/sec.sql)` and `Edit(/{{DATA_DIR}}/sec.db)`. No `Write(...)` rules: an `Edit(...)` rule also denies the Write tool, and `Write(...)` rules are not matched (spike in `tests/test_settings.py`). `sqlite3` reads are not denied (the person and other assistants may query `sec.db`).
- After `upgrade` or `migrate`, `install.sh` greps `<data>/CLAUDE.md` and `<data>/CLAUDE.local.md` (read-only) for the removed paths (`pendencias.md`, `knowledge/`) and prints a warning with the lines found and the replacement (`sec.py kb show <path>`, `sec.py client <name> --md`, `sec.py list --all`). It never edits those files.
- `scaffold` on a folder whose `sec.toml` has an older schema → the script prints "run install.sh --update" (from the `upgrade-required` JSON) and exits 2, never a traceback.
- `selftest` (7b) runs on a throw-away branch as v1 and ends with `db rebuild` so `sec.db` matches the branch you return to.

- **Explicit data dir never falls through (added after the 2026-11-25 incident).** `config.resolve_data_dir`: a **set** `SEC_DATA_DIR` that is not a directory with `sec.toml` raises `data-dir-not-found` (details: `source: "SEC_DATA_DIR"`, `tried`), exactly like a wrong `--data`; it never falls through to `CLAUDE_PROJECT_DIR` or `~/.config/sec/path`. `CLAUDE_PROJECT_DIR` (set by Claude Code, not by the person) keeps falling through. `leak_guard`/`leakcheck` keep their v1 behaviour on `data-dir-not-found` (one warning, generic rules). Tests: wrong `SEC_DATA_DIR` + a valid pointer file → error, pointer not used; empty `SEC_DATA_DIR` (`""`) counts as unset.

### 3.10 `leak.py` + hooks (platform-dev, T10)

- `personal_patterns(ctx)` takes the v1 config values plus, from `db.connect(ctx.data_dir)` (read mode, never writes): `clients.name`, `clients.title`, every alias, and the `Aliases…:` values in `clients.preamble` (same filters as v1). Whenever v1 md sources exist (`paths.accounts`, `paths.clients/*.md`), **also** read them and take the union with the db names, even when a db exists (an empty scaffolded db next to un-adopted md files must not switch protection off). When `kb_docs` has `knowledge/accounts.md`, its first table (first column + any header containing `alias`) is read too. The preamble alias rule is the same regex as migrate (`^\s*Aliases[^:]*:`). An unreadable db → `personal-source-unreadable` (exit 1), as v1.
- `leak.py` blocks any file whose name starts with `sec.db` or `sec.sql` (case-insensitive, e.g. `sec.sql.bak`), and any `*.sqlite*`/`*.db` in the code repo, except `tests/fixtures/**/sec.sql` (synthetic, text, scanned like any file).

## 4. Data formats (v2)

### 4.1 Schema (`db.SCHEMA_SQL`, verbatim; `TABLES` follows this order)

```sql
CREATE TABLE meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
) WITHOUT ROWID;
-- keys: 'pending.preamble' (text before the first '## ' of pendencias.md),
--       'pending.notes' (other non-item lines, each prefixed '<section> / <subsection>: '),
--       'accounts.preamble' (accounts.md text that is not the index table)

CREATE TABLE items (
  id         INTEGER PRIMARY KEY CHECK (id > 0),
  owner      TEXT    NOT NULL,                       -- 'user' or a partner key
  done       INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
  struck     INTEGER NOT NULL DEFAULT 0 CHECK (struck IN (0, 1)),
  archived   INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),  -- was under '## Concluídas'
  date       TEXT    NOT NULL CHECK (date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  origin     TEXT    NOT NULL,
  account    TEXT    NOT NULL,
  project    TEXT,
  what       TEXT    NOT NULL,
  context    TEXT    NOT NULL,                        -- '—' = none
  done_date  TEXT,
  pair       INTEGER,
  source     TEXT,
  subsection TEXT
);

CREATE TABLE clients (
  slug     TEXT PRIMARY KEY CHECK (slug <> '' AND slug NOT GLOB '*[^a-z0-9-]*'),
  name     TEXT NOT NULL,                             -- index name
  aliases  TEXT NOT NULL DEFAULT '[]',                -- canonical JSON array, index order
  title    TEXT,                                      -- '# ' heading of the client file; NULL = index row without a file
  preamble TEXT NOT NULL DEFAULT ''                   -- lines between the title and the first '## ', verbatim
) WITHOUT ROWID;

CREATE TABLE client_sections (
  client  TEXT    NOT NULL REFERENCES clients(slug) ON UPDATE CASCADE ON DELETE CASCADE,
  pos     INTEGER NOT NULL,                           -- order in the file, 1-based
  kind    TEXT    NOT NULL CHECK (kind IN ('people', 'stack', 'projects', 'log', 'text')),
  title   TEXT    NOT NULL,                           -- heading after '## ', as written
  intro   TEXT    NOT NULL DEFAULT '',                -- 'text': the whole body; others: lines before the first row
  columns TEXT,                                       -- 'people' only: canonical JSON array of header cells
  PRIMARY KEY (client, pos)
) WITHOUT ROWID;
CREATE UNIQUE INDEX client_sections_kind ON client_sections(client, kind) WHERE kind <> 'text';

CREATE TABLE people (
  id     INTEGER PRIMARY KEY,
  client TEXT NOT NULL REFERENCES clients(slug) ON UPDATE CASCADE ON DELETE CASCADE,
  cells  TEXT NOT NULL                                -- canonical JSON array aligned with the section's columns
);
CREATE TABLE stack (
  id     INTEGER PRIMARY KEY,
  client TEXT NOT NULL REFERENCES clients(slug) ON UPDATE CASCADE ON DELETE CASCADE,
  text   TEXT NOT NULL                                -- bullet text without '- '; continuation lines kept after '\n'
);
CREATE TABLE projects (
  id     INTEGER PRIMARY KEY,
  client TEXT NOT NULL REFERENCES clients(slug) ON UPDATE CASCADE ON DELETE CASCADE,
  text   TEXT NOT NULL
);
CREATE TABLE log (
  id     INTEGER PRIMARY KEY,                         -- display order: id DESC (newest first)
  client TEXT NOT NULL REFERENCES clients(slug) ON UPDATE CASCADE ON DELETE CASCADE,
  date   TEXT NOT NULL CHECK (date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  text   TEXT NOT NULL                                -- after 'YYYY-MM-DD: ', verbatim (includes '_(fonte: ...)_')
);

CREATE TABLE kb_docs (
  path  TEXT PRIMARY KEY,                             -- 'knowledge/people.md', 'knowledge/sources/slack.md'
  title TEXT NOT NULL,
  body  TEXT NOT NULL                                 -- the whole file text, byte-identical
) WITHOUT ROWID;

CREATE TABLE state (
  key   TEXT PRIMARY KEY,                             -- top-level key of the v1 state JSON
  value TEXT NOT NULL                                 -- canonical JSON
) WITHOUT ROWID;

CREATE TABLE _sync (                                  -- never dumped
  id         INTEGER PRIMARY KEY CHECK (id = 1),
  sql_sha256 TEXT NOT NULL                            -- sha256 of the sec.sql text this db was last synced with
);
```

- `TABLES = ("meta", "items", "clients", "client_sections", "people", "stack", "projects", "log", "kb_docs", "state")`. `PRAGMA user_version = 2`.
- **Row order** in people/stack/projects is `id` ascending; log is `id` descending. New rows get `max(id)+1` of their table, so a write never renumbers other rows (one-line diffs).
- `pair` has no foreign key on purpose (pairs are created in two steps and checked by `check`).
- No `REAL` columns and no timestamps written by the tool except `state` values and dates the person sees, so a dump only changes when data changes.

### 4.2 Dump `sec.sql` (deterministic)

```
-- sec.sql: data of /sec. Generated by sec.py; edit through sec.py, or edit sec.db and run snapshot.
PRAGMA user_version=2;
BEGIN TRANSACTION;
<SCHEMA_SQL, verbatim>
INSERT INTO meta VALUES('pending.preamble','# Pendências
...');
INSERT INTO items VALUES(1,'user',0,0,0,'2026-11-20','A','Acme',NULL,'Send the demo','—',NULL,NULL,NULL,'Acme');
...
COMMIT;
```

1. Header line, `PRAGMA user_version=2;`, `BEGIN TRANSACTION;`, `SCHEMA_SQL` exactly as in `db.py` (not as `sqlite_master` stores it), then rows, then `COMMIT;`. UTF-8, LF line ends, file ends with one `\n`.
2. Tables in `TABLES` order; inside a table `ORDER BY` the primary key (`meta`, `kb_docs`, `state` by `key`/`path` with `COLLATE BINARY`; `client_sections` by `(client, pos)`). `_sync` is never dumped.
3. One `INSERT INTO <table> VALUES(...);` per row, columns in DDL order, no column list, no quotes around the table name.
4. `literal(v)`: `NULL`; integers in decimal; text as `'…'` with `'` doubled. LF and TAB stay raw inside the literal (so multi-line bodies diff line by line). Any other control character (U+0000–U+001F, U+007F) splits the literal: `'a'||char(13)||'b'`. Booleans are stored as 0/1, never Python `True`. SQLite limits expression depth to 1000, so a CRLF file of 500+ lines would make `sec.sql` unloadable: when a literal has more than 64 parts, group them left to right into parenthesized chunks of 64 (`(p1||…||p64)||(p65||…)`), and repeat on the chunks until there are at most 64 at the top level. Deterministic, depth O(64·log₆₄ n). Values the schema does not allow (BLOB, REAL from a hand edit) raise `SecError("db-invalid", details={"table", "rowid"})`, never a traceback.
5. Canonical JSON for `aliases`, `columns`, `cells`, `state.value`: `json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"))`.
6. Properties tested in `test_db.py`: `dump(load(dump(x))) == dump(x)`; same data inserted in a different order → same dump; dump independent of Python/SQLite version (no `iterdump`); a text with every control char, quotes, `||`, `--`, `;` and a newline at the end round-trips.

### 4.3 Sync between `sec.db` and `sec.sql`

`F` = sha256 of the `sec.sql` file, `S` = `_sync.sql_sha256`, `D` = sha256 of `dump(sec.db)`.

| Status (`db status`) | Condition | Read (`connect`) | Write (`connect(write=True)`) | `snapshot` |
|---|---|---|---|---|
| `clean` | `F == S == D` | use sec.db | use sec.db | git part only |
| `missing-db` | no sec.db, sec.sql exists | `:memory:` from sec.sql | rebuild sec.db | rebuild sec.db |
| `sql-changed` | `F != S`, `D == S` (git revert/checkout/pull, hand edit of sec.sql) | `:memory:` from sec.sql | rebuild sec.db | rebuild sec.db |
| `db-changed` | `F == S`, `D != S` (hand edit in sec.db with `sqlite3`) | use sec.db | `snapshot-required` | write dump to sec.sql, then commit `chore: manual edits before sec` |
| `conflict` | `F != S` and `D != S` | use sec.db, `check` reports it | `db-conflict` | `db-conflict` (details: how to resolve: `db rebuild --force` keeps sec.sql, `snapshot --keep-db` keeps the db) |
| `missing-sql` | sec.db exists, no sec.sql | use sec.db | `snapshot-required` | write sec.sql |

`db status` JSON: `{"status", "db": path|null, "sql": path|null, "user_version": n|null, "rows": {table: n}}`. `snapshot --keep-db` is the only extra flag v2 adds to `snapshot`.

### 4.4 Client rendering (`clients.render_md(conn, slug) -> str`)

```
# <title or name>
<preamble>
## <section title>          (each section in pos order, blank line before and after headings)
<intro>
<rows>
```
- `people`: `| c1 | c2 | ... |` header from `columns`, then `|---|---|...|`, then one row per person (`| cell | ... |`).
- `stack` / `projects`: `- <text>` per row (continuation lines as stored).
- `log`: `- <date>: <text>` per row, newest first.
- `text`: `intro` as stored.
- Default layout for `client-new` (replaces `templates/client.md`): preamble `Aliases: <a>, <b>` (or `Aliases: —`), sections `People` (columns `Name`, `Role`, `Area`, `Notes`), `Stack`, `Projects`, `Log`.
- Section kind on import, by the folded title's first word: `people` → people, `log` → log, `projects` → projects; a title containing `stack` → stack; anything else → `text`. A structured section whose body does not fit its grammar (people: optional intro lines, then exactly one table, nothing after; stack/projects: intro, then `- ` bullets with optional indented continuation lines; log: intro, then `- YYYY-MM-DD: ` lines) is imported as `text` with the body verbatim. Repeated kinds after the first are `text`. In `stack`, `projects` and `log` sections, blank lines **between rows** are cosmetic: the gate ignores them (render emits none), so bullets separated by blank lines still import as rows. When a client's section of that kind is a `text` section (it did not fit), `client-add` / `client-log` / `client-person` refuse with `section-is-text` (details: `title`), never create a second section of the same title; the skill then uses `client-section`.

### 4.5 What happens to each v1 file

| v1 file | v2 home | Removed by |
|---|---|---|
| `pendencias.md` | `items`, `meta['pending.preamble']`, `meta['pending.notes']` | upgrade step 1→2 / `migrate` |
| `knowledge/accounts.md` | `clients` (name, slug, aliases), `meta['accounts.preamble']` | same |
| `knowledge/clients/<slug>.md` | `clients` (title, preamble), `client_sections`, `people`, `stack`, `projects`, `log` | same |
| `knowledge/clients/_*.md`, `knowledge/people.md`, `knowledge/sources/*.md`, any other `knowledge/**/*.md` | `kb_docs` (path = relpath) | same |
| `state/sec-state.json` | `state` | same |
| `knowledge/clients/assets/**` | stays a file | — |
| `sec.toml` | stays TOML, `schema = 2` | — |

An index row whose file is missing → `clients` row with `title = NULL`, no sections. A client file not in the index → `clients` row with `name` = title, `aliases` from its `Aliases…:` line (split on `,`/`;`, `—` = none), listed in `report["unindexed"]`.

## 5. Tests (v2 additions to v1 §5)

- Fixture layout after T10: `tests/fixtures/data/` = v2 folder (`sec.toml` with `schema = 2`, `sec.sql`, no md); `tests/fixtures/md-v1/` = the v1 folder that `data/` is today (schema 1, md files, state json). `sec.sql` in fixtures is generated by `migrate.import_markdown` from `md-v1` and reviewed by hand.
- `conftest.py` (T10): `data_dir` = writable copy of `fixtures/data` (sec.db is built on first `connect`); new `md_data_dir` = writable copy of `fixtures/md-v1`. Until T10 lands, core-dev tests build a v2 folder in their own test module with a local helper.
- v1 §5.1 rules all hold (synthetic values, the repo passes its own `leakcheck`, field validation).
- Required adversarial cases (T5/T10): migrate of a client file with a free section, prose inside People, a 5-column table, continuation lines, a Log line without a date, CRLF line ends, a BOM, an empty file → all lossless or `migrate-lossy`, never silent loss; undo of the upgrade commit; undo after a hand `sqlite3` edit (refuses, then `--force`); `sec.sql` edited by `git checkout` of an older commit (reads see the old data, the next write rebuilds first); two writes in one batch → one commit; dump determinism across insert orders.

## 6. Merge flow

1. Work on your branch, small Conventional Commits with the `Co-authored-by:` trailer from the run instructions. Rebase on `main` before asking for review.
2. Full `pytest` green on your branch, and `python skill/scripts/sec.py leakcheck` clean.
3. Send the TL the SHA and what to review. The TL merges with `--no-ff`.
4. **Checkpoint M2.** T3/T4/T5 switch storage while `conftest` and fixtures (T10) still describe v1. These merge as one batch: core-dev's branch and platform-dev's T10 fixture/conftest commit are merged back to back and `main` is green after the pair. Coordinate the fixture swap between you; send the TL both SHAs together.
