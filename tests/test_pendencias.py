"""Pending items on SQLite (CONTRACTS v2 §3.2): same CLI and JSON as v1, rows instead of lines."""
import json

import pytest

from seclib import SecError, db, pending as P
from v2data import add_item, make_v2


@pytest.fixture
def folder(tmp_path):
    root = make_v2(tmp_path / "data")
    with db.write(root) as c:
        add_item(c, 1, account="Acme", project="Projeto X", what="Enviar o código",
                 context="sexta 2026-11-06", pair=4, subsection="Acme")
        add_item(c, 2, done=1, done_date="2026-11-05", account="Acme", what="Revisar", subsection="Acme")
        add_item(c, 3, account="Globex", what="Mandar proposta", context="2026-11-30",
                 source="DEXAMPLE01", subsection="Globex")
        add_item(c, 4, owner="parceiro", account="Acme", project="Projeto X",
                 what="Enviar o código", context="sexta 2026-11-06", pair=1)
        add_item(c, 5, owner="parceiro", done=1, done_date="2026-11-02", account="Globex", what="Ligar")
        add_item(c, 6, struck=1, account="Globex", what="Cancelado")
    return root


@pytest.fixture
def cli(folder, run_sec):
    def go(*args, ok=True):
        r = run_sec("--data", str(folder), *args)
        if ok:
            assert r.returncode == 0, r.stderr
        return r
    return go


def jout(r):
    return json.loads(r.stdout)


def test_item_format_matches_v1_line():
    it = P.Item(1, False, "2026-11-02", "A", "Acme", "Enviar", "ctx", project="Projeto X", pair=4,
                source="S1")
    assert it.format() == "- [ ] #1 2026-11-02 (A) | Acme › Projeto X | Enviar | ctx | par #4 | fonte S1"
    it.done, it.done_date, it.struck = True, "2026-11-05", True
    assert it.format().startswith("~~- [x] #1") and "feito 2026-11-05" in it.format()


def test_parse_item_line_roundtrips_format():
    line = "- [x] #2 2026-11-03 (S) | Acme | Revisar | — | feito 2026-11-05"
    assert P.parse_item_line(line).format() == line
    assert P.parse_item_line("~~" + line + "~~").struck
    assert P.parse_item_line("not an item") is None
    assert P.parse_item_line("- [ ] #x broken") == "broken"


def test_next_id_counts(cli):
    assert jout(cli("next-id")) == {"id": 7}
    assert jout(cli("counts")) == {"open": 2, "partner_open": {"parceiro": 1}, "done": 2, "struck": 1}


def test_list_order_and_filters(cli):
    out = jout(cli("list"))["sections"]
    assert [s["owner"] for s in out] == ["user", "parceiro"]
    assert out[0]["title"] == "Minhas (Fulano)" and out[1]["title"] == "Do Parceiro (só acompanhar)"
    assert [i["id"] for i in out[0]["items"]] == [1, 3]
    assert all(i["line"] is None for s in out for i in s["items"])
    assert [i["id"] for i in jout(cli("list", "--all"))["sections"][0]["items"]] == [1, 2, 3, 6]
    assert [i["id"] for i in jout(cli("list", "--done"))["sections"][1]["items"]] == [5]
    only = jout(cli("list", "--client", "acme", "--owner", "user"))["sections"]
    assert [s["owner"] for s in only] == ["user"] and [i["id"] for i in only[0]["items"]] == [1]


def test_item_json_shape_and_project_split(cli):
    item = jout(cli("list"))["sections"][0]["items"][0]
    assert item == {"id": 1, "done": False, "date": "2026-11-02", "origin": "A", "account": "Acme",
                    "project": "Projeto X", "what": "Enviar o código", "context": "sexta 2026-11-06",
                    "done_date": None, "pair": 4, "source": None, "owner": "user",
                    "subsection": "Acme", "line": None}


def test_add_uses_subsection_when_account_grouped_and_writes_dump(cli, folder):
    item = jout(cli("add", "--origin", "S", "--account", "Acme", "--what", "Novo", "--date", "2026-11-10"))["item"]
    assert item["id"] == 7 and item["subsection"] == "Acme" and item["context"] == "—"
    new = jout(cli("add", "--origin", "S", "--account", "Initech", "--what", "Outro"))["item"]
    assert new["subsection"] is None and new["id"] == 8
    sql = (folder / "sec.sql").read_text(encoding="utf-8")
    assert "'Novo'" in sql and db.status(folder)["status"] == "clean"


def test_add_pairs_both_ways(cli):
    new = jout(cli("add", "--owner", "parceiro", "--origin", "D", "--account", "Globex",
                   "--what", "Contrapartida", "--pair", "3"))["item"]
    assert new["pair"] == 3
    assert [i for s in jout(cli("list", "--all"))["sections"] for i in s["items"] if i["id"] == 3][0]["pair"] == new["id"]
    assert jout(cli("check", ok=False)) == {"ok": True, "problems": []}


def test_add_errors(cli):
    assert cli("add", "--owner", "nobody", "--origin", "A", "--account", "X", "--what", "y", ok=False).returncode == 2
    r = cli("add", "--origin", "A", "--account", "X", "--what", "y", "--pair", "99", ok=False)
    assert r.returncode == 2 and json.loads(r.stderr)["error"] == "pending-error"
    r = cli("add", "--origin", "A", "--account", "X", "--what", "y", "--date", "11/02", ok=False)
    assert json.loads(r.stderr)["error"] == "bad-date"


