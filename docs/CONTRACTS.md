# Contracts: modules, owners, interfaces, formats

Owner of this file: tech lead. Change it only through the tech lead (send the proposed diff).
Source of truth for behaviour: `docs/architecture.md` Part A (A0–A11) and `docs/prd.md` (`AC-x.y`), which move into this repo in T19.
Until then, the specs are in the data folder; read **Part A only**.

## 0. Ground rules (all roles)

- **Synthetic data only.** Use Acme, Globex, Fulano, Ana Exemplo, `UEXAMPLE01`, `DEXAMPLE01`, partner key `parceiro`, and e-mails under `example.com`. Never copy a value from a real data folder.
- Python ≥ 3.11, **stdlib only** at runtime. `pytest` is the only dev dependency.
- Code identifiers, docstrings, commit messages and `SKILL.md` are in English. User-facing text (install prompts, hook messages shown to the person) follows `user.language` (default `pt-BR`). Keep it in a small `{"pt-BR": ..., "en": ...}` dict in the module that prints it.
- Every git operation on the data folder uses `git -C <data_dir>`, never the cwd.
- Touch only the files your task owns (§2). If you need a change in someone else's file, send the owner (or the TL) the diff.

## 1. CLI architecture (decided in T1)

`skill/scripts/sec.py` is a dispatcher. It imports every `skill/scripts/seclib/<name>.py` (skipping `_private` modules) that defines:

```python
def register(subparsers) -> None:
    p = subparsers.add_parser("counts", help="...")
    p.add_argument(...)
    p.set_defaults(func=_cmd_counts)   # func(args) -> int exit code

def _cmd_counts(args) -> int:
    ctx = seclib.load_context(args.data)   # resolves the data folder + config
    seclib.emit({...})                     # JSON on stdout
    return seclib.EXIT_OK
```

- **Adding a command never touches `sec.py`.** Two modules registering the same name makes `sec.py` fail at start-up (tested).
- The global option `--data DIR` comes before the subcommand: `sec.py --data /x counts`. It beats every rule in A2.
- **Output:** machine-readable JSON on stdout, one document per call (`seclib.emit`). The skill (the model) turns JSON into user text in `user.language`. Exceptions: `leakcheck` and the git hooks print `path:line: rule` lines for people, and `diff-last` may print a raw diff in a `"diff"` JSON field.
- **Errors:** raise `seclib.SecError(code, message, exit_code=..., **details)`. `sec.py` prints `{"error": code, "message": ..., "details": {...}}` on **stderr** and exits with `exit_code`. `code` is stable kebab-case (the skill branches on it). `message` is short English.
- **Exit codes:** `0` OK · `1` ran but found problems (`check`, `leakcheck`, `config check`, `--check`) · `2` usage/config/environment error, nothing written.
- Library functions take explicit arguments (`data_dir: Path`, `cfg: dict`, file text) and return plain data. They are unit-tested without a subprocess. CLI wrappers stay thin.
- **Alternatives considered:** (a) one big `sec.py` with all commands, rejected because 4 devs would edit the same file; (b) entry points via `pyproject`, rejected because the skill runs `python3 ${CLAUDE_SKILL_DIR}/scripts/sec.py` with no install step; (c) human text output, rejected because the model is the consumer and must branch on structure; i18n stays in the skill.

## 2. File ownership

| Owner | Task | Files |
|---|---|---|
| tech-lead | T1, T19 | `pyproject.toml`, `.gitignore`, `skill/scripts/sec.py`, `skill/scripts/seclib/__init__.py`, `tests/conftest.py`, `tests/test_dispatcher.py`, `docs/CONTRACTS.md`; later `docs/prd.md`, `docs/architecture.md`, `docs/todo.md` |
| qa | T2, T18, T20 | `docs/spikes.md`, `tests/test_adversarial_*.py`, `tests/acceptance/**` |
| skill-dev | T3 | `tests/fixtures/**`, `templates/pendencias.md`, `templates/client.md`, `templates/accounts.md` |
| skill-dev | T11, T15 | `skill/SKILL.md` |
| skill-dev | T13 | `seclib/slack.py`, `seclib/state.py`, `tests/test_slack_filter.py`, `tests/test_state.py` |
| skill-dev | T14 | `seclib/gdoc.py`, `tests/test_gdoc_parse.py` |
| skill-dev | T15 | `seclib/printcmd.py`, `tests/test_print.py` |
| platform-dev | T4 | `seclib/config.py`, `templates/sec.toml.example`, `tests/test_config.py` |
| platform-dev | T5 | `seclib/leak.py`, `hooks/leak_guard.py`, `hooks/pre-commit`, `hooks/pre-push`, `tests/test_leak_guard.py` |
| platform-dev | T6 | `hooks/slack_guard.py`, `templates/settings.local.json.tmpl`, `.claude/settings.json`, `tests/test_guard.py`, `tests/test_settings.py` |
| platform-dev | T10, T17 | `install.sh`, `templates/gitignore-data`, `tests/test_install.py`, `README.md` |
| core-dev | T7 | `seclib/pending.py`, `tests/test_pendencias.py` |
| core-dev | T8 | `seclib/migrate.py`, `tests/test_migrate.py` |
| core-dev | T9 | `seclib/gitops.py`, `tests/test_gitops.py` |
| core-dev | T12 | `seclib/clients.py`, `tests/test_clients.py` |
| core-dev | T16 | `seclib/upgrade.py`, `tests/test_upgrade.py` |

