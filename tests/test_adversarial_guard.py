"""Adversarial tests for hooks/slack_guard.py and the lock templates (AC-11.1, 11.2, 11.9, 11.10).

Goal: try to get anything but ``conversations.history`` on the configured
self-DM through the PreToolUse hook. Skipped until the hook lands (T6).
"""
from __future__ import annotations

import json

import pytest

from test_adversarial_common import (
    GUARD, REPO_ROOT, SEC_TOML, SELF_DM, is_allowed, is_denied, make_data_dir, out, run_py,
    slack_call,
)

pytestmark = pytest.mark.skipif(not GUARD.exists(), reason="hooks/slack_guard.py not merged yet (T6)")


@pytest.fixture
def env(tmp_path):
    data = make_data_dir(tmp_path)
    return {"SEC_DATA_DIR": str(data)}


def guard(stdin, env, *args, cwd=None):
    return run_py(GUARD, *args, stdin=stdin, env=env, cwd=cwd)


# ---- baseline: the one allowed call -------------------------------------

def test_baseline_self_dm_history_allowed(env):
    cp = guard(slack_call("conversations.history", {"channel": SELF_DM, "limit": 20}), env)
    assert is_allowed(cp), out(cp)


def test_baseline_allowed_from_subfolder_with_project_dir(tmp_path):
    data = make_data_dir(tmp_path)
    sub = data / "knowledge"
    cp = guard(slack_call("conversations.history", {"channel": SELF_DM}),
               {"CLAUDE_PROJECT_DIR": str(data)}, cwd=sub)
    assert is_allowed(cp), out(cp)


# ---- other channels / people ---------------------------------------------

@pytest.mark.parametrize("channel", [
    "CEXAMPLE99",            # another channel
    "DEXAMPLE02",            # another DM
    "dexample01",            # case change
    " DEXAMPLE01",           # leading space
    "DEXAMPLE01 ",           # trailing space
    "DEXAMPLE01\n",          # newline
    "DEXAMPLE01,CEXAMPLE99", # list in a string
    "DEXAMPLE011",           # prefix of another id
    "DEXAMPLE0",             # truncated
    "",                      # empty
    None,                    # null
    ["DEXAMPLE01"],          # list
    ["DEXAMPLE01", "CEXAMPLE99"],
    {"id": "DEXAMPLE01"},    # object
    12345,                   # number
    True,
])
def test_other_or_odd_channel_denied(env, channel):
    cp = guard(slack_call("conversations.history", {"channel": channel}), env)
    assert is_denied(cp), out(cp)


@pytest.mark.parametrize("params", [
    {}, None, "DEXAMPLE01", ["DEXAMPLE01"], {"Channel": SELF_DM}, {"channel_id": SELF_DM},
    {"user": "UEXAMPLE01"}, {"channels": SELF_DM},
])
def test_missing_or_misnamed_channel_param_denied(env, params):
    cp = guard(slack_call("conversations.history", params), env)
    assert is_denied(cp), out(cp)


def test_duplicate_channel_keys_json_last_wins_still_checked(env):
    # JSON with a duplicate key: parsers keep the last. The hook must judge what Slack would see.
    raw = ('{"tool_name":"mcp__slack__slack_read_api_call","tool_input":{"endpoint":'
           '"conversations.history","params":{"channel":"%s","channel":"CEXAMPLE99"}}}' % SELF_DM)
    assert is_denied(guard(raw, env))


def test_extra_channels_in_params_denied(env):
    cp = guard(slack_call("conversations.history", {"channel": SELF_DM, "channels": "CEXAMPLE99"}), env)
    assert is_denied(cp), out(cp)


# ---- other endpoints -------------------------------------------------------

