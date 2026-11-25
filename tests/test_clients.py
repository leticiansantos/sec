"""Clients on SQLite (CONTRACTS v2 §3.4, §4.4). Synthetic data only."""
import contextlib
import json

import pytest

from seclib import SecError, clients, db
from v2data import add_item, make_v2


@pytest.fixture
def folder(tmp_path):
    root = make_v2(tmp_path / "data")
    with db.write(root) as c:
        clients.create_client(c, "Acme", ["Acme Corp", "ACM"])
        clients.create_client(c, "Globex")
        clients.create_client(c, "Açaí Ltda", ["Acai"])
        add_item(c, 1, account="Acme", what="Send the demo")
        add_item(c, 2, account="acm", what="Alias match")
        add_item(c, 3, account="Acme", done=1, done_date="2026-11-05", what="Done one")
        add_item(c, 4, account="Globex", what="Other client")
    return root


@pytest.fixture
def cli(folder, run_sec):
    def go(*args, ok=True, **kw):
        r = run_sec("--data", str(folder), *args, **kw)
        assert (r.returncode == 0) == ok, r.stderr + r.stdout
        return r
    return go


def out(r):
    return json.loads(r.stdout)


def err(r):
    return json.loads(r.stderr)


def sql(folder):
    return (folder / "sec.sql").read_text(encoding="utf-8").splitlines()


# ---- names
@pytest.mark.parametrize("name,slug", [("Acme", "acme"), ("  Açaí Ltda. ", "acai-ltda"),
                                       ("Grupo São João / BR", "grupo-sao-joao-br"), ("", "")])
def test_slugify(name, slug):
    assert clients.slugify(name) == slug


@pytest.mark.parametrize("title,kind", [("People", "people"), ("Pessoas", "text"), ("Log of things", "log"),
                                        ("Projects 2026", "projects"), ("Tech stack", "stack"),
                                        ("Notes", "text"), ("Stack", "stack")])
def test_section_kind(title, kind):
    assert clients.section_kind(title) == kind


def test_resolve_by_name_alias_slug_and_accents(folder):
    with contextlib.closing(db.connect(folder)) as c:
        for n in ("Acme", "ACME", "acme corp", " Acm ", "acme"):
            assert clients.resolve(c, n)["slug"] == "acme"
        assert clients.resolve(c, "ACAI")["slug"] == "acai-ltda"
        with pytest.raises(SecError) as e:
            clients.resolve(c, "!!!")
        assert e.value.code == "invalid-name"


def test_candidates_for_typo_and_partial(folder):
    with contextlib.closing(db.connect(folder)) as c:
        rows = clients.load_rows(c)
    assert [x["slug"] for x in clients.candidates("Acmee", rows)] == ["acme"]
    assert [x["slug"] for x in clients.candidates("Globex Corporation", rows)] == ["globex"]
    assert clients.candidates("Initech", rows) == [] and clients.candidates("Ac", rows) == []


# ---- reads
def test_accounts_ordered_by_folded_name(cli):
    got = out(cli("accounts"))["accounts"]
    assert [a["slug"] for a in got] == ["acai-ltda", "acme", "globex"]  # "acai" < "acme" once folded
    assert got[1] == {"name": "Acme", "slug": "acme", "aliases": ["Acme Corp", "ACM"]}


def test_client_read_shape(cli):
    got = out(cli("client", "acme corp"))
    assert got["client"] == {"slug": "acme", "name": "Acme", "path": None, "exists": True}
    assert [i["id"] for i in got["pending"]] == [1, 2]            # open, by name/alias/slug; done #3 excluded
    assert got["aliases"] == ["Acme Corp", "ACM"]
    assert got["people"] == {"columns": ["Name", "Role", "Area", "Notes"], "rows": []}
    assert got["stack"] == [] and got["projects"] == [] and got["log"] == [] and got["log_head"] == []
    assert [(s["pos"], s["kind"], s["title"]) for s in got["sections"]] == [
        (1, "people", "People"), (2, "stack", "Stack"), (3, "projects", "Projects"), (4, "log", "Log")]