def test_done_reopen_change_one_dump_line(cli, folder):
    before = (folder / "sec.sql").read_text(encoding="utf-8").splitlines()
    assert jout(cli("done", "1", "--date", "2026-11-12"))["item"]["done_date"] == "2026-11-12"
    after = (folder / "sec.sql").read_text(encoding="utf-8").splitlines()
    assert sum(a != b for a, b in zip(before, after)) == 1 and len(before) == len(after)
    assert jout(cli("reopen", "1"))["item"]["done"] is False
    assert (folder / "sec.sql").read_text(encoding="utf-8").splitlines() == before


def test_done_twice_and_reopen_open_refused(cli):
    assert json.loads(cli("done", "2", ok=False).stderr)["error"] == "pending-error"
    assert json.loads(cli("reopen", "1", ok=False).stderr)["error"] == "pending-error"
    assert json.loads(cli("done", "99", ok=False).stderr)["error"] == "pending-error"


def test_edit_returns_before_and_clears_optional(cli):
    out = jout(cli("edit", "1", "--what", "Enviar v2", "--project", ""))
    assert out["before"]["what"] == "Enviar o código" and out["before"]["project"] == "Projeto X"
    assert out["item"]["what"] == "Enviar v2" and out["item"]["project"] is None
    assert cli("edit", "1", ok=False).returncode == 2


@pytest.mark.parametrize("bad", ["a | b", "a\nb", "a\rb"])
def test_invalid_field_refused_and_dump_unchanged(cli, folder, bad):
    before = (folder / "sec.sql").read_bytes()
    r = cli("add", "--origin", "A", "--account", "Acme", "--what", bad, ok=False)
    assert r.returncode == 2 and json.loads(r.stderr)["error"] == "invalid-field"
    assert (folder / "sec.sql").read_bytes() == before


def test_library_refuses_nul_but_allows_tab():
    with pytest.raises(SecError):
        P._validate_fields(what="a\x00b")
    P._validate_fields(what="a\tb")


def test_check_reports_problems(cli, folder):
    c = __import__("sqlite3").connect(folder / "sec.db")
    c.execute("UPDATE items SET pair = 99 WHERE id = 3")           # pair does not exist
    c.execute("UPDATE items SET pair = 1 WHERE id = 5")            # not linked back
    c.execute("UPDATE items SET done = 1, done_date = NULL WHERE id = 3")
    c.execute("UPDATE items SET done_date = '2026-11-01' WHERE id = 6")  # open with feito
    c.execute("UPDATE items SET owner = 'ghost' WHERE id = 2")
    c.commit(); c.close()
    r = cli("check", ok=False)
    assert r.returncode == 1
    out = jout(r)
    text = " ".join(p["problem"] for p in out["problems"])
    assert not out["ok"] and all(p["line"] is None for p in out["problems"])
    for frag in ("#3: pair #99 does not exist", "#5: pair #1 is not linked back",
                 "#3: is done without", "#6: is open but", "#2: owner 'ghost'"):
        assert frag in text, frag


def test_check_reports_conflict(cli, folder):
    import sqlite3
    c = sqlite3.connect(folder / "sec.db"); c.execute("UPDATE items SET what='x' WHERE id=1"); c.commit(); c.close()
    sql = folder / "sec.sql"
    sql.write_text(sql.read_text(encoding="utf-8").replace("COMMIT;", "INSERT INTO meta VALUES('k','v');\nCOMMIT;"), encoding="utf-8")
    r = cli("check", ok=False)
    assert r.returncode == 1 and "both changed" in r.stdout


def test_write_blocked_after_hand_edit(cli, folder):
    import sqlite3
    c = sqlite3.connect(folder / "sec.db"); c.execute("UPDATE items SET what='x' WHERE id=1"); c.commit(); c.close()
    r = cli("done", "1", ok=False)
    assert r.returncode == 2 and json.loads(r.stderr)["error"] == "snapshot-required"
    assert cli("list").returncode == 0  # reads still work


def test_activity_since(folder):
    from seclib import Context
    ctx = Context(data_dir=folder, config={}, source="--data")
    done, opened = P.activity_since(ctx, "2026-11-03")
    assert [i["id"] for i in done] == [2] and opened == []
    done, opened = P.activity_since(ctx, "2026-11-02")
    assert [i["id"] for i in done] == [2, 5] and [i["id"] for i in opened] == [1, 2, 3, 4, 5]


def test_old_schema_requires_upgrade(tmp_path, run_sec):
    root = make_v2(tmp_path / "old")
    (root / "sec.toml").write_text((root / "sec.toml").read_text().replace("schema = 2", "schema = 1"))
    r = run_sec("--data", str(root), "list")
    assert r.returncode == 2 and json.loads(r.stderr)["error"] == "upgrade-required"


@pytest.mark.parametrize("ch", ["\x85", " ", " ", "\x9f"])
def test_c1_and_line_separators_are_refused(ch):
    with pytest.raises(SecError):
        P._validate_fields(what=f"a{ch}b")
