"""db.py: schema, deterministic dump, sync rules, atomic writes, CLI (CONTRACTS §3.1, §4)."""
import json
import sqlite3

import pytest

from seclib import SecError, db


def _seed(conn):
    rows = [
        ("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')",),
        ("INSERT INTO clients(slug, name, aliases) VALUES('globex', 'Globex', '[\"GLX\"]')",),
        ("INSERT INTO items(id, owner, date, origin, account, what, context) "
         "VALUES(1, 'user', '2026-11-20', 'A', 'Acme', 'Send the demo', '—')",),
        ("INSERT INTO items(id, owner, date, origin, account, what, context) "
         "VALUES(2, 'parceiro', '2026-11-21', 'A', 'Globex', 'Review', '—')",),
        ("INSERT INTO log(id, client, date, text) VALUES(1, 'acme', '2026-11-01', 'first')",),
        ("INSERT INTO log(id, client, date, text) VALUES(2, 'acme', '2026-11-02', 'second')",),
        ("INSERT INTO kb_docs VALUES('knowledge/b.md', 'B', 'x')",),
        ("INSERT INTO kb_docs VALUES('knowledge/a.md', 'A', 'y')",),
    ]
    for (sql,) in rows:
        conn.execute(sql)


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "data"
    assert db.init(d) is True
    return d


def _fresh():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(db.SCHEMA_SQL)
    return conn


# -- literal and dump -------------------------------------------------------

def test_literal_basics():
    assert db.literal(None) == "NULL"
    assert db.literal(7) == "7"
    assert db.literal(True) == "1"
    assert db.literal("it's") == "'it''s'"
    assert db.literal("a\nb\tc") == "'a\nb\tc'"
    assert db.literal("a\rb") == "'a'||char(13)||'b'"
    assert db.literal("\x00") == "char(0)"
    assert db.literal("") == "''"
    with pytest.raises(TypeError):
        db.literal(1.5)


def test_every_control_char_round_trips():
    nasty = "".join(chr(c) for c in range(0x20)) + "\x7f" + "q'uote || -- ; end\n"
    conn = _fresh()
    conn.execute("INSERT INTO meta VALUES('k', ?)", (nasty,))
    text = db.dump(conn)
    again = db.load(text)
    assert again.execute("SELECT value FROM meta WHERE key='k'").fetchone()[0] == nasty
    assert db.dump(again) == text


def test_dump_is_idempotent_and_ordered_independent():
    a, b = _fresh(), _fresh()
    _seed(a)
    # reversed insert order (children after parents still required by FKs)
    for sql in [
        "INSERT INTO clients(slug, name) VALUES('globex', 'Globex')",
        "INSERT INTO clients(slug, name) VALUES('acme', 'Acme')",
    ]:
        b.execute(sql)
    b.execute("UPDATE clients SET aliases='[\"GLX\"]' WHERE slug='globex'")
    for sql in [
        "INSERT INTO kb_docs VALUES('knowledge/a.md', 'A', 'y')",
        "INSERT INTO kb_docs VALUES('knowledge/b.md', 'B', 'x')",
        "INSERT INTO log(id, client, date, text) VALUES(2, 'acme', '2026-11-02', 'second')",
        "INSERT INTO log(id, client, date, text) VALUES(1, 'acme', '2026-11-01', 'first')",
        "INSERT INTO items(id, owner, date, origin, account, what, context) "
        "VALUES(2, 'parceiro', '2026-11-21', 'A', 'Globex', 'Review', '—')",
        "INSERT INTO items(id, owner, date, origin, account, what, context) "
        "VALUES(1, 'user', '2026-11-20', 'A', 'Acme', 'Send the demo', '—')",
    ]:
        b.execute(sql)
    assert db.dump(a) == db.dump(b)
    assert db.dump(db.load(db.dump(a))) == db.dump(a)


def test_dump_shape():
    conn = _fresh()
    _seed(conn)
    text = db.dump(conn)
    lines = text.split("\n")
    assert lines[0].startswith("-- sec.sql:")
    assert lines[1] == "PRAGMA user_version=2;" and lines[2] == "BEGIN TRANSACTION;"
    assert text.endswith("COMMIT;\n") and not text.endswith("\n\n")
    assert "\r" not in text and "_sync" in db.SCHEMA_SQL
    assert "INSERT INTO _sync" not in text
    assert "INSERT INTO items VALUES(1,'user',0,0,0,'2026-11-20','A','Acme',NULL,'Send the demo','—',NULL,NULL,NULL,NULL);" in text
    # log is newest first, kb_docs by path
    assert text.index("'second'") < text.index("'first'")
    assert text.index("knowledge/a.md") < text.index("knowledge/b.md")


def test_tables_follow_schema_order():
    conn = _fresh()
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '\\_%' ESCAPE '\\' ORDER BY rowid")]
    assert tuple(names) == db.TABLES