def test_client_unknown_and_ambiguous(cli, folder):
    assert out(cli("client", "Acmee")) == {"client": None, "candidates": [
        {"name": "Acme", "slug": "acme", "path": None}]}
    assert out(cli("client", "Initech")) == {"client": None, "candidates": []}
    cli("client-new", "Acme Labs", "--alias", "Labs")
    cli("client-alias", "Acme Labs", "--add", "Other")
    c = db.connect(folder, write=True)
    c.execute("UPDATE clients SET aliases='[\"ACM\"]' WHERE slug='acme-labs'")  # force a shared alias
    c.close()
    sync = db.sync(folder)  # dump the hand edit
    assert sync["action"] == "dumped"
    got = out(cli("client", "ACM"))
    assert got["client"] is None and sorted(x["slug"] for x in got["candidates"]) == ["acme", "acme-labs"]
    assert err(cli("client-log", "ACM", "--summary", "x", "--source", "y", ok=False))["error"] == "ambiguous-client"


def test_client_requires_a_name_with_letters(cli):
    assert err(cli("client", "!!!", ok=False))["error"] == "invalid-name"


# ---- client-new
def test_client_new_creates_default_sections_and_renders(cli, folder):
    got = out(cli("client-new", "Initech Brasil", "--alias", "Initech"))
    assert got == {"client": {"slug": "initech-brasil", "name": "Initech Brasil", "path": None, "exists": True}}
    md = out(cli("client", "initech", "--md"))["markdown"]
    assert md == ("# Initech Brasil\n\nAliases: Initech\n\n## People\n\n| Name | Role | Area | Notes |\n"
                  "|---|---|---|---|\n\n## Stack\n\n## Projects\n\n## Log\n")
    assert out(cli("client-new", "Hooli"))["client"]["slug"] == "hooli"
    assert "Aliases: —" in out(cli("client", "hooli", "--md"))["markdown"]


@pytest.mark.parametrize("args", [("Acme",), ("acme corp",), ("New One", "--alias", "ACM"), ("New", "--alias", "Globex")])
def test_client_new_exists(cli, args):
    r = cli("client-new", *args, ok=False)
    assert err(r)["error"] == "client-exists" and r.returncode == 2


def test_client_new_invalid(cli):
    assert err(cli("client-new", "!!!", ok=False))["error"] == "invalid-name"
    assert err(cli("client-new", "Bad\nName", ok=False))["error"] == "invalid-field"


# ---- client-alias
def test_client_alias(cli, folder):
    got = out(cli("client-alias", "Globex", "--add", "GLX"))
    assert got["aliases"] == ["GLX"] and got["client"]["slug"] == "globex"
    assert out(cli("client-alias", "globex", "--add", "glx"))["aliases"] == ["GLX"]  # no duplicate
    assert "Aliases: GLX" in out(cli("client", "GLX", "--md"))["markdown"]
    r = cli("client-alias", "Globex", "--add", "Acme Corp", ok=False)
    assert err(r)["error"] == "alias-taken"


def test_unknown_client_errors_carry_candidates(cli):
    e = err(cli("client-alias", "Acmee", "--add", "x", ok=False))
    assert e["error"] == "unknown-client" and e["details"]["candidates"][0]["slug"] == "acme"


# ---- people
def test_client_person_named_and_cells(cli, folder):
    got = out(cli("client-person", "Acme", "--name", "Ana Exemplo", "--role", "CTO",
                  "--notes", "Sponsor", "--cell", "area=Data"))
    assert got["columns"] == ["Name", "Role", "Area", "Notes"]
    assert got["person"] == {"id": 1, "cells": ["Ana Exemplo", "CTO", "Data", "Sponsor"]}
    assert out(cli("client-person", "Acme", "--cell", "Name=Beto"))["person"] == {
        "id": 2, "cells": ["Beto", "", "", ""]}
    md = out(cli("client", "Acme", "--md"))["markdown"]
    assert "| Ana Exemplo | CTO | Data | Sponsor |\n| Beto |  |  |  |\n" in md


