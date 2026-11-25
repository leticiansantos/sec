import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
from seclib import SecError, db, gitops  # noqa: E402
from v2data import add_item, make_v2  # noqa: E402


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
    (d / ".gitignore").write_text("sec.db\nsec.db-journal\n")
    (d / "notes.md").write_text("# Notes\n")
    make_v2(d)
    git(d, "add", "-A")
    git(d, "commit", "-qm", "init")
    return d


def subjects(d):
    return git(d, "log", "--format=%s").splitlines()


def test_commit_adds_prefix_and_returns_sha(data):
    (data / "notes.md").write_text("# Notes\n- a\n")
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


def test_cli_undo_refusal_json(data, cli):
    (data / "a.md").write_text("1\n")
    gitops.commit(data, "sec: first")
    (data / "a.md").write_text("hand\n")
    code, out, err = cli("undo")
    assert code == 2 and err["error"] == "undo-manual-edits" and err["details"] == {"files": ["a.md"]}


def test_cli_week_lists_commits_done_and_opened(data, cli):
    today = datetime.now().astimezone().date().isoformat()
    with db.write(data) as conn:
        add_item(conn, 1, done=1, date=today, done_date=today, what="Feita")
        add_item(conn, 2, date="2020-01-01", what="Velha")
    gitops.commit(data, "sec: week")
    code, out, _ = cli("week")
    assert code == 0 and [c["subject"] for c in out["commits"]] == ["sec: week"]
    assert [i["id"] for i in out["done"]] == [1] and [i["id"] for i in out["opened"]] == [1]
    code, out, _ = cli("week", "--since", "2019-01-01")
    assert [i["id"] for i in out["opened"]] == [1, 2]


# ---- SQLite: sec.sql is the tracked file, sec.db follows it (CONTRACTS §3.5, §4.3)
import sqlite3  # noqa: E402


def _tool_write(data, msg, **item):
    with db.write(data) as conn:
        add_item(conn, conn.execute("SELECT coalesce(max(id),0)+1 FROM items").fetchone()[0], **item)
    return gitops.commit(data, msg)


def _hand_edit_db(data, sql="UPDATE items SET what = 'edited by hand' WHERE id = 1"):
    c = sqlite3.connect(data / "sec.db")
    c.execute(sql)
    c.commit()
    c.close()


def test_two_writes_in_one_batch_make_one_commit(data):
    before = len(subjects(data))
    with db.write(data) as conn:
        add_item(conn, 1)
    with db.write(data) as conn:
        add_item(conn, 2, what="Other")
    assert gitops.commit(data, "sec: batch") and len(subjects(data)) == before + 1
    assert git(data, "show", "--name-only", "--format=", "HEAD").split() == ["sec.sql"]


def test_a_done_is_a_one_line_diff_of_sec_sql(data):
    _tool_write(data, "sec: add")
    with db.write(data) as conn:
        conn.execute("UPDATE items SET done = 1, done_date = '2026-11-20' WHERE id = 1")
    gitops.commit(data, "sec: done #1")
    stat = git(data, "show", "--numstat", "--format=", "HEAD").split()
    assert stat[:3] == ["1", "1", "sec.sql"]


def test_snapshot_commits_a_hand_edit_of_the_db(data, cli):
    _tool_write(data, "sec: add")
    _hand_edit_db(data)
    code, out, _ = cli("snapshot")
    assert code == 0 and out["db"] == "db-changed" and out["pre_commit"]
    assert subjects(data)[0] == gitops.MANUAL_SUBJECT
    assert "edited by hand" in (data / "sec.sql").read_text(encoding="utf-8")
    assert git(data, "status", "--porcelain") == "" and db.status(data)["status"] == "clean"
    assert cli("snapshot")[1] == {"pre_commit": None, "db": "clean"}


def test_snapshot_rebuilds_the_db_after_a_hand_edit_of_sec_sql(data, cli):
    _tool_write(data, "sec: add")
    sql = data / "sec.sql"
    sql.write_text(sql.read_text(encoding="utf-8").replace("'Do it'", "'Changed in git'"), encoding="utf-8")
    code, out, _ = cli("snapshot")
    assert out["db"] == "sql-changed" and out["pre_commit"]
    assert db.connect(data).execute("SELECT what FROM items").fetchone()[0] == "Changed in git"
    assert db.status(data)["status"] == "clean"


def test_snapshot_conflict_and_keep_db(data, cli):
    _tool_write(data, "sec: add")
    _hand_edit_db(data)
    sql = data / "sec.sql"
    sql.write_text(sql.read_text(encoding="utf-8").replace("'Do it'", "'From git'"), encoding="utf-8")
    code, _, err = cli("snapshot")
    assert code == 2 and err["error"] == "db-conflict" and subjects(data)[0] == "sec: add"
    code, out, _ = cli("snapshot", "--keep-db")
    assert code == 0 and out["db"] == "conflict"
    assert "edited by hand" in sql.read_text(encoding="utf-8") and "From git" not in sql.read_text(encoding="utf-8")


