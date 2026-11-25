"""upgrade: schema 1 (Markdown) -> 2 (SQLite), rollback, undo, chained steps (CONTRACTS §3.6)."""
import json
import shutil
from pathlib import Path

import pytest

from seclib import SecError, config, db, gitops, upgrade

FIX = next(p for p in (Path(__file__).resolve().parent / "fixtures" / n for n in ("md-v1", "data"))
           if (p / "pendencias.md").exists())


@pytest.fixture
def data(tmp_path, make_git_repo):
    d = tmp_path / "datadir"
    shutil.copytree(FIX, d)
    (d / "sec.toml").write_text((d / "sec.toml").read_text().replace("schema = 2", "schema = 1"))
    (d / ".gitignore").write_text("sec.db\nsec.db-journal\n")
    make_git_repo(d)
    return d


@pytest.fixture
def cli(data, capsys):
    import sec

    def go(*argv):
        code = sec.main(["--data", str(data), *argv])
        cap = capsys.readouterr()
        return (code, json.loads(cap.out) if cap.out.strip() else None,
                json.loads(cap.err) if cap.err.strip() else None)
    return go


def snapshot(d):
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in d.rglob("*")
            if p.is_file() and ".git" not in p.parts and p.name not in ("sec.db",)}


def head(d):
    return gitops._git(d, "rev-parse", "HEAD").stdout


def test_same_schema_is_a_noop(tmp_path, make_git_repo, cli, data):
    upgrade.apply(data)
    before, h = snapshot(data), head(data)
    code, out, _ = cli("upgrade")
    assert code == 0 and out == {"from": 2, "to": 2, "diff": "", "commit": None}
    assert snapshot(data) == before and head(data) == h


def test_old_schema_blocks_commands_until_upgrade(data, cli):
    code, _, err = cli("done", "1")
    assert code == 2 and err["error"] == "upgrade-required" and err["details"] == {"from": 1, "to": 2}
    assert not (data / "sec.sql").exists()


def test_dry_run_previews_and_writes_nothing(data, cli):
    before = snapshot(data)
    code, out, _ = cli("upgrade", "--dry-run")
    assert (out["from"], out["to"], out["commit"]) == (1, 2, None)
    assert "sec.sql: created (" in out["diff"] and "pendencias.md: deleted (" in out["diff"]
    assert "+schema = 2" in out["diff"] and "INSERT INTO" not in out["diff"]
    assert out["summary"]["items"] == 9 and out["summary"]["clients"] == 2
    assert snapshot(data) == before and gitops._git(data, "status", "--porcelain").stdout == ""
    assert not (data / "sec.db").exists()


def test_upgrade_commits_and_undo_reverts(data, cli):
    before = snapshot(data)
    code, out, err = cli("upgrade")
    assert code == 0 and out["commit"], err
    assert gitops._git(data, "log", "-1", "--format=%s").stdout.strip() == "sec: upgrade schema 1→2"
    assert "schema = 2" in (data / "sec.toml").read_text()
    assert not (data / "pendencias.md").exists() and not (data / "knowledge/clients/acme.md").exists()
    assert (data / "sec.sql").exists() and db.status(data)["status"] == "clean"
    touched = set(gitops._git(data, "show", "--name-only", "--format=", "HEAD").stdout.split())
    assert {"sec.sql", "sec.toml", "pendencias.md", "knowledge/accounts.md",
            "knowledge/clients/acme.md", "state/sec-state.json"} <= touched
    assert cli("done", "1")[0] == 0           # writes work again at the new schema
    gitops.commit(data, "sec: done #1")
    gitops.undo(data)                          # undoes the done
    info = {}
    gitops.undo(data, info=info)               # undoes the upgrade
    assert info["db"] == "removed" and not (data / "sec.db").exists()
    assert snapshot(data) == before
    assert cli("upgrade", "--dry-run")[1]["from"] == 1


def test_data_survives_the_upgrade(data, cli):
    cli("upgrade")
    out = cli("list", "--all")[1]
    assert sum(len(s["items"]) for s in out["sections"]) == 9
    assert cli("client", "acme")[1]["client"]["name"] == "Acme"
    assert cli("state", "get")[1]["slack"]["channel"] == "DEXAMPLE01"


def test_hand_edits_are_committed_separately_first(data, cli):
    (data / "knowledge" / "hand.md").write_text("by hand\n")
    cli("upgrade")
    subjects = gitops._git(data, "log", "--format=%s", "-3").stdout.splitlines()
    assert subjects[:2] == ["sec: upgrade schema 1→2", gitops.MANUAL_SUBJECT]
    assert db.connect(data).execute("SELECT 1 FROM kb_docs WHERE path='knowledge/hand.md'").fetchone()