def test_load_rejects_attach_and_pragmas(tmp_path):
    bad = db.dump(_fresh()).replace("COMMIT;", f"ATTACH '{tmp_path}/x.db' AS x;\nCOMMIT;")
    with pytest.raises(SecError) as e:
        db.load(bad)
    assert e.value.code == "sql-invalid"
    bad = db.dump(_fresh()).replace("BEGIN TRANSACTION;", "PRAGMA writable_schema=1;\nBEGIN TRANSACTION;")
    with pytest.raises(SecError):
        db.load(bad)
    assert not (tmp_path / "x.db").exists()


def test_load_rejects_garbage():
    with pytest.raises(SecError) as e:
        db.load("this is not sql")
    assert e.value.code == "sql-invalid"


# -- init, connect, write ---------------------------------------------------

def test_init_creates_both_files_once(folder):
    assert (folder / "sec.db").is_file() and (folder / "sec.sql").is_file()
    assert db.init(folder) is False
    assert db.status(folder)["status"] == "clean"
    assert db.status(folder)["user_version"] == 2
    assert not [p for p in folder.iterdir() if p.name.startswith(".")]


def test_no_files_is_db_missing(tmp_path):
    with pytest.raises(SecError) as e:
        db.connect(tmp_path)
    assert e.value.code == "db-missing" and e.value.exit_code == 2


def test_write_dumps_sql_in_the_same_step(folder):
    with db.write(folder) as conn:
        conn.execute("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')")
    sql = (folder / "sec.sql").read_text(encoding="utf-8")
    assert "INSERT INTO clients VALUES('acme','Acme','[]',NULL,'');" in sql
    assert db.status(folder)["status"] == "clean"
    conn = db.connect(folder)
    assert conn.execute("SELECT name FROM clients").fetchall() == [("Acme",)]


def test_write_rolls_back_and_leaves_sql_untouched(folder):
    before = (folder / "sec.sql").read_bytes()
    with pytest.raises(RuntimeError):
        with db.write(folder) as conn:
            conn.execute("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')")
            raise RuntimeError("boom")
    assert (folder / "sec.sql").read_bytes() == before
    assert db.connect(folder).execute("SELECT count(*) FROM clients").fetchone()[0] == 0
    assert db.status(folder)["status"] == "clean"
    assert not [p for p in folder.iterdir() if p.name.startswith(".")]


def test_write_constraint_error_rolls_back(folder):
    with pytest.raises(sqlite3.IntegrityError):
        with db.write(folder) as conn:
            conn.execute("INSERT INTO clients(slug, name) VALUES('Bad Slug', 'x')")
    assert db.status(folder)["rows"]["clients"] == 0


def test_foreign_keys_are_enforced(folder):
    with pytest.raises(sqlite3.IntegrityError):
        with db.write(folder) as conn:
            conn.execute("INSERT INTO stack(client, text) VALUES('nobody', 'x')")


def test_unchanged_write_keeps_the_sql_file_bytes(folder):
    with db.write(folder) as conn:
        conn.execute("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')")
    mtime = (folder / "sec.sql").stat().st_mtime_ns
    with db.write(folder):
        pass
    assert (folder / "sec.sql").stat().st_mtime_ns == mtime


def test_no_journal_files_after_write(folder):
    with db.write(folder) as conn:
        conn.execute("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')")
    names = {p.name for p in folder.iterdir()}
    assert names == {"sec.db", "sec.sql"}


def test_read_connection_cannot_write(folder):
    conn = db.connect(folder)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')")


# -- sync states ------------------------------------------------------------

def _hand_edit(folder):
    c = sqlite3.connect(folder / "sec.db")
    c.execute("INSERT INTO clients(slug, name) VALUES('hand', 'Hand')")
    c.commit()
    c.close()


def test_db_changed_reads_db_and_blocks_write(folder):
    _hand_edit(folder)
    assert db.status(folder)["status"] == "db-changed"
    assert db.connect(folder).execute("SELECT count(*) FROM clients").fetchone()[0] == 1
    with pytest.raises(SecError) as e:
        db.write(folder).__enter__()
    assert e.value.code == "snapshot-required"


def test_sync_dumps_a_hand_edit_then_write_works(folder):
    _hand_edit(folder)
    res = db.sync(folder)
    assert res == {"status": "db-changed", "action": "dumped"}
    assert "'hand'" in (folder / "sec.sql").read_text()
    assert db.status(folder)["status"] == "clean"
    with db.write(folder) as conn:
        conn.execute("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')")


