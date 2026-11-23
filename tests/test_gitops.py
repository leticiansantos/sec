import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
from seclib import gitops  # noqa: E402


def git(d, *a, env=None):
    import os
    return subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True,
                          text=True, env={**os.environ, **(env or {})}).stdout


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.name", "T")
    git(d, "config", "user.email", "t@example.com")
    git(d, "config", "core.hooksPath", "/dev/null")
    (d / "pendencias.md").write_text("# Pendencias\n")
    (d / "sec.toml").write_text('schema = 1\n[user]\nname = "Fulano"\nslack_user = "UEXAMPLE01"\n'
                                '[slack]\nself_dm_channel = "DEXAMPLE01"\n')
    git(d, "add", "-A")
    git(d, "commit", "-qm", "init")
    return d


def subjects(d):
    return git(d, "log", "--format=%s").splitlines()


def test_commit_adds_prefix_and_returns_sha(data):
    (data / "pendencias.md").write_text("# Pendencias\n- a\n")
    sha = gitops.commit(data, "add item")
    assert sha and subjects(data)[0] == "sec: add item"


def test_commit_nothing_to_do_returns_none(data):
    assert gitops.commit(data, "sec: noop") is None


def test_manual_edit_committed_before_sec(data):
    (data / "pendencias.md").write_text("# Pendencias\n- by hand\n")
    assert gitops.commit_manual(data)
    (data / "clients.md").write_text("x\n")
    gitops.commit(data, "sec: capture")
    assert subjects(data)[:2] == ["sec: capture", gitops.MANUAL_SUBJECT]
    # the sec commit contains only the sec write
    assert git(data, "show", "--name-only", "--format=", "HEAD").split() == ["clients.md"]
    assert gitops.commit_manual(data) is None


def test_undo_reverts_batch_and_is_not_redone(data):
    (data / "a.md").write_text("1\n")
    (data / "b.md").write_text("2\n")
    gitops.commit(data, "sec: pull batch")
    sha, subj = gitops.undo(data)
    assert subj == "sec: pull batch"
    assert not (data / "a.md").exists() and not (data / "b.md").exists()
    assert subjects(data)[0].startswith("sec: undo")
    with pytest.raises(gitops.NothingToUndo):
        gitops.undo(data)  # does not revert its own undo


def test_undo_only_touches_sec_commits(data):
    (data / "m.md").write_text("manual\n")
    gitops.commit_manual(data)
    with pytest.raises(gitops.NothingToUndo):
        gitops.undo(data)
    assert (data / "m.md").exists()


def test_undo_walks_back_one_at_a_time(data):
    for n in ("one", "two"):
        (data / f"{n}.md").write_text(n)
        gitops.commit(data, f"sec: {n}")
    gitops.undo(data)
    assert not (data / "two.md").exists() and (data / "one.md").exists()
    gitops.undo(data)
    assert not (data / "one.md").exists()


def test_undo_refuses_on_manual_edit_unless_forced(data):
    (data / "a.md").write_text("1\n")
    gitops.commit(data, "sec: first")
    (data / "a.md").write_text("1\nhand\n")
    with pytest.raises(gitops.ManualEditConflict) as e:
        gitops.undo(data)
    assert e.value.files == ["a.md"]
    assert (data / "a.md").read_text() == "1\nhand\n"
    # confirmed: hand edit is kept in history; same-file overlap is a real conflict, refused cleanly
    with pytest.raises(gitops.RevertConflict):
        gitops.undo(data, force=True)
    assert gitops.MANUAL_SUBJECT in subjects(data)
    assert git(data, "status", "--porcelain") == ""


def test_undo_forced_with_non_conflicting_hand_edit(data):
    body = "".join(f"line{i}\n" for i in range(20))
    (data / "a.md").write_text(body)
    git(data, "add", "-A"); git(data, "commit", "-qm", "base")
    (data / "a.md").write_text("TOP\n" + body)
    gitops.commit(data, "sec: top")
    (data / "a.md").write_text("TOP\n" + body + "tail by hand\n")
    gitops.undo(data, force=True)
    assert (data / "a.md").read_text() == body + "tail by hand\n"


def test_undo_refuses_hand_edit_committed_after(data):
    (data / "a.md").write_text("1\n")
    gitops.commit(data, "sec: first")
    (data / "a.md").write_text("2\n")
    git(data, "commit", "-qam", "manual change")
    head = git(data, "rev-parse", "HEAD")
    with pytest.raises(gitops.ManualEditConflict) as e:
        gitops.undo(data)
    assert e.value.code == "undo-manual-edits" and e.value.details == {"files": ["a.md"]}
    # confirmed: real conflict, refused, tree left clean
    with pytest.raises(gitops.RevertConflict) as e:
        gitops.undo(data, force=True)
    assert e.value.code == "undo-conflict"
    assert git(data, "rev-parse", "HEAD") == head
    assert git(data, "status", "--porcelain") == ""
    assert (data / "a.md").read_text() == "2\n"