def test_client_person_errors(cli):
    e = err(cli("client-person", "Acme", "--name", "A", "--added", "2026-11-01", ok=False))
    assert e["error"] == "unknown-column" and e["details"]["columns"] == ["Name", "Role", "Area", "Notes"]
    assert err(cli("client-person", "Acme", "--role", "CTO", ok=False))["error"] == "invalid-field"
    assert err(cli("client-person", "Acme", "--cell", "Nope=1", "--name", "A", ok=False))["error"] == "unknown-column"
    assert err(cli("client-person", "Acme", "--name", "A | B", ok=False))["error"] == "invalid-field"
    assert err(cli("client-person", "Acme", "--name", "A\tB", ok=False))["error"] == "invalid-field"
    assert err(cli("client-person", "Acme", "--name", "A", "--cell", "bad", ok=False))["error"] == "invalid-field"


# ---- stack / projects / log
def test_client_add_and_log(cli, folder):
    assert out(cli("client-add", "Acme", "--kind", "stack", "--text", "Spark on AWS"))["entry"] == {
        "id": 1, "kind": "stack", "text": "Spark on AWS"}
    assert out(cli("client-add", "Acme", "--kind", "projects", "--text", "Migration"))["entry"]["id"] == 1
    assert out(cli("client-add", "Globex", "--kind", "stack", "--text", "Kafka"))["entry"]["id"] == 2
    e1 = out(cli("client-log", "Acme", "--summary", "Kickoff held", "--source", "chat", "--date", "2026-11-10"))["entry"]
    assert e1 == {"id": 1, "kind": "log", "date": "2026-11-10", "text": "Kickoff held _(fonte: chat)_"}
    out(cli("client-log", "Acme", "--summary", "Second", "--source", "doc", "--date", "2026-11-12"))
    got = out(cli("client", "Acme"))
    assert got["log_head"] == ["- 2026-11-12: Second _(fonte: doc)_", "- 2026-11-10: Kickoff held _(fonte: chat)_"]
    assert [e["id"] for e in got["log"]] == [2, 1]
    assert got["stack"] == [{"id": 1, "text": "Spark on AWS"}]
    md = out(cli("client", "Acme", "--md"))["markdown"]
    assert md.endswith("## Stack\n\n- Spark on AWS\n\n## Projects\n\n- Migration\n\n## Log\n\n"
                       "- 2026-11-12: Second _(fonte: doc)_\n- 2026-11-10: Kickoff held _(fonte: chat)_\n")


def test_client_log_defaults_to_today_and_validates(cli):
    e = out(cli("client-log", "Acme", "--summary", "S", "--source", "x"))["entry"]
    assert len(e["date"]) == 10
    assert err(cli("client-log", "Acme", "--summary", "S", "--source", "x", "--date", "1/2", ok=False))["error"] == "bad-date"
    assert err(cli("client-log", "Acme", "--summary", "a\nb", "--source", "x", ok=False))["error"] == "invalid-field"


def test_pipe_allowed_in_text_but_not_cells(cli):
    cli("client-add", "Acme", "--kind", "stack", "--text", "a | b")
    assert err(cli("client-person", "Acme", "--name", "a|b", ok=False))["error"] == "invalid-field"


def test_missing_section_is_created_on_demand(cli, folder):
    c = db.connect(folder, write=True)
    c.execute("DELETE FROM client_sections WHERE client='globex' AND kind='log'")
    c.close()
    db.sync(folder)
    cli("client-log", "Globex", "--summary", "S", "--source", "x", "--date", "2026-11-01")
    assert [s["kind"] for s in out(cli("client", "Globex"))["sections"]] == ["people", "stack", "projects", "log"]


