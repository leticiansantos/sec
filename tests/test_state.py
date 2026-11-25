"""State file, atomic writes and tmp cleanup."""
import contextlib
import json
from datetime import datetime, timezone

import pytest

from seclib import SecError, db, state as st
from v2data import make_v2

CFG = {"slack": {"self_dm_channel": "DEXAMPLE01"}, "pending_doc": {"google_doc_id": "doc-example-01"}}


def test_missing_rows_give_default_and_write_nothing(tmp_path):
    root = make_v2(tmp_path / "d")
    before = (root / "sec.sql").read_bytes()
    with contextlib.closing(db.connect(root)) as conn:
        data = st.load_state(conn, CFG)
    assert data["slack"]["channel"] == "DEXAMPLE01" and data["slack"]["imported_ts"] == []
    assert (root / "sec.sql").read_bytes() == before


def test_save_load_roundtrip_one_row_per_key(tmp_path):
    root = make_v2(tmp_path / "d")
    data = st.default_state(CFG)
    data["extra"] = {"k": [1, 2]}
    with db.write(root) as conn:
        st.save_state(conn, data)
    with contextlib.closing(db.connect(root)) as conn:
        assert [r[0] for r in conn.execute("SELECT key FROM state ORDER BY key")] == ["extra", "gdoc", "installed_at", "slack", "version"]
        assert st.load_state(conn, CFG) == data
    assert "INSERT INTO state VALUES('version','1');" in (root / "sec.sql").read_text(encoding="utf-8")


def test_save_replaces_removed_keys(tmp_path):
    root = make_v2(tmp_path / "d")
    with db.write(root) as conn:
        st.save_state(conn, {**st.default_state(CFG), "extra": 1})
    with db.write(root) as conn:
        st.save_state(conn, st.default_state(CFG))
    with contextlib.closing(db.connect(root)) as conn:
        assert "extra" not in st.load_state(conn, CFG)


def test_failed_write_keeps_old_state(tmp_path):
    root = make_v2(tmp_path / "d")
    with db.write(root) as conn:
        st.save_state(conn, st.default_state(CFG))
    before = (root / "sec.sql").read_bytes()
    with pytest.raises(TypeError):
        with db.write(root) as conn:
            st.save_state(conn, {**st.default_state(CFG), "bad": object()})
    assert (root / "sec.sql").read_bytes() == before


def test_set_pull_merges_dedups_and_never_goes_back():
    d = st.default_state(CFG)
    st.set_pull(d, "1700000200.000100", ["1700000100.000100"], ["1700000200.000100"])
    st.set_pull(d, "1700000100.000100", ["1700000100.000100", "1700000300.000100"], [])
    assert d["slack"]["imported_ts"] == ["1700000100.000100", "1700000300.000100"]
    assert d["slack"]["last_pull_ts"] == "1700000200.000100"


def test_set_pull_rejects_bad_ts():
    with pytest.raises(SecError) as e:
        st.set_pull(st.default_state(CFG), "yesterday", [], [])
    assert e.value.code == "bad-ts"


def test_set_gdoc_records_version():
    d = st.set_gdoc(st.default_state(CFG), 42, datetime(2026, 11, 24, tzinfo=timezone.utc))
    assert d["gdoc"]["last_version"] == "42" and d["gdoc"]["last_import_at"].startswith("2026-11-24")


def test_bad_shape_is_an_error(tmp_path):
    root = make_v2(tmp_path / "d")
    with db.write(root) as conn:
        conn.execute("INSERT INTO state VALUES('slack', '[1]')")
    with contextlib.closing(db.connect(root)) as conn, pytest.raises(SecError) as e:
        st.load_state(conn, CFG)
    assert e.value.code == "state-invalid"


def test_parse_state_json():
    assert st.parse_state_json(json.dumps(st.default_state(CFG)))["version"] == 1
    with pytest.raises(SecError):
        st.parse_state_json("{nope")


def test_clean_tmp(tmp_path):
    (tmp_path / "tmp").mkdir()
    (tmp_path / "tmp" / "h.json").write_text("{}")
    assert st.clean_tmp(tmp_path) == ["h.json"]
    assert not (tmp_path / "tmp").exists()
    assert st.clean_tmp(tmp_path) == []


def test_cli_roundtrip(tmp_path, run_sec):
    root = make_v2(tmp_path / "d")
    base = ["--data", str(root)]
    r = run_sec(*base, "state", "set-pull", "--last-ts", "1700000100.000100",
                "--imported", "1700000100.000100", "--skipped", "1700000050.000100")
    assert r.returncode == 0, r.stderr
    got = json.loads(run_sec(*base, "state", "get").stdout)
    assert got["slack"]["last_pull_ts"] == "1700000100.000100"
    assert got["slack"]["skipped_ts"] == ["1700000050.000100"]
    assert json.loads(run_sec(*base, "state", "set-gdoc", "--version", "7").stdout)["last_version"] == "7"
    assert db.status(root)["status"] == "clean"
    (root / "state" / "tmp").mkdir(parents=True)
    (root / "state" / "tmp" / "x.json").write_text("{}")
    assert json.loads(run_sec(*base, "state", "clean").stdout) == {"removed": ["x.json"]}


def test_set_pull_compares_ts_exactly():
    d = st.default_state(CFG)
    st.set_pull(d, "1700000000.000101", [], [])
    st.set_pull(d, "1700000000.000100", [], [])  # 0.000001 older: must not win
    assert d["slack"]["last_pull_ts"] == "1700000000.000101"
    st.set_pull(d, "1700000000.000102", [], [])
    assert d["slack"]["last_pull_ts"] == "1700000000.000102"
