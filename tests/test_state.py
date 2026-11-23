"""State file, atomic writes and tmp cleanup."""
import json
from datetime import datetime, timezone

import pytest

from seclib import SecError, state as st

CFG = {"slack": {"self_dm_channel": "DEXAMPLE01"}, "pending_doc": {"google_doc_id": "doc-example-01"}}


def test_missing_file_gives_default_and_writes_nothing(tmp_path):
    data = st.load_state(tmp_path / "state", CFG)
    assert data["slack"]["channel"] == "DEXAMPLE01" and data["slack"]["imported_ts"] == []
    assert not (tmp_path / "state").exists()


def test_save_is_atomic_and_leaves_no_temp(tmp_path):
    sdir = tmp_path / "state"
    st.save_state(sdir, st.default_state(CFG))
    assert [p.name for p in sdir.iterdir()] == ["sec-state.json"]
    assert json.loads((sdir / "sec-state.json").read_text())["version"] == 1


def test_save_failure_keeps_old_file(tmp_path):
    sdir = tmp_path / "state"
    st.save_state(sdir, st.default_state(CFG))
    with pytest.raises(TypeError):
        st.save_state(sdir, {"bad": object()})
    assert json.loads((sdir / "sec-state.json").read_text())["version"] == 1
    assert [p.name for p in sdir.iterdir()] == ["sec-state.json"]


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


def test_corrupt_state_is_an_error(tmp_path):
    (tmp_path / "sec-state.json").write_text("{nope")
    with pytest.raises(SecError) as e:
        st.load_state(tmp_path, CFG)
    assert e.value.code == "state-invalid"


def test_clean_tmp(tmp_path):
    (tmp_path / "tmp").mkdir()
    (tmp_path / "tmp" / "h.json").write_text("{}")
    assert st.clean_tmp(tmp_path) == ["h.json"]
    assert not (tmp_path / "tmp").exists()
    assert st.clean_tmp(tmp_path) == []


def test_cli_roundtrip(data_dir, run_sec):
    base = ["--data", str(data_dir)]
    r = run_sec(*base, "state", "set-pull", "--last-ts", "1700000100.000100",
                "--imported", "1700000100.000100", "--skipped", "1700000050.000100")
    assert r.returncode == 0, r.stderr
    got = json.loads(run_sec(*base, "state", "get").stdout)
    assert got["slack"]["last_pull_ts"] == "1700000100.000100"
    assert got["slack"]["skipped_ts"] == ["1700000050.000100"]
    assert json.loads(run_sec(*base, "state", "set-gdoc", "--version", "7").stdout)["last_version"] == "7"
    (data_dir / "state" / "tmp").mkdir()
    (data_dir / "state" / "tmp" / "x.json").write_text("{}")
    assert json.loads(run_sec(*base, "state", "clean").stdout) == {"removed": ["x.json"]}


def test_set_pull_compares_ts_exactly():
    d = st.default_state(CFG)
    st.set_pull(d, "1700000000.000101", [], [])
    st.set_pull(d, "1700000000.000100", [], [])  # 0.000001 older: must not win
    assert d["slack"]["last_pull_ts"] == "1700000000.000101"
    st.set_pull(d, "1700000000.000102", [], [])
    assert d["slack"]["last_pull_ts"] == "1700000000.000102"
