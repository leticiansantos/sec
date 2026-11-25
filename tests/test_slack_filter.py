"""slack-filter: only the user's prefixed top-level notes survive."""
import json
import shutil

import pytest

from seclib import SecError, slack

CFG = {"slack": {"prefix": "sec"}, "user": {"slack_user": "UEXAMPLE01", "timezone": "America/Sao_Paulo"}}
SLACK = "slack"

@pytest.fixture
def data_dir(data_dir):
    """Shared fixture upgraded to schema 2 (sec.db + sec.sql)."""
    from v2_helpers import to_v2
    return to_v2(data_dir)



def run(fixtures_dir, name, seen=()):
    raw = json.loads((fixtures_dir / SLACK / f"{name}.json").read_text())
    return slack.filter_history(raw, CFG, set(seen))


@pytest.mark.parametrize("name,n", [
    ("prefix-simple", 1), ("prefix-uppercase", 1), ("file-ref", 1), ("summarized", 1),
    ("summarized-no-prefix", 1),
    ("no-prefix", 0), ("bot-message", 0), ("subtype", 0), ("thread-reply", 0), ("other-user", 0),
])
def test_single_cases(fixtures_dir, name, n):
    _, out = run(fixtures_dir, name)
    assert len(out["candidates"]) == n
    assert out["counts"] == {"total": 1, "with_prefix": n, "ignored": 1 - n}


def test_mixed_history(fixtures_dir):
    kept, out = run(fixtures_dir, "history-mixed")
    assert out["counts"] == {"total": 10, "with_prefix": 5, "ignored": 5}
    by_ts = {c["ts"]: c for c in out["candidates"]}
    assert by_ts["1700000900.000100"]["has_file_ref"] is True
    assert by_ts["1700000800.000100"]["summarized"] is True
    assert by_ts["1700000100.000100"]["has_file_ref"] is False
    assert len(kept) == 5


def test_local_time_uses_configured_timezone(fixtures_dir):
    _, out = run(fixtures_dir, "prefix-simple")
    assert out["candidates"][0]["local_time"] == "2023-11-14 19:15"


def test_seen_ts_are_skipped(fixtures_dir):
    _, out = run(fixtures_dir, "history-mixed", seen={"1700000100.000100"})
    assert "1700000100.000100" not in {c["ts"] for c in out["candidates"]}


def test_prefix_is_configurable_and_escaped():
    rx = slack.prefix_regex("a.b")
    assert rx.match("A.B: x") and not rx.match("axb: x")


def test_no_messages_list_is_an_error():
    with pytest.raises(SecError):
        slack.filter_history({"ok": True}, CFG, set())


def _setup(data_dir, fixtures_dir, name="history-mixed"):
    tmp = data_dir / "state" / "tmp"
    tmp.mkdir(parents=True)
    f = tmp / "history.json"
    shutil.copy(fixtures_dir / SLACK / f"{name}.json", f)
    return f


def test_cli_rewrites_file_with_candidates_only_and_never_echoes_others(data_dir, fixtures_dir, run_sec):
    f = _setup(data_dir, fixtures_dir)
    r = run_sec("--data", str(data_dir), "slack-filter", str(f))
    assert r.returncode == 0, r.stderr
    assert "buy coffee" not in r.stdout and "not mine" not in r.stdout
    left = f.read_text()
    assert "buy coffee" not in left and "not mine" not in left and "automated reminder" not in left
    assert len(json.loads(left)["messages"]) == 5


def test_cli_respects_state(data_dir, fixtures_dir, run_sec):
    base = ["--data", str(data_dir)]
    run_sec(*base, "state", "set-pull", "--imported", "1700000100.000100")
    f = _setup(data_dir, fixtures_dir)
    out = json.loads(run_sec(*base, "slack-filter", str(f)).stdout)
    assert out["counts"]["with_prefix"] == 4


def test_cli_refuses_file_outside_tmp(data_dir, fixtures_dir, run_sec):
    r = run_sec("--data", str(data_dir), "slack-filter", str(fixtures_dir / SLACK / "history-mixed.json"))
    assert r.returncode == 2 and json.loads(r.stderr)["error"] == "path-outside-tmp"


def test_cli_summarized_non_json_is_reported(data_dir, run_sec):
    tmp = data_dir / "state" / "tmp"
    tmp.mkdir(parents=True)
    f = tmp / "history.json"
    f.write_text("[MCP_PRIVACY_SUMMARIZED] a summary of the channel")
    r = run_sec("--data", str(data_dir), "slack-filter", str(f))
    assert r.returncode == 2 and json.loads(r.stderr)["error"] == "privacy-summarized"


def test_cli_refuses_symlink_and_dotdot_escape(data_dir, fixtures_dir, run_sec, tmp_path):
    f = _setup(data_dir, fixtures_dir)
    outside = tmp_path / "outside.json"
    shutil.copy(f, outside)
    link = f.parent / "link.json"
    link.symlink_to(outside)
    for arg in (link, f.parent / ".." / ".." / "sec.toml"):
        r = run_sec("--data", str(data_dir), "slack-filter", str(arg))
        assert r.returncode == 2 and json.loads(r.stderr)["error"] == "path-outside-tmp"
    assert "buy coffee" in outside.read_text()  # untouched


def test_summarized_without_prefix_is_a_candidate_and_never_echoed(fixtures_dir):
    _, out = run(fixtures_dir, "summarized-no-prefix")
    (c,) = out["candidates"]
    assert c["summarized"] is True and c["text"] == ""


def test_summarized_from_bot_or_other_user_is_still_ignored():
    raw = {"messages": [
        {"user": "UEXAMPLE02", "text": "[MCP_PRIVACY_SUMMARIZED] x", "ts": "1700000000.000100"},
        {"user": "UEXAMPLE01", "bot_id": "B1", "text": "[MCP_PRIVACY_SUMMARIZED] x", "ts": "1700000000.000200"},
        {"user": "UEXAMPLE01", "text": "[MCP_PRIVACY_SUMMARIZED] x", "ts": "1700000000.000300",
         "thread_ts": "1700000000.000100"},
    ]}
    _, out = slack.filter_history(raw, CFG, set())
    assert out["candidates"] == []


def test_candidate_text_has_no_prefix(fixtures_dir):
    _, a = run(fixtures_dir, "prefix-simple")
    _, b = run(fixtures_dir, "prefix-uppercase")
    assert a["candidates"][0]["text"] == "Acme - send the demo to Fulano by Friday"
    assert b["candidates"][0]["text"] == "Globex - prepare the workshop"