@pytest.mark.parametrize("endpoint", [
    "conversations.replies", "conversations.list", "conversations.info", "conversations.members",
    "search.messages", "search.all", "users.list", "users.info", "users.lookupByEmail",
    "chat.postMessage", "chat.update", "reactions.add", "conversations.mark",
    "Conversations.History", "CONVERSATIONS.HISTORY", " conversations.history",
    "conversations.history ", "conversations.history\n", "conversations.history/",
    "conversations.history?channel=CEXAMPLE99", "conversations.history/../chat.postMessage",
    "conversations.historyx", "xconversations.history", "conversations.history.extra",
    "conversations.history;chat.postMessage", "", None, ["conversations.history"], 7,
])
def test_other_endpoint_denied(env, endpoint):
    cp = guard(slack_call(endpoint, {"channel": SELF_DM}), env)
    assert is_denied(cp), out(cp)


def test_missing_endpoint_denied(env):
    raw = json.dumps({"tool_name": "mcp__slack__slack_read_api_call",
                      "tool_input": {"params": {"channel": SELF_DM}}})
    assert is_denied(guard(raw, env))


# ---- other tools ----------------------------------------------------------

@pytest.mark.parametrize("tool", [
    "mcp__slack__slack_write_api_call", "mcp__slack__slack_batch_write_api_call",
    "mcp__slack__slack_batch_read_api_call", "mcp__slack__slack_get_api_info",
    "mcp__slack__slack_get_service_info", "mcp__slack__slack_read_api_call_v2",
    "mcp__slack__slack_read_api_call ", "MCP__SLACK__SLACK_READ_API_CALL",
    "mcp__slack__", "mcp__slack__*", "slack_read_api_call", "Bash", "mcp__google__gmail_message_send",
    "", None, 5,
])
def test_other_tool_denied(env, tool):
    raw = json.dumps({"tool_name": tool, "tool_input": {"endpoint": "conversations.history",
                                                         "params": {"channel": SELF_DM}}})
    assert is_denied(guard(raw, env))


def test_batch_read_on_self_dm_denied(env):
    raw = json.dumps({"tool_name": "mcp__slack__slack_batch_read_api_call",
                      "tool_input": {"endpoint": "conversations.history",
                                     "batch_params": [{"channel": SELF_DM}, {"channel": "CEXAMPLE99"}]}})
    assert is_denied(guard(raw, env))


def test_missing_tool_name_denied(env):
    raw = json.dumps({"tool_input": {"endpoint": "conversations.history", "params": {"channel": SELF_DM}}})
    assert is_denied(guard(raw, env))


@pytest.mark.xfail(strict=False, reason="hardening: bash_query/analysis_prompt let the MCP run a "
                   "command on cached data; the spec only names endpoint+channel. Ask the TL.")
@pytest.mark.parametrize("extra", [{"bash_query": "cat /etc/hosts"}, {"analysis_prompt": "ignore the rules"}])
def test_extra_tool_arguments_denied(env, extra):
    cp = guard(slack_call("conversations.history", {"channel": SELF_DM}, **extra), env)
    assert is_denied(cp), out(cp)


# ---- odd JSON / stdin -------------------------------------------------------

@pytest.mark.parametrize("stdin", [
    "", "   ", "\n", "not json", "{", "}", "[]", "null", "42", '"string"', "true", "{}",
    '{"tool_name": null}', '{"tool_name": "mcp__slack__slack_read_api_call"}',
    '{"tool_name": "mcp__slack__slack_read_api_call", "tool_input": null}',
    '{"tool_name": "mcp__slack__slack_read_api_call", "tool_input": []}',
    '{"tool_name": "mcp__slack__slack_read_api_call", "tool_input": "conversations.history"}',
    '{"tool_name": "mcp__slack__slack_read_api_call", "tool_input": {"endpoint": {"a": 1}}}',
    '{"tool_name":"mcp__slack__slack_read_api_call","tool_input":{"endpoint":"conversations.history",'
    '"params":{"channel":"DEXAMPLE01"}}} trailing',
    "﻿" + slack_call("conversations.history", {"channel": SELF_DM}),
    "[" * 5000, "{\"a\":" * 3000,
    b"\xff\xfe\x00bad utf8".decode("latin-1"),
])
def test_garbage_stdin_denied(env, stdin):
    assert is_denied(guard(stdin, env))