def test_unrelated_hand_edits_do_not_block_undo(data):
    (data / "a.md").write_text("1\n")
    gitops.commit(data, "sec: first")
    (data / "other.md").write_text("x\n")
    git(data, "add", "-A"); git(data, "commit", "-qm", "manual other")
    gitops.undo(data)
    assert not (data / "a.md").exists() and (data / "other.md").exists()


def test_refuses_data_inside_code_repo(tmp_path):
    code = tmp_path / "sec"
    inner = code / "data"
    inner.mkdir(parents=True)
    git(inner, "init", "-q")
    for fn in (lambda: gitops.commit(inner, "x", code_root=code),
               lambda: gitops.undo(inner, code_root=code),
               lambda: gitops.commit_manual(inner, code_root=code)):
        with pytest.raises(gitops.UnsafeDataDir):
            fn()


def test_refuses_data_that_is_not_its_own_git_root(tmp_path):
    parent = tmp_path / "p"
    sub = parent / "sub"
    sub.mkdir(parents=True)
    git(parent, "init", "-q")
    with pytest.raises(gitops.UnsafeDataDir):
        gitops.commit(sub, "x", code_root=tmp_path / "other")
    with pytest.raises(gitops.UnsafeDataDir):
        gitops.commit(tmp_path / "missing", "x", code_root=tmp_path / "other")


def test_diff_last(data):
    assert gitops.diff_last(data) == ""
    (data / "a.md").write_text("hello\n")
    gitops.commit(data, "sec: add a")
    out = gitops.diff_last(data)
    assert "sec: add a" in out and "+hello" in out


def test_week_window_and_filter(data):
    now = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)

    def at(days_ago, name, msg):
        when = (now - timedelta(days=days_ago)).isoformat()
        (data / name).write_text(name)
        env = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        git(data, "add", "-A")
        git(data, "commit", "-qm", msg, env=env)

    at(10, "old.md", "sec: too old")
    at(3, "mid.md", "sec: in window")
    at(2, "hand.md", "manual stuff")
    at(1, "new.md", "sec: newest")
    items = gitops.week(data, now=now)
    assert [i["subject"] for i in items] == ["sec: newest", "sec: in window"]
    assert items[0]["files"] == ["new.md"]


# ---- CLI (real config from the synthetic sec.toml)
@pytest.fixture
def cli(data, monkeypatch, capsys):
    import sec

    def run(*argv):
        code = sec.main(["--data", str(data), *argv])
        cap = capsys.readouterr()
        import json
        return code, (json.loads(cap.out) if cap.out.strip() else None), \
            (json.loads(cap.err) if cap.err.strip() else None)
    return run


def test_cli_commit_diff_undo(data, cli):
    (data / "hand.md").write_text("by hand\n")
    code, out, _ = cli("snapshot")
    assert code == 0 and out["pre_commit"]
    (data / "a.md").write_text("hello\n")
    code, out, _ = cli("commit", "capture")
    assert code == 0 and out["files"] == ["a.md"] and out["pre_commit"] is None
    code, out, _ = cli("diff-last")
    assert out["subject"] == "sec: capture" and "+hello" in out["diff"]
    code, out, _ = cli("undo")
    assert code == 0 and out["subject"] == "sec: capture"
    code, out, err = cli("undo")
    assert code == 2 and err["error"] == "nothing-to-undo"


def test_cli_commit_keeps_tool_write_separate_from_snapshot(data, cli):
    (data / "hand.md").write_text("h\n")
    cli("snapshot")
    (data / "a.md").write_text("x\n")
    code, out, _ = cli("commit", "sec: x")
    assert out["files"] == ["a.md"]
    assert subjects(data)[:2] == ["sec: x", gitops.MANUAL_SUBJECT]


def test_cli_commit_pre_snapshot_flag(data, cli):
    (data / "hand.md").write_text("h\n")
    code, out, _ = cli("commit", "--pre-snapshot", "sec: x")
    assert out["pre_commit"] and out["commit"] is None


def test_cli_undo_refusal_json(data, cli):
    (data / "a.md").write_text("1\n")
    gitops.commit(data, "sec: first")
    (data / "a.md").write_text("hand\n")
    code, out, err = cli("undo")
    assert code == 2 and err["error"] == "undo-manual-edits" and err["details"] == {"files": ["a.md"]}


def test_cli_week_lists_commits_done_and_opened(data, cli):
    today = datetime.now().astimezone().date().isoformat()
    (data / "pendencias.md").write_text(
        "## Minhas (Fulano)\n"
        f"- [x] #1 {today} (A) | Acme | Feita | — | feito {today}\n"
        "- [ ] #2 2020-01-01 (A) | Acme | Velha | —\n")
    gitops.commit(data, "sec: week")
    code, out, _ = cli("week")
    assert code == 0 and [c["subject"] for c in out["commits"]] == ["sec: week"]
    assert [i["id"] for i in out["done"]] == [1] and [i["id"] for i in out["opened"]] == [1]
    code, out, _ = cli("week", "--since", "2019-01-01")
    assert [i["id"] for i in out["opened"]] == [1, 2]