`seclib/` means `skill/scripts/seclib/`. The `.gitkeep` files in empty dirs can be deleted by whoever adds the first real file there.

## 3. Modules and public interfaces

`ctx` below is a `seclib.Context(data_dir: Path, config: dict, source: str)`, and `ctx.path(key)` gives the absolute path of a `[paths]` key.

### 3.1 `config.py` (platform-dev, T4) — A1, A2
- `resolve_data_dir(override: str | None = None) -> tuple[Path, str]`: order `--data` → `SEC_DATA_DIR` → `CLAUDE_PROJECT_DIR` → `~/.config/sec/path`. The first that exists **and** contains `sec.toml` wins. The second value names the rule. An explicit `--data` never falls through: if it is wrong, that is an error. None found → `SecError("data-dir-not-found")`.
- Refuses a data dir that is inside the code repo (`<repo>/…`, where repo = the dir that holds `skill/`): `SecError("data-dir-inside-repo")` (A3, R2).
- `load_config(data_dir: Path) -> dict`: `tomllib` + defaults (§4.4) + validation. Unknown keys are errors (schema is pinned), so fixtures use only the §4.4 keys. Invalid → `SecError("config-invalid", details={"problems": [...]})`. Schema checked first: `schema` < tool → `SecError("upgrade-required", details={"from", "to"})` (the skill says "run install.sh --update"); `schema` > tool → `SecError("tool-too-old")`. `upgrade` reads `sec.toml` raw via `resolve_data_dir`, never `load_context`.
- `validate(cfg: dict) -> list[str]`: problem list, empty = valid.
- `load_context(override) -> Context`: what `seclib.load_context` calls.
- CLI: `where` → `{"data_dir", "source", "config_path", "repo_dir", "lock": {"status": "ok"|"missing"|"diverged", "path"}}` (the lock check is a stub until T6; then it compares with the template) · `config check` → `{"ok": bool, "problems": [...]}`, exit 1 if problems.