# ---- edit / move
def test_client_edit_each_kind(cli):
    cli("client-person", "Acme", "--name", "Ana Exemplo", "--role", "CTO")
    cli("client-add", "Acme", "--kind", "projects", "--text", "Old")
    cli("client-log", "Acme", "--summary", "S", "--source", "x", "--date", "2026-11-01")
    got = out(cli("client-edit", "Acme", "--kind", "people", "--id", "1", "--cell", "Role=CEO"))
    assert got["entry"]["cells"][1] == "CEO" and got["before"]["cells"][1] == "CTO"
    got = out(cli("client-edit", "Acme", "--kind", "projects", "--id", "1", "--text", "New"))
    assert got["entry"] == {"id": 1, "kind": "projects", "text": "New"} and got["before"]["text"] == "Old"
    got = out(cli("client-edit", "Acme", "--kind", "log", "--id", "1", "--text", "Fixed"))
    assert got["entry"]["text"] == "Fixed" and got["entry"]["date"] == "2026-11-01"


def test_client_edit_errors(cli):
    cli("client-add", "Acme", "--kind", "stack", "--text", "x")
    assert err(cli("client-edit", "Acme", "--kind", "stack", "--id", "9", "--text", "y", ok=False))["error"] == "entry-not-found"
    assert err(cli("client-edit", "Globex", "--kind", "stack", "--id", "1", "--text", "y", ok=False))["error"] == "entry-not-found"
    assert err(cli("client-edit", "Acme", "--kind", "stack", "--id", "1", ok=False))["error"] == "invalid-field"
    assert err(cli("client-edit", "Acme", "--kind", "people", "--id", "1", "--text", "y", ok=False))["error"] == "invalid-field"


def test_client_move(cli, folder):
    cli("client-add", "Acme", "--kind", "stack", "--text", "Kafka")
    cli("client-person", "Acme", "--name", "Ana Exemplo", "--role", "CTO")
    cli("client-log", "Acme", "--summary", "S", "--source", "x", "--date", "2026-11-01")
    got = out(cli("client-move", "--kind", "stack", "--id", "1", "--to", "globex"))
    assert got == {"entry": {"id": 1, "kind": "stack", "text": "Kafka"}, "from": "acme", "to": "globex"}
    assert out(cli("client", "Acme"))["stack"] == [] and out(cli("client", "Globex"))["stack"][0]["text"] == "Kafka"
    assert out(cli("client-move", "--kind", "people", "--id", "1", "--to", "Globex"))["entry"]["cells"][0] == "Ana Exemplo"
    assert out(cli("client-move", "--kind", "log", "--id", "1", "--to", "Globex"))["entry"]["date"] == "2026-11-01"
    assert err(cli("client-move", "--kind", "log", "--id", "1", "--to", "Globex", ok=False))["error"] == "invalid-field"
    assert err(cli("client-move", "--kind", "log", "--id", "7", "--to", "Globex", ok=False))["error"] == "entry-not-found"
    assert err(cli("client-move", "--kind", "log", "--id", "1", "--to", "Nobody", ok=False))["error"] == "unknown-client"


def test_move_person_remaps_columns(cli, folder):
    c = db.connect(folder, write=True)
    c.execute("UPDATE client_sections SET columns='[\"Notes\",\"Name\"]' WHERE client='globex' AND kind='people'")
    c.close()
    db.sync(folder)
    cli("client-person", "Acme", "--name", "Ana Exemplo", "--notes", "Sponsor")
    got = out(cli("client-move", "--kind", "people", "--id", "1", "--to", "Globex"))
    assert got["entry"]["cells"] == ["Sponsor", "Ana Exemplo"]
    cli("client-person", "Acme", "--name", "Beto", "--role", "CTO")
    assert err(cli("client-move", "--kind", "people", "--id", "2", "--to", "Globex", ok=False))["error"] == "unknown-column"


