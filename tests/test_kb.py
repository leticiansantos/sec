"""kb: knowledge documents in the kb_docs table (library + CLI)."""
from __future__ import annotations

import json
import sqlite3

import pytest

from seclib import SecError, kb

DDL = "CREATE TABLE kb_docs (path TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL) WITHOUT ROWID;"


def _schema() -> str:
    try:
        from seclib import db
        return db.SCHEMA_SQL
    except (ImportError, AttributeError):
        return DDL


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(_schema())
    docs = {
        "knowledge/people.md": "# People\n\nAna Exemplo: Solutions Architect\n",
        "knowledge/sources/slack.md": "# Slack\n\nCanal de notas: use o prefixo\nAção rápida\n",
        "knowledge/sources/drive.md": "no heading here\n",
    }
    for path, body in docs.items():
        c.execute("INSERT INTO kb_docs VALUES (?, ?, ?)", (path, kb.title_of(body, path), body))
    return c


def test_normalize_path_accepts_short_forms():
    assert kb.normalize_path("sources/slack") == "knowledge/sources/slack.md"
    assert kb.normalize_path("knowledge/people.md") == "knowledge/people.md"
    assert kb.normalize_path("people") == "knowledge/people.md"


@pytest.mark.parametrize("bad", ["../x", "knowledge/../x", "a//b", "Sources/Slack", "x y", "", ".md"])
def test_normalize_path_rejects(bad):
    with pytest.raises(SecError) as err:
        kb.normalize_path(bad)
    assert err.value.code == "invalid-path"


def test_title_from_heading_or_stem():
    assert kb.title_of("intro\n# Real Title\n", "knowledge/x.md") == "Real Title"
    assert kb.title_of("no heading\n", "knowledge/sources/drive.md") == "drive"


def test_list_ordered_with_sizes(conn):
    docs = kb.list_docs(conn)
    assert [d["path"] for d in docs] == sorted(d["path"] for d in docs)
    people = next(d for d in docs if d["path"] == "knowledge/people.md")
    assert people == {"path": "knowledge/people.md", "title": "People", "bytes": 43, "lines": 3}


def test_show_and_not_found_with_candidates(conn):
    assert kb.get_doc(conn, "sources/slack")["title"] == "Slack"
    with pytest.raises(SecError) as err:
        kb.get_doc(conn, "sources/slak")
    assert err.value.code == "kb-not-found"
    assert "knowledge/sources/slack.md" in err.value.details["candidates"]


def test_search_folds_case_and_accents(conn):
    out = kb.search(conn, "acao RAPIDA")
    assert out["matches"] == [{"path": "knowledge/sources/slack.md", "title": "Slack",
                               "line": 4, "text": "Ação rápida"}]
    assert out["truncated"] is False


def test_search_prefix_and_limit(conn):
    assert kb.search(conn, "e", prefix="sources")["matches"]
    assert all(m["path"].startswith("knowledge/sources/") for m in kb.search(conn, "e", prefix="sources")["matches"])
    out = kb.search(conn, "e", limit=1)
    assert len(out["matches"]) == 1 and out["truncated"] is True


def test_search_validates(conn):
    for kwargs in ({"query": "  "}, {"query": "x", "limit": 0}, {"query": "x", "limit": 501}):
        with pytest.raises(SecError):
            kb.search(conn, **kwargs)


def test_search_text_is_capped(conn):
    conn.execute("INSERT INTO kb_docs VALUES ('knowledge/long.md', 'long', ?)", ("needle " + "x" * 500,))
    hit = kb.search(conn, "needle", prefix="long")["matches"][0]
    assert len(hit["text"]) == 200


def test_put_creates_then_replaces_with_diff(conn):
    out = kb.put(conn, "notes/new", "# Fresh\nline\n")
    assert out["created"] is True and out["doc"]["title"] == "Fresh"
    assert "+line" in out["diff"]
    again = kb.put(conn, "notes/new", "# Fresh\nchanged\n")
    assert again["created"] is False
    assert "-line" in again["diff"] and "+changed" in again["diff"]
    assert kb.get_doc(conn, "notes/new")["body"] == "# Fresh\nchanged\n"


def test_put_rejects_control_chars_and_size(conn):
    with pytest.raises(SecError) as err:
        kb.put(conn, "x", "bad\x00body")
    assert err.value.code == "invalid-field"
    with pytest.raises(SecError) as err:
        kb.put(conn, "x", "a" * (256 * 1024 + 1))
    assert err.value.code == "body-too-large"
    assert conn.execute("SELECT count(*) FROM kb_docs WHERE path = 'knowledge/x.md'").fetchone()[0] == 0


def test_put_keeps_tabs_and_newlines(conn):
    kb.put(conn, "tabs", "a\tb\nc\n")
    assert kb.get_doc(conn, "tabs")["body"] == "a\tb\nc\n"


# --- CLI (needs seclib.db from T2) ---------------------------------------------------

@pytest.fixture
def cli_data(data_dir):
    db = pytest.importorskip("seclib.db")
    if not hasattr(db, "init") or not (data_dir / "sec.toml").exists():
        pytest.skip("db.init or fixture data folder not available yet")
    toml = data_dir / "sec.toml"  # the shared fixture may still be schema 1 (owned by T10)
    toml.write_text(toml.read_text(encoding="utf-8").replace("schema = 1", "schema = 2"), encoding="utf-8")
    db.init(data_dir)
    with db.write(data_dir) as c:
        kb.put(c, "people", "# People\nAna Exemplo\n")
    return data_dir


def test_cli_list_show_search(cli_data, run_sec):
    base = ["--data", str(cli_data), "kb"]
    listed = json.loads(run_sec(*base, "list").stdout)
    assert [d["path"] for d in listed["docs"]] == ["knowledge/people.md"]
    shown = json.loads(run_sec(*base, "show", "people").stdout)
    assert shown["doc"]["body"] == "# People\nAna Exemplo\n"
    found = json.loads(run_sec(*base, "search", "exemplo").stdout)
    assert found["matches"][0]["line"] == 2
    missing = run_sec(*base, "show", "nope")
    assert missing.returncode == 2 and json.loads(missing.stderr)["error"] == "kb-not-found"


def test_cli_put_requires_tmp(cli_data, run_sec, tmp_path):
    outside = tmp_path / "x.md"
    outside.write_text("# X\n", encoding="utf-8")
    proc = run_sec("--data", str(cli_data), "kb", "put", "x", "--from", str(outside))
    assert proc.returncode == 2 and json.loads(proc.stderr)["error"] == "path-outside-tmp"
    tmp = cli_data / "state" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "x.md").write_text("# X\n", encoding="utf-8")
    ok = run_sec("--data", str(cli_data), "kb", "put", "x", "--from", str(tmp / "x.md"))
    assert ok.returncode == 0 and json.loads(ok.stdout)["created"] is True