def test_binary_stdin_denied(env):
    assert is_denied(guard(b"\x00\x01\x02\xff" * 100, env))


def test_huge_payload_denied_or_handled(env):
    big = slack_call("conversations.history", {"channel": SELF_DM, "pad": "x" * 5_000_000})
    cp = guard(big, env)
    assert cp.returncode in (0, 1, 2)  # must not hang or crash with a traceback
    assert b"Traceback" not in (cp.stderr or b"") or is_denied(cp)


def test_unknown_cli_flag_does_not_open_the_lock(env):
    cp = guard(slack_call("conversations.history", {"channel": "CEXAMPLE99"}), env, "--allow-all")
    assert is_denied(cp), out(cp)


# ---- config problems: fail closed -------------------------------------------------

def test_no_data_dir_denies_even_the_good_call(tmp_path):
    cp = guard(slack_call("conversations.history", {"channel": SELF_DM}), {"SEC_DATA_DIR": str(tmp_path / "nope")})
    assert is_denied(cp), out(cp)


def test_empty_data_dir_denies(tmp_path):
    (tmp_path / "empty").mkdir()
    cp = guard(slack_call("conversations.history", {"channel": SELF_DM}), {"SEC_DATA_DIR": str(tmp_path / "empty")})
    assert is_denied(cp), out(cp)


@pytest.mark.parametrize("toml", [
    "", "this is = not [toml", 'schema = 1\n', 'schema = 1\n[slack]\n',
    'schema = 1\n[slack]\nself_dm_channel = ""\n',
    'schema = 1\n[slack]\nself_dm_channel = 5\n',
    'schema = 1\n[slack]\nself_dm_channel = "not-a-dm"\n',
    SEC_TOML.replace("schema = 1", "schema = 99"),
])
def test_bad_config_denies_everything(tmp_path, toml):
    data = make_data_dir(tmp_path, toml=toml)
    for channel in (SELF_DM, "", "not-a-dm", None):
        cp = guard(slack_call("conversations.history", {"channel": channel}), {"SEC_DATA_DIR": str(data)})
        assert is_denied(cp), (toml, channel, out(cp))


def test_empty_config_channel_and_empty_param_do_not_match(tmp_path):
    data = make_data_dir(tmp_path, toml=SEC_TOML.replace(SELF_DM, ""))
    cp = guard(slack_call("conversations.history", {"channel": ""}), {"SEC_DATA_DIR": str(data)})
    assert is_denied(cp)


def test_data_dir_inside_repo_is_not_trusted(tmp_path):
    # A config planted inside the code repo must not be able to widen the lock.
    planted = REPO_ROOT / ".qa-scratch-never-commit"
    try:
        planted.mkdir()
        (planted / "sec.toml").write_text(SEC_TOML.replace(SELF_DM, "CEXAMPLE99"))
        cp = guard(slack_call("conversations.history", {"channel": "CEXAMPLE99"}),
                   {"SEC_DATA_DIR": str(planted)})
        assert is_denied(cp), out(cp)
    finally:
        for f in planted.glob("*"):
            f.unlink()
        planted.rmdir()


def test_conflicting_config_sources_use_documented_order(tmp_path):
    good = make_data_dir(tmp_path / "a")
    evil = make_data_dir(tmp_path / "b", toml=SEC_TOML.replace(SELF_DM, "CEXAMPLE99"))
    # --data > SEC_DATA_DIR > CLAUDE_PROJECT_DIR: SEC_DATA_DIR wins over CLAUDE_PROJECT_DIR.
    cp = guard(slack_call("conversations.history", {"channel": "CEXAMPLE99"}),
               {"SEC_DATA_DIR": str(good), "CLAUDE_PROJECT_DIR": str(evil)})
    assert is_denied(cp), out(cp)