# ---- free sections
def _tmp_file(folder, text, name="body.md"):
    d = folder / "state" / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(text, encoding="utf-8")
    return str(d / name)


def test_client_section_append_then_replace(cli, folder):
    f = _tmp_file(folder, "\nFirst line\n\n- bullet\tx\n")
    got = out(cli("client-section", "Acme", "--title", "Architecture notes", "--from", f))
    assert got == {"section": {"pos": 5, "kind": "text", "title": "Architecture notes"}, "created": True}
    f2 = _tmp_file(folder, "Second\n", "b.md")
    got = out(cli("client-section", "Acme", "--title", "architecture NOTES", "--from", f2))
    assert got["created"] is False and got["section"]["pos"] == 5
    sections = out(cli("client", "Acme"))["sections"]
    assert sections[4]["intro"] == "Second" and len(sections) == 5
    assert out(cli("client", "Acme", "--md"))["markdown"].endswith("## Architecture notes\n\nSecond\n")


def test_client_section_errors(cli, folder):
    f = _tmp_file(folder, "x")
    assert err(cli("client-section", "Acme", "--title", "People", "--from", f, ok=False))["error"] == "section-is-structured"
    assert err(cli("client-section", "Acme", "--title", "Tech stack", "--from", f, ok=False))["error"] == "section-is-structured"
    outside = folder / "x.md"
    outside.write_text("x")
    assert err(cli("client-section", "Acme", "--title", "N", "--from", str(outside), ok=False))["error"] == "path-outside-tmp"
    assert err(cli("client-section", "Acme", "--title", "N", "--from", str(folder / "state/tmp/none.md"), ok=False))["error"] in (
        "file-not-found", "path-outside-tmp")
    assert err(cli("client-section", "Acme", "--title", "N", "--from", _tmp_file(folder, "a\x07b", "c.md"), ok=False))["error"] == "invalid-field"
    assert err(cli("client-section", "Acme", "--title", "N", "--from", _tmp_file(folder, "a\r\nb", "d.md"), ok=False))["error"] == "invalid-field"
    assert err(cli("client-section", "Acme", "--title", "N", "--from", _tmp_file(folder, "x" * 70000, "e.md"), ok=False))["error"] == "invalid-field"
    # a structured section that was imported under a non-structured-looking title is refused too
    c = db.connect(folder, write=True)
    c.execute("UPDATE client_sections SET title='Contacts' WHERE client='acme' AND kind='people'")
    c.close()
    db.sync(folder)
    assert err(cli("client-section", "Acme", "--title", "Contacts", "--from", f, ok=False))["error"] == "section-is-structured"


# ---- ids and dump diffs
def test_ids_never_renumber_and_diffs_are_small(cli, folder):
    for t in ("a", "b", "c"):
        cli("client-add", "Acme", "--kind", "stack", "--text", t)
    before = sql(folder)
    cli("client-add", "Acme", "--kind", "stack", "--text", "d")
    after = sql(folder)
    assert len(after) == len(before) + 1 and set(before) <= set(after)
    before = after
    cli("client-edit", "Acme", "--kind", "stack", "--id", "2", "--text", "B")
    after = sql(folder)
    assert len(after) == len(before) and sum(a != b for a, b in zip(before, after)) == 1


def test_ids_are_not_reused_across_clients(cli):
    cli("client-add", "Acme", "--kind", "stack", "--text", "a")
    cli("client-move", "--kind", "stack", "--id", "1", "--to", "Globex")
    assert out(cli("client-add", "Acme", "--kind", "stack", "--text", "b"))["entry"]["id"] == 2


def test_each_write_dumps_sql_and_stays_clean(cli, folder):
    cli("client-add", "Acme", "--kind", "stack", "--text", "Kafka")
    assert any("Kafka" in ln for ln in sql(folder)) and db.status(folder)["status"] == "clean"


