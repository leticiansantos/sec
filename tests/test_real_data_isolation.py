"""The dev test suite can never reach the person's real data folder."""
from __future__ import annotations

import os
from pathlib import Path

from seclib import SecError, config


def test_pointer_file_is_not_read_when_sec_data_dir_names_a_real_folder(tmp_path, monkeypatch):
    """Even with the real HOME back in place, a valid SEC_DATA_DIR wins over ~/.config/sec/path."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "sec.toml").write_text("schema = 2\n")
    monkeypatch.setenv("HOME", str(_real_home()))
    monkeypatch.setenv("SEC_DATA_DIR", str(data))
    path, source = config.resolve_data_dir(None)
    assert path == data.resolve() and source == "SEC_DATA_DIR"


def test_explicit_data_never_falls_through_to_the_pointer(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(_real_home()))
    try:
        config.resolve_data_dir(str(tmp_path / "missing"))
    except SecError as err:
        assert err.code == "data-dir-not-found" and err.details["tried"] == ["--data"]
    else:
        raise AssertionError("an invalid --data must be an error")


def test_default_isolation_resolves_nothing():
    try:
        config.resolve_data_dir(None)
    except SecError as err:
        assert err.code == "data-dir-not-found"
    else:
        raise AssertionError("the isolated environment resolved a data folder")


def _real_home() -> Path:
    import pwd
    return Path(pwd.getpwuid(os.getuid()).pw_dir)