def test_sql_changed_reads_memory_and_next_write_rebuilds(folder):
    with db.write(folder) as conn:
        conn.execute("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')")
    old = (folder / "sec.sql").read_text()
    with db.write(folder) as conn:
        conn.execute("INSERT INTO clients(slug, name) VALUES('globex', 'Globex')")
    (folder / "sec.sql").write_text(old)  # like git checkout of an older commit
    assert db.status(folder)["status"] == "sql-changed"
    db_bytes = (folder / "sec.db").read_bytes()
    rd = db.connect(folder)
    assert [r[0] for r in rd.execute("SELECT slug FROM clients")] == ["acme"]
    assert (folder / "sec.db").read_bytes() == db_bytes  # a read wrote nothing
    with db.write(folder) as conn:
        assert [r[0] for r in conn.execute("SELECT slug FROM clients")] == ["acme"]
        conn.execute("INSERT INTO clients(slug, name) VALUES('initech', 'Initech')")
    assert db.status(folder)["status"] == "clean"


def test_missing_db_reads_memory_and_write_rebuilds(folder):
    with db.write(folder) as conn:
        conn.execute("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')")
    (folder / "sec.db").unlink()
    assert db.status(folder)["status"] == "missing-db"
    assert db.connect(folder).execute("SELECT count(*) FROM clients").fetchone()[0] == 1
    assert not (folder / "sec.db").exists()
    with db.write(folder) as conn:
        conn.execute("INSERT INTO clients(slug, name) VALUES('globex', 'Globex')")
    assert (folder / "sec.db").exists()
    assert db.status(folder)["rows"]["clients"] == 2


def test_missing_sql_blocks_write_and_sync_restores_it(folder):
    (folder / "sec.sql").unlink()
    assert db.status(folder)["status"] == "missing-sql"
    assert db.connect(folder)
    with pytest.raises(SecError) as e:
        db.write(folder).__enter__()
    assert e.value.code == "snapshot-required"
    assert db.sync(folder)["action"] == "dumped"
    assert (folder / "sec.sql").exists() and db.status(folder)["status"] == "clean"


def test_conflict(folder):
    _hand_edit(folder)
    text = (folder / "sec.sql").read_text()
    (folder / "sec.sql").write_text(text.replace("COMMIT;", "INSERT INTO meta VALUES('k','v');\nCOMMIT;"))
    assert db.status(folder)["status"] == "conflict"
    with pytest.raises(SecError) as e:
        db.write(folder).__enter__()
    assert e.value.code == "db-conflict" and "keep_sql" in e.value.details
    with pytest.raises(SecError) as e:
        db.sync(folder)
    assert e.value.code == "db-conflict"
    # the db can be read while in conflict
    assert db.connect(folder).execute("SELECT count(*) FROM clients").fetchone()[0] == 1
    assert db.sync(folder, keep_db=True)["action"] == "dumped"
    assert db.status(folder)["status"] == "clean"
    assert "'hand'" in (folder / "sec.sql").read_text()


def test_rebuild_discards_a_hand_edit(folder):
    _hand_edit(folder)
    db.rebuild(folder)
    assert db.status(folder)["status"] == "clean"
    assert db.status(folder)["rows"]["clients"] == 0


def test_rebuild_drops_a_stale_journal(folder):
    (folder / "sec.db-journal").write_bytes(b"\x00" * 512)
    db.rebuild(folder)
    assert not (folder / "sec.db-journal").exists()
    assert db.status(folder)["status"] == "clean"


def test_corrupt_db_with_sql_is_rebuilt_on_write(folder):
    (folder / "sec.db").write_bytes(b"this is not a database" * 100)
    assert db.status(folder)["status"] == "missing-db"
    with db.write(folder) as conn:
        conn.execute("INSERT INTO clients(slug, name) VALUES('acme', 'Acme')")
    assert db.status(folder)["status"] == "clean"


def test_corrupt_db_without_sql_is_an_error(folder):
    (folder / "sec.sql").unlink()
    (folder / "sec.db").write_bytes(b"this is not a database" * 100)
    with pytest.raises(SecError) as e:
        db.connect(folder)
    assert e.value.code == "db-unreadable"


# -- schema versions --------------------------------------------------------

def _with_version(folder, n):
    sql = (folder / "sec.sql").read_text().replace("user_version=2", f"user_version={n}")
    (folder / "sec.sql").write_text(sql)
    (folder / "sec.db").unlink()


def test_older_schema_is_upgrade_required(folder):
    _with_version(folder, 1)
    with pytest.raises(SecError) as e:
        db.connect(folder)
    assert e.value.code == "upgrade-required" and e.value.details == {"from": 1, "to": 2}


def test_newer_schema_is_tool_too_old(folder):
    _with_version(folder, 3)
    with pytest.raises(SecError) as e:
        db.connect(folder, write=True)
    assert e.value.code == "tool-too-old" and e.value.details == {"found": 3, "supported": 2}
    assert not (folder / "sec.db").exists()


# -- review fixes ------------------------------------------------------------

