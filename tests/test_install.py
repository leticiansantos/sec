"""Tests for install.sh. Each test installs a COPY of the repo into a temp dir.

HOME is isolated by conftest, so ~/.config/sec/path and git config never touch
the real machine. No network, no push, no remote.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent

PERSON = ["--name", "Ana Exemplo", "--slack-user", "UEXAMPLE01", "--dm-channel", "DEXAMPLE01",
          "--partner", "parceiro:Fulano:AE", "--language", "en"]


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-co", "--exclude-standard", "-z"],
                         capture_output=True, text=True, check=True).stdout
    return [p for p in out.split("\0") if p and (REPO / p).is_file()]


@pytest.fixture
def layout(tmp_path):
    """tmp/data/sec = copy of the code repo, tmp/data = the data folder (default layout)."""
    data = tmp_path / "data"
    code = data / "sec"
    for rel in tracked_files():
        dest = code / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dest)
    return data, code


def install(code: Path, *args: str, stdin: str = "", env: dict | None = None):
    full = dict(os.environ)
    full["PATH"] = str(Path(sys.executable).parent) + os.pathsep + full["PATH"]
    full.update(env or {})
    return subprocess.run(["bash", str(code / "install.sh"), "--skip-venv", *args],
                          capture_output=True, text=True, input=stdin, env=full)


def snapshot(root: Path, skip=(".git", "sec")) -> dict[str, str]:
    out = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if rel.parts[0] in skip or ".git" in rel.parts:
            continue
        if path.is_symlink():
            out[str(rel)] = "link:" + os.readlink(path)
        elif path.is_file():
            out[str(rel)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def git(path: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def real_install(layout, *extra):
    data, code = layout
    r = install(code, "--skip-tests", "--yes", *PERSON, *extra)
    assert r.returncode == 0, r.stdout + r.stderr
    return r


# ----------------------------------------------------------------- happy path

def test_install_sets_everything_up(layout):
    data, code = layout
    r = real_install(layout)
    assert "Open 'claude'" in r.stdout
    toml = (data / "sec.toml").read_text()
    assert 'name = "Ana Exemplo"' in toml and 'key = "parceiro"' in toml
    pend = (data / "pendencias.md").read_text()
    assert "## Mine (Ana Exemplo)" in pend and "## From Fulano (track only)" in pend
    assert (data / "knowledge" / "accounts.md").is_file()
    assert json.loads((data / "state" / "sec-state.json").read_text())["installed_at"]
    link = data / ".claude" / "skills" / "sec"
    assert link.is_symlink() and os.readlink(link) == "../../sec/skill"   # relative: repo inside data
    assert (link / "scripts" / "sec.py").is_file()
    lock = json.loads((data / ".claude" / "settings.local.json").read_text())
    assert any("slack_guard.py" in json.dumps(e) for e in lock["hooks"]["PreToolUse"])
    assert f"Edit(/{data.resolve()}/sec.toml)" in lock["permissions"]["deny"]
    assert Path(os.environ["HOME"], ".config", "sec", "path").read_text().strip() == str(data.resolve())
    gi = (data / ".gitignore").read_text().splitlines()
    assert "sec/" in gi and ".claude/settings.local.json" in gi
    for h in ("pre-commit", "pre-push"):
        hook = code / ".git" / "hooks" / h
        assert hook.is_symlink() and os.access(hook, os.X_OK)
    prepush = data / ".git" / "hooks" / "pre-push"
    assert os.access(prepush, os.X_OK)
    assert subprocess.run([str(prepush)], capture_output=True).returncode == 1
    assert git(data, "remote") == "" and git(code, "remote") == ""
    assert git(data, "status", "--porcelain") == ""
    assert git(data, "branch", "--format=%(refname:short)") == "main"       # selftest branch gone
    assert git(data, "log", "--format=%s") == "chore: install sec"          # selftest left no commits


def test_second_run_changes_nothing(layout):
    data, code = layout
    real_install(layout)
    before = (snapshot(data), git(data, "rev-parse", "HEAD"), git(data, "log", "--format=%H"),
              snapshot(code / ".git" / "hooks"))
    r = install(code, "--skip-tests", "--yes", *PERSON)
    assert r.returncode == 0, r.stdout + r.stderr
    after = (snapshot(data), git(data, "rev-parse", "HEAD"), git(data, "log", "--format=%H"),
             snapshot(code / ".git" / "hooks"))
    assert before == after
    assert git(data, "status", "--porcelain") == ""


def test_check_passes_after_install_and_writes_nothing(layout):
    data, code = layout
    real_install(layout)
    before = snapshot(data)
    r = install(code, "--check")
    assert r.returncode == 0, r.stdout
    assert r.stdout.count("ok ") >= 7 and "FAIL" not in r.stdout
    assert snapshot(data) == before


def test_demo_installs_synthetic_data_and_writes_a_missing_pointer(tmp_path):
    data = tmp_path / "demo"
    code = tmp_path / "code"
    for rel in tracked_files():
        dest = code / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dest)
    r = install(code, "--demo", "--data", str(data), "--skip-tests")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Ana Exemplo" in (data / "sec.toml").read_text()
    assert Path(os.environ["HOME"], ".config", "sec", "path").read_text().strip() == str(data.resolve())
    assert "ponta a ponta ok" in r.stdout        # seeded files count as new: the selftest runs
    assert os.readlink(data / ".claude" / "skills" / "sec") == str((code / "skill").resolve())
    again = install(code, "--demo", "--data", str(data), "--skip-tests")
    assert again.returncode == 0, again.stdout + again.stderr
    assert git(data, "status", "--porcelain") == ""
    assert install(code, "--demo", "--check", "--data", str(data)).returncode == 0


def test_demo_refuses_a_non_empty_folder(tmp_path):
    data = tmp_path / "demo"
    data.mkdir()
    (data / "something.txt").write_text("x")
    code = tmp_path / "code"
    for rel in tracked_files():
        (code / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, code / rel)
    r = install(code, "--demo", "--data", str(data), "--skip-tests")
    assert r.returncode == 2 and (data / "something.txt").read_text() == "x"


# ------------------------------------------------------------------- --check

@pytest.mark.parametrize("breakage,needle", [
    (lambda d, c: (d / ".claude" / "settings.local.json").unlink(), "lock"),
    (lambda d, c: (d / ".claude" / "skills" / "sec").unlink(), "skill link"),
    (lambda d, c: (c / ".git" / "hooks" / "pre-push").unlink(), "hook pre-push"),
    (lambda d, c: (c / "hooks" / "pre-commit").chmod(0o644), "hook pre-commit"),
    (lambda d, c: (d / ".git" / "hooks" / "pre-push").unlink(), "data repo pre-push"),
    (lambda d, c: (d / "sec.toml").write_text("schema = 1\n"), "config"),
    (lambda d, c: git(d, "remote", "add", "origin", "https://example.invalid/x.git"), "remote"),
    (lambda d, c: Path(os.environ["HOME"], ".config", "sec", "path").write_text("/elsewhere\n"), "pointer"),
])
def test_check_reports_each_breakage(layout, breakage, needle):
    data, code = layout
    real_install(layout)
    breakage(data, code)
    r = install(code, "--check")
    assert r.returncode == 1, r.stdout
    assert any(line.startswith("FAIL") and needle in line for line in r.stdout.splitlines()), r.stdout


def test_check_flags_a_neutered_lock(layout):
    data, code = layout
    real_install(layout)
    path = data / ".claude" / "settings.local.json"
    doc = json.loads(path.read_text())
    doc["permissions"]["deny"].remove("mcp__slack__slack_write_api_call")
    path.write_text(json.dumps(doc))
    assert install(code, "--check").returncode == 1


def test_check_without_install_fails_and_creates_nothing(layout):
    data, code = layout
    r = install(code, "--check")
    assert r.returncode == 1 and "FAIL" in r.stdout
    assert not (data / "sec.toml").exists() and not (data / ".git").exists()


# ------------------------------------------------------------------- refusals

def test_refuses_data_folder_inside_repo(layout):
    _, code = layout
    r = install(code, "--yes", *PERSON, "--data", str(code / "mydata"))
    assert r.returncode == 2 and not (code / "mydata").exists()


def test_refuses_a_data_folder_with_a_remote(layout):
    data, code = layout
    real_install(layout)
    git(data, "remote", "add", "origin", "https://example.invalid/x.git")
    r = install(code, "--yes", *PERSON, "--skip-tests")
    assert r.returncode == 2 and "remote" in r.stderr


def test_does_not_overwrite_a_foreign_skill_or_hook(layout):
    data, code = layout
    (data / ".claude" / "skills").mkdir(parents=True)
    (data / ".claude" / "skills" / "sec").mkdir()
    r = install(code, "--skip-tests", "--yes", *PERSON)
    assert r.returncode == 2 and "sec" in r.stderr
    assert (data / ".claude" / "skills" / "sec").is_dir()
    assert not (data / ".claude" / "skills" / "sec").is_symlink()


def test_does_not_overwrite_a_foreign_hook(layout):
    data, code = layout
    subprocess.run(["git", "-C", str(code), "init", "-q", "-b", "main"], check=True)
    hook = code / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho mine\n")
    hook.chmod(0o755)
    r = install(code, "--skip-tests", "--yes", *PERSON)
    assert r.returncode == 2 and hook.read_text() == "#!/bin/sh\necho mine\n"


def test_missing_answers_without_a_terminal_fail(layout):
    data, code = layout
    r = install(code, "--skip-tests")
    assert r.returncode == 2 and not (data / "sec.toml").exists()


def test_invalid_answers_fail_before_writing(layout):
    data, code = layout
    r = install(code, "--skip-tests", "--name", "Ana", "--slack-user", "bad", "--dm-channel", "DEXAMPLE01")
    assert r.returncode == 2 and not (data / "sec.toml").exists()


def test_unknown_option_and_help(layout):
    _, code = layout
    assert install(code, "--nope").returncode == 2
    r = install(code, "--help")
    assert r.returncode == 0 and "--check" in r.stdout


# ----------------------------------------------------------- existing data

def test_existing_pending_file_is_left_alone_when_not_adopted(layout):
    data, code = layout
    data.mkdir(exist_ok=True)
    legacy = "# Pendências\n\n## Minhas (Ana Exemplo)\n\n- [ ] call Fulano about the demo\n"
    (data / "pendencias.md").write_text(legacy)
    r = install(code, "--skip-tests", "--yes", "--no-adopt", *PERSON)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (data / "pendencias.md").read_text() == legacy


def test_existing_lock_is_merged_only_with_confirmation(layout):
    data, code = layout
    path = data / ".claude" / "settings.local.json"
    path.parent.mkdir(parents=True)
    original = json.dumps({"env": {"A": "1"}, "permissions": {"deny": ["Bash(rm*)"]}})
    path.write_text(original)
    r = install(code, "--skip-tests", *PERSON)             # no --yes, no terminal: declined
    assert r.returncode == 2 and path.read_text() == original
    r = install(code, "--skip-tests", "--yes", *PERSON)
    assert r.returncode == 0, r.stdout + r.stderr
    merged = json.loads(path.read_text())
    assert merged["env"] == {"A": "1"} and merged["permissions"]["deny"][0] == "Bash(rm*)"
    assert "mcp__slack__slack_write_api_call" in merged["permissions"]["deny"]


def test_adopts_a_numbered_legacy_file_when_asked(layout):
    data, code = layout
    data.mkdir(exist_ok=True)
    (data / "pendencias.md").write_text(
        "# Pendências\n\n## Minhas (Ana Exemplo)\n\n### Acme\n\n- [ ] Send the demo\n")
    r = install(code, "--skip-tests", "--yes", "--adopt", "--name", "Ana Exemplo",
                "--slack-user", "UEXAMPLE01", "--dm-channel", "DEXAMPLE01", "--language", "pt-BR")
    assert r.returncode == 0, r.stdout + r.stderr
    text = (data / "pendencias.md").read_text()
    assert "- [ ] #1 " in text and "| Acme | Send the demo |" in text
    assert git(data, "log", "--format=%s").splitlines()[0] == "sec: migração" or \
        "sec: migração" in git(data, "log", "--format=%s")
    assert git(data, "status", "--porcelain") == ""


def test_adopt_passes_legacy_date_and_origin_to_migrate(layout):
    data, code = layout
    data.mkdir(exist_ok=True)
    (data / "pendencias.md").write_text(
        "# Pendências\n\n## Minhas (Ana Exemplo)\n\n### Acme\n\n- [ ] Send the demo\n\n"
        "## Concluídas\n\n- Book the discovery call\n")
    r = install(code, "--skip-tests", "--yes", "--adopt", "--legacy-date", "2026-11-03",
                "--legacy-origin", "D", *PERSON)
    assert r.returncode == 0, r.stdout + r.stderr
    text = (data / "pendencias.md").read_text()
    assert "2026-11-03 (D) | Acme | Send the demo" in text
    assert "(D) |" in text.split("Concluídas")[1]


def test_legacy_flag_needs_a_value(layout):
    data, code = layout
    r = install(code, "--skip-tests", "--yes", "--legacy-date")
    assert r.returncode == 2


def _legacy_with_bad_seed(data: Path) -> None:
    data.mkdir(exist_ok=True)
    (data / "pendencias.md").write_text(
        "# Pendências\n\n## Minhas (Ana Exemplo)\n\n### Acme\n\n- [ ] Send the demo\n")
    (data / "links-seed.txt").write_text("1 99\n")  # unknown id: migrate fails


def test_adopt_failure_stops_install_when_adopt_was_asked(layout):
    data, code = layout
    _legacy_with_bad_seed(data)
    before = (data / "pendencias.md").read_text()
    r = install(code, "--skip-tests", "--yes", "--adopt", *PERSON)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "bad-seed" in r.stderr
    assert (data / "pendencias.md").read_text() == before


def test_adopt_failure_is_shown_not_hidden(layout):
    data, code = layout
    _legacy_with_bad_seed(data)
    before = (data / "pendencias.md").read_text()
    r = install(code, "--skip-tests", "--yes", *PERSON)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "bad-seed" in r.stderr
    assert (data / "pendencias.md").read_text() == before


# ------------------------------------------------------------------ language

def test_messages_follow_the_chosen_language(layout):
    data, code = layout
    r = install(code, "--skip-tests", "--yes", "--name", "Ana Exemplo", "--slack-user", "UEXAMPLE01",
                "--dm-channel", "DEXAMPLE01", "--language", "pt-BR")
    assert r.returncode == 0 and "Pronto. Abra o 'claude'" in r.stdout


def test_shell_syntax():
    assert subprocess.run(["bash", "-n", str(REPO / "install.sh")]).returncode == 0
    shellcheck = shutil.which("shellcheck")
    if shellcheck:
        assert subprocess.run([shellcheck, str(REPO / "install.sh")]).returncode == 0


# ------------------------------------------------------------ scaffold unit

def test_scaffold_titles_follow_config_and_never_overwrite(tmp_path):
    from seclib import config, install, pending

    d = tmp_path / "d"
    d.mkdir()
    config.init_config(d, {"name": "Ana Exemplo", "slack_user": "UEXAMPLE01", "dm_channel": "DEXAMPLE01",
                           "timezone": "America/Sao_Paulo", "language": "pt-BR", "prefix": "sec",
                           "doc_id": "", "partners": []})
    cfg = config.load_config(d)
    assert install.scaffold(d, cfg) == ["pendencias.md", "knowledge/accounts.md", "state/sec-state.json"]
    text = (d / "pendencias.md").read_text()
    assert "## Minhas (Ana Exemplo)" in text and "## Concluídas" in text and "Do <" not in text
    assert pending.parse(text, cfg).check() == []
    (d / "pendencias.md").write_text("mine\n")
    assert install.scaffold(d, cfg) == []
    assert (d / "pendencias.md").read_text() == "mine\n"


# ------------------------------------------------------------------- --update

def data_files(data: Path) -> dict[str, str]:
    """Hashes of the data folder's tracked files (what --update must never touch)."""
    names = git(data, "ls-files").splitlines()
    return {n: hashlib.sha256((data / n).read_bytes()).hexdigest() for n in names}


