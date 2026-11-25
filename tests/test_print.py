"""print-latest and print-copy with synthetic image files."""
import json
import os
import time

import pytest

from seclib import SecError, printcmd

NOW = 1_700_000_000.0

@pytest.fixture
def data_dir(data_dir):
    """Shared fixture upgraded to schema 2 (sec.db + sec.sql)."""
    from v2_helpers import to_v2
    return to_v2(data_dir)



def touch(path, age_min, data=b"synthetic"):
    path.write_bytes(data)
    t = NOW - age_min * 60
    os.utime(path, (t, t))
    return path


def test_latest_newest_first_and_age_filter(tmp_path):
    touch(tmp_path / "synthetic-old.png", 120)
    touch(tmp_path / "synthetic-a.png", 20)
    touch(tmp_path / "synthetic-b.JPG", 5)
    touch(tmp_path / "notes.txt", 1)
    touch(tmp_path / ".hidden.png", 1)
    got = printcmd.find_latest([tmp_path], 30, now=NOW)
    assert [c["path"].rsplit("/", 1)[1] for c in got] == ["synthetic-b.JPG", "synthetic-a.png"]
    assert got[0]["mtime"].endswith("-03:00")


def test_latest_ignores_future_files_and_missing_dirs(tmp_path):
    touch(tmp_path / "synthetic-future.png", -10)
    assert printcmd.find_latest([tmp_path, tmp_path / "nope"], 30, now=NOW) == []


def test_latest_dedups_same_file_in_two_dirs(tmp_path):
    touch(tmp_path / "synthetic-a.png", 1)
    assert len(printcmd.find_latest([tmp_path, tmp_path / "."], 30, now=NOW)) == 1


def test_copy_names_and_never_overwrites(tmp_path):
    src = touch(tmp_path / "synthetic-shot.png", 1)
    a = printcmd.copy_asset(src, tmp_path / "assets", "acme", "architecture", "2026-11-24")
    b = printcmd.copy_asset(src, tmp_path / "assets", "acme", "architecture", "2026-11-24")
    assert a.name == "acme-architecture-2026-11-24.png"
    assert b.name == "acme-architecture-2026-11-24-2.png"
    assert a.read_bytes() == b"synthetic"


@pytest.mark.parametrize("slug,topic", [("../x", "t"), ("Acme", "t"), ("acme", "a b"), ("acme", "")])
def test_copy_rejects_bad_names(tmp_path, slug, topic):
    src = touch(tmp_path / "synthetic-shot.png", 1)
    with pytest.raises(SecError) as e:
        printcmd.copy_asset(src, tmp_path / "assets", slug, topic, "2026-11-24")
    assert e.value.code == "invalid-name"
    assert not (tmp_path / "assets").exists()


def test_copy_rejects_non_image_and_missing(tmp_path):
    txt = tmp_path / "secret.txt"
    txt.write_text("x")
    with pytest.raises(SecError) as e:
        printcmd.copy_asset(txt, tmp_path / "assets", "acme", "t", "2026-11-24")
    assert e.value.code == "not-an-image"
    with pytest.raises(SecError) as e:
        printcmd.copy_asset(tmp_path / "gone.png", tmp_path / "assets", "acme", "t", "2026-11-24")
    assert e.value.code == "file-not-found"


def test_cli_copy_and_latest(data_dir, tmp_path, run_sec, isolated_env):
    desk = isolated_env / "Desktop"
    desk.mkdir()
    src = touch(desk / "synthetic-shot.png", 0)
    os.utime(src, (time.time(), time.time()))
    base = ["--data", str(data_dir)]
    out = json.loads(run_sec(*base, "print-latest", env={"HOME": str(isolated_env)}).stdout)
    assert [c["path"].rsplit("/", 1)[1] for c in out["candidates"]] == ["synthetic-shot.png"]
    r = run_sec(*base, "print-copy", str(src), "--client", "acme", "--topic", "diagram",
                env={"HOME": str(isolated_env)})
    assert r.returncode == 0, r.stderr
    asset = json.loads(r.stdout)["asset"]
    assert asset.startswith("knowledge/clients/assets/acme-diagram-") and (data_dir / asset).is_file()
