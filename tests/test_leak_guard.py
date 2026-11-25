"""Tests for the leak guard (seclib.leak, hooks/leak_guard.py, git hook shims).

Every "bad" value is built at run time (CONTRACTS §5.1), so this file
passes the repo's own leakcheck. Synthetic data only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from seclib import config, leak

REPO = Path(__file__).resolve().parent.parent
HOOKS = REPO / "hooks"

SLACK_ID = "U0" + "ABCDE1234"
EMAIL = "someone@" + "corp" + ".io"
DOC_ID = "1" + "aB3x" * 10
PERSON = "Bela" + " Quark"          # runtime-built personal name
CLIENT = "Zorp" + "Industries"
ALIAS = "Zorp" + "ie"
PARTNER = "Tobias" + "Nex"


def rules(findings):
    return sorted({f["rule"] for f in findings})


def _personal_toml() -> str:
    return ('schema = 2\n[user]\nname = "%s"\nslack_user = "%s"\n[slack]\nself_dm_channel = "D0%s"\n'
            '[[partners]]\nkey = "%s"\ndisplay = "%s"\n' % (
                PERSON, SLACK_ID, "QRSTU5678", PARTNER.lower(), PARTNER))


def personal_data(tmp_path: Path):
    """A v2 data folder (sec.sql) holding values that must never reach the repo."""
    from seclib import db

    d = tmp_path / "pdata"
    d.mkdir()
    (d / "sec.toml").write_text(_personal_toml())
    db.init(d)
    with db.write(d) as conn:
        conn.execute("INSERT INTO clients VALUES('zorp',?,?,?,?)",
                     (CLIENT, db.canonical_json([ALIAS, "ZI"]), CLIENT, f"Aliases: {ALIAS}, ZI"))
        conn.execute("INSERT INTO clients VALUES('other',?,'[]',?,?)",
                     ("Other" + "Corp", "Other" + "Corp", "Aliases: Oc"))
    return d


def personal_md_data(tmp_path: Path):
    """The same values as Markdown files, no sec.db/sec.sql yet (a folder caught mid-install)."""
    d = tmp_path / "pdata-md"
    (d / "knowledge" / "clients").mkdir(parents=True)
    (d / "sec.toml").write_text(_personal_toml())
    (d / "knowledge" / "accounts.md").write_text(
        "# Accounts\n\n| Account | Slug | Aliases | File |\n|---|---|---|---|\n"
        f"| {CLIENT} | zorp | {ALIAS}, ZI | zorp.md |\n")
    (d / "knowledge" / "clients" / "other.md").write_text("# Other" + "Corp\n\nAliases: Oc\n")
    return d


# --------------------------------------------------------------- path rules

@pytest.mark.parametrize("path,ok", [
    ("skill/scripts/sec.py", True), ("hooks/pre-commit", True), ("templates/x.md", True),
    ("tests/test_x.py", True), ("docs/a.md", True), ("README.md", True), ("LICENSE", True),
    ("install.sh", True), ("pyproject.toml", True), (".gitignore", True),
    (".claude/settings.json", True),
    ("notes.md", False), ("knowledge/clients/acme.md", False), (".claude/settings.local.json", False),
    ("pendencias.md", False), ("skill", False), ("docs/../x.md", False), ("src/a.py", False),
])
def test_path_allow_list(path, ok):
    assert leak.path_allowed(path) is ok


def test_scan_blob_path_rule():
    f = leak.scan_blob("notes.md", b"hello")
    assert rules(f) == ["path-not-allowed"] and "notes" not in f[0]["path"]
    f = leak.scan_blob("knowledge/clients/x.md", b"hello")
    assert f[0]["path"] == "knowledge/***"
    assert leak.scan_blob("docs/notes.md", b"hello") == []


# ------------------------------------------------------------ binary / size

def test_binary_rules():
    png = b"\x89PNG\r\n\x1a\n\0\0"
    assert leak.scan_blob("tests/fixtures/synthetic-shot.png", png) == []
    assert rules(leak.scan_blob("tests/fixtures/shot.png", png)) == ["binary-not-allowed"]
    assert rules(leak.scan_blob("docs/shot.png", png)) == ["binary-not-allowed"]
    assert rules(leak.scan_blob("docs/data.bin", b"ab\0cd")) == ["binary-not-allowed"]
    # synthetic name but not an image
    assert rules(leak.scan_blob("tests/fixtures/synthetic-x.pdf", b"%PDF")) == ["binary-not-allowed"]


def test_size_limit():
    big = b"a" * (leak.MAX_BYTES + 1)
    assert "file-too-large" in rules(leak.scan_blob("docs/big.txt", big))
    assert leak.scan_blob("docs/ok.txt", b"a" * leak.MAX_BYTES) == []


# ---------------------------------------------------------- generic patterns

def test_slack_ids():
    assert rules(leak.scan_text("docs/a.md", f"id {SLACK_ID} here")) == ["slack-id"]
    for ok in ("UEXAMPLE01", "DEXAMPLE01", "CTEST12345", "PLATFORMS", "CONTRACTS"):
        assert leak.scan_text("docs/a.md", ok) == [], ok


def test_emails():
    assert rules(leak.scan_text("docs/a.md", f"mail {EMAIL}")) == ["email"]
    for ok in ("ana@example.com", "ana@example.org", "git@github.com:x/y.git"):
        assert leak.scan_text("docs/a.md", ok) == [], ok


def test_email_subdomains_of_example_are_not_exempt():
    assert rules(leak.scan_text("docs/a.md", "ana@" + "sub." + "example.com")) == ["email"]


def test_doc_ids():
    assert rules(leak.scan_text("docs/a.md", f"doc {DOC_ID}")) == ["gdoc-id"]
    assert leak.scan_text("tests/fixtures/a.md", f"doc {DOC_ID}") == []
    sha = "a1b2c3d4" * 5
    long_name = "test_pending_add_hostile_what_stays_one_inert_line"
    for ok in (sha, "-" * 50, "a" * 45, "x_" * 25, long_name, long_name + "_2", "a1" * 22):
        assert leak.scan_text("docs/a.md", ok) == [], ok


def test_excerpt_never_has_full_value():
    f = leak.scan_text("docs/a.md", f"{SLACK_ID} {EMAIL} {DOC_ID}")
    blob = json.dumps(f)
    for secret in (SLACK_ID, EMAIL, DOC_ID):
        assert secret not in blob
    assert leak.mask("abc") == "***"
    assert leak.mask(SLACK_ID) == "U0***(11)"


# ------------------------------------------------------------ personal rules

def test_personal_patterns_built_from_data(tmp_path):
    ctx = config.load_context(str(personal_data(tmp_path)))
    got = leak.personal_patterns(ctx)
    lowered = {g.lower() for g in got}
    for v in (PERSON, "Quark", SLACK_ID, PARTNER, CLIENT, ALIAS, "Other" + "Corp"):
        assert v.lower() in lowered, v
    assert "zi" not in lowered and "oc" not in lowered  # shorter than 3 characters


def test_no_data_folder_means_no_personal_patterns():
    assert leak.personal_patterns(None) == []


def test_synthetic_demo_values_are_not_personal(data_dir):
    ctx = config.load_context(str(data_dir))
    got = leak.personal_patterns(ctx)
    assert not any("exemplo" in g.lower() or "acme" in g.lower() for g in got)


def test_personal_match_is_case_accent_and_word_insensitive(tmp_path):
    ctx = config.load_context(str(personal_data(tmp_path)))
    p = leak.personal_patterns(ctx)
    assert rules(leak.scan_text("docs/a.md", f"met {CLIENT.upper()} today", p)) == ["personal-value"]
    assert rules(leak.scan_text("docs/a.md", "met " + CLIENT.replace("o", "ó", 1), p)) == ["personal-value"]
    assert leak.scan_text("docs/a.md", f"met {CLIENT}s", p) == []   # inside a longer word
    assert rules(leak.scan_text("docs/a.md", f"({ALIAS})", p)) == ["personal-value"]


def test_personal_in_path_and_masked(tmp_path):
    ctx = config.load_context(str(personal_data(tmp_path)))
    p = leak.personal_patterns(ctx)
    f = leak.scan_blob(f"docs/{CLIENT.lower()}.md", b"x", p)
    assert rules(f) == ["personal-value"]
    assert CLIENT.lower() not in json.dumps(f)          # the path itself is masked


def test_license_copyright_line_exempt(tmp_path):
    p = [PERSON]
    assert leak.scan_text("LICENSE", f"Copyright (c) 2026 {PERSON}", p) == []
    assert rules(leak.scan_text("LICENSE", f"other {PERSON}", p)) == ["personal-value"]
    assert rules(leak.scan_text("docs/a.md", f"Copyright (c) {PERSON}", p)) == ["personal-value"]


# ------------------------------------------------------------- repo scanning

def test_scan_paths_working_tree_and_staged(make_git_repo):
    repo = make_git_repo()
    repo.write("docs/a.md", "clean\n")
    repo.git("add", "-A")
    repo.write("docs/a.md", f"dirty {EMAIL}\n")        # worktree dirty, index clean
    assert leak.scan_paths(repo.path, ["docs/a.md"], [], staged=True) == []
    f = leak.scan_paths(repo.path, ["docs/a.md"], [])
    assert rules(f) == ["email"] and f[0]["line"] == 1 and f[0]["path"] == "docs/a.md"
    repo.git("add", "-A")
    assert leak.staged_files(repo.path) == ["docs/a.md"]
    assert rules(leak.scan_paths(repo.path, ["docs/a.md"], [], staged=True)) == ["email"]


def test_list_files_includes_untracked_not_ignored(make_git_repo):
    repo = make_git_repo()
    repo.write(".gitignore", "ign.md\n")
    repo.write("docs/new.md", "x")
    repo.write("ign.md", "x")
    assert leak.list_files(repo.path) == [".gitignore", "docs/new.md"]


def test_symlink_is_refused(make_git_repo, tmp_path):
    repo = make_git_repo()
    (tmp_path / "outside.txt").write_text("x")
    os.symlink(tmp_path / "outside.txt", repo.path / "docs-link")
    assert rules(leak.scan_paths(repo.path, ["docs-link"], [])) == ["not-a-regular-file"]


def test_repo_passes_its_own_leakcheck():
    findings = leak.scan_paths(REPO, leak.list_files(REPO), [])
    assert findings == [], [leak.format_finding(f) for f in findings]


# ------------------------------------------------------------------ history

def test_history_finds_removed_content_and_messages(make_git_repo):
    repo = make_git_repo()
    repo.write("docs/a.md", f"one\ntwo {EMAIL}\n")
    first = repo.commit_all("add notes")
    repo.write("docs/a.md", "one\n")
    repo.commit_all(f"remove it\n\nreviewed by {EMAIL}")
    f = leak.scan_history(repo.path, [])
    got = {(x["path"].split(":", 1)[0], x["path"].split(":", 1)[1], x["line"]) for x in f}
    assert (first[:7], "docs/a.md", 2) in got
    assert any(p.endswith("message") for _, p, _ in got)
    assert EMAIL not in json.dumps(f)


def test_history_skips_coauthored_trailer_only(make_git_repo):
    repo = make_git_repo()
    repo.write("docs/a.md", "x\n")
    trailer = "Co-authored-by: Isaac <no-reply@" + "corp" + ".io>"
    repo.commit_all(f"feat: thing\n\nwhy\n\n{trailer}")
    assert leak.scan_history(repo.path, []) == []
    repo.write("docs/a.md", "y\n")
    repo.commit_all(f"feat: other\n\nsee {EMAIL}\n\n{trailer}")
    f = leak.scan_history(repo.path, [])
    assert [x["line"] for x in f] == [3]


def test_history_path_binary_and_personal(make_git_repo, tmp_path):
    ctx = config.load_context(str(personal_data(tmp_path)))
    p = leak.personal_patterns(ctx)
    repo = make_git_repo()
    repo.write("notes.md", "x\n")
    (repo.path / "docs").mkdir()
    (repo.path / "docs" / "pic.png").write_bytes(b"\x89PNG\0\0")
    repo.write("docs/c.md", f"met {CLIENT}\n")
    repo.commit_all("add stuff")
    got = rules(leak.scan_history(repo.path, p))
    assert got == ["binary-not-allowed", "path-not-allowed", "personal-value"]


def test_history_clean_and_empty_repo(make_git_repo):
    repo = make_git_repo(initial_commit=False)
    assert leak.scan_history(repo.path, []) == []
    repo.write("docs/a.md", "fine\n")
    repo.commit_all("ok")
    assert leak.scan_history(repo.path, []) == []


def test_history_deleted_file_not_path_flagged_but_content_is(make_git_repo):
    repo = make_git_repo()
    repo.write("notes.md", f"{EMAIL}\n")
    repo.commit_all("add")
    repo.git("rm", "-q", "notes.md")
    repo.commit_all("rm")
    f = leak.scan_history(repo.path, [])
    assert sorted(rules(f)) == ["email", "path-not-allowed"]
    assert len(f) == 2   # the deletion commit adds no findings


# ---------------------------------------------------------------------- CLI

def test_cli_leakcheck(make_git_repo, run_sec):
    repo = make_git_repo()
    repo.write("docs/a.md", f"mail {EMAIL}\n")
    r = run_sec("leakcheck", "--repo", str(repo.path))
    assert r.returncode == 1
    assert "docs/a.md:1: email" in r.stdout and EMAIL not in r.stdout
    repo.write("docs/a.md", "fine\n")
    assert run_sec("leakcheck", "--repo", str(repo.path)).returncode == 0
    r = run_sec("leakcheck", "--repo", str(repo.path), "--paths", "docs/a.md")
    assert r.returncode == 0


def test_cli_leakcheck_uses_data_folder_at_run_time(make_git_repo, run_sec, tmp_path):
    repo = make_git_repo()
    repo.write("docs/a.md", f"met {CLIENT}\n")
    data = personal_data(tmp_path)
    assert run_sec("leakcheck", "--repo", str(repo.path)).returncode == 0
    r = run_sec("--data", str(data), "leakcheck", "--repo", str(repo.path))
    assert r.returncode == 1 and "personal-value" in r.stdout and CLIENT not in r.stdout


def test_cli_broken_data_folder_fails_closed(make_git_repo, run_sec, tmp_path):
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "sec.toml").write_text("schema = 2\n")
    repo = make_git_repo()
    r = run_sec("--data", str(bad), "leakcheck", "--repo", str(repo.path))
    assert r.returncode == 2 and "config-invalid" in r.stderr


# --------------------------------------------------------------- git hooks

@pytest.fixture
def hooked(make_git_repo, monkeypatch):
    """A temp repo whose local hooksPath is this repo's hooks/ directory."""
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    repo = make_git_repo()
    repo.git("config", "core.hooksPath", str(HOOKS))
    return repo


