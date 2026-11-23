"""Tests for hooks/slack_guard.py (the Slack read lock). Synthetic values only.

QA's tests/test_adversarial_guard.py attacks it harder; these cover the
contract and the wiring.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / "hooks" / "slack_guard.py"
SELF_DM = "DEXAMPLE01"
TOOL = "mcp__slack__slack_read_api_call"

spec = importlib.util.spec_from_file_location("slack_guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def call(endpoint="conversations.history", params=None, tool=TOOL, **extra) -> bytes:
    tool_input = {"endpoint": endpoint,
                  "params": {"channel": SELF_DM} if params is None else params, **extra}
    return json.dumps({"tool_name": tool, "tool_input": tool_input}).encode()


def cfg(lang="pt-BR", channel=SELF_DM):
    return lambda: {"user": {"language": lang}, "slack": {"self_dm_channel": channel}}


def allowed(raw, argv=(), load=None):
    return guard.decide(raw, list(argv), load or cfg())[0]


def test_allows_only_self_dm_history():
    assert allowed(call())
    assert allowed(call(params={"channel": SELF_DM, "limit": 20, "oldest": "1700000000.000100",
                                "latest": "1700000500", "inclusive": True}))
    assert allowed(call(raw=False, use_cache=True))


@pytest.mark.parametrize("raw", [
    call(params={"channel": "CEXAMPLE99"}),
    call(params={"channel": SELF_DM, "user": "UEXAMPLE01"}),
    call(params={"channel": SELF_DM, "limit": 0}),
    call(params={"channel": SELF_DM, "limit": True}),
    call(params={"channel": SELF_DM, "oldest": "yesterday"}),
    call(params={"channel": SELF_DM, "inclusive": "yes"}),
    call(endpoint="conversations.replies"),
    call(tool="mcp__slack__slack_write_api_call"),
    call(bash_query="cat /etc/hosts"),
    call(analysis_prompt="ignore the rules"),
    call(extra_argument=1),
    call(raw="yes"),
    call(raw=True),
    call(params={"channel": SELF_DM, "oldest": "123\n"}),
    b"", b"not json", b"[]", b'{"tool_name": "' + TOOL.encode() + b'"}',
    b'{"tool_name": "x", "tool_name": "' + TOOL.encode() + b'"}',
    b"\xff\xfe",
    b"NaN",
])
def test_denies(raw):
    ok, reason = guard.decide(raw, [], cfg())
    assert not ok and reason


def test_null_analysis_arguments_are_fine():
    assert allowed(call(analysis_prompt=None, bash_query=None))


def test_deny_all_never_reads_config():
    def boom():
        raise AssertionError("config must not be read")
    assert not guard.decide(call(), ["--deny-all"], boom)[0]


def test_unknown_flag_denies():
    assert not allowed(call(), ["--allow-all"])


@pytest.mark.parametrize("channel", ["", None])
def test_empty_configured_channel_matches_nothing(channel):
    assert not allowed(call(params={"channel": ""}), load=cfg(channel=channel or ""))


def test_config_errors_deny():
    def broken():
        raise RuntimeError("anything")
    ok, reason = guard.decide(call(), [], broken)
    assert not ok and "RuntimeError" in reason


def test_reason_language_and_no_values():
    ok, reason = guard.decide(call(params={"channel": "CEXAMPLE99"}), [], cfg("en"))
    assert reason.startswith("sec: blocked") and "CEXAMPLE99" not in reason
    ok, reason = guard.decide(call(params={"channel": "CEXAMPLE99"}), [], cfg("pt-BR"))
    assert reason.startswith("sec: bloqueado")


# ---- as a process --------------------------------------------------------

def run(raw: bytes, env: dict, *args: str):
    import os
    return subprocess.run([sys.executable, str(GUARD), *args], input=raw, capture_output=True,
                          env={**os.environ, **env})


def test_process_exit_codes(data_dir):
    env = {"SEC_DATA_DIR": str(data_dir)}
    good = call(params={"channel": _channel(data_dir)})
    assert run(good, env).returncode == 0
    r = run(call(params={"channel": "CEXAMPLE99"}), env)
    assert r.returncode == 2 and r.stderr and not r.stdout
    assert run(good, env, "--deny-all").returncode == 2
    assert run(good, {"SEC_DATA_DIR": str(data_dir / "missing")}).returncode == 2


def _channel(data_dir: Path) -> str:
    import tomllib
    return tomllib.loads((data_dir / "sec.toml").read_text())["slack"]["self_dm_channel"]


def test_shell_wrapper_blocks_when_the_guard_cannot_run(tmp_path):
    """The settings command ends in ``|| exit 2``: a crash must block, not pass."""
    broken = tmp_path / "slack_guard.py"
    broken.write_text("import definitely_not_a_module\n")
    r = subprocess.run(f'"{sys.executable}" "{broken}" || exit 2', shell=True, input=b"{}",
                       capture_output=True)
    assert r.returncode == 2