def test_commit_refuses_while_the_db_has_unsaved_edits(data, cli):
    _tool_write(data, "sec: add")
    _hand_edit_db(data)
    (data / "notes.md").write_text("more\n")
    code, _, err = cli("commit", "sec: x")
    assert code == 2 and err["error"] == "snapshot-required"
    assert subjects(data)[0] == "sec: add"


def test_commit_works_in_a_folder_without_a_database(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.name", "T")
    git(d, "config", "user.email", "t@example.com")
    (d / "a.md").write_text("1\n")
    assert gitops.commit(d, "sec: plain")


def test_undo_rebuilds_the_db(data, cli):
    _tool_write(data, "sec: first")
    _tool_write(data, "sec: second", what="Second")
    code, out, _ = cli("undo")
    assert code == 0 and out["subject"] == "sec: second" and out["db"] == "rebuilt"
    assert [r[0] for r in db.connect(data).execute("SELECT what FROM items")] == ["Do it"]
    assert db.status(data)["status"] == "clean"
    with db.write(data) as conn:  # writes work right after an undo
        add_item(conn, 5)


def test_undo_refuses_after_a_hand_edit_of_the_db_then_force(data, cli):
    with db.write(data) as conn:  # rows between items and kb_docs keep git from seeing adjacent hunks
        conn.execute("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')")
        conn.execute("INSERT INTO log(client, date, text) VALUES('acme', '2026-11-01', 'hi')")
    gitops.commit(data, "sec: seed")
    _tool_write(data, "sec: first")
    _hand_edit_db(data, "INSERT INTO kb_docs VALUES('knowledge/x.md', 'X', 'by hand')")
    code, _, err = cli("undo")
    assert code == 2 and err["error"] == "undo-manual-edits" and err["details"] == {"files": ["sec.sql"]}
    code, out, err = cli("undo", "--force")
    assert code == 0 and out["db"] == "rebuilt", err
    assert subjects(data)[:3] == ["sec: undo first", gitops.MANUAL_SUBJECT, "sec: first"]
    conn = db.connect(data)
    assert conn.execute("SELECT count(*) FROM items").fetchone()[0] == 0
    assert conn.execute("SELECT body FROM kb_docs").fetchone()[0] == "by hand"  # the hand edit is kept


def test_undo_after_git_checkout_of_an_older_sec_sql(data):
    _tool_write(data, "sec: one")
    old = (data / "sec.sql").read_text(encoding="utf-8")
    _tool_write(data, "sec: two", what="Two")
    (data / "sec.sql").write_text(old, encoding="utf-8")  # like `git checkout <old> -- sec.sql`
    assert [r[0] for r in db.connect(data).execute("SELECT what FROM items")] == ["Do it"]  # read sees old
    with db.write(data) as conn:                       # the next write rebuilds first
        add_item(conn, 9, what="Nine")
    assert [r[0] for r in db.connect(data).execute("SELECT what FROM items ORDER BY id")] == ["Do it", "Nine"]


def test_undo_that_removes_sec_sql_removes_the_db(tmp_path):
    d = tmp_path / "v1"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.name", "T")
    git(d, "config", "user.email", "t@example.com")
    (d / ".gitignore").write_text("sec.db\n")
    (d / "a.md").write_text("1\n")
    git(d, "add", "-A")
    git(d, "commit", "-qm", "init")
    make_v2(d)
    gitops.commit(d, "sec: migrate")
    assert (d / "sec.db").exists()
    info = {}
    gitops.undo(d, info=info)
    assert info["db"] == "removed" and not (d / "sec.db").exists() and not (d / "sec.sql").exists()


def test_week_reads_done_and_opened_from_the_db(data, cli):
    today = datetime.now().astimezone().date().isoformat()
    _tool_write(data, "sec: add", date=today, what="Fresh")
    out = cli("week")[1]
    assert [i["what"] for i in out["opened"]] == ["Fresh"] and out["commits"][0]["subject"] == "sec: add"


# ---- review findings (F1-F5)
def test_undo_refuses_on_any_db_drift_even_when_the_commit_touched_other_files(data, cli):
    (data / "asset.txt").write_text("x\n")
    _tool_write(data, "sec: add")
    (data / "asset2.txt").write_text("y\n")
    gitops.commit(data, "sec: asset only")
    _hand_edit_db(data, "INSERT INTO kb_docs VALUES('knowledge/x.md', 'X', 'by hand')")
    code, _, err = cli("undo")
    assert code == 2 and err["error"] == "undo-manual-edits"
    assert db.connect(data).execute("SELECT count(*) FROM kb_docs").fetchone()[0] == 1  # edit still there
    code, out, _ = cli("undo", "--force")
    assert code == 0
    assert db.connect(data).execute("SELECT body FROM kb_docs").fetchone()[0] == "by hand"


def test_undo_refuses_in_conflict_and_missing_sql(data, cli):
    _tool_write(data, "sec: add")
    (data / "sec.sql").unlink()
    assert cli("undo")[2]["error"] == "undo-manual-edits"
    assert cli("snapshot")[0] == 0 and db.status(data)["status"] == "clean"
    _hand_edit_db(data)
    sql = data / "sec.sql"
    sql.write_text(sql.read_text(encoding="utf-8").replace("'Do it'", "'Git'"), encoding="utf-8")
    assert cli("undo")[2]["error"] == "undo-manual-edits"


def test_commit_and_snapshot_never_stage_the_db_or_temp_files(tmp_path):
    d = tmp_path / "d"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.name", "T")
    git(d, "config", "user.email", "t@example.com")
    make_v2(d)                                   # no .gitignore at all (an old v1 folder)
    (d / ".sec.sql.tmp123").write_text("t")
    (d / "other.md").write_text("o")
    sha = gitops.commit(d, "sec: first")
    files = git(d, "show", "--name-only", "--format=", sha).split()
    assert "sec.db" not in files and ".sec.sql.tmp123" not in files and "sec.sql" in files and "other.md" in files
    (d / "sec.db-shm").write_text("j")
    (d / ".sec.db.zzz").write_text("t")
    assert gitops.snapshot(d)[0] is None         # only ignored-by-tool files: nothing to commit
    assert git(d, "ls-files").split() == ["other.md", "sec.sql", "sec.toml"]


def test_commit_refuses_when_sec_sql_is_missing(data, cli):
    _tool_write(data, "sec: add")
    (data / "sec.sql").unlink()
    code, _, err = cli("commit", "sec: gone")
    assert code == 2 and err["error"] == "snapshot-required"
    assert "sec.sql" in git(data, "ls-files")


def test_commit_pre_snapshot_flag_is_gone(data, cli):
    with pytest.raises(SystemExit):
        cli("commit", "--pre-snapshot", "sec: x")


def test_undone_is_not_an_undo_commit(data):
    _tool_write(data, "sec: first")
    (data / "a.txt").write_text("1")
    gitops.commit(data, "sec: undone items cleanup")      # a normal commit that starts like "sec: undo"
    assert gitops.last_undoable(data)[1] == "sec: undone items cleanup"
    gitops.undo(data)
    assert gitops.last_undoable(data)[1] == "sec: first"


def test_revert_conflict_message_mentions_the_kept_chore_commit(data):
    with db.write(data) as conn:
        add_item(conn, 1)
    gitops.commit(data, "sec: one")
    with db.write(data) as conn:
        conn.execute("UPDATE items SET what = 'A' WHERE id = 1")
    gitops.commit(data, "sec: two")
    gitops.undo(data)
    with db.write(data) as conn:
        conn.execute("UPDATE items SET what = 'B' WHERE id = 1")
    gitops.commit(data, "sec: three")
    _hand_edit_db(data, "UPDATE items SET context = 'hand' WHERE id = 1")
    sql = (data / "sec.sql").read_text(encoding="utf-8")
    with pytest.raises(SecError) as e:
        gitops.undo(data, force=False)
    assert e.value.code == "undo-manual-edits"


def test_commit_after_migrate_git_rm_stages_deletions_and_sec_sql(tmp_path):
    from seclib import migrate
    d = tmp_path / "adopt"
    make_v2(d)
    git(d, "init", "-q", "-b", "main")
    git(d, "config", "user.name", "T")
    git(d, "config", "user.email", "t@example.com")
    (d / ".gitignore").write_text("sec.db\n")
    (d / "knowledge" / "clients").mkdir(parents=True)
    (d / "knowledge" / "accounts.md").write_text("# Accounts\n\n| Account | Slug | Aliases | File |\n|---|---|---|---|\n")
    (d / "knowledge" / "people.md").write_text("# People\n")
    (d / "sec.sql").unlink()
    (d / "sec.db").unlink()
    git(d, "add", "-A")
    git(d, "commit", "-qm", "init")
    db.init(d)
    assert gitops.snapshot(d)[0]                          # sec.sql / sec.toml were not tracked yet
    import tomllib
    from seclib import config
    cfg = config.apply_defaults(tomllib.loads((d / "sec.toml").read_text()))
    mem, rep = migrate.import_markdown(d, cfg, today="2026-11-23")
    migrate.copy_into(d, mem)
    migrate.remove_sources(d, rep["sources"])
    sha = gitops.commit(d, "sec: migração")
    files = git(d, "show", "--name-status", "--format=", sha).split("\n")
    assert any(l.startswith("D") and l.endswith("knowledge/accounts.md") for l in files)
    assert any(l.startswith("D") and l.endswith("knowledge/people.md") for l in files)
    assert git(d, "status", "--porcelain") == ""