def commit(repo, msg="c"):
    repo.git("add", "-A")
    return repo.git("commit", "-q", "-m", msg, check=False)


def test_hooks_are_executable():
    for name in ("pre-commit", "pre-push", "leak_guard.py"):
        assert os.access(HOOKS / name, os.X_OK), name


def test_pre_commit_blocks_and_allows(hooked, tmp_path):
    hooked.write("docs/a.md", f"mail {EMAIL}\n")
    r = commit(hooked)
    assert r.returncode != 0
    assert "docs/a.md:1: email" in r.stderr and EMAIL not in r.stderr
    hooked.write("docs/a.md", "fine\n")
    assert commit(hooked).returncode == 0


def test_pre_commit_scans_the_index_not_the_worktree(hooked):
    hooked.write("docs/a.md", "fine\n")
    hooked.git("add", "-A")
    hooked.write("docs/a.md", f"mail {EMAIL}\n")           # unstaged change
    r = hooked.git("commit", "-q", "-m", "c", check=False)
    assert r.returncode == 0


def test_pre_commit_uses_personal_values_from_data(hooked, tmp_path, monkeypatch):
    monkeypatch.setenv("SEC_DATA_DIR", str(personal_data(tmp_path)))
    hooked.write("docs/a.md", f"met {CLIENT}\n")
    r = commit(hooked)
    assert r.returncode != 0 and "personal-value" in r.stderr and CLIENT not in r.stderr