def test_failed_write_changes_nothing(cli, folder):
    before = (folder / "sec.sql").read_bytes()
    cli("client-person", "Acme", "--name", "A", "--role", "B | C", ok=False)
    assert (folder / "sec.sql").read_bytes() == before


# ---- render / normalize
def test_render_md_text_section_and_intro(folder):
    with db.write(folder) as c:
        c.execute("UPDATE clients SET preamble='Aliases: x\n\nNote line' WHERE slug='globex'")
        c.execute("UPDATE client_sections SET intro='Intro text\n' WHERE client='globex' AND kind='stack'")
        c.execute("INSERT INTO stack(id, client, text) VALUES(1, 'globex', 'one\n  continued')")
        c.execute("INSERT INTO client_sections VALUES('globex', 5, 'text', 'Free', '\nbody\n\nmore\n', NULL)")
    with contextlib.closing(db.connect(folder)) as c:
        md = clients.render_md(c, "globex")
    assert md.startswith("# Globex\n\nAliases: x\n\nNote line\n\n## People")
    assert "## Stack\n\nIntro text\n\n- one\n  continued\n\n## Projects" in md
    assert md.endswith("## Free\n\nbody\n\nmore\n")


def test_render_unknown_client_raises(folder):
    with contextlib.closing(db.connect(folder)) as c, pytest.raises(SecError):
        clients.render_md(c, "nobody")


def test_normalize_md():
    a = "# T\n\n\nAliases: x  \n## P\n\n\n| a |\n\n\n\n| b |\n## L\n"
    b = "# T\nAliases: x\n\n## P\n| a |\n\n| b |\n\n## L\n\n\n"
    assert clients.normalize_md(a) == clients.normalize_md(b) == "# T\nAliases: x\n## P\n| a |\n\n| b |\n## L\n"
    assert clients.normalize_md("") == clients.normalize_md("\n\n") == ""


def test_name_only_client_resolves_with_exists_true(cli, folder):
    c = db.connect(folder, write=True)
    c.execute("INSERT INTO clients(slug, name) VALUES('stub', 'Stub Co')")
    c.close()
    db.sync(folder)
    got = out(cli("client", "stub co"))
    assert got["client"]["exists"] is True and got["sections"] == []
    assert out(cli("client", "stub co", "--md"))["markdown"] == "# Stub Co\n"


# ---- review fixes
def _set_preamble(folder, slug, text):
    with db.write(folder) as c:
        c.execute("UPDATE clients SET preamble=? WHERE slug=?", (text, slug))


def test_client_alias_appends_to_the_files_own_aliases_line(folder, cli):
    _set_preamble(folder, "acme", "Aliases: Acme Corp, ACM, Only In File\nOther prose")
    cli("client-alias", "Acme", "--add", "Acme BR")
    with contextlib.closing(db.connect(folder)) as c:
        pre = c.execute("SELECT preamble FROM clients WHERE slug='acme'").fetchone()[0]
    assert pre == "Aliases: Acme Corp, ACM, Only In File, Acme BR\nOther prose"


def test_client_alias_without_an_aliases_line_changes_only_the_index(folder, cli):
    _set_preamble(folder, "globex", "Some prose")
    cli("client-alias", "Globex", "--add", "GLX")
    with contextlib.closing(db.connect(folder)) as c:
        assert c.execute("SELECT preamble, aliases FROM clients WHERE slug='globex'").fetchone() == ("Some prose", '["GLX"]')


@pytest.mark.parametrize("bad", ["a,b", "a;b", "!!!", "x y", "x\x85y"])
def test_alias_validation(folder, cli, bad):
    assert err(cli("client-alias", "Globex", "--add", bad, ok=False))["error"] == "invalid-field"
    assert err(cli("client-new", "Initech", "--alias", bad, ok=False))["error"] == "invalid-field"


def test_client_new_refuses_repeated_aliases(folder, cli):
    r = cli("client-new", "Initech", "--alias", "Init", "--alias", "INIT", ok=False)
    assert err(r)["error"] == "invalid-field"