def test_thousands_of_control_chars_round_trip_and_reload(folder):
    body = "line\r\n" * 2500 + "end\x01"
    with db.write(folder) as conn:
        conn.execute("INSERT INTO kb_docs VALUES('knowledge/big.md', 'Big', ?)", (body,))
    (folder / "sec.db").unlink()                     # a clone has only sec.sql
    assert db.connect(folder).execute("SELECT body FROM kb_docs").fetchone()[0] == body
    with db.write(folder) as conn:                   # rebuild + write
        assert conn.execute("SELECT body FROM kb_docs").fetchone()[0] == body
    assert db.status(folder)["status"] == "clean"


def test_literal_chunks_stay_shallow():
    lit = db.literal("\r" * 5000)
    assert lit.count("char(13)") == 5000 and lit.count("||") < 5100
    conn = _fresh()
    conn.execute("INSERT INTO meta VALUES('k', ?)", ("\r" * 5000,))
    assert db.dump(db.load(db.dump(conn))) == db.dump(conn)


def test_path_with_hash_and_question_mark(tmp_path):
    d = tmp_path / "a#b?c%d"
    db.init(d)
    c = sqlite3.connect(d / "sec.db")
    c.execute("INSERT INTO clients(slug, name) VALUES('hand', 'Hand')")
    c.commit()
    c.close()
    assert db.status(d)["status"] == "db-changed"
    assert not (tmp_path / "a").exists()


def test_locked_db_is_busy_not_rebuilt(folder):
    _hand_edit(folder)
    locker = sqlite3.connect(folder / "sec.db", isolation_level=None)
    locker.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(SecError) as e:
            db.connect(folder, write=True)
        assert e.value.code == "db-busy"
    finally:
        locker.execute("ROLLBACK")
        locker.close()
    assert db.status(folder)["status"] == "db-changed"   # the hand edit survived
    assert db.sync(folder)["action"] == "dumped"


def test_invalid_utf8_in_db_is_unreadable_not_rebuilt(folder):
    c = sqlite3.connect(folder / "sec.db")
    c.text_factory = bytes
    c.execute("INSERT INTO meta VALUES('k', CAST(x'ff' AS TEXT))")
    c.commit()
    c.close()
    with pytest.raises(SecError) as e:
        db.connect(folder, write=True)
    assert e.value.code == "db-unreadable" and (folder / "sec.db").exists()


def test_blob_and_real_values_are_db_invalid(folder):
    c = sqlite3.connect(folder / "sec.db")
    c.execute("INSERT INTO meta VALUES('k', x'0102')")
    c.commit()
    c.close()
    with pytest.raises(SecError) as e:
        db.status(folder)
    assert e.value.code == "db-invalid" and e.value.details["table"] == "meta"


def test_newer_sql_without_sync_is_tool_too_old(folder):
    (folder / "sec.sql").write_text("PRAGMA user_version=9;\nBEGIN TRANSACTION;\nCREATE TABLE x(a);\nCOMMIT;\n")
    (folder / "sec.db").unlink()
    with pytest.raises(SecError) as e:
        db.connect(folder)
    assert e.value.code == "tool-too-old"


def test_rebuild_never_leaves_the_db_missing(folder, monkeypatch):
    real_replace = db.os.replace
    seen = []

    def spy(src, dst):
        seen.append((folder / "sec.db").exists())
        return real_replace(src, dst)
    monkeypatch.setattr(db.os, "replace", spy)
    db.rebuild(folder)
    assert seen == [True]


# -- CLI --------------------------------------------------------------------

def test_cli_status_and_rebuild(folder, monkeypatch, capsys):
    import argparse

    from seclib import Context

    ctx = Context(data_dir=folder, config={}, source="--data")
    monkeypatch.setattr(db, "load_context", lambda _data: ctx)
    ns = argparse.Namespace(data=None, force=False)
    assert db._cmd_status(ns) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "clean"
    _hand_edit(folder)
    with pytest.raises(SecError) as e:
        db._cmd_rebuild(ns)
    assert e.value.code == "db-conflict"
    ns.force = True
    assert db._cmd_rebuild(ns) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["rebuilt"] is True and out["rows"]["clients"] == 0


def test_cli_is_registered_once():
    import argparse
    p = argparse.ArgumentParser()
    db.register(p.add_subparsers())
    assert p.parse_args(["db", "status"]).func is db._cmd_status


def test_cli_meta(folder, monkeypatch, capsys):
    import argparse

    from seclib import Context

    with db.write(folder) as conn:
        conn.execute("INSERT INTO meta VALUES('pending.notes', 'a note')")
    monkeypatch.setattr(db, "load_context", lambda _d: Context(data_dir=folder, config={}, source="--data"))
    assert db._cmd_meta(argparse.Namespace(data=None)) == 0
    assert json.loads(capsys.readouterr().out) == {"meta": {"pending.notes": "a note"}}