def test_pre_commit_on_a_schema_1_md_folder_catches_a_planted_client(hooked, md_data_dir, monkeypatch):
    """The shared hook runs this code against a real folder that is still schema 1 (not yet upgraded)."""
    planted = "Quark" + "Dynamics"
    (md_data_dir / "knowledge" / "clients" / "quark.md").write_text(f"# {planted}\n\nAliases: Qd\n")
    toml = (md_data_dir / "sec.toml").read_text()
    assert "schema = 1" in toml
    monkeypatch.setenv("SEC_DATA_DIR", str(md_data_dir))
    hooked.write("docs/a.md", f"call with {planted}\n")
    r = commit(hooked)
    assert r.returncode != 0 and "personal-value" in r.stderr and planted not in r.stderr
    assert "schema mismatch" in r.stderr and "upgrade-required" not in r.stderr
    hooked.write("docs/a.md", "fine\n")
    assert commit(hooked).returncode == 0                           # clean commits are not blocked


def test_wrong_sec_data_dir_gives_generic_rules_and_one_warning(hooked, tmp_path, monkeypatch):
    """A set but wrong SEC_DATA_DIR is data-dir-not-found: no fall-through to a valid pointer."""
    good = personal_data(tmp_path)
    pointer = Path(os.environ["HOME"]) / ".config" / "sec" / "path"
    pointer.parent.mkdir(parents=True)
    pointer.write_text(str(good) + "\n")
    monkeypatch.setenv("SEC_DATA_DIR", str(tmp_path / "wrong"))
    hooked.write("docs/a.md", f"met {CLIENT}\n")                 # personal value: not known, so not blocked
    r = commit(hooked)
    assert r.returncode == 0
    assert r.stderr.count("personal") == 1 and "regras pessoais" in r.stderr
    hooked.write("docs/b.md", f"mail {EMAIL}\n")                 # generic rules still apply
    r = commit(hooked)
    assert r.returncode != 0 and "email" in r.stderr