def test_client_section_refuses_headings_and_returns_the_stored_title(folder, cli):
    bad = _tmp_file(folder, "text\n## People\nmore\n")
    assert err(cli("client-section", "Acme", "--title", "Notes", "--from", bad, ok=False))["error"] == "invalid-field"
    ok = _tmp_file(folder, "fine\n### Sub heading is allowed\n", "ok.md")
    cli("client-section", "Acme", "--title", "Architecture notes", "--from", ok)
    got = out(cli("client-section", "Acme", "--title", "ARCHITECTURE notes", "--from", ok))
    assert got["section"]["title"] == "Architecture notes" and got["created"] is False


def test_client_log_checks_real_dates(folder, cli):
    r = cli("client-log", "Acme", "--summary", "x", "--source", "chat", "--date", "2026-13-45", ok=False)
    assert err(r)["error"] == "bad-date"


def test_client_edit_refuses_empty_text(folder, cli):
    cli("client-add", "Acme", "--kind", "stack", "--text", "Cloud: x")
    r = cli("client-edit", "Acme", "--kind", "stack", "--id", "1", "--text", "  ", ok=False)
    assert err(r)["error"] == "invalid-field"


def test_people_cells_are_stripped(folder, cli):
    got = out(cli("client-person", "Acme", "--name", "  Ana Exemplo  ", "--role", " Lead "))
    assert got["person"]["cells"][:2] == ["Ana Exemplo", "Lead"]


def test_text_section_named_like_a_kind_is_never_duplicated(folder, cli):
    with db.write(folder) as c:
        c.execute("DELETE FROM client_sections WHERE client='acme' AND kind IN ('log', 'stack', 'people')")
        c.execute("INSERT INTO client_sections(client, pos, kind, title, intro) VALUES('acme', 9, 'text', 'Log', 'free')")
        c.execute("INSERT INTO client_sections(client, pos, kind, title, intro) VALUES('acme', 10, 'text', 'People notes', 'x')")
        c.execute("INSERT INTO client_sections(client, pos, kind, title, intro) VALUES('acme', 11, 'text', 'Stack', 'x')")
    before = sql(folder)
    for argv in (("client-log", "Acme", "--summary", "s", "--source", "chat"),
                 ("client-add", "Acme", "--kind", "stack", "--text", "x"),
                 ("client-person", "Acme", "--name", "Ana Exemplo")):
        e = err(cli(*argv, ok=False))
        assert e["error"] == "section-is-text" and e["details"]["title"] in ("Log", "Stack", "People notes")
    assert sql(folder) == before
    # a client with a real section of that kind is unaffected
    cli("client-log", "Globex", "--summary", "s", "--source", "chat")


def test_writes_on_a_name_only_client_add_the_default_section_and_heading(folder, cli):
    with db.write(folder) as c:
        c.execute("INSERT INTO clients(slug, name) VALUES('stub', 'Stub Co')")
    got = out(cli("client-log", "Stub Co", "--summary", "first contact", "--source", "chat", "--date", "2026-11-20"))
    assert got["entry"]["text"].startswith("first contact")
    md = out(cli("client", "stub", "--md"))["markdown"]
    assert md.startswith("# Stub Co\n\nAliases: —\n") and "## Log" in md and "2026-11-20: first contact" in md
    assert [s["kind"] for s in out(cli("client", "stub"))["sections"]] == ["log"]
    cli("client-person", "Stub Co", "--name", "Ana Exemplo")
    assert [s["kind"] for s in out(cli("client", "stub"))["sections"]] == ["log", "people"]


def test_client_new_on_a_name_only_client_is_client_exists(folder, cli):
    with db.write(folder) as c:
        c.execute("INSERT INTO clients(slug, name) VALUES('stub', 'Stub Co')")
    assert err(cli("client-new", "Stub Co", ok=False))["error"] == "client-exists"