def test_gitignore_keeps_machine_files_out_of_the_first_commit(layout):
    data, code = layout
    (data / ".team").mkdir(parents=True)
    (data / ".team" / "note.md").write_text("x")
    real_install(layout)
    tracked = git(data, "ls-files").splitlines()
    assert not [t for t in tracked if t.startswith(("sec/", ".team/", ".venv/", ".claude/skills"))]
    assert ".claude/settings.local.json" not in tracked


def test_update_repairs_links_hooks_and_lock_without_touching_data(layout):
    data, code = layout
    real_install(layout)
    before_files, before_log = data_files(data), git(data, "log", "--format=%H")
    (code / ".git" / "hooks" / "pre-commit").unlink()
    link = data / ".claude" / "skills" / "sec"
    link.unlink()
    os.symlink("/nonexistent/old/skill", link)                       # the repo "moved"
    lock = data / ".claude" / "settings.local.json"
    doc = json.loads(lock.read_text())
    doc["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = 'python3 "/old/place/hooks/slack_guard.py" || exit 2'
    lock.write_text(json.dumps(doc))
    assert install(code, "--check").returncode == 1
    r = install(code, "--update", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert install(code, "--check").returncode == 0
    assert data_files(data) == before_files and git(data, "log", "--format=%H") == before_log
    assert git(data, "status", "--porcelain") == ""
    again = install(code, "--update", "--yes")
    assert again.returncode == 0 and "already at version" in again.stdout


def test_update_needs_confirmation_to_change_an_existing_lock(layout):
    data, code = layout
    real_install(layout)
    lock = data / ".claude" / "settings.local.json"
    doc = json.loads(lock.read_text())
    doc["permissions"]["deny"].remove("mcp__slack__slack_write_api_call")
    lock.write_text(json.dumps(doc))
    r = install(code, "--update")                                   # no --yes, no terminal
    assert r.returncode == 2 and json.loads(lock.read_text()) == doc
    assert install(code, "--update", "--yes").returncode == 0
    assert install(code, "--check").returncode == 0


def test_update_refuses_a_real_directory_in_place_of_the_link(layout):
    data, code = layout
    real_install(layout)
    link = data / ".claude" / "skills" / "sec"
    link.unlink()
    link.mkdir()
    assert install(code, "--update", "--yes").returncode == 2 and link.is_dir() and not link.is_symlink()


@pytest.mark.parametrize("schema", [0, 9])
def test_update_stops_on_a_schema_it_cannot_handle(layout, schema):
    data, code = layout
    real_install(layout)
    toml = (data / "sec.toml").read_text().replace("schema = 1", f"schema = {schema}")
    (data / "sec.toml").write_text(toml)
    git(data, "commit", "-qam", "edit schema")
    before = data_files(data)
    r = install(code, "--update", "--yes")
    assert r.returncode == 2 and ("no-migration" in r.stderr or "tool-too-old" in r.stderr), r.stderr
    assert data_files(data) == before


def test_update_without_an_install_and_bad_combinations(layout):
    data, code = layout
    assert install(code, "--update", "--yes").returncode == 2
    assert install(code, "--update", "--check").returncode == 2
    assert install(code, "--update", "--demo").returncode == 2
    assert not (data / "sec.toml").exists()


# ------------------------------------------------------- review fixes (T10)

def test_adopt_commits_hand_edits_separately(layout):
    data, code = layout
    data.mkdir(exist_ok=True)
    (data / "pendencias.md").write_text("# Pendências\n\n## Minhas (Ana Exemplo)\n\n- [ ] Send the demo\n")
    subprocess.run(["git", "-C", str(data), "init", "-q", "-b", "main"], check=True)
    (data / ".gitignore").write_text("sec/\n")
    git(data, "add", "-A")
    git(data, "commit", "-qm", "baseline")
    (data / "knowledge").mkdir()
    (data / "knowledge" / "hand.md").write_text("edited by hand\n")             # uncommitted
    r = install(code, "--skip-tests", "--yes", "--adopt", *PERSON)
    assert r.returncode == 0, r.stdout + r.stderr
    subjects = git(data, "log", "--format=%s").splitlines()
    assert "sec: migração" in subjects and "chore: manual edits before sec" in subjects
    assert "knowledge/hand.md" not in git(data, "show", "--name-only", "--format=", "HEAD")
    assert "hand.md" in git(data, "show", "--name-only", "--format=", "HEAD~1")


def test_existing_gitignore_without_trailing_newline(layout):
    data, code = layout
    data.mkdir(exist_ok=True)
    (data / ".gitignore").write_text("foo")                                    # no newline
    real_install(layout)
    lines = (data / ".gitignore").read_text().splitlines()
    assert "foo" in lines and ".claude/settings.local.json" in lines and "sec/" in lines


def test_check_flags_a_missing_ignore_line_for_the_repo(layout):
    data, code = layout
    real_install(layout)
    gi = data / ".gitignore"
    gi.write_text("\n".join(line for line in gi.read_text().splitlines() if line != "sec/") + "\n")
    r = install(code, "--check")
    assert r.returncode == 1 and "FAIL  code repo is not in the data repo .gitignore" in r.stdout


@pytest.mark.parametrize("state", ["merge", "detached"])
def test_refuses_a_data_repo_mid_merge_or_detached(layout, state):
    data, code = layout
    real_install(layout)
    if state == "merge":
        (data / ".git" / "MERGE_HEAD").write_text(git(data, "rev-parse", "HEAD") + "\n")
    else:
        git(data, "checkout", "-q", "--detach")
    (data / ".gitignore").write_text("only-this\n")                           # would force a commit
    r = install(code, "--skip-tests", "--yes", *PERSON)
    assert r.returncode == 2 and "merge" in r.stderr and "Traceback" not in r.stderr


def test_does_not_replace_a_foreign_hook_link(layout):
    data, code = layout
    subprocess.run(["git", "-C", str(code), "init", "-q", "-b", "main"], check=True)
    hook = code / ".git" / "hooks" / "pre-commit"
    os.symlink("/somewhere/else/hooks/pre-commit", hook)
    r = install(code, "--skip-tests", "--yes", *PERSON)
    assert r.returncode == 2 and os.readlink(hook) == "/somewhere/else/hooks/pre-commit"


def test_remote_is_refused_before_anything_is_written(layout):
    data, code = layout
    data.mkdir(exist_ok=True)
    subprocess.run(["git", "-C", str(data), "init", "-q", "-b", "main"], check=True)
    git(data, "remote", "add", "origin", "https://example.invalid/x.git")
    r = install(code, "--skip-tests", "--yes", *PERSON)
    assert r.returncode == 2
    assert not (data / "sec.toml").exists()
    assert not Path(os.environ["HOME"], ".config", "sec", "path").exists()


def test_pointer_pointing_elsewhere_is_only_changed_with_confirmation(layout, tmp_path):
    data, code = layout
    ptr = Path(os.environ["HOME"], ".config", "sec", "path")
    ptr.parent.mkdir(parents=True)
    ptr.write_text("/other/data\n")
    r = install(code, "--skip-tests", *PERSON, "--no-adopt")
    assert r.returncode == 0 and ptr.read_text() == "/other/data\n"            # no terminal: declined
    r = install(code, "--skip-tests", "--yes", *PERSON)
    assert r.returncode == 0 and ptr.read_text().strip() == str(data.resolve())


def test_tilde_in_data_is_expanded_and_the_repo_check_uses_real_paths(layout, tmp_path):
    data, code = layout
    home = Path(os.environ["HOME"])
    r = install(code, "--skip-tests", "--yes", *PERSON, "--data", "~/mydata")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (home / "mydata" / "sec.toml").is_file() and not (code / "~").exists()
    link = tmp_path / "alias"
    os.symlink(code, link)
    r = install(code, "--skip-tests", "--yes", *PERSON, "--data", str(link / "newdata"))
    assert r.returncode == 2 and not (code / "newdata").exists()


def test_demo_leaves_an_existing_pointer_and_prints_the_export_line(tmp_path):
    ptr = Path(os.environ["HOME"], ".config", "sec", "path")
    ptr.parent.mkdir(parents=True)
    ptr.write_text("/my/real/data\n")
    data, code = tmp_path / "demo", tmp_path / "code"
    for rel in tracked_files():
        (code / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, code / rel)
    r = install(code, "--demo", "--data", str(data), "--skip-tests")
    assert r.returncode == 0, r.stdout + r.stderr
    assert ptr.read_text() == "/my/real/data\n"
    assert f"export SEC_DATA_DIR={data.resolve()}" in r.stdout
    assert "ponta a ponta ok" in r.stdout
    again = install(code, "--demo", "--data", str(data), "--skip-tests")
    assert again.returncode == 0 and ptr.read_text() == "/my/real/data\n"