def test_pre_commit_fails_closed_on_broken_config(hooked, tmp_path, monkeypatch):
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "sec.toml").write_text("schema = 2\n")
    monkeypatch.setenv("SEC_DATA_DIR", str(bad))
    hooked.write("docs/a.md", "fine\n")
    r = commit(hooked)
    assert r.returncode != 0 and "config-invalid" in r.stderr


def test_pre_commit_blocks_disallowed_path(hooked):
    hooked.write("pendencias.md", "x\n")
    r = commit(hooked)
    assert r.returncode != 0 and "path-not-allowed" in r.stderr


def test_hook_found_through_symlink(make_git_repo, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    repo = make_git_repo()
    link = repo.path / ".git" / "hooks" / "pre-commit"
    link.parent.mkdir(exist_ok=True)
    os.symlink(HOOKS / "pre-commit", link)
    repo.write("docs/a.md", f"mail {EMAIL}\n")
    assert commit(repo).returncode != 0


def _global_hooks(tmp_path: Path, script_body: str) -> Path:
    gdir = tmp_path / "global-hooks"
    gdir.mkdir()
    hook = gdir / "pre-commit"
    hook.write_text("#!/bin/sh\n" + script_body)
    hook.chmod(0o755)
    cfg = Path(os.environ["HOME"]) / ".gitconfig"
    cfg.write_text(f"[core]\n\thooksPath = {gdir}\n")
    return gdir


def test_chains_to_global_hooks_dir(hooked, tmp_path):
    marker = tmp_path / "ran"
    _global_hooks(tmp_path, f'echo "$@" >> "{marker}"\n')
    hooked.write("docs/a.md", "fine\n")
    assert commit(hooked).returncode == 0
    assert marker.read_text().count("\n") == 1


def test_global_hook_failure_blocks_commit(hooked, tmp_path):
    _global_hooks(tmp_path, "exit 7\n")
    hooked.write("docs/a.md", "fine\n")
    assert commit(hooked).returncode != 0


def test_guard_failure_still_blocks_when_global_ok(hooked, tmp_path):
    marker = tmp_path / "ran"
    _global_hooks(tmp_path, f'echo x >> "{marker}"\n')
    hooked.write("docs/a.md", f"mail {EMAIL}\n")
    assert commit(hooked).returncode != 0


def test_non_executable_global_hook_blocks(hooked, tmp_path):
    gdir = _global_hooks(tmp_path, "exit 0\n")
    (gdir / "pre-commit").chmod(0o644)
    hooked.write("docs/a.md", "fine\n")
    assert commit(hooked).returncode != 0


def test_no_chain_when_git_already_runs_the_global_dir(make_git_repo, tmp_path, monkeypatch):
    """Global dir is the effective hooksPath and calls repo-local hooks: do not loop."""
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    marker = tmp_path / "ran"
    repo = make_git_repo()
    gdir = _global_hooks(
        tmp_path,
        f'echo global >> "{marker}"\n'
        f'exec "$(git rev-parse --git-common-dir)/hooks/pre-commit" "$@"\n')
    hooks = repo.path / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    os.symlink(HOOKS / "pre-commit", hooks / "pre-commit")
    repo.write("docs/a.md", "fine\n")
    assert commit(repo).returncode == 0
    assert marker.read_text().count("global") == 1
    assert gdir.exists()


# ----------------------------------------------------------------- pre-push

@pytest.fixture
def pushable(hooked, tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    hooked.git("remote", "add", "origin", str(bare))
    return hooked, bare


def remote_refs(bare: Path) -> str:
    return subprocess.run(["git", "-C", str(bare), "for-each-ref"], capture_output=True,
                          text=True).stdout


def test_push_requires_allow_variable(pushable):
    repo, bare = pushable
    r = repo.git("push", "-q", "origin", "main", check=False)
    assert r.returncode != 0 and "SEC_ALLOW_PUSH" in r.stderr
    assert remote_refs(bare) == ""


def test_push_with_allow_variable(pushable, monkeypatch):
    repo, bare = pushable
    monkeypatch.setenv("SEC_ALLOW_PUSH", "1")
    assert repo.git("push", "-q", "origin", "main", check=False).returncode == 0
    assert "refs/heads/main" in remote_refs(bare)


@pytest.mark.parametrize("value", ["0", "", "yes", "true", "1 "])
def test_push_only_exact_one_counts(pushable, monkeypatch, value):
    repo, bare = pushable
    monkeypatch.setenv("SEC_ALLOW_PUSH", value)
    assert repo.git("push", "-q", "origin", "main", check=False).returncode != 0
    assert remote_refs(bare) == ""


def test_push_scans_history_and_blocks(pushable, monkeypatch):
    repo, bare = pushable
    repo.write("docs/a.md", f"mail {EMAIL}\n")
    repo.git("add", "-A")
    # commit with the hook bypassed through the environment of this test only
    repo.git("-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "leaky")
    monkeypatch.setenv("SEC_ALLOW_PUSH", "1")
    r = repo.git("push", "-q", "origin", "main", check=False)
    assert r.returncode != 0 and "email" in r.stderr and EMAIL not in r.stderr
    assert remote_refs(bare) == ""


def test_push_scans_only_new_commits(pushable, monkeypatch):
    repo, bare = pushable
    monkeypatch.setenv("SEC_ALLOW_PUSH", "1")
    assert repo.git("push", "-q", "origin", "main", check=False).returncode == 0
    repo.write("docs/a.md", "fine\n")
    repo.commit_all("ok")
    assert repo.git("push", "-q", "origin", "main", check=False).returncode == 0


def test_push_delete_needs_allow_but_scans_nothing(pushable, monkeypatch):
    repo, bare = pushable
    monkeypatch.setenv("SEC_ALLOW_PUSH", "1")
    repo.git("push", "-q", "origin", "main:extra")
    assert repo.git("push", "-q", "origin", ":extra", check=False).returncode == 0


# ----------------------------------------------- history parsing (review fixes)

def test_history_control_byte_in_line_does_not_truncate(make_git_repo):
    repo = make_git_repo()
    repo.write("docs/a.md", f"a\x01b\x02c\nmail {EMAIL}\n")
    repo.commit_all("add")
    f = leak.scan_history(repo.path, [])
    assert rules(f) == ["email"] and f[0]["line"] == 2


def test_history_quoted_path_is_scanned(make_git_repo):
    repo = make_git_repo()
    repo.write("docs/a\tb.md", f"mail {EMAIL}\n")
    repo.write('docs/q"uote.md', f"mail {EMAIL}\n")
    repo.commit_all("add")
    f = leak.scan_history(repo.path, [])
    assert [x["rule"] for x in f] == ["email", "email"]
    assert {x["path"].split(":", 1)[1] for x in f} == {"docs/a\tb.md", 'docs/q"uote.md'}


def test_history_unparseable_header_is_a_finding():
    patch = 'diff --git "a/x" b/y\n@@ -0,0 +1 @@\n+fine\n'
    assert rules(leak._scan_patch("abc1234", patch, None)) == ["unparseable-diff"]


def test_history_added_line_that_looks_like_a_header(make_git_repo):
    repo = make_git_repo()
    repo.write("docs/a.md", f"keep\n++ mail {EMAIL}\n")      # becomes "+++ mail ..." in -U0
    repo.commit_all("add")
    assert rules(leak.scan_history(repo.path, [])) == ["email"]
    repo.write("docs/a.md", f"keep\n++ mail {EMAIL}\n-- x\n")
    repo.commit_all("more")
    assert rules(leak.scan_history(repo.path, [])) == ["email"]


def test_history_merge_resolution_is_scanned(make_git_repo):
    repo = make_git_repo()
    repo.write("docs/a.md", "base\n")
    repo.commit_all("base")
    repo.git("checkout", "-q", "-b", "side")
    repo.write("docs/a.md", "side\n")
    repo.commit_all("side")
    repo.git("checkout", "-q", "main")
    repo.write("docs/a.md", "main\n")
    repo.commit_all("main")
    repo.git("merge", "-q", "side", check=False)
    repo.write("docs/a.md", f"merged {EMAIL}\n")
    repo.commit_all("merge")
    assert "email" in rules(leak.scan_history(repo.path, []))


def test_history_symlink_and_staged_symlink(make_git_repo, tmp_path):
    repo = make_git_repo()
    os.symlink("/etc/hosts", repo.path / "docs-link")
    repo.git("add", "-A")
    assert rules(leak.scan_paths(repo.path, leak.staged_files(repo.path), [], staged=True)) \
        == ["not-a-regular-file"]
    repo.git("commit", "-q", "-m", "link")
    assert "not-a-regular-file" in rules(leak.scan_history(repo.path, []))


def test_staged_type_change_is_scanned(make_git_repo):
    repo = make_git_repo()
    repo.write("docs/a.md", "x\n")
    repo.commit_all("a")
    (repo.path / "docs" / "a.md").unlink()
    os.symlink("/etc/hosts", repo.path / "docs" / "a.md")
    repo.git("add", "-A")
    assert leak.staged_files(repo.path) == ["docs/a.md"]
    assert rules(leak.scan_paths(repo.path, ["docs/a.md"], [], staged=True)) == ["not-a-regular-file"]


def test_unreadable_personal_source_fails(tmp_path):
    data = personal_data(tmp_path)
    ctx = config.load_context(str(data))
    sql = data / "sec.sql"
    sql.chmod(0)
    try:
        if os.access(sql, os.R_OK):
            pytest.skip("running as a user that can read anything")
        with pytest.raises(leak.SecError) as e:
            leak.personal_patterns(ctx)
        assert e.value.code == "personal-source-unreadable" and e.value.exit_code == 1
    finally:
        sql.chmod(0o644)
    sql.unlink()                       # no database at all: only the config values remain
    assert leak.personal_patterns(ctx)


def test_corrupt_database_fails_closed(tmp_path):
    data = personal_data(tmp_path)
    ctx = config.load_context(str(data))
    (data / "sec.sql").write_text("this is not sql;\n")
    (data / "sec.db").write_bytes(b"not a database")
    with pytest.raises(leak.SecError) as e:
        leak.personal_patterns(ctx)
    assert e.value.code == "personal-source-unreadable" and e.value.exit_code == 1


def test_clients_come_from_the_database(tmp_path):
    data = personal_data(tmp_path)
    (data / "sec.db").unlink()                                   # only sec.sql is left
    ctx = config.load_context(str(data))
    found = leak.personal_patterns(ctx)
    assert {CLIENT, ALIAS, "Other" + "Corp"} <= set(found)
    assert not (data / "sec.db").exists()                        # read mode never writes a file


def test_accounts_index_imported_as_a_kb_doc_is_still_protected(tmp_path):
    from seclib import db

    data = personal_data(tmp_path)
    acme = "Vesper" + "Logistica"
    body = ("# Accounts\n\n| Account | Evidence | Pointers |\n|---|---|---|\n"
            f"| {acme} | notes | see x |\n")
    with db.write(data) as conn:
        conn.execute("INSERT INTO kb_docs VALUES('knowledge/accounts.md','Accounts',?)", (body,))
    found = leak.personal_patterns(config.load_context(str(data)))
    assert acme in found
    body2 = body.replace("Pointers", "Aliases").replace("see x", f"{'Vesper'}ia, VL")
    with db.write(data) as conn:
        conn.execute("UPDATE kb_docs SET body = ? WHERE path = 'knowledge/accounts.md'", (body2,))
    found = leak.personal_patterns(config.load_context(str(data)))
    assert {acme, "Vesper" + "ia"} <= set(found)


# --- schema skew: the guard keeps protecting instead of blocking every commit ----------------

@pytest.fixture(autouse=True)
def _fresh_skew_warning(monkeypatch):
    monkeypatch.setattr(leak, "_skew_warned", False)     # the warning is once per process


def _skewed(tmp_path, schema: int):
    d = personal_data(tmp_path)
    (d / "sec.toml").write_text((d / "sec.toml").read_text().replace("schema = 2", f"schema = {schema}"))
    return d


@pytest.mark.parametrize("schema", [1, 3])
def test_skewed_config_still_gives_personal_patterns_and_one_warning(tmp_path, capsys, schema):
    d = _skewed(tmp_path, schema)
    with pytest.raises(leak.SecError):
        config.load_context(str(d))                               # every other command keeps the gate
    found = set(leak.load_personal(str(d)))
    assert {PERSON, CLIENT, ALIAS} <= found
    assert capsys.readouterr().err.count("schema mismatch") == 1


def test_leak_is_still_caught_under_skew(tmp_path, make_git_repo, run_sec):
    d = _skewed(tmp_path, 1)
    repo = make_git_repo()
    repo.write("docs/a.md", f"notes about {CLIENT}\n")
    r = run_sec("--data", str(d), "leakcheck", "--repo", str(repo.path))
    assert r.returncode == 1 and "personal-value" in r.stdout and CLIENT not in r.stdout + r.stderr
    assert "schema mismatch" in r.stderr


def test_database_newer_than_the_tool_is_read_directly(tmp_path, capsys):
    d = personal_data(tmp_path)
    sql = (d / "sec.sql").read_text().replace("PRAGMA user_version=2;", "PRAGMA user_version=9;")
    (d / "sec.sql").write_text(sql)
    (d / "sec.db").unlink()
    found = set(leak.load_personal(str(d)))
    assert {CLIENT, ALIAS} <= found and not (d / "sec.db").exists()
    assert "schema mismatch" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["this is = not [toml", "schema = 1\n", 'schema = 1\n[user]\nname = "x"\nbogus = 1\n'])
def test_skew_does_not_excuse_a_broken_config(tmp_path, make_git_repo, run_sec, bad):
    d = tmp_path / "bad"
    d.mkdir()
    (d / "sec.toml").write_text(bad)
    r = run_sec("--data", str(d), "leakcheck", "--repo", str(make_git_repo().path))
    assert r.returncode == 2 and "config-invalid" in r.stderr


def test_md_files_still_protect_even_when_a_database_exists(tmp_path):
    """An un-adopted install: an empty db next to v1 md files must not hide the md client names."""
    from seclib import db

    d = personal_md_data(tmp_path)
    db.init(d)                                                   # empty clients table
    found = set(leak.personal_patterns(config.load_context(str(d))))
    assert {CLIENT, ALIAS, "Other" + "Corp"} <= found


def test_aliases_line_variants_are_read(tmp_path):
    from seclib import db

    d = personal_data(tmp_path)
    with db.write(d) as conn:
        conn.execute("INSERT INTO clients VALUES('zz',?,'[]',?,?)",
                     ("Zz" + "Corp", "Zz" + "Corp", "  Aliases (pt): Zeta" + "Zeta; Zz2"))
    assert "Zeta" + "Zeta" in leak.personal_patterns(config.load_context(str(d)))


def test_markdown_clients_still_protect_a_folder_without_a_database(tmp_path):
    ctx = config.load_context(str(personal_md_data(tmp_path)))
    assert {CLIENT, ALIAS, "Other" + "Corp"} <= set(leak.personal_patterns(ctx))


@pytest.mark.parametrize("path,flagged", [
    ("sec.sql", True), ("sec.db", True), ("docs/sec.sql", True), ("skill/data/sec.db-journal", True),
    ("tests/fixtures/data/sec.sql", False), ("tests/fixtures/md-v1/x.md", False),
    ("tests/fixtures/data/sec.db", True), ("tests/other.sqlite", True),
    ("sec.sql.bak", True), ("docs/SEC.SQL.old", True), ("tests/fixtures/data/sec.sql.bak", True),
])
def test_data_files_never_enter_the_repo(path, flagged):
    found = rules(leak.scan_blob(path, b"-- x\n"))
    assert bool(set(found) & {"data-file-not-allowed", "path-not-allowed", "binary-not-allowed"}) is flagged, found


def test_missing_data_folder_warns_once_and_passes(make_git_repo, run_sec):
    repo = make_git_repo()
    repo.write("docs/a.md", "fine\n")
    r = run_sec("leakcheck", "--repo", str(repo.path))
    assert r.returncode == 0
    assert len([ln for ln in r.stderr.splitlines() if ln.strip()]) == 1
    assert "personal" in r.stderr


def test_hook_warns_without_data_folder(hooked):
    hooked.write("docs/a.md", "fine\n")
    r = commit(hooked)
    assert r.returncode == 0 and "personal" in r.stderr


def test_very_long_lines_scan_fast():
    import time
    start = time.monotonic()
    leak.scan_blob("docs/a.md", b"a" * (leak.MAX_BYTES - 10) + b"\n", [PERSON])
    leak.scan_text("docs/a.md", "a@" * 50_000 + "\n" + "a." * 50_000)
    assert time.monotonic() - start < 5