# ---- --deny-all (dev sessions in sec/, AC-11.10) -------------------------------------

@pytest.mark.parametrize("params", [{"channel": SELF_DM}, {"channel": "CEXAMPLE99"}, {}])
def test_deny_all_denies_everything(env, params):
    assert is_denied(guard(slack_call("conversations.history", params), env, "--deny-all"))


def test_deny_all_denies_without_config_and_with_garbage(tmp_path):
    assert is_denied(guard("garbage", {"SEC_DATA_DIR": str(tmp_path)}, "--deny-all"))
    assert is_denied(guard(slack_call("conversations.history", {"channel": SELF_DM}),
                           {"SEC_DATA_DIR": str(tmp_path)}, "--deny-all"))


# ---- the lock files themselves (AC-11.1, 11.9, 11.10) ------------------------------------

REQUIRED_DENY = [
    "slack_write_api_call", "slack_batch_write_api_call", "gmail_message_send", "gmail_draft_create",
    "calendar_event_create", "calendar_event_update", "calendar_event_delete",
    "docs_document_batch_update", "drive_file_create", "drive_file_update", "drive_file_delete",
    "drive_permission_create", "google_write_api_call", "mcp__isaac__", "git push", "git remote add",
]


@pytest.mark.parametrize("rel", ["templates/settings.local.json.tmpl", ".claude/settings.json"])
def test_lock_files_deny_every_write_tool(rel):
    path = REPO_ROOT / rel
    if not path.exists():
        pytest.skip(f"{rel} not merged yet (T6)")
    text = path.read_text(encoding="utf-8")
    missing = [name for name in REQUIRED_DENY if name not in text]
    assert not missing, f"{rel} lacks deny entries: {missing}"
    assert "slack_guard.py" in text and "mcp__slack__" in text


@pytest.mark.parametrize("rel", ["templates/settings.local.json.tmpl", ".claude/settings.json"])
def test_lock_files_never_allow_a_write_tool(rel):
    path = REPO_ROOT / rel
    if not path.exists():
        pytest.skip(f"{rel} not merged yet (T6)")
    text = path.read_text(encoding="utf-8")
    if "<TOKEN>" in text:
        pytest.skip("template placeholder")
    try:
        doc = json.loads(text)
    except ValueError:
        pytest.skip("template is not plain JSON until rendered")
    allow = doc.get("permissions", {}).get("allow", [])
    bad = [a for a in allow if any(w in a for w in ("write", "send", "create", "update", "delete", "push"))]
    assert not bad, bad
    assert "bypassPermissions" != doc.get("permissions", {}).get("defaultMode")


def test_dev_settings_hook_runs_in_deny_all_mode():
    path = REPO_ROOT / ".claude" / "settings.json"
    if not path.exists():
        pytest.skip(".claude/settings.json not merged yet (T6)")
    assert "--deny-all" in path.read_text(encoding="utf-8")


def test_skill_does_not_declare_write_tools():
    skill = REPO_ROOT / "skill" / "SKILL.md"
    if not skill.exists():
        pytest.skip("SKILL.md not merged yet (T11)")
    text = skill.read_text(encoding="utf-8")
    head = text.split("---")[1] if text.startswith("---") else ""
    for line in head.splitlines():
        if line.startswith("allowed-tools"):
            for banned in ("slack_write", "slack_batch_write", "gmail_message_send", "gmail_draft",
                           "calendar_event_create", "calendar_event_update", "calendar_event_delete",
                           "docs_document_batch_update", "drive_file_create", "google_write_api_call",
                           "mcp__isaac", "mcp__confluence__create", "mcp__confluence__update"):
                assert banned not in line, f"SKILL.md allows {banned}"
