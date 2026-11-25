# sec

`/sec` is a small personal assistant for [Claude Code](https://docs.claude.com/en/docs/claude-code). It keeps your to-dos, promises and customer notes in plain Markdown files on your own computer, tracked in git, and answers questions about them.

You talk to it in a Claude Code session. You can also jot a note on your phone in your Slack self-DM, starting with a prefix such as `sec:`, and pull it in later.

This repository holds the **code** only. Your data lives in a separate folder that only you have.

## What it does

- Records a promise or to-do from a chat message, a pasted screenshot, a Slack self-DM note, or a Google Doc list.
- Saves customer facts (people, stack, projects, decisions) in one file per customer.
- Lists what is pending, marks items done or reopens them, and undoes its last change.
- Summarizes one customer or your week.
- Every change is one small git commit in your data folder, so you can see it and revert it.

## What it never does

The assistant reads from other tools but does not act in them. It never sends an e-mail or a Slack message, never creates or changes calendar events, never edits Google Docs or Drive files, never updates a CRM, and never pushes code or data anywhere. This is enforced by [a lock](#how-the-lock-works), not only by instructions to the model.

## Requirements

- macOS or Linux, `bash`, `git`
- Python 3.11 or newer (the tool uses only the standard library; `pytest` is for development)
- Claude Code (`claude`) to use the skill
- Optional: the Slack and Google MCP servers in Claude Code, only for the Slack pull and the Google Doc import

## Install

Put this repo where you want to keep it. The default layout puts it inside your data folder:

```
my-data/               <- data folder (its own git repo, no remote)
├── sec.toml           <- your settings
├── sec.db             <- all your data: pending items, customers, knowledge documents, state (SQLite, git-ignored)
├── sec.sql            <- a text dump of sec.db, rewritten on every change; this is what git tracks
├── state/tmp/         <- scratch files for one command (git-ignored)
├── .claude/           <- the lock and the skill link (git-ignored)
└── sec/               <- this code repo (git-ignored by the data repo)
```

Then:

```sh
git clone <this repo> my-data/sec
my-data/sec/install.sh
```

The script asks a few questions (your name, your Slack user ID, the ID of your self-DM channel, language `pt-BR` or `en`, time zone, optional partners) and then:

1. checks Python, git and `claude`;
2. installs the leak-guard git hooks in this repo, creates `.venv` and runs the tests;
3. writes `sec.toml` in your data folder and remembers the folder in `~/.config/sec/path`;
4. turns the data folder into a git repo with no remote and a `pre-push` hook that always refuses;
5. creates an empty `sec.db` and its `sec.sql` if they are missing (it never overwrites existing data);
6. links the skill into `my-data/.claude/skills/sec`;
7. writes the lock to `my-data/.claude/settings.local.json`;
8. runs a synthetic add, list, done and undo cycle on a throw-away branch to prove it all works.

Run it again at any time: the second run changes nothing and only reports.

If your data folder already has a `pendencias.md` or a `knowledge/` folder, the script offers to import them into `sec.db` (`--adopt` or `--no-adopt` answers for you). The import checks that nothing is lost before it writes, and the Markdown files are removed in the same commit, so `undo` brings them back. If you decline, the files stay exactly as they are and `/sec` does not read them.

Finally, open `claude` **in the data folder** and type `/sec`.

### Options

| Option | Meaning |
|---|---|
| `--data DIR` | data folder (default: the parent of this repo) |
| `--demo` | synthetic data and example values, no questions. Writes `~/.config/sec/path` only if it does not exist yet. Default folder: `$TMPDIR/sec-demo` |
| `--check` | only verify config, hooks, skill link, lock, remotes and pointer; exit 1 if anything differs; writes nothing |
| `--update` | after a `git pull` or after moving the repo, see [Updating](#updating) |
| `--yes` | answer yes to confirmations (needed when there is no terminal) |
| `--adopt`, `--no-adopt` | number an existing `pendencias.md`, or leave it alone |
| `--skip-venv`, `--skip-tests` | do not create `.venv`, or do not run the tests |
| `--name`, `--slack-user`, `--dm-channel`, `--language`, `--timezone`, `--prefix`, `--doc-id`, `--partner KEY:DISPLAY[:ROLE]` | answer the questions without being asked |

To try everything with fake data first: `install.sh --demo --data /tmp/sec-demo`, then open `claude` in `/tmp/sec-demo`.

A Claude session finds the data folder through `~/.config/sec/path`. A demo never replaces that file if it already points to your real folder. In that case the installer prints a line to run first, and you open `claude` in the same terminal:

```sh
export SEC_DATA_DIR=/tmp/sec-demo
```

## Using it

Type `/sec` followed by what you need. The assistant answers in the language set in `sec.toml`.

| You type | What happens |
|---|---|
| `/sec Send the demo to Fulano by Friday` | records a to-do (an absolute date is shown for "Friday") |
| `/sec print` | takes the latest screenshot, files it under the right customer |
| `/sec pull` | reads your Slack self-DM notes that start with the prefix and asks before saving |
| `/sec pendente` (or `pending`) | lists open items, oldest first |
| `/sec feito 12` / `/sec reabre 12` | marks item 12 done / open again |
| `/sec desfaz` | reverts the last change the assistant made |
| `/sec cliente Acme` | shows what is known about a customer |
| `/sec kb sources/slack` (or `kb list`, `kb search <text>`) | shows a knowledge document, lists them, or searches them |
| `/sec importar` | imports a list from your Google Doc, with a preview |
| `/sec semana` | what you did and what changed this week |
| `/sec check` / `/sec where` | validates the data / shows the data folder and the lock status |

## Where your data lives

Everything `/sec` manages is in one SQLite file, `sec.db`, in your data folder: pending items, customers (people, stack, projects, log, free sections), the accounts index, knowledge documents and the pull/import state. Only `sec.toml` stays a text file. There are no Markdown copies.

- **Git tracks `sec.sql`**, not `sec.db`. After every change the tool rewrites `sec.sql` as a plain-text dump with one row per line, so a diff shows exactly what changed (marking an item done is a one-line diff). `sec.db` is git-ignored and can be rebuilt from `sec.sql` at any time (`sec.py db rebuild`).
- **Undo** reverts the last `sec:` commit and rebuilds `sec.db` from it.
- **Hand edits.** Open `sec.db` with any SQLite tool if you want to change something by hand. On the next `/sec` command the tool notices the difference with `sec.sql`, commits it as `chore: manual edits before sec`, and then continues. If you edit `sec.sql` by hand instead, the database is rebuilt from it. If you change both before `/sec` runs, it stops with `db-conflict` and asks you which to keep. The assistant itself never edits either file; it uses `sec.py` commands only.
- **Other assistants that read your old files.** If another tool or `CLAUDE.md` in your data folder reads `knowledge/*.md` or `pendencias.md`, those files are gone after the import. Point it at the commands instead: `sec.py kb show <path>` for a knowledge document (for example `sec.py kb show sources/slack`), `sec.py client <name> --md` for a customer as one Markdown text, `sec.py list --all` for the pending items. Read access with `sqlite3 sec.db` also works. `install.sh` prints the lines in `CLAUDE.md` that still mention the old paths; it never edits them.

## How the lock works

Claude Code reads `<data>/.claude/settings.local.json` for any session started in the data folder or below it. The installer writes two things there, from `templates/settings.local.json.tmpl`:

- **A deny list** for every write tool: Slack writes, Gmail send/draft/label changes, Calendar, Docs, Sheets, Slides, Drive, Tasks, Confluence writes, `git push`, `git remote add` and `set-url`. Anything on a deny list is refused whatever the model "wants".
- **A hook** (`hooks/slack_guard.py`) on every Slack tool. The only call it lets through is reading the history of your own self-DM channel. Any other endpoint, channel, parameter or tool is blocked. If its config is unreadable, the hook blocks everything. The hook command ends in `|| exit 2`, so a crash or a missing Python also blocks.

It also denies the **Edit tool on its own files** (`sec.toml`, `.claude/**`, this repo, `~/.config/sec/`), so a hostile note cannot talk the model into loosening the lock. The assistant changes data only through `sec.py`, which is not affected.

Check it any time with `install.sh --check`, `sec.py lock check`, or `/sec where` (it runs at the start of every `/sec`). If the file was deleted or edited, the status is `missing` or `diverged`, and `install.sh --update` puts it back. A `disableAllHooks` setting in your own Claude settings is also reported.

To add your own deny entries (another MCP server, for example), put them in the same file. `lock apply` and `install.sh --update` keep entries you added; they only add the tool's own.

### Known limits

- The lock covers the tools Claude Code lists. A determined shell command is outside it: `env git push`, `curl`, or `gh` are not recognised by the deny rules. Do not run `/sec` with permissions set to bypass mode.
- A session started outside the data folder (and outside its git root) does not read the lock. Always open `claude` in the data folder.
- Development sessions in this repo use `.claude/settings.json`, which denies the same tools and blocks **all** Slack calls (`--deny-all`).

## The leak guard

Your personal data must never reach this repo. Two git hooks run the guard (`hooks/leak_guard.py`):

- `pre-commit` scans what you are about to commit;
- `pre-push` refuses unless `SEC_ALLOW_PUSH=1` is set for that push, then scans every commit that would leave (diffs and messages).

It rejects files outside the allowed folders, binaries other than `tests/fixtures/synthetic-*` images, files over 200 KB, Slack IDs, e-mails outside `example.com` and `example.org`, long document IDs, and your own values (name, IDs, partners, customer names), which it reads from your data folder at run time and never stores. There is no ignore option; fix the file. Never commit or push with `--no-verify`: it skips this guard and the secret scan, which are the last line of defence before your data leaves your computer. Run it by hand with `python3 skill/scripts/sec.py leakcheck [--history]`.

If git has a global `core.hooksPath` (for example a company-wide hook set), the guard works with it: the global hooks call the repo hooks, or the guard calls them.

When you write tests or docs for this repo, use only made-up values: `Acme`, `Globex`, `Fulano`, `Ana Exemplo`, `UEXAMPLE01`, `DEXAMPLE01`, `parceiro`, `example.com`.

## Updating

```sh
cd my-data/sec && git pull && ./install.sh --update
```

`--update` redoes the hook links, the skill link and the lock (it shows a diff and asks before it changes an existing lock). If the data format is older than the tool's, it shows the change, asks, and commits it as `sec: upgrade schema N→M`, which `/sec desfaz` can revert. It does not touch any other data file. If the data is newer than the code it stops and tells you to update the code.

To move the repo or the data folder, move it and run `install.sh --update --data <folder>`. The data does not depend on where the code lives.

## Configuration

`sec.toml` in the data folder (see `templates/sec.toml.example`). Required: `schema`, `user.name`, `user.slack_user`, `slack.self_dm_channel`. Everything else has a default. `sec.py config check` validates it. Unknown keys are errors.

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

Python 3.11+, standard library only at runtime. `docs/` has the product requirements (`prd.md`), the architecture (`architecture.md`), the module contracts (`CONTRACTS.md`) and the backlog (`todo.md`). Each command is a module in `skill/scripts/seclib/` with a `register(subparsers)` function, so adding one never touches `sec.py`.

## License

MIT, see `LICENSE`.