### 3.2 `leak.py` (platform-dev, T5) — A4
- `scan_paths(repo: Path, paths: list[str], personal: list[str]) -> list[Finding]`, `scan_history(repo: Path, personal) -> list[Finding]`, `personal_patterns(ctx | None) -> list[str]` (from `sec.toml` and the client index, built at run time, never stored).
- `--history` scans `git log -p` diffs **and** commit messages, except `Co-authored-by:` trailer lines (they are mandated by the org's commit policy and are not data).
- `Finding = {"path", "line", "rule", "excerpt"}`; `excerpt` is masked, never the full sensitive value (AC-14.7).
- CLI: `leakcheck [--history] [--staged] [--paths ...]` → prints `path:line: rule` per finding, exit 1 if any. `hooks/pre-commit` and `hooks/pre-push` call `hooks/leak_guard.py`, then chain to the global hook (`git config --global core.hooksPath`, if set and not ours).

### 3.3 `pending.py` (core-dev, T7) — format §4.1
- `parse(text: str, cfg: dict) -> Doc`, `render(doc) -> str` with **byte-for-byte round trip**.
- `Item` JSON (also what `list` emits):
  ```json
  {"id": 12, "done": false, "date": "2026-11-20", "origin": "A",
   "account": "Acme", "project": "Data platform", "what": "Send the demo to Fulano",
   "context": "sem prazo", "done_date": null, "pair": null, "source": null,
   "owner": "user", "subsection": "Acme", "line": 14}
  ```
  `owner` is `"user"` or a partner `key`; `project` is `null` when the account field has no `›`.
- CLI: `next-id` → `{"id": N}` · `add --owner user|<key> --origin A|D|S|P --account ... [--project ...] --what ... [--context ...] [--pair N] [--source ...] [--date YYYY-MM-DD]` → `{"item": Item}` · `done N [--date]` / `reopen N` → `{"item": Item}` (1-line diff) · `edit N --field value...` → `{"item": Item, "before": Item}` · `list [--owner] [--client] [--open|--done|--all]` → `{"sections": [{"owner", "title", "items": [Item]}]}` (user first, then partners in config order) · `counts` → `{"open": n, "partner_open": {"<key>": n}, "done": n}` · `check` → `{"ok": bool, "problems": [{"line", "problem"}]}`, exit 1 if not ok.
- Every write refuses when the config/format `schema` is older than the tool's: `SecError("upgrade-required")` (A8 8b).

### 3.4 `migrate.py` (core-dev, T8)
- CLI: `migrate [--seed links-seed.txt] [--dry-run]` → `{"changed": bool, "diff": "...", "counts": {...}}`. A second run is a no-op (`changed: false`).
- `links-seed.txt` (in the data folder): one pair per line, `<id> <id>` after numbering, `#` comments allowed. Synthetic examples only in fixtures.

### 3.5 `gitops.py` (core-dev, T9) — A3
- All calls are `git -C <data_dir>`. Refuses when `data_dir` is inside the code repo.
- CLI: `commit "<sec: message>"` → `{"commit": sha, "files": [...], "pre_commit": sha|null}` (first commits pending hand edits as `chore: manual edits before sec`, so the `sec:` commit holds only the tool's change) · `undo [--force]` → `{"reverted": sha, "subject"}`. **AC-8.5:** if the files touched by the last `sec:` commit have hand edits (uncommitted, or committed after it), `undo` refuses with `SecError("undo-manual-edits", details={"files": [...]})`; the skill warns and asks; after the person says yes it calls `undo --force`, which commits the hand edits as `chore: manual edits before sec` and then reverts. A revert conflict → `SecError("undo-conflict")` with the tree left clean · `diff-last` → `{"commit", "subject", "diff"}` of the last `sec:` commit · `week [--since YYYY-MM-DD]` → `{"since", "until", "commits": [{"sha", "date", "subject"}], "done": [Item], "opened": [Item]}`.
- Commit subjects written by the tool always start with `sec:` (that's how `undo` finds them).

### 3.6 `clients.py` (core-dev, T12)
- `slugify(name) -> str`, `resolve(name, accounts_text) -> {"slug", "name", "path", "exists"}` with alias matching (case and accent insensitive).
- CLI: `client <name>` → `{"client": {...resolve...}, "pending": [Item], "log_head": [str]}`; unknown → `{"client": null, "candidates": [...]}`.

### 3.7 `slack.py` + `state.py` (skill-dev, T13) — A6 pull
- CLI: `slack-filter <file>` → reads the raw `conversations.history` JSON written to `state/tmp/`, **rewrites the file with candidates only**, and prints `{"candidates": [{"ts", "local_time", "text", "has_file_ref", "summarized"}], "counts": {"total", "with_prefix", "ignored"}}`. User, prefix, timezone come from config. Messages without the prefix are counted only, never echoed.
- CLI: `state get` → the state JSON (§4.3) · `state set-pull --last-ts TS --imported TS... --skipped TS...` · `state set-gdoc --version V` · `state clean` → removes `state/tmp/` → `{"removed": [...]}`.

### 3.8 `gdoc.py` (skill-dev, T14) — A6 import
- CLI: `gdoc-parse <file>` → `{"lines": [{"n", "indent", "text", "done", "partial_strike", "partner_fup": key|null, "partner": key|null}]}`. Markers come from `partners[].key`: `fup (<key>)` is tested before `(<key>)`. No `pending_doc.google_doc_id` → the skill says "not configured"; the parser itself does not need it.

### 3.9 `printcmd.py` (skill-dev, T15)
- CLI: `print-latest [--max-age MIN]` → `{"candidates": [{"path", "mtime"}]}` newest first, from `screenshots.dirs` plus the macOS screenshot location · `print-copy <src> --client <slug> --topic <t>` → `{"asset": "<assets>/<slug>-<topic>-<YYYY-MM-DD>.<ext>"}`.

### 3.10 `upgrade.py` (core-dev, T16)
- `TOOL_SCHEMA: int` (current: 1). CLI: `upgrade [--dry-run]` → `{"from": n, "to": m, "diff": "..."}`; commit only through `gitops` with subject `sec: upgrade schema N→M`.

### 3.11 Hooks (platform-dev, T5/T6)
- `hooks/slack_guard.py [--deny-all]`: Claude Code `PreToolUse` hook. Reads the tool call JSON on stdin. Allows only `mcp__slack__slack_read_api_call` with `conversations.history` on `slack.self_dm_channel`. Anything else, unreadable config or bad JSON → deny (fail closed). Uses `config.resolve_data_dir`/`load_config` (import via `sys.path` to `skill/scripts`).

## 4. Data formats (from A1, A6, v2 §4)

### 4.1 Pending line (`pendencias.md`)

```
- [ ] #<id> <YYYY-MM-DD> (<origin>) | <account>[ › <project>] | <what> | <due/context>[ | feito YYYY-MM-DD][ | par #<id>][ | fonte <ref>]
```

- `[ ]` open, `[x]` done. `#<id>`: positive int, unique across the whole file (all sections, done included); `next-id` = max + 1, ids are never reused.
- `origin`: `A` chat · `D` Google Doc · `S` Slack self-DM (with `fonte slack ts=<ts>`, the pull idempotency key) · `P` print.
- The separator is ` | ` (space, pipe, space). The `›` (U+203A) splits account and project. A `—` context means "none".
- Optional trailing fields, in this order: `feito <date>`, `par #<id>`, `fonte <ref>`. Their keywords stay in pt-BR (`feito`, `par`, `fonte`) whatever the language, because they are a file format, not UI.
- **Done never moves a line:** `[x]` + `| feito <date>`, a 1-line diff. Reopen removes both, also 1 line.
- **Pairs (`fup (<key>)`):** two items, one in the user's section and one in the partner's, each with `par #<other>`.
- **Owner = section.** Level-2 headings, titles from config and `user.language`:

  | Section | pt-BR | en |
  |---|---|---|
  | user | `## Minhas (<user.name>)` | `## Mine (<user.name>)` |
  | partner (one per `[[partners]]`, config order) | `## Do <display> (só acompanhar)` | `## From <display> (track only)` |
  | old done items | `## Concluídas` | `## Done` |

  Level-3 headings inside a section are account subsections (`### Acme`). Any other text (file header, notes) is preserved verbatim by the round trip and ignored by the parser.
- A line that starts with `- [` but does not match the grammar is a `check` problem, not a crash.

### 4.2 Client files (`knowledge/clients/<slug>.md`, index `knowledge/accounts.md`)
- `check` validates: a `# <Name>` title, an `Aliases:` line, a `## People` table with 4 columns, a `## Log` section.
- Every write adds a Log line, newest first: `- YYYY-MM-DD: <summary> _(fonte: chat | print <file> | Slack self-DM <dd/mm HH:MM> ts=<ts> | doc <id> v<version>)_`.
- Corrections never delete: edit the line and add `- <date>: correção: <before> → <after>`.
- Templates (T3) define the exact layout; `clients.py` reads only what is listed here.

### 4.3 `state/sec-state.json`

```json
{
  "version": 1,
  "installed_at": "2026-11-24T10:00:00-03:00",
  "slack": {"channel": "DEXAMPLE01", "last_pull_ts": null, "imported_ts": [], "skipped_ts": []},
  "gdoc": {"id": "", "last_version": null, "last_import_at": null}
}
```
- `last_pull_ts` advances only after every candidate is decided, and never past the first blocked (summarized) one.
- `state/tmp/` is git-ignored, rewritten by `slack-filter`, removed by `state clean` at the start of every `/sec` and at the end, on error or on cancel.
- Writes are atomic (write a temp file in the same dir, then `os.replace`).

### 4.4 `sec.toml` (schema 1)

| Key | Type | Required | Default | Rule |
|---|---|---|---|---|
| `schema` | int | yes | — | `== 1` for this tool version |
| `user.name` | str | yes | — | non-empty |
| `user.slack_user` | str | yes | — | `^U[A-Z0-9]{8,11}$` |
| `user.timezone` | str | no | `America/Sao_Paulo` | valid `zoneinfo` name |
| `user.language` | str | no | `pt-BR` | `pt-BR` or `en` |
| `slack.self_dm_channel` | str | yes | — | `^D[A-Z0-9]{8,11}$` |
| `slack.prefix` | str | no | `sec` | non-empty, no spaces; matched as `^\s*<prefix>\s*:` case-insensitive |
| `slack.history_limit` | int | no | `20` | 1–200 |
| `partners[]` | array of tables | no | `[]` | 0..n |
| `partners[].key` | str | yes | — | lowercase, unique, `^[a-z0-9_-]+$` |
| `partners[].display` | str | yes | — | non-empty |
| `partners[].role` | str | no | `""` | free text |
| `pending_doc.google_doc_id` | str | no | `""` | empty = import disabled |
| `paths.pending` | str | no | `pendencias.md` | relative to data dir, no `..` |
| `paths.accounts` | str | no | `knowledge/accounts.md` | idem |
| `paths.clients` | str | no | `knowledge/clients` | idem |
| `paths.assets` | str | no | `knowledge/clients/assets` | idem |
| `paths.state` | str | no | `state` | idem |
| `screenshots.dirs` | list[str] | no | `["~/Desktop", "~/Downloads"]` | `~` expanded |
| `screenshots.max_age_minutes` | int | no | `30` | > 0 |

`load_config` returns a plain dict with every default filled in, so callers never use `.get()` with their own defaults.
The example values (Ana Exemplo, `UEXAMPLE01`, `DEXAMPLE01`, `parceiro`) are the only ones allowed in the repo.

## 5. Tests (`tests/conftest.py`)

- `isolated_env` (autouse): `HOME` = empty tmp dir, `SEC_DATA_DIR`, `CLAUDE_PROJECT_DIR`, `SEC_ALLOW_PUSH`, `XDG_CONFIG_HOME` unset, git author/committer set to `sec-test@example.com`. Tests never see the real `~/.config/sec/path` nor the real global git config.
- `fixtures_dir` → `tests/fixtures` (read-only).
- `data_dir` → writable copy of `tests/fixtures/data/` (the synthetic data folder from T3: `sec.toml`, `pendencias.md`, `knowledge/accounts.md`, `knowledge/clients/{acme,globex}.md`, `state/sec-state.json`).
- `make_git_repo(path=None, initial_commit=True) -> GitRepo` with `.git(...)`, `.write(rel, text)`, `.commit_all(msg)`, `.head()`, `.log_subjects()`.
- `run_sec(*args, env=None, cwd=None, input=None)` → `subprocess.CompletedProcess` of `python sec.py ...`.
- Fixture layout (T3): `tests/fixtures/data/` (one full data folder, 1 partner), `tests/fixtures/variants/` (`sec-0-partners.toml`, `sec-2-partners.toml`, matching `pendencias-*.md`), `tests/fixtures/slack/*.json` (history cases from A7), `tests/fixtures/gdoc/*.md` (exports). Images only as `synthetic-*`.

### 5.1 Rules for tests that need "bad" values (decided at T18 review)
- **The repo must pass its own `leakcheck`.** A test that needs a real-looking Slack ID, a non-example e-mail or a long doc ID builds it at run time (for example `"U0" + "ABCDE1234"`, `"someone@" + "corp" + ".io"`), so no trigger literal sits in a source file. The same applies to `tests/test_leak_guard.py`. There is still no ignore option (A4.5).
- Never use a real company or person domain in tests, not even as a "bad" example. Use `corp.io`, `evil.org` or `gmail`-like generic providers built at run time.
- `slack-filter <file>` refuses any path that, after `resolve()`, is not inside `<data>/<paths.state>/tmp/`, including symlinks and `..`: `SecError("path-outside-tmp")`.
- `add`/`edit` refuse field values that contain a newline, ` | `, or any other control character (U+0000–U+001F except tab, and U+007F) (`SecError("invalid-field")`, exit 2, file unchanged). Escaping is not supported. A NUL cannot be passed in argv, so tests of NUL go through the library function, not the CLI.
- `counts` → `{"open", "partner_open": {key: n}, "done", "struck"}`: `done` counts `[x]` items across all owners; `struck` counts `~~…~~` lines. Items under the done section (`## Concluídas`/`## Done`) have owner `user`.
- **Write flow for every `/sec` that writes:** `sec.py snapshot` (commits hand edits as `chore: manual edits before sec`, returns `{"pre_commit"}`) → the write (`add`, `done`, ...) → `sec.py commit "sec: ..."`. `commit` never snapshots by itself.
- The Slack guard denies with exit 2 **or** a JSON `permissionDecision: "deny"`; tests accept both.
- `hooks/pre-commit` and `hooks/pre-push` find `leak_guard.py` relative to their own location, so `core.hooksPath=hooks` works in a copy of the repo.

## 6. Merge flow

1. Work on your branch in your worktree, small commits, Conventional Commits, the `Co-authored-by:` trailer line given in the run instructions.
2. Rebase on `main` and run the full `pytest` (and `python skill/scripts/sec.py leakcheck` once T5 is on `main`).
3. Send the TL the SHA and what to review. The TL reviews the diff (tests, contracts, the leak rule) and merges with `--no-ff`.
