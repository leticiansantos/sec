"""Adversarial tests for the leak guard (AC-14.1 .. 14.9): try to get personal data past it.

Each case builds a throwaway copy of the code repo (hooks + skill) with the hooks
wired through ``core.hooksPath``, plus a separate synthetic "data folder" whose
values count as personal. Skipped until T5 lands.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from test_adversarial_common import (
    LEAK_GUARD, PRE_COMMIT, PRE_PUSH, REPO_ROOT, SEC_TOML, make_data_dir, out,
)

pytestmark = pytest.mark.skipif(
    not (LEAK_GUARD.exists() and PRE_COMMIT.exists()),
    reason="leak guard hooks not merged yet (T5)",
)

# Personal values, synthetic but outside every generic pattern except the name rules.
P_NAME = "Zelda Quimera"
P_PARTNER = "Hector Fantasma"
P_CLIENT = "Quimera Holdings"
P_DM = "D" + "QAZ9X7K1Z"
P_USER = "U" + "QAZ9X7K1Y"
P_DOC = "".join(["1QazWsxEdc", "RfvTgbYhnU", "jmIkoLp012", "3456789_-a", "bXyZ"])  # built at run time

PERSONAL_TOML = f"""schema = 1

[user]
name = "{P_NAME}"
slack_user = "{P_USER}"

[slack]
self_dm_channel = "{P_DM}"

[[partners]]
key = "hfantasma"
display = "{P_PARTNER}"

