"""Shape tests for the lock files and seclib.lock (the real Slack matcher cannot be tested live)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from seclib import SecError, lock

REPO = Path(__file__).resolve().parent.parent
TEMPLATE = REPO / "templates" / "settings.local.json.tmpl"
DEV = REPO / ".claude" / "settings.json"
DATA = Path("/srv/sec-data-example")

REQUIRED = [
    "mcp__slack__slack_write_api_call", "mcp__slack__slack_batch_write_api_call",
    "mcp__google__gmail_message_send", "mcp__google__gmail_draft_create",
    "mcp__google__calendar_event_create", "mcp__google__calendar_event_update",
    "mcp__google__calendar_event_delete", "mcp__google__docs_document_batch_update",
    "mcp__google__drive_file_create", "mcp__google__drive_file_update",
    "mcp__google__drive_file_delete", "mcp__google__drive_permission_create",
    "mcp__google__google_write_api_call", "mcp__isaac__*",
    "mcp__confluence__create_confluence_page", "mcp__confluence__update_confluence_page",
    "Bash(git push*)", "Bash(git remote add*)",
]


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def hook_commands(doc: dict) -> list[str]:
    return [h["command"] for e in doc["hooks"]["PreToolUse"] for h in e["hooks"]]


@pytest.mark.parametrize("path", [TEMPLATE, DEV])
def test_lock_files_shape(path):
    doc = load(path)
    deny = doc["permissions"]["deny"]
    assert set(REQUIRED) <= set(deny)
    assert len(deny) == len(set(deny))
    entry, = doc["hooks"]["PreToolUse"]
    assert entry["matcher"] == "mcp__slack__.*"
    cmd, = [h["command"] for h in entry["hooks"] if h["type"] == "command"]
    assert "slack_guard.py" in cmd
    assert cmd.endswith("|| exit 2")       # a crashing guard must block, not pass
    assert "allow" not in doc.get("permissions", {})
    assert doc.get("permissions", {}).get("defaultMode") is None


def test_dev_and_template_deny_the_same_tools():
    """The template adds only the Edit(...) path rules (data folder, code repo, pointer)."""
    template = [d for d in load(TEMPLATE)["permissions"]["deny"] if not d.startswith("Edit(")]
    assert load(DEV)["permissions"]["deny"] == template


def test_template_denies_editing_its_own_lock():
    """Spike (claude -p, 2.1.x): Edit(//abs/path) rules deny both the Edit and Write tools,
    ``**`` globs work, and Write(...) rules are not matched at all (a warning), so only
    Edit(...) rules are used. Paths are real paths (/private/var on macOS)."""
    edits = [d for d in load(TEMPLATE)["permissions"]["deny"] if d.startswith("Edit(")]
    assert sorted(edits) == sorted([
        "Edit(/{{DATA_DIR}}/.claude/**)", "Edit(/{{DATA_DIR}}/sec.toml)",
        "Edit(/{{DATA_DIR}}/sec.sql)", "Edit(/{{DATA_DIR}}/sec.db)",
        "Edit(/{{REPO_DIR}}/**)", "Edit(~/.config/sec/**)"])
    assert not [d for d in load(TEMPLATE)["permissions"]["deny"] if d.startswith("Write(")]


WRITE_VERBS = ("create", "update", "delete", "send", "modify", "append", "move", "copy", "edit",
               "find_replace", "apply", "rename", "resolve", "clear", "write")


def test_every_google_entry_is_a_write_tool():
    google = [d for d in load(TEMPLATE)["permissions"]["deny"] if d.startswith("mcp__google__")]
    assert google
    bad = [d for d in google if not any(v in d for v in WRITE_VERBS)]
    assert not bad, bad


def test_dev_hook_is_deny_all_and_template_hook_is_not():
    assert "--deny-all" in hook_commands(load(DEV))[0]
    assert "--deny-all" not in TEMPLATE.read_text()


def test_template_only_has_known_placeholders():
    text = TEMPLATE.read_text()
    import re
    assert set(re.findall(r"\{\{[A-Z_]+\}\}", text)) == {"{{PYTHON}}", "{{HOOKS_DIR}}", "{{DATA_DIR}}", "{{REPO_DIR}}"}


def test_no_personal_values_in_lock_files():
    for path in (TEMPLATE, DEV):
        assert "/Users/" not in path.read_text()


# ---- render / merge / status -----------------------------------------------

def test_render_fills_guard_and_edit_rules():
    doc = lock.render(DATA)
    deny = doc["permissions"]["deny"]
    assert f"Edit(/{DATA}/.claude/**)" in deny and f"Edit(/{DATA}/sec.toml)" in deny
    assert f"Edit(/{REPO}/**)" in deny and "Edit(~/.config/sec/**)" in deny
    cmd = hook_commands(doc)[0]
    assert "{{" not in json.dumps(doc)
    assert str(REPO / "hooks" / "slack_guard.py") in cmd and cmd.startswith("python3 ")


def test_render_resolves_symlinked_repo(tmp_path):
    link = tmp_path / "skilllink"
    os.symlink(REPO, link)
    assert str(REPO.resolve() / "hooks" / "slack_guard.py") in hook_commands(lock.render(DATA, link))[0]


@pytest.mark.parametrize("bad", ['/tmp/a"b', "/tmp/a$b", "/tmp/a`b", "/tmp/a*b", "/tmp/a(b)"])
def test_render_refuses_unsafe_paths(tmp_path, bad):
    with pytest.raises(SecError) as e:
        lock.render(DATA, Path(bad))
    assert e.value.code == "lock-path-unsafe"


@pytest.mark.parametrize("bad", ["/tmp/a*b", "/tmp/a[b]", "/tmp/a(b)", "/tmp/a?b"])
def test_render_refuses_data_paths_that_change_rule_meaning(bad):
    with pytest.raises(SecError) as e:
        lock.render(Path(bad))
    assert e.value.code == "lock-path-unsafe"


def test_merge_into_nothing_equals_rendered():
    r = lock.render(DATA)
    assert lock.merge(None, r) == r


def test_merge_keeps_foreign_keys_and_replaces_old_guard():
    r = lock.render(DATA)
    other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo hi"}]}
    old_guard = {"matcher": "mcp__slack__.*", "hooks": [{"type": "command",
                                                          "command": "python3 /old/slack_guard.py"}]}
    existing = {"env": {"A": "1"}, "permissions": {"deny": ["Bash(rm*)"], "allow": ["Read"]},
                "hooks": {"PreToolUse": [other, old_guard], "Stop": [{"hooks": []}]}}
    merged = lock.merge(existing, r)
    assert merged["env"] == {"A": "1"} and merged["permissions"]["allow"] == ["Read"]
    assert merged["permissions"]["deny"][0] == "Bash(rm*)"
    assert set(r["permissions"]["deny"]) <= set(merged["permissions"]["deny"])
    assert merged["hooks"]["PreToolUse"] == [other] + r["hooks"]["PreToolUse"]
    assert merged["hooks"]["Stop"] == [{"hooks": []}]
    assert lock.merge(merged, r) == merged               # idempotent
    assert existing["permissions"]["deny"] == ["Bash(rm*)"]  # input not mutated


def make_data(tmp_path, make_git_repo):
    d = tmp_path / "d"
    d.mkdir()
    make_git_repo(d, initial_commit=False)
    return d


def test_status_missing_ok_diverged(tmp_path, make_git_repo):
    d = make_data(tmp_path, make_git_repo)
    assert lock.status(d)["status"] == "missing"
    path = lock.lock_file(d)
    path.parent.mkdir()
    path.write_text(json.dumps(lock.render(d)))
    assert lock.status(d)["status"] == "ok"
    doc = lock.render(d)
    doc["permissions"]["deny"].remove("mcp__slack__slack_write_api_call")
    path.write_text(json.dumps(doc))
    assert lock.status(d)["status"] == "diverged"
    doc = lock.render(d)
    doc["disableAllHooks"] = True
    path.write_text(json.dumps(doc))
    assert lock.status(d)["status"] == "diverged"
    doc = lock.render(d)
    doc["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = "true"       # neutered guard
    path.write_text(json.dumps(doc))
    assert lock.status(d)["status"] == "diverged"
    path.write_text("not json")
    assert lock.status(d)["status"] == "diverged"


def test_status_accepts_extra_user_entries(tmp_path, make_git_repo):
    d = make_data(tmp_path, make_git_repo)
    path = lock.lock_file(d)
    path.parent.mkdir()
    path.write_text(json.dumps(lock.merge({"permissions": {"deny": ["Bash(rm*)"]}}, lock.render(d))))
    assert lock.status(d)["status"] == "ok"


def test_status_diverged_when_guard_file_is_gone(tmp_path, make_git_repo):
    d = make_data(tmp_path, make_git_repo)
    fake_repo = tmp_path / "moved"
    (fake_repo / "hooks").mkdir(parents=True)
    path = lock.lock_file(d)
    path.parent.mkdir()
    path.write_text(json.dumps(lock.render(d, fake_repo)))
    assert lock.status(d, fake_repo)["status"] == "diverged"


def test_lock_file_is_at_git_root_from_subfolder(tmp_path, make_git_repo):
    d = make_data(tmp_path, make_git_repo)
    sub = d / "knowledge" / "clients"
    sub.mkdir(parents=True)
    assert lock.lock_file(sub) == d / ".claude" / "settings.local.json"


# ---- CLI ---------------------------------------------------------------------

def test_cli_apply_dry_run_then_write_then_noop(tmp_path, make_git_repo, run_sec, data_dir):
    d = make_git_repo(data_dir, initial_commit=False).path
    r = run_sec("--data", str(d), "lock", "apply")
    out = json.loads(r.stdout)
    assert r.returncode == 0 and out["changed"] and not out["written"] and out["diff"]
    assert not (d / ".claude" / "settings.local.json").exists()
    out = json.loads(run_sec("--data", str(d), "lock", "apply", "--write").stdout)
    assert out["written"]
    assert run_sec("--data", str(d), "lock", "check").returncode == 0
    out = json.loads(run_sec("--data", str(d), "lock", "apply", "--write").stdout)
    assert not out["changed"] and not out["written"] and out["diff"] == ""


def test_cli_check_missing_exits_1(make_git_repo, run_sec, data_dir):
    d = make_git_repo(data_dir, initial_commit=False).path
    r = run_sec("--data", str(d), "lock", "check")
    assert r.returncode == 1 and json.loads(r.stdout)["status"] == "missing"


def test_cli_apply_refuses_invalid_existing(make_git_repo, run_sec, data_dir):
    d = make_git_repo(data_dir, initial_commit=False).path
    (d / ".claude").mkdir()
    (d / ".claude" / "settings.local.json").write_text("{broken")
    r = run_sec("--data", str(d), "lock", "apply", "--write")
    assert r.returncode == 2 and json.loads(r.stderr)["error"] == "lock-unreadable"
    assert (d / ".claude" / "settings.local.json").read_text() == "{broken"


def test_cli_render(run_sec, data_dir):
    r = run_sec("--data", str(data_dir), "lock", "render")
    assert r.returncode == 0 and "slack_guard.py" in r.stdout and str(data_dir.resolve()) in r.stdout


def test_status_flags_hooks_switched_off_elsewhere(tmp_path, make_git_repo):
    d = make_data(tmp_path, make_git_repo)
    path = lock.lock_file(d)
    path.parent.mkdir()
    path.write_text(json.dumps(lock.render(d)))
    assert lock.status(d)["status"] == "ok"
    for where in (d / ".claude" / "settings.json", Path.home() / ".claude" / "settings.json"):
        where.parent.mkdir(parents=True, exist_ok=True)
        where.write_text('{"disableAllHooks": true}')
        assert lock.status(d)["status"] == "diverged", where
        where.unlink()
    assert lock.status(d)["status"] == "ok"
