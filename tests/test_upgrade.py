import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
from seclib import SecError, config, gitops, upgrade  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "data"


def migrate_1_to_2(read):
    """Synthetic migration: add a format marker line to the pending file."""
    text = read("pendencias.md")
    return {"pendencias.md": text.replace("# Pendências\n", "# Pendências\n\n<!-- format 2 -->\n", 1)}


@pytest.fixture
def data(tmp_path, make_git_repo):
    d = tmp_path / "datadir"
    shutil.copytree(FIX, d)
    make_git_repo(d)
    return d


@pytest.fixture
def tool2(monkeypatch):
    """Pretend the tool is at schema 2, with one synthetic migration."""
    monkeypatch.setattr(upgrade, "TOOL_SCHEMA", 2)
    monkeypatch.setattr(config, "SCHEMA", 2)
    monkeypatch.setitem(upgrade.MIGRATIONS, 1, migrate_1_to_2)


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
            if p.is_file() and ".git" not in p.parts}


def test_same_schema_is_a_noop(data, cli):
    before, head = snapshot(data), gitops._git(data, "rev-parse", "HEAD").stdout
    code, out, _ = cli("upgrade")
    assert code == 0 and out == {"from": 1, "to": 1, "diff": "", "commit": None}
    assert snapshot(data) == before and gitops._git(data, "rev-parse", "HEAD").stdout == head


def test_dry_run_previews_and_writes_nothing(data, cli, tool2):
    before = snapshot(data)
    code, out, _ = cli("upgrade", "--dry-run")
    assert (out["from"], out["to"], out["commit"]) == (1, 2, None)
    assert "+<!-- format 2 -->" in out["diff"] and "+schema = 2" in out["diff"]
    assert snapshot(data) == before
    assert gitops._git(data, "status", "--porcelain").stdout == ""


def test_old_schema_blocks_writes_until_upgrade(data, cli, tool2):
    code, _, err = cli("done", "1")
    assert code == 2 and err["error"] in ("config-invalid", "upgrade-required")
    assert (data / "pendencias.md").read_bytes() == (FIX / "pendencias.md").read_bytes()


def test_upgrade_commits_and_undo_reverts(data, cli, tool2):
    before = snapshot(data)
    code, out, _ = cli("upgrade")
    assert code == 0 and out["commit"]
    assert gitops._git(data, "log", "-1", "--format=%s").stdout.strip() == "sec: upgrade schema 1→2"
    assert "schema = 2" in (data / "sec.toml").read_text()
    assert gitops._git(data, "show", "--name-only", "--format=", "HEAD").stdout.split() == \
        ["pendencias.md", "sec.toml"]
    assert cli("done", "1")[0] == 0           # writes work again at the new schema
    gitops.commit(data, "sec: done #1")
    gitops.undo(data)                          # undoes the done
    gitops.undo(data)                          # undoes the upgrade
    assert snapshot(data) == before
    assert cli("upgrade", "--dry-run")[1]["from"] == 1


def test_hand_edits_are_committed_separately_first(data, cli, tool2):
    (data / "knowledge" / "hand.md").write_text("by hand\n")
    cli("upgrade")
    subjects = gitops._git(data, "log", "--format=%s", "-3").stdout.splitlines()
    assert subjects[:2] == ["sec: upgrade schema 1→2", gitops.MANUAL_SUBJECT]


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
    monkeypatch.setitem(upgrade.MIGRATIONS, 1, migrate_1_to_2)
    monkeypatch.setitem(upgrade.MIGRATIONS, 2, lambda read: {"pendencias.md": read("pendencias.md") + "tail\n"})
    changes = upgrade.plan(data)
    old, new = changes["pendencias.md"]
    assert old == (FIX / "pendencias.md").read_text() and new.endswith("tail\n") and "format 2" in new
    assert "schema = 3" in changes["sec.toml"][1]


def test_unsafe_migration_path_refused(data, monkeypatch):
    monkeypatch.setattr(upgrade, "TOOL_SCHEMA", 2)
    monkeypatch.setitem(upgrade.MIGRATIONS, 1, lambda read: {"../outside.md": "x"})
    with pytest.raises(SecError) as e:
        upgrade.plan(data)
    assert e.value.code == "no-migration"


def test_code_update_alone_changes_no_data_file(data, cli):
    """A code pull (same schema) followed by upgrade leaves data untouched."""
    before = snapshot(data)
    cli("upgrade")
    assert snapshot(data) == before and gitops._git(data, "status", "--porcelain").stdout == ""