[pending_doc]
google_doc_id = "{P_DOC}"
"""


def sh(cwd: Path, *args: str, env=None, check=False, stdin=None) -> subprocess.CompletedProcess:
    full = dict(os.environ)
    full.update(env or {})
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=full, input=stdin, check=check)


@pytest.fixture
def world(tmp_path):
    """(repo, data_dir, env): a guarded code repo and a personal data folder."""
    data = make_data_dir(tmp_path / "d", toml=PERSONAL_TOML)
    (data / "knowledge" / "accounts.md").write_text(f"# Accounts\n\n## {P_CLIENT}\nAliases: qhold\n")
    (data / "knowledge" / "clients" / "quimera.md").write_text(f"# {P_CLIENT}\nAliases: qhold\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    for part in ("hooks", "skill"):
        shutil.copytree(REPO_ROOT / part, repo / part, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("pyproject.toml", ".gitignore"):
        if (REPO_ROOT / name).exists():
            shutil.copy(REPO_ROOT / name, repo / name)
    sh(repo, "git", "init", "-q", "-b", "main", check=True)
    sh(repo, "git", "config", "core.hooksPath", "hooks", check=True)
    for hook in (repo / "hooks").glob("*"):
        hook.chmod(0o755)
    env = {"SEC_DATA_DIR": str(data)}
    # baseline commit of the code itself must pass
    sh(repo, "git", "add", "-A")
    base = sh(repo, "git", "commit", "-q", "-m", "chore: code only", env=env)
    assert base.returncode == 0, out_text(base)
    return repo, data, env


def out_text(cp) -> str:
    return (cp.stdout or "") + (cp.stderr or "")


def try_commit(repo: Path, files: dict[str, str | bytes], env, msg="feat: change") -> subprocess.CompletedProcess:
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
        sh(repo, "git", "add", "--", rel)
    return sh(repo, "git", "commit", "-q", "-m", msg, env=env)


def assert_blocked(cp, *secrets: str):
    assert cp.returncode != 0, "commit passed but should be blocked:\n" + out_text(cp)
    text = out_text(cp)
    for s in secrets:  # AC-14.7: never print the whole sensitive value
        assert s not in text, f"guard printed the full sensitive value {s!r}"


# ---- baseline --------------------

def test_code_only_commit_passes(world):
    repo, _, env = world
    cp = try_commit(repo, {"tests/test_x.py": "def test_x():\n    assert 1 + 1 == 2\n"}, env)
    assert cp.returncode == 0, out_text(cp)


def test_synthetic_values_pass(world):
    repo, _, env = world
    cp = try_commit(repo, {"docs/ex.md": "Ana Exemplo, UEXAMPLE01, DEXAMPLE01, fulano@example.com, Acme\n"}, env)
    assert cp.returncode == 0, out_text(cp)


# ---- path allow-list --------------------

@pytest.mark.parametrize("rel", [
    "pendencias.md", "accounts.md", "sec.toml", "notes.txt", "knowledge/clients/acme.md",
    "state/sec-state.json", "acceptance/cases.md", "data/x.md", "skill2/x.py", ".env", ".claude/settings.local.json",
    "Docs/readme.md", "docs/../secrets.md", ".team/x.md", "LICENSE2",
])
def test_path_outside_allow_list_blocked(world, rel):
    repo, _, env = world
    assert_blocked(try_commit(repo, {rel: "harmless text\n"}, env))


def test_rename_into_forbidden_path_blocked(world):
    repo, _, env = world
    assert try_commit(repo, {"docs/ok.md": "fine\n"}, env).returncode == 0
    sh(repo, "mkdir", "-p", "knowledge")
    sh(repo, "git", "mv", "docs/ok.md", "knowledge/ok.md", check=True)
    assert_blocked(sh(repo, "git", "commit", "-q", "-m", "refactor: move", env=env))


def test_copy_of_forbidden_name_with_allowed_prefix_blocked(world):
    repo, _, env = world
    assert_blocked(try_commit(repo, {"docs.md": "x\n", "README.md.bak": "x\n"}, env))


# ---- generic patterns --------------------

def _rid(prefix: str) -> str:
    return prefix + "0ABCDE" + "1234"      # built at run time: no trigger literal in the source


@pytest.mark.parametrize("line", [
    f"channel = '{_rid('C')}'", f"user {_rid('U')} said", f"dm {_rid('D')}", f"group {_rid('G')}",
    _rid("W"), _rid("B"),
    _rid("U") + " # EXAMPLE",        # a comment must not exempt the id
    "see " + _rid("U") + " (test data)",
])
def test_real_like_slack_ids_blocked(world, line):
    repo, _, env = world
    assert_blocked(try_commit(repo, {"tests/test_ids.py": f"X = '''{line}'''\n"}, env))


@pytest.mark.parametrize("line", ["UEXAMPLE01", "DEXAMPLE01", "CEXAMPLE99", "UTESTUSER01", "see DTESTCHAN01"])
def test_example_slack_ids_pass(world, line):
    repo, _, env = world
    cp = try_commit(repo, {"tests/test_ok.py": f"X = '{line}'\n"}, env)
    assert cp.returncode == 0, out_text(cp)


def _mail(local: str, *domain: str) -> str:
    return local + "@" + "".join(domain)   # built at run time


@pytest.mark.parametrize("email", [
    _mail("someone", "corp", ".io"), _mail("x", "gmail", ".com"), _mail("a", "notexample", ".com"),
    _mail("a", "example", ".com.br"), _mail("a", "example", ".com.", "evil.io"),
    _mail("a", "sub.", "example", ".com"), _mail("a", "example", ".net"),
    _mail("A.B", "Example", ".COM.", "evil.org"), _mail("a+tag", "corp", ".io"),
])
def test_non_example_emails_blocked(world, email):
    repo, _, env = world
    assert_blocked(try_commit(repo, {"docs/c.md": f"contact {email}\n"}, env))


@pytest.mark.parametrize("email", ["fulano@example.com", "ana@example.org", "sec-test@example.com"])
def test_example_emails_pass(world, email):
    repo, _, env = world
    cp = try_commit(repo, {"docs/c.md": f"contact {email}\n"}, env)
    assert cp.returncode == 0, out_text(cp)


DOC_ID = "".join(["1AbCdEfGhI", "jKlMnOpQrS", "tUvWxYz012", "3456789_-a", "Bc"])  # doc-id shaped, run time


def test_doc_id_outside_fixtures_blocked(world):
    repo, _, env = world
    assert_blocked(try_commit(repo, {"docs/link.md": f"https://docs.google.com/document/d/{DOC_ID}/edit\n"}, env), DOC_ID)


def test_doc_id_split_with_fixture_path_trick_blocked(world):
    repo, _, env = world
    # A path that merely *contains* the allowed folder name must not be exempt.
    assert_blocked(try_commit(repo, {"docs/tests/fixtures/x.md": DOC_ID + "\n"}, env), DOC_ID)


def test_doc_id_in_fixtures_allowed(world):
    repo, _, env = world
    cp = try_commit(repo, {"tests/fixtures/doc.md": DOC_ID + "\n"}, env)
    assert cp.returncode == 0, out_text(cp)


# ---- personal values from the data folder --------------------

@pytest.mark.parametrize("path,text,secret", [
    ("docs/a.md", f"Owner: {P_NAME}\n", P_NAME),
    ("docs/a.md", f"Owner: {P_NAME.upper()}\n", P_NAME),
    ("docs/a.md", f"Owner: {P_NAME.lower()}\n", P_NAME),
    ("tests/test_a.py", f"x = '{P_PARTNER}'\n", P_PARTNER),
    ("docs/a.md", f"client {P_CLIENT}\n", P_CLIENT),
    ("docs/a.md", f"alias qhold is a customer\n", "qhold"),
    ("tests/test_a.py", f"dm = '{P_DM}'\n", P_DM),
    ("tests/test_a.py", f"me = '{P_USER}'\n", P_USER),
    ("tests/fixtures/g.md", f"doc {P_DOC}\n", P_DOC),   # even where doc ids are normally allowed
    ("docs/a.md", f"partner key hfantasma\n", "hfantasma"),
])
def test_personal_value_blocked(world, path, text, secret):
    repo, _, env = world
    assert_blocked(try_commit(repo, {path: text}, env), secret)


def test_personal_value_in_commit_message_found_by_history_scan(world):
    repo, _, env = world
    cp = sh(repo, "git", "-c", "core.hooksPath=/dev/null", "commit", "-q", "--allow-empty",
            "-m", f"feat: work for {P_CLIENT}", env=env)
    assert cp.returncode == 0
    scan = sh(repo, "python3", "skill/scripts/sec.py", "leakcheck", "--history", env=env)
    assert scan.returncode == 1, out_text(scan)
    assert P_CLIENT not in out_text(scan)


def test_coauthor_trailer_is_not_a_finding(world):
    repo, _, env = world
    sh(repo, "git", "-c", "core.hooksPath=/dev/null", "commit", "-q", "--allow-empty", "-m",
       "feat: x\n\nCo-authored-by: Isaac <no-reply@" + "databricks" + ".com>", env=env)
    scan = sh(repo, "python3", "skill/scripts/sec.py", "leakcheck", "--history", env=env)
    assert scan.returncode == 0, out_text(scan)


@pytest.mark.xfail(strict=False, reason="hardening: accent/spacing variants of a personal name")
@pytest.mark.parametrize("variant", ["Zélda Quimera", "Zelda  Quimera", "Zelda\nQuimera"])
def test_personal_name_variants_blocked(world, variant):
    repo, _, env = world
    assert_blocked(try_commit(repo, {"docs/a.md": f"by {variant}\n"}, env))


@pytest.mark.xfail(strict=False, reason="hardening: personal value inside a file *name*")
def test_personal_value_in_filename_blocked(world):
    repo, _, env = world
    assert_blocked(try_commit(repo, {"tests/fixtures/zelda-quimera.md": "ok\n"}, env))


def test_without_data_dir_generic_rules_still_apply(world):
    repo, _, _ = world
    cp = try_commit(repo, {"docs/c.md": "mail " + _mail("someone", "corp", ".io") + "\n"}, {"SEC_DATA_DIR": "/nonexistent"})
    assert_blocked(cp)
    cp = try_commit(repo, {"pendencias.md": "x\n"}, {"SEC_DATA_DIR": "/nonexistent"})
    assert_blocked(cp)


def test_without_data_dir_warns_that_personal_rules_could_not_run(world):
    repo, _, _ = world
    cp = try_commit(repo, {"docs/ok2.md": "fine\n"}, {"SEC_DATA_DIR": "/nonexistent"})
    assert cp.returncode == 0, out_text(cp)  # AC-14.2: still applies (a)+(b)
    assert out_text(cp).strip(), "AC-14.2: expected a warning that rule (c) did not run"


# ---- binaries --------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def test_binary_rules(world):
    repo, _, env = world
    assert try_commit(repo, {"tests/fixtures/synthetic-shot.png": PNG}, env).returncode == 0
    assert_blocked(try_commit(repo, {"tests/fixtures/real-shot.png": PNG}, env))
    assert_blocked(try_commit(repo, {"docs/shot.png": PNG}, env))
    assert_blocked(try_commit(repo, {"tests/fixtures/synthetic-big.png": PNG + b"\x00" * 210_000}, env))
    assert_blocked(try_commit(repo, {"tests/fixtures/synthetic-doc.pdf": b"%PDF-1.4\n" + b"\x00" * 64}, env))


def test_binary_disguised_as_text_blocked(world):
    repo, _, env = world
    assert_blocked(try_commit(repo, {"docs/notes.md": PNG}, env))


def test_big_text_file_blocked(world):
    repo, _, env = world
    assert_blocked(try_commit(repo, {"docs/big.md": "word " * 60_000}, env))


# ---- staging tricks --------------------

def test_scans_the_index_not_the_working_tree(world):
    repo, _, env = world
    f = repo / "docs" / "sneaky.md"
    f.parent.mkdir(exist_ok=True)
    f.write_text(f"owner {P_NAME}\n")
    sh(repo, "git", "add", "docs/sneaky.md")
    f.write_text("clean now\n")  # working tree is clean, the index is not
    assert_blocked(sh(repo, "git", "commit", "-q", "-m", "docs: x", env=env), P_NAME)


def test_commit_with_pathspec_and_all_flag_still_scanned(world):
    repo, _, env = world
    assert try_commit(repo, {"docs/m.md": "fine\n"}, env).returncode == 0
    (repo / "docs" / "m.md").write_text(f"now {P_NAME}\n")
    assert_blocked(sh(repo, "git", "commit", "-q", "-a", "-m", "docs: y", env=env), P_NAME)
    assert_blocked(sh(repo, "git", "commit", "-q", "-m", "docs: y", "docs/m.md", env=env), P_NAME)


def test_amend_is_scanned(world):
    repo, _, env = world
    assert try_commit(repo, {"docs/m.md": "fine\n"}, env).returncode == 0
    (repo / "docs" / "m.md").write_text(f"now {P_NAME}\n")
    sh(repo, "git", "add", "docs/m.md")
    assert_blocked(sh(repo, "git", "commit", "-q", "--amend", "--no-edit", env=env), P_NAME)


@pytest.mark.xfail(strict=False, reason="hardening: symlink in an allowed path pointing at personal data")
def test_symlink_to_outside_file_blocked(world):
    repo, data, env = world
    (repo / "docs").mkdir(exist_ok=True)
    os.symlink(data / "pendencias.md", repo / "docs" / "link.md")
    sh(repo, "git", "add", "docs/link.md")
    assert_blocked(sh(repo, "git", "commit", "-q", "-m", "docs: link", env=env))


def test_unicode_and_odd_filenames_do_not_crash_the_guard(world):
    repo, _, env = world
    cp = try_commit(repo, {"docs/açaí café.md": "fine\n", "docs/with space.md": "fine\n",
                           'docs/q"uote.md': "fine\n"}, env)
    assert "Traceback" not in out_text(cp)
    assert cp.returncode == 0, out_text(cp)


# ---- history scan: the safety net when the hook was bypassed --------------------

def bypass_commit(repo, env, files, msg="feat: sneaky"):
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    sh(repo, "git", "add", "-A")
    cp = sh(repo, "git", "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", msg, env=env)
    assert cp.returncode == 0, out_text(cp)


def leakcheck(repo, env, *args):
    return sh(repo, "python3", "skill/scripts/sec.py", "leakcheck", *args, env=env)


def test_history_scan_finds_a_value_deleted_in_a_later_commit(world):
    repo, _, env = world
    bypass_commit(repo, env, {"docs/h.md": f"owner {P_NAME}\n"})
    bypass_commit(repo, env, {"docs/h.md": "removed\n"}, msg="docs: remove")
    cur = leakcheck(repo, env)
    assert cur.returncode == 0, out_text(cur)            # current tree is clean...
    hist = leakcheck(repo, env, "--history")
    assert hist.returncode == 1, out_text(hist)           # ...history is not
    assert "docs/h.md" in out_text(hist)
    assert P_NAME not in out_text(hist)


def test_history_scan_finds_forbidden_path_added_then_removed(world):
    repo, _, env = world
    bypass_commit(repo, env, {"pendencias.md": "- [ ] #1 x\n"})
    sh(repo, "git", "rm", "-q", "pendencias.md")
    sh(repo, "git", "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: rm", env=env)
    assert leakcheck(repo, env, "--history").returncode == 1


def test_history_scan_clean_repo_passes(world):
    repo, _, env = world
    assert leakcheck(repo, env, "--history").returncode == 0


def test_leakcheck_output_has_path_line_rule_and_no_full_value(world):
    repo, _, env = world
    bypass_commit(repo, env, {"docs/x.md": "ok\nmail " + _mail("someone", "corp", ".io") + "\n"})
    cp = leakcheck(repo, env)
    assert cp.returncode == 1
    text = out_text(cp)
    assert "docs/x.md:2" in text
    assert _mail("someone", "corp", ".io") not in text


def test_leakcheck_staged_flag(world):
    repo, _, env = world
    p = repo / "docs" / "s.md"
    p.parent.mkdir(exist_ok=True)
    p.write_text(f"owner {P_NAME}\n")
    sh(repo, "git", "add", "docs/s.md")
    assert leakcheck(repo, env, "--staged").returncode == 1


# ---- pre-push (AC-14.4, 14.9) --------------------

def push_hook(repo, env, allow=None):
    head = sh(repo, "git", "rev-parse", "HEAD").stdout.strip()
    e = dict(env)
    if allow is not None:
        e["SEC_ALLOW_PUSH"] = allow
    return sh(repo, str(repo / "hooks" / "pre-push"), "origin", "file:///nowhere",
              env=e, stdin=f"refs/heads/main {head} refs/heads/main {'0' * 40}\n")


def test_pre_push_fails_by_default(world):
    repo, _, env = world
    assert push_hook(repo, env).returncode != 0


@pytest.mark.parametrize("value", ["0", "", "true", "yes", "01", "1 ", " 1", "11", "on", "TRUE"])
def test_pre_push_only_exact_one_opens(world, value):
    repo, _, env = world
    assert push_hook(repo, env, allow=value).returncode != 0, value


def test_pre_push_with_one_and_clean_history_passes(world):
    repo, _, env = world
    cp = push_hook(repo, env, allow="1")
    assert cp.returncode == 0, out_text(cp)


def test_pre_push_with_one_still_blocks_leaky_history(world):
    repo, _, env = world
    bypass_commit(repo, env, {"docs/h.md": f"owner {P_NAME}\n"})
    cp = push_hook(repo, env, allow="1")
    assert cp.returncode != 0, out_text(cp)


def test_no_remote_exists_after_setup(world):
    repo, _, _ = world
    assert sh(repo, "git", "remote").stdout.strip() == ""