def test_data_newer_than_tool_is_refused(data, cli):
    (data / "sec.toml").write_text((data / "sec.toml").read_text().replace("schema = 1", "schema = 5"))
    code, _, err = cli("upgrade")
    assert code == 2 and err["error"] == "tool-too-old"


def test_missing_migration_is_refused_and_writes_nothing(data, cli, monkeypatch):
    monkeypatch.setattr(upgrade, "TOOL_SCHEMA", 3)
    before = snapshot(data)
    code, _, err = cli("upgrade")
    assert code == 2 and err["error"] == "no-migration" and snapshot(data) == before


def test_chained_migrations_run_in_order(data, monkeypatch):
    monkeypatch.setattr(upgrade, "TOOL_SCHEMA", 3)
    monkeypatch.setitem(upgrade.MIGRATIONS, 2,
                        lambda d, read: {"sec.sql": read("sec.sql") + "-- tail\n"})
    changes = upgrade.plan(data)
    old, new = changes["sec.sql"]
    assert old == "" and new.endswith("-- tail\n") and "INSERT INTO items" in new
    assert changes["pendencias.md"][1] is None
    assert "schema = 3" in changes["sec.toml"][1]


def test_unsafe_migration_path_refused(data, monkeypatch):
    monkeypatch.setitem(upgrade.MIGRATIONS, 1, lambda d, read: {"../outside.md": "x"})
    with pytest.raises(SecError) as e:
        upgrade.plan(data)
    assert e.value.code == "no-migration"


def test_failure_after_writing_restores_everything(data, monkeypatch):
    before, h = snapshot(data), head(data)
    monkeypatch.setattr(db, "rebuild", lambda d: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        upgrade.apply(data)
    assert snapshot(data) == before and head(data) == h
    assert not (data / "sec.sql").exists() and not (data / "sec.db").exists()
    assert gitops._git(data, "status", "--porcelain").stdout == ""


def test_lossy_data_stops_the_upgrade_before_any_write(data, cli):
    (data / "pendencias.md").write_text("## Rascunho\n- [ ] #1 2026-11-02 (A) | Acme | x | —\n")
    gitops.commit_manual(data)
    before = snapshot(data)
    code, _, err = cli("upgrade")
    assert code == 1 and err["error"] == "migrate-check-failed" and snapshot(data) == before


def test_upgrade_leaves_assets_and_seed_alone(data, cli):
    (data / "knowledge/clients/assets").mkdir(parents=True)
    (data / "knowledge/clients/assets/shot.png").write_bytes(b"png")
    (data / "links-seed.txt").write_text("1 7\n")
    gitops.commit_manual(data)
    cli("upgrade")
    assert (data / "knowledge/clients/assets/shot.png").read_bytes() == b"png"
    assert (data / "links-seed.txt").exists()


def test_upgrade_ignores_the_database_files(data, cli):
    (data / ".gitignore").write_text("state/tmp/\n")      # a v1 ignore file without sec.db
    gitops.commit_manual(data)
    cli("upgrade")
    ignore = (data / ".gitignore").read_text().splitlines()
    assert "state/tmp/" in ignore and {"sec.db", "sec.db-journal", ".sec.db.*", ".sec.sql.*"} <= set(ignore)
    assert "sec.db" not in gitops._git(data, "ls-files").stdout.split()
    assert gitops._git(data, "status", "--porcelain").stdout == ""


def test_upgrade_creates_the_ignore_file_when_missing(data, cli):
    (data / ".gitignore").unlink()
    gitops.commit_manual(data)
    cli("upgrade")
    assert "sec.db" in (data / ".gitignore").read_text().splitlines()
    assert "sec.db" not in gitops._git(data, "ls-files").stdout.split()


def test_failed_commit_rolls_everything_back(data, monkeypatch):
    before, h = snapshot(data), head(data)

    def boom(*a, **k):
        raise gitops.GitOpsError("hook said no")
    monkeypatch.setattr(gitops, "commit", boom)
    with pytest.raises(gitops.GitOpsError):
        upgrade.apply(data)
    assert snapshot(data) == before and head(data) == h
    assert not (data / "sec.sql").exists() and not (data / "sec.db").exists()
    assert gitops._git(data, "status", "--porcelain").stdout == ""
    assert gitops._git(data, "diff", "--cached", "--name-only").stdout == ""


def test_git_ignored_source_stops_the_upgrade(data, cli):
    (data / ".gitignore").write_text("knowledge/clients/globex.md\n")
    gitops._git(data, "rm", "-q", "--cached", "knowledge/clients/globex.md")
    gitops._git(data, "add", ".gitignore")
    gitops._git(data, "commit", "-qm", "ignore globex")
    before = snapshot(data)
    code, _, err = cli("upgrade")
    assert code == 1 and err["error"] == "migrate-ignored-source" and snapshot(data) == before
