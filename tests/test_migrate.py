import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
from seclib import SecError, migrate  # noqa: E402
from seclib.migrate import MdDoc as Doc  # noqa: E402
from seclib.pending import Sections  # noqa: E402

CFG = {"user": {"name": "Fulano", "language": "pt-BR", "timezone": "America/Sao_Paulo"},
       "partners": [{"key": "parceiro", "display": "Parceiro"}],
       "paths": {"pending": "pendencias.md"}, "schema": 1}

LEGACY = """# Pendências

Notas livres no topo.

## Minhas (Fulano)

### Acme
- [ ] Send the demo to Fulano
- [x] Share the pricing sheet
  - sub-bullet stays as is
- Review the architecture draft
~~- [ ] Struck item~~

### Globex
- [ ] Prepare the workshop agenda

## Do Parceiro (só acompanhar)

- [ ] Confirm the kickoff date
- [ ] Send the proposal

## Concluídas

- [x] Book the discovery call
"""


def run(text=LEGACY, pairs=(), today="2026-11-23"):
    return migrate.migrate_text(text, CFG, today, pairs)


def test_numbers_legacy_in_file_order_and_counts():
    new, info = run()
    d = Doc.parse(new, Sections.from_config(CFG))
    assert [i.id for i in d.items] == list(range(1, 9))
    assert info["converted"] == 8 and info["skipped"] == 0
    assert d.check() == []
    assert info["counts"] == {"open": 3, "partner_open": {"parceiro": 2}, "done": 3, "struck": 0}
    first = d.get(1)
    assert (first.account, first.what, first.origin, first.date, first.context) == \
        ("Acme", "Send the demo to Fulano", "A", "2026-11-23", "—")
    assert d.get(2).done and d.get(2).done_date == "2026-11-23"
    assert d.get(4).done  # struck line = done
    assert d.get(8).owner == "user" and d.get(7).owner == "parceiro" and d.get(6).owner == "parceiro"


def test_other_lines_untouched():
    new, _ = run()
    old, out = LEGACY.splitlines(), new.splitlines()
    assert len(old) == len(out)
    for a, b in zip(old, out):
        assert a == b or a.startswith(("- ", "~~- "))
    assert "  - sub-bullet stays as is" in out and "Notas livres no topo." in out


def test_second_run_is_noop():
    new, _ = run()
    again, info = run(new)
    assert again == new and info["converted"] == 0


def test_pairs_linked_both_ways_and_idempotent():
    new, _ = run(pairs=[(1, 7)])
    d = Doc.parse(new, Sections.from_config(CFG))
    assert d.get(1).pair == 7 and d.get(7).pair == 1 and d.check() == []
    again, _ = run(new, pairs=[(1, 7)])
    assert again == new


def test_seed_errors(tmp_path):
    with pytest.raises(SecError) as e:
        run(pairs=[(1, 99)])
    assert e.value.code == "bad-seed"
    with pytest.raises(SecError):
        run(pairs=[(1, 7), (1, 8)])
    seed = tmp_path / "s.txt"
    seed.write_text("# comment\n1 7  # trailing\n\n2 8\n")
    assert migrate.read_seed(seed) == [(1, 7), (2, 8)]
    seed.write_text("1 one\n")
    with pytest.raises(SecError):
        migrate.read_seed(seed)


def test_item_with_pipe_is_not_corrupted_and_migrate_fails_loudly():
    text = "## Minhas (Fulano)\n- [ ] a | b\n- [ ] ok\n"
    with pytest.raises(SecError) as e:               # the untouched line would fail `check`
        run(text)
    assert e.value.code == "migrate-check-failed" and e.value.exit_code == 1
    assert e.value.details["problems"][0]["line"] == 2


def test_lines_outside_known_sections_untouched_but_reported():
    text = "## Minhas (Fulano)\n- [ ] mine\n\n## Rascunho\n- [ ] not mine\n"
    with pytest.raises(SecError) as e:               # `check` flags the stray checkbox line
        run(text)
    assert e.value.code == "migrate-check-failed"
    assert any("not mine" in p["problem"] for p in e.value.details["problems"])
    ok = "## Minhas (Fulano)\n- [ ] mine\n\n## Rascunho\nplain notes here\n"
    new, info = run(ok)
    assert new.endswith("## Rascunho\nplain notes here\n") and info["converted"] == 1


def test_mixed_file_keeps_existing_ids():
    text = "## Minhas (Fulano)\n- [ ] #5 2026-01-01 (A) | Acme | old | —\n- [ ] legacy\n"
    d = Doc.parse(run(text)[0], Sections.from_config(CFG))
    assert [i.id for i in d.items] == [5, 6]


# ---- CLI
def test_done_section_legacy_lines_migrate_as_done():
    text = "## Concluídas\n\n- Plain old item\n- [ ] Unchecked old item\n"
    d = Doc.parse(run(text)[0], Sections.from_config(CFG))
    assert [(i.done, i.done_date) for i in d.items] == [(True, "2026-11-23")] * 2
    assert d.check() == []
    en = Doc.parse(run("## Done\n- Old\n")[0], Sections.from_config(CFG))
    assert en.items[0].done


def test_seed_hash_ids_are_not_comments(tmp_path):
    seed = tmp_path / "s.txt"
    seed.write_text("#1 #7\n2 #8  # real comment\n3 9 #another\n# whole line\n")
    assert migrate.read_seed(seed) == [(1, 7), (2, 8), (3, 9)]


# ---- T21: legacy headings with suffixes, pipe-form lines without id, free-text done lines
CFG_NAME = {**CFG, "user": {**CFG["user"], "name": "Fulano da Silva"}}

LEGACY_SUFFIX = """# Pendências

## Minhas (Fulano)

### Acme
- [ ] 2026-11-23 (A) | Acme › Projeto X | Send the demo | sexta | par #3
- [x] 2026-11-20 (D) | Acme | Review the draft | —
- [ ] 2026-11-21 (S) | Acme | Check the log | — | par #1 | fonte slack ts=1700000000.000100

## Do Parceiro (só acompanhar; não são suas)

- Confirm the kickoff date
- Send the proposal

## Concluídas (riscadas no doc)

- [x] Acme: thing done
- Globex: another thing done
~~- [ ] Globex: struck thing~~
"""


def run2(text=LEGACY_SUFFIX, cfg=CFG_NAME, pairs=()):
    return migrate.migrate_text(text, cfg, "2026-11-23", pairs)


def test_suffixed_headings_are_rewritten_to_canonical_titles():
    new, info = run2()
    heads = [l for l in new.splitlines() if l.startswith("## ")]
    assert heads == ["## Minhas (Fulano da Silva)", "## Do Parceiro (só acompanhar)", "## Concluídas"]
    assert info["headings"] == 3


def test_suffix_fixture_counts_owners_and_check():
    new, info = run2()
    d = Doc.parse(new, Sections.from_config(CFG_NAME))
    assert d.check() == []
    owners = [(i.id, i.owner, i.done) for i in d.items]
    assert owners == [(1, "user", False), (2, "user", True), (3, "user", False),
                      (4, "parceiro", False), (5, "parceiro", False),
                      (6, "user", True), (7, "user", True), (8, "user", True)]
    assert info["counts"] == {"open": 2, "partner_open": {"parceiro": 2}, "done": 4, "struck": 0}


def test_pipe_form_gets_id_and_keeps_every_field_in_order():
    new, _ = run2()
    lines = new.splitlines()
    assert "- [ ] #1 2026-11-23 (A) | Acme › Projeto X | Send the demo | sexta | par #3" in lines
    assert "- [ ] #3 2026-11-21 (S) | Acme | Check the log | — | par #1 | fonte slack ts=1700000000.000100" in lines
    # a pipe-form done line without 'feito' gets one, in canonical order
    assert "- [x] #2 2026-11-20 (D) | Acme | Review the draft | — | feito 2026-11-23" in lines


def test_plain_partner_bullets_become_open_partner_items():
    d = Doc.parse(run2()[0], Sections.from_config(CFG_NAME))
    assert [(i.what, i.owner, i.done, i.account) for i in d.items if i.owner == "parceiro"] == [
        ("Confirm the kickoff date", "parceiro", False, "—"),
        ("Send the proposal", "parceiro", False, "—")]


def test_free_text_done_lines_keep_text_and_get_id_and_date():
    d = Doc.parse(run2()[0], Sections.from_config(CFG_NAME))
    done = [i for i in d.items if i.id >= 6]
    assert [i.what for i in done] == ["Acme: thing done", "Globex: another thing done",
                                      "Globex: struck thing"]
    assert all(i.done and i.done_date == "2026-11-23" and i.date == "2026-11-23" for i in done)


def test_suffix_fixture_second_run_is_noop_and_roundtrips():
    new, _ = run2()
    again, info = run2(new)
    assert again == new and info["converted"] == 0 and info["headings"] == 0
    d = Doc.parse(new, Sections.from_config(CFG_NAME))
    assert d.render() == new


def test_english_and_mixed_language_headings():
    cfg_en = {**CFG_NAME, "user": {**CFG_NAME["user"], "language": "en"}}
    text = "## Mine (anything here)\n- [ ] a\n## From Parceiro (note)\n- b\n## Done (struck in the doc)\n- [x] c\n"
    new, _ = run2(text, cfg_en)
    assert [l for l in new.splitlines() if l.startswith("## ")] == \
        ["## Mine (Fulano da Silva)", "## From Parceiro (track only)", "## Done"]
    # pt headings under an en config are still recognised, and rewritten to en
    new2, _ = run2("## Minhas (x)\n- [ ] a\n", cfg_en)
    assert new2.startswith("## Mine (Fulano da Silva)\n")


def test_canonical_headings_in_other_language_are_left_alone():
    text = "## Mine (Fulano da Silva)\n- [ ] a\n"
    assert run2(text)[0].startswith("## Mine (Fulano da Silva)\n")  # pt config, en heading: no churn


def test_prefix_needs_a_word_boundary():
    # "Minhas" must not match "Minhasxyz"; "Do Parceiro" must not match "Do Parceiros Outros"
    text = "## Minhasxyz\n- [ ] a\n## Do Parceiros Outros\n- b\n"
    with pytest.raises(SecError) as e:
        run2(text)
    assert e.value.code == "migrate-no-items"


def test_no_items_is_a_clear_error_not_a_silent_noop():
    text = "# Pendências\n\n## Rascunho\n- [ ] one\n- two\n\n## Outra coisa\n- three\n"
    with pytest.raises(SecError) as e:
        run2(text)
    err = e.value
    assert err.code == "migrate-no-items" and err.exit_code == 1
    assert err.details["found"] == ["Rascunho", "Outra coisa"]
    assert any(t.startswith("Minhas") for t in err.details["expected"])
    assert "Rascunho" in err.message and "Minhas" in err.message and "Do Parceiro" in err.message


def test_file_without_list_lines_is_still_a_plain_noop():
    text = "# Pendências\n\nNothing here yet.\n"
    assert run2(text)[0] == text


# ---- T22: 3-field lines, --legacy-date/--legacy-origin, check-after-migrate invariant
LEGACY_3FIELD = """## Minhas (Fulano)

### Acme
- [ ] 2026-11-03 (D) | Acme | Do the thing
- [ ] 2026-11-04 (S) | Acme › Projeto X | Another one | fonte slack ts=1700000000.000200
- [x] 2026-11-05 (A) | Acme | Done three fields
- [ ] 2026-11-06 (P) | Acme | Four fields | sexta

## Do Parceiro (só acompanhar)

- Plain partner bullet

## Concluídas

- Free text done
- [x] 2026-10-01 (D) | Globex | Done with date and origin
"""

ALL_LEGACY = [LEGACY, LEGACY_SUFFIX, LEGACY_3FIELD]


def test_three_field_lines_get_id_and_dash_context():
    new, info = run2(LEGACY_3FIELD, CFG)
    lines = new.splitlines()
    assert "- [ ] #1 2026-11-03 (D) | Acme | Do the thing | —" in lines
    assert "- [ ] #2 2026-11-04 (S) | Acme › Projeto X | Another one | — | fonte slack ts=1700000000.000200" in lines
    assert "- [x] #3 2026-11-05 (A) | Acme | Done three fields | — | feito 2026-11-23" in lines
    assert "- [ ] #4 2026-11-06 (P) | Acme | Four fields | sexta" in lines
    assert info["converted"] == 7 and info["skipped"] == 0


def test_legacy_date_and_origin_apply_only_to_items_without_their_own():
    new, _ = migrate.migrate_text(LEGACY_3FIELD, CFG, "2026-11-23",
                                  legacy_date="2026-09-15", legacy_origin="D")
    d = Doc.parse(new, Sections.from_config(CFG))
    by_what = {i.what: i for i in d.items}
    bullet, free = by_what["Plain partner bullet"], by_what["Free text done"]
    assert (bullet.date, bullet.origin) == ("2026-09-15", "D")
    assert (free.date, free.origin, free.done_date) == ("2026-09-15", "D", "2026-09-15")
    own = by_what["Do the thing"]                      # carries its own date and origin
    assert (own.date, own.origin) == ("2026-11-03", "D")
    own_done = by_what["Done with date and origin"]
    assert (own_done.date, own_done.origin, own_done.done_date) == ("2026-10-01", "D", "2026-09-15")
    assert d.check() == []


def test_defaults_unchanged_without_legacy_flags():
    d = Doc.parse(run2(LEGACY_3FIELD, CFG)[0], Sections.from_config(CFG))
    bullet = next(i for i in d.items if i.what == "Plain partner bullet")
    assert (bullet.date, bullet.origin) == ("2026-11-23", "A")


def test_an_already_failing_file_is_refused_not_ignored():
    text = "## Minhas (Fulano)\n- [ ] #5 2026-01-01 (A) | Acme | one | —\n- [ ] #5 2026-01-02 (A) | Acme | two | —\n"
    with pytest.raises(SecError) as e:
        run(text)
    assert e.value.code == "migrate-check-failed" and e.value.exit_code == 1


# ---- v2: md -> SQLite import (CONTRACTS §3.6, §4.4, §4.5)
import contextlib  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402

from seclib import clients, db  # noqa: E402
from seclib import pending as P  # noqa: E402
from v2data import TOML, make_v2  # noqa: E402

FIXTURE_MD = next(p for p in (Path(__file__).parent / "fixtures" / n for n in ("md-v1", "data"))
                  if (p / "pendencias.md").exists())


def full_cfg():
    import tomllib
    from seclib import config
    return config.apply_defaults(tomllib.loads(TOML))


ACCOUNTS = """# Accounts

Index of accounts.

| Account | Slug | Aliases | File |
|---|---|---|---|
| Acme | acme | Acme Corp | knowledge/clients/acme.md |
| Globex | globex | | knowledge/clients/globex.md |
"""

ACME_ODD = """﻿# Acme\r
\r
Aliases: Acme Corp\r
Free note before the first section.\r
\r
## People\r
\r
Prose before the table.\r
\r
|Name|Role|Area|Notes|Since|\r
|---|---|---|---|---|\r
|Fulano|Lead|Data||2026|\r
| Sicrano | Eng | Data | Joined late | 2025 |\r
\r
## Stack\r
\r
Intro line.\r
- Cloud: example-cloud\r
  continued on a second line\r
- Orchestration: example-scheduler\r
\r
## Free section\r
\r
Anything the person wrote, with a | pipe and a table:\r
\r
| a | b |\r
|---|---|\r
| 1 | 2 |\r
\r
## Projects\r
\r
- Data platform\r
text that breaks the bullet grammar\r
\r
## Log\r
\r
- 2026-11-15: Kickoff _(fonte: chat)_\r
- no date here\r
"""


@pytest.fixture
def md_folder(tmp_path, make_git_repo):
    """A v2 folder (sec.toml schema 2, empty db) that still holds v1 md files, in git."""
    root = make_v2(tmp_path / "data")
    repo = make_git_repo(root, initial_commit=False)
    repo.write(".gitignore", "sec.db\nsec.db-journal\n")
    repo.write("pendencias.md", LEGACY)
    repo.write("links-seed.txt", "1 7\n")
    repo.write("knowledge/accounts.md", ACCOUNTS)
    repo.write("knowledge/clients/acme.md", "# Acme\n\nAliases: Acme Corp\n\n## Log\n\n- 2026-11-01: Hi\n")
    repo.write("knowledge/clients/globex.md", "# Globex\n\nAliases: —\n")
    repo.write("knowledge/people.md", "# People\r\n\r\nFulano — lead\r\n")
    repo.write("knowledge/sources/slack.md", "no heading here\n")
    repo.write("knowledge/clients/_template.md", "# <Account>\n")
    repo.write("knowledge/clients/assets/shot.png", "binary-ish")
    repo.write("state/sec-state.json", json.dumps({"version": 1, "slack": {"channel": "DEXAMPLE01"},
                                                     "gdoc": {"id": "x"}, "installed_at": "2026-11-01"}))
    repo.commit_all("init")
    return repo


def imp(root, **kw):
    kw.setdefault("today", "2026-11-23")
    return migrate.import_markdown(root, full_cfg(), **kw)


def test_import_everything_and_counts(md_folder):
    mem, rep = imp(md_folder.path, pairs=[(1, 7)])
    with contextlib.closing(mem):
        assert (rep["items"], rep["clients"], rep["log"], rep["kb_docs"], rep["state_keys"]) == (8, 2, 1, 3, 4)
        assert sorted(rep["sources"]) == sorted([
            "pendencias.md", "knowledge/accounts.md", "knowledge/clients/acme.md",
            "knowledge/clients/globex.md", "knowledge/people.md", "knowledge/sources/slack.md",
            "knowledge/clients/_template.md", "state/sec-state.json"])
        assert [r[0] for r in mem.execute("SELECT path FROM kb_docs ORDER BY path")] == [
            "knowledge/clients/_template.md", "knowledge/people.md", "knowledge/sources/slack.md"]
        assert mem.execute("SELECT body FROM kb_docs WHERE path='knowledge/people.md'").fetchone()[0] \
            == "# People\r\n\r\nFulano — lead\r\n"
        assert mem.execute("SELECT title FROM kb_docs WHERE path='knowledge/sources/slack.md'").fetchone()[0] == "slack"
        assert mem.execute("SELECT aliases FROM clients WHERE slug='globex'").fetchone()[0] == "[]"
        assert "pending.preamble" in dict(mem.execute("SELECT key, value FROM meta"))
        pairs = dict(mem.execute("SELECT id, pair FROM items WHERE pair IS NOT NULL"))
        assert pairs == {1: 7, 7: 1}


def test_import_is_pure_and_dump_is_stable(md_folder):
    before = {p: p.read_bytes() for p in md_folder.path.rglob("*") if p.is_file() and ".git" not in p.parts}
    a = db.dump(imp(md_folder.path)[0])
    b = db.dump(imp(md_folder.path)[0])
    assert a == b
    assert before == {p: p.read_bytes() for p in md_folder.path.rglob("*") if p.is_file() and ".git" not in p.parts}
    assert not (md_folder.path / "sec.sql").read_text().count("INSERT INTO items")  # nothing written


def test_pending_lines_round_trip_item_by_item(md_folder):
    mem, rep = imp(md_folder.path)
    with contextlib.closing(mem):
        got = [i.format() for i in P.fetch_items(mem)]
    doc = Doc.parse(migrate.migrate_text(LEGACY, CFG, "2026-11-23")[0], Sections.from_config(CFG))
    assert got == [i.raw for i in sorted(doc.items, key=lambda i: i.id)]


def test_pending_free_text_and_archived_land_in_meta_and_flags(md_folder):
    text = ("# Pendências\n\nTop note.\n\n## Minhas (Fulano)\n\nA stray remark.\n\n### Acme\n"
            "- [ ] #1 2026-11-02 (A) | Acme | Do it | —\n#### deep heading\n\n## Concluídas\n\n"
            "- [x] #2 2026-11-01 (A) | Acme | Old | — | feito 2026-11-02\n")
    md_folder.write("pendencias.md", text)
    mem, rep = imp(md_folder.path)
    with contextlib.closing(mem):
        meta = dict(mem.execute("SELECT key, value FROM meta"))
        assert meta["pending.preamble"] == "# Pendências\n\nTop note.\n\n"
        assert meta["pending.notes"] == "Minhas (Fulano) / : A stray remark.\nMinhas (Fulano) / Acme: #### deep heading"
        rows = mem.execute("SELECT id, archived, subsection FROM items ORDER BY id").fetchall()
        assert rows == [(1, 0, "Acme"), (2, 1, None)]


def test_item_outside_a_known_section_is_lossy(md_folder):
    md_folder.write("pendencias.md", "## Rascunho\n- [ ] #1 2026-11-02 (A) | Acme | Do it | —\n")
    with pytest.raises(SecError) as e:
        imp(md_folder.path)
    assert e.value.code == "migrate-check-failed" and e.value.exit_code == 1


def test_odd_client_file_is_lossless(md_folder):
    md_folder.write("knowledge/clients/acme.md", ACME_ODD)
    mem, rep = imp(md_folder.path)
    with contextlib.closing(mem):
        kinds = mem.execute("SELECT pos, kind, title FROM client_sections WHERE client='acme' ORDER BY pos").fetchall()
        # 5-column table with a prose intro still fits; free section stays text; bullets with
        # a stray line and a Log line without a date fall back to text with the body verbatim
        assert kinds == [(1, "people", "People"), (2, "stack", "Stack"), (3, "text", "Free section"),
                         (4, "text", "Projects"), (5, "text", "Log")]
        cols = json.loads(mem.execute("SELECT columns FROM client_sections WHERE client='acme' AND kind='people'").fetchone()[0])
        assert cols == ["Name", "Role", "Area", "Notes", "Since"]
        assert [json.loads(r[0]) for r in mem.execute("SELECT cells FROM people ORDER BY id")][0] == \
            ["Fulano", "Lead", "Data", "", "2026"]
        assert mem.execute("SELECT text FROM stack").fetchone()[0] == \
            "Cloud: example-cloud\n  continued on a second line"
        src = migrate.canon_lines(ACME_ODD)
        assert migrate.canon_lines(clients.render_md(mem, "acme")) == src
        assert mem.execute("SELECT preamble FROM clients WHERE slug='acme'").fetchone()[0] == \
            "Aliases: Acme Corp\nFree note before the first section."


@pytest.mark.parametrize("text", ["", "\n\n", "# Acme\n", "no title at all\n## Log\n- 2026-01-01: x\n"])
def test_degenerate_client_files_are_lossless_or_loud(md_folder, text):
    md_folder.write("knowledge/clients/acme.md", text)
    try:
        mem, _ = imp(md_folder.path)
    except SecError as exc:
        assert exc.code == "migrate-lossy" and exc.details["files"] == ["knowledge/clients/acme.md"]
        return
    with contextlib.closing(mem):
        assert migrate.canon_lines(clients.render_md(mem, "acme")) == migrate.canon_lines(text)


def test_unindexed_client_file_is_imported_and_reported(md_folder):
    md_folder.write("knowledge/clients/initech.md", "# Initech\n\nAliases: Init, Initech Ltd\n\n## Log\n\n- 2026-11-02: Hi\n")
    mem, rep = imp(md_folder.path)
    with contextlib.closing(mem):
        assert rep["unindexed"] == ["knowledge/clients/initech.md"]
        row = mem.execute("SELECT slug, name, aliases FROM clients WHERE slug='initech'").fetchone()
        assert row == ("initech", "Initech", '["Init","Initech Ltd"]')


def test_index_row_without_file_has_no_title(md_folder):
    (md_folder.path / "knowledge/clients/globex.md").unlink()
    mem, rep = imp(md_folder.path)
    with contextlib.closing(mem):
        assert mem.execute("SELECT title FROM clients WHERE slug='globex'").fetchone()[0] is None
        assert mem.execute("SELECT count(*) FROM client_sections WHERE client='globex'").fetchone()[0] == 0


def test_index_path_outside_clients_folder_is_refused(md_folder):
    md_folder.write("knowledge/accounts.md", ACCOUNTS.replace("knowledge/clients/acme.md", "../secret.md"))
    with pytest.raises(SecError) as e:
        imp(md_folder.path)
    assert e.value.code == "invalid-path"


def test_fixture_folder_imports_losslessly():
    mem, rep = migrate.import_markdown(FIXTURE_MD, full_cfg(), today="2026-11-23")
    with contextlib.closing(mem):
        assert rep["clients"] == 2 and rep["items"] >= 8 and rep["sections_text"] == 0
        for slug, in mem.execute("SELECT slug FROM clients").fetchall():
            src = (FIXTURE_MD / "knowledge" / "clients" / f"{slug}.md").read_text(encoding="utf-8")
            assert migrate.canon_lines(clients.render_md(mem, slug)) == migrate.canon_lines(src)
        assert db.dump(db.load(db.dump(mem))) == db.dump(mem)


# ---- CLI
@pytest.fixture
def cli(md_folder, capsys):
    import sec

    def go(*argv):
        code = sec.main(["--data", str(md_folder.path), *argv])
        cap = capsys.readouterr()
        return (code, json.loads(cap.out) if cap.out.strip() else None,
                json.loads(cap.err) if cap.err.strip() else None)
    go.repo, go.root = md_folder, md_folder.path
    return go


def test_cli_dry_run_writes_nothing(cli):
    head = cli.repo.head()
    before = (cli.root / "sec.sql").read_bytes()
    code, out, _ = cli("migrate", "--dry-run", "--date", "2026-11-23")
    assert code == 0 and out["changed"] and out["imported"]["items"] == 8 and out["removed"] == []
    assert out["diff"].startswith("sec.sql: +") and out["diff"].endswith("removed: 8 files")
    assert (cli.root / "pendencias.md").read_text() == LEGACY and (cli.root / "sec.sql").read_bytes() == before
    assert cli.repo.git("status", "--porcelain").stdout == "" and cli.repo.head() == head


def test_cli_migrate_imports_removes_md_and_stages_deletions(cli):
    code, out, err = cli("migrate", "--date", "2026-11-23")
    assert code == 0, err
    assert out["changed"] and out["counts"]["partner_open"] == {"parceiro": 2}
    assert sorted(out["removed"]) == sorted(out["imported"]["sources"])
    root = cli.root
    for rel in out["removed"]:
        assert not (root / rel).exists()
    assert (root / "knowledge/clients/assets/shot.png").exists() and (root / "links-seed.txt").exists()
    assert not (root / "state").exists()  # empty folder left behind is removed
    status = cli.repo.git("status", "--porcelain").stdout
    assert "D  pendencias.md" in status and "sec.sql" in status
    assert db.status(root)["status"] == "clean"
    code, out2, _ = cli("list", "--all")
    flat = {i["id"]: i for s in out2["sections"] for i in s["items"]}
    assert flat[1]["pair"] == 7 and flat[7]["pair"] == 1
    assert cli("check")[1]["ok"]
    assert cli("client", "acme")[1]["client"]["slug"] == "acme"


def test_cli_second_run_is_a_noop(cli):
    cli("migrate", "--date", "2026-11-23")
    code, out, _ = cli("migrate")
    assert code == 0 and out["changed"] is False and out["diff"] == "" and out["removed"] == []


def test_cli_refuses_to_import_over_existing_data(cli):
    with db.write(cli.root) as conn:
        conn.execute("INSERT INTO clients(slug, name) VALUES('zed', 'Zed')")
    code, _, err = cli("migrate")
    assert code == 2 and err["error"] == "db-exists"
    assert (cli.root / "pendencias.md").exists()


def test_cli_keeps_existing_state_rows(cli):
    with db.write(cli.root) as conn:
        conn.execute("INSERT INTO state VALUES('custom', '1')")
    assert cli("migrate", "--date", "2026-11-23")[0] == 0
    assert dict(db.connect(cli.root).execute("SELECT key, value FROM state"))["custom"] == "1"


def test_cli_missing_explicit_seed_and_bad_flags(cli):
    code, _, err = cli("migrate", "--seed", "nope.txt")
    assert code == 2 and err["error"] == "seed-not-found"
    assert cli("migrate", "--date", "yesterday")[2]["error"] == "bad-date"
    assert cli("migrate", "--legacy-date", "last week")[2]["error"] == "bad-date"
    with pytest.raises(SystemExit):
        cli("migrate", "--legacy-origin", "Z")


def test_cli_legacy_flags_end_to_end(cli):
    (cli.root / "pendencias.md").write_text(LEGACY_3FIELD)
    (cli.root / "links-seed.txt").unlink()
    code, out, err = cli("migrate", "--date", "2026-11-23", "--legacy-date", "2026-09-15", "--legacy-origin", "D")
    assert code == 0, err
    rows = db.connect(cli.root).execute("SELECT date, origin FROM items WHERE what='Plain partner bullet'").fetchall()
    assert rows == [("2026-09-15", "D")]
    assert cli("check")[1]["ok"]


@pytest.mark.parametrize("text", ALL_LEGACY, ids=["basic", "suffix", "three-field"])
def test_check_is_ok_after_import_of_every_legacy_fixture(text, cli):
    (cli.root / "pendencias.md").write_text(text)
    (cli.root / "links-seed.txt").unlink()
    toml = cli.root / "sec.toml"
    toml.write_text(toml.read_text().replace('name = "Fulano"', 'name = "Fulano da Silva"') if text == LEGACY_SUFFIX
                    else toml.read_text())
    code, out, err = cli("migrate", "--date", "2026-11-23")
    assert code == 0, err
    assert cli("check")[1] == {"ok": True, "problems": []}


def test_cli_fails_loudly_when_pending_would_not_check(cli):
    text = ("## Minhas (Fulano)\n- [ ] #5 2026-01-01 (A) | Acme | one | —\n"
            "- [ ] #5 2026-01-02 (A) | Acme | two | —\n- [ ] legacy line\n")
    (cli.root / "pendencias.md").write_text(text)
    (cli.root / "links-seed.txt").unlink()
    for argv in (("migrate",), ("migrate", "--dry-run")):
        code, out, err = cli(*argv)
        assert (code, out, err["error"]) == (1, None, "migrate-check-failed")
    assert (cli.root / "pendencias.md").read_text() == text and db.status(cli.root)["rows"]["items"] == 0


def test_cli_lossy_import_writes_nothing(cli):
    (cli.root / "pendencias.md").write_text("- [ ] #1 2026-11-02 (A) | Acme | Floating | —\n## Minhas (Fulano)\n")
    (cli.root / "links-seed.txt").unlink()
    code, out, err = cli("migrate")
    assert code == 1 and err["error"] == "migrate-check-failed", err
    assert (cli.root / "knowledge/people.md").exists() and db.status(cli.root)["rows"]["kb_docs"] == 0


# ---- review fixes
def test_index_with_another_header_is_kept_verbatim_as_kb_doc(md_folder):
    text = "# Accounts\n\n| Account | Slug | Aliases |\n|---|---|---|\n| Acme | acme | A1 |\n| Initech | initech | |\n"
    md_folder.write("knowledge/accounts.md", text)
    mem, rep = imp(md_folder.path)
    with contextlib.closing(mem):
        assert rep["accounts_index"] == "kb"
        assert mem.execute("SELECT body FROM kb_docs WHERE path='knowledge/accounts.md'").fetchone()[0] == text
        slugs = {r[0] for r in mem.execute("SELECT slug FROM clients")}
        assert slugs == {"acme", "globex", "initech"}  # files, plus a name-only record for the new row
        assert rep["index_added"] == 1 and rep["index_linked"] == 1
        assert "knowledge/accounts.md" in rep["sources"]


def test_v1_index_row_with_a_wrong_cell_count_is_lossy(md_folder):
    md_folder.write("knowledge/accounts.md", ACCOUNTS + "| Initech | initech | knowledge/clients/initech.md |\n")
    with pytest.raises(SecError) as e:
        imp(md_folder.path)
    assert e.value.code == "migrate-lossy"


def test_index_aliases_dash_and_semicolon(md_folder):
    md_folder.write("knowledge/accounts.md", ACCOUNTS.replace("| Acme Corp |", "| Acme Corp; ACME ; — |")
                    .replace("| Globex | globex |  |", "| Globex | globex | — |"))
    mem, _ = imp(md_folder.path)
    with contextlib.closing(mem):
        assert json.loads(mem.execute("SELECT aliases FROM clients WHERE slug='acme'").fetchone()[0]) == ["Acme Corp", "ACME"]
        assert mem.execute("SELECT aliases FROM clients WHERE slug='globex'").fetchone()[0] == "[]"


@pytest.mark.parametrize("cell", ["knowledge/clients/acme.md", "clients/acme.md", "acme.md"])
def test_file_column_links_by_slug(md_folder, cell):
    md_folder.write("knowledge/accounts.md", ACCOUNTS.replace("knowledge/clients/acme.md", cell))
    mem, rep = imp(md_folder.path)
    with contextlib.closing(mem):
        assert mem.execute("SELECT title FROM clients WHERE slug='acme'").fetchone()[0] == "Acme"
        assert rep["unindexed"] == []


@pytest.mark.parametrize("cell", ["/etc/x.md", "../x.md", "knowledge/../../x.md"])
def test_file_column_refuses_absolute_and_dotdot(md_folder, cell):
    md_folder.write("knowledge/accounts.md", ACCOUNTS.replace("knowledge/clients/acme.md", cell))
    with pytest.raises(SecError) as e:
        imp(md_folder.path)
    assert e.value.code == "invalid-path"


@pytest.mark.parametrize("line", [
    "  - [ ] #3 2026-11-02 (A) | Acme | Indented | —",
    "- [ ] #3 2026-11-02 (A) | Acme | Has | pipe | in | text | — | extra",
    "- [ ]  #3 2026-11-02 (A) | Acme | Two spaces | —",
])
def test_item_like_line_that_does_not_parse_is_refused_even_unchanged(line):
    text = f"## Minhas (Fulano)\n- [ ] #1 2026-11-02 (A) | Acme | ok | —\n{line}\n"
    with pytest.raises(SecError) as e:
        migrate.migrate_text(text, CFG, "2026-11-23")
    assert e.value.code == "migrate-check-failed"


def test_u2028_inside_an_item_does_not_split_the_line():
    text = "## Minhas (Fulano)\n- [ ] #1 2026-11-02 (A) | Acme | one two | —\n"
    new, _ = migrate.migrate_text(text, CFG, "2026-11-23")
    doc = Doc.parse(new, Sections.from_config(CFG))
    assert [i.what for i in doc.items] == ["one two"]


def test_html_comment_lines_in_pending_are_notes_not_items(md_folder):
    text = ("## Minhas (Fulano)\n<!-- template:\n- [ ] #9 2026-11-02 (A) | Acme | not real | —\n- plain bullet\n-->\n"
            "- [ ] #1 2026-11-02 (A) | Acme | real | —\n")
    md_folder.write("pendencias.md", text)
    (md_folder.path / "links-seed.txt").unlink()
    mem, _ = imp(md_folder.path)
    with contextlib.closing(mem):
        assert [r[0] for r in mem.execute("SELECT id FROM items")] == [1]
        notes = dict(mem.execute("SELECT key, value FROM meta"))["pending.notes"]
        assert "not real" in notes and "plain bullet" in notes


def test_blank_line_ends_a_people_table_and_two_tables_do_not_merge(md_folder):
    text = ("# Acme\n\n## People\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n| c | d |\n|---|---|\n| 3 | 4 |\n")
    md_folder.write("knowledge/clients/acme.md", text)
    mem, _ = imp(md_folder.path)
    with contextlib.closing(mem):
        assert mem.execute("SELECT kind FROM client_sections WHERE client='acme'").fetchall() == [("text",)]
        assert migrate.canon_lines(clients.render_md(mem, "acme")) == migrate.canon_lines(text)


def test_blank_runs_are_collapsed_not_dropped_by_the_gate(md_folder):
    text = "# Acme\n\n## Notes\n\nline one\n\nline two\n"
    md_folder.write("knowledge/clients/acme.md", text)
    mem, _ = imp(md_folder.path)
    with contextlib.closing(mem):
        assert mem.execute("SELECT intro FROM client_sections WHERE client='acme'").fetchone()[0] == "line one\n\nline two"
    assert migrate.canon_lines("a\n\n\n\nb\n") == ["a", "", "b"]


def test_u2028_in_a_client_file_is_not_a_line_break(md_folder):
    md_folder.write("knowledge/clients/acme.md", "# Acme\n\n## Notes\n\none two\n")
    mem, _ = imp(md_folder.path)
    with contextlib.closing(mem):
        assert mem.execute("SELECT intro FROM client_sections WHERE client='acme'").fetchone()[0] == "one two"


def test_cli_refuses_to_import_over_other_tables(cli):
    with db.write(cli.root) as conn:
        conn.execute("INSERT INTO kb_docs VALUES('knowledge/mine.md', 'Mine', 'x')")
    code, _, err = cli("migrate")
    assert code == 2 and err["error"] == "db-exists"
    assert db.connect(cli.root).execute("SELECT count(*) FROM kb_docs").fetchone()[0] == 1


def test_git_ignored_source_is_refused_before_anything_is_deleted(cli):
    (cli.root / ".gitignore").write_text("sec.db\nknowledge/sources/\n")
    cli.repo.git("rm", "-r", "-q", "--cached", "knowledge/sources")   # untracked and ignored
    cli.repo.commit_all("ignore")
    for argv in (("migrate",), ("migrate", "--dry-run")):
        code, _, err = cli(*argv)
        assert code == 1 and err["error"] == "migrate-ignored-source"
        assert err["details"]["files"] == ["knowledge/sources/slack.md"]
    assert (cli.root / "knowledge/sources/slack.md").exists() and (cli.root / "pendencias.md").exists()
    assert db.status(cli.root)["rows"]["items"] == 0


def test_the_notes_and_preambles_are_readable_with_db_meta(cli, capsys):
    cli.repo.write("pendencias.md", "# Top\n\n## Minhas (Fulano)\nstray remark\n- [ ] #1 2026-11-02 (A) | Acme | x | —\n")
    (cli.root / "links-seed.txt").unlink()
    assert cli("migrate", "--date", "2026-11-23")[0] == 0
    code, out, _ = cli("db", "meta")
    assert code == 0 and "stray remark" in out["meta"]["pending.notes"] and out["meta"]["pending.preamble"].startswith("# Top")


def test_blank_lines_between_rows_are_cosmetic_for_stack_projects_and_log(md_folder):
    text = ("# Acme\n\n## Stack\n\n- Cloud: x\n\n- Orchestration: y\n  continued\n\n## Projects\n\n- P1\n\n- P2\n\n"
            "## Log\n\n- 2026-11-02: two\n\n- 2026-11-01: one\n")
    md_folder.write("knowledge/clients/acme.md", text)
    mem, rep = imp(md_folder.path)
    with contextlib.closing(mem):
        assert [r[0] for r in mem.execute("SELECT kind FROM client_sections WHERE client='acme' ORDER BY pos")] == \
            ["stack", "projects", "log"]
        assert rep["stack"] == 2 and rep["projects"] == 2 and rep["log"] == 2 and rep["sections_text"] == 0
        assert [r[0] for r in mem.execute("SELECT id FROM log WHERE client='acme' ORDER BY id DESC")] == [2, 1]
        assert migrate._nonblank(clients.render_md(mem, "acme")) == migrate._nonblank(text)


def test_people_table_still_ends_at_a_blank_line(md_folder):
    text = "# Acme\n\n## People\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n| 3 | 4 |\n"
    md_folder.write("knowledge/clients/acme.md", text)
    mem, _ = imp(md_folder.path)
    with contextlib.closing(mem):
        assert mem.execute("SELECT kind FROM client_sections WHERE client='acme'").fetchall() == [("text",)]


THREE_COL = """# Accounts

Some prose.

| Account | Evidence | Pointers |
|---|---|---|
| **Initech** | seen in 3 meetings | slack:#initech |
| [Umbrella Corp](https://example.com/u) | doc | none |
| — | n/a | n/a |
| Acme Corp | alias of a client file | x |
| Globex | matches the title of a client file | x |
| Initech BR | second row, other name | x |
| initech | same slug as row one | x |
| `Soylent` | code ticks | x |

| Other | Table |
|---|---|
| Not Imported | y |
"""


def test_three_column_index_creates_name_only_clients(md_folder):
    md_folder.write("knowledge/accounts.md", THREE_COL)
    mem, rep = imp(md_folder.path)
    with contextlib.closing(mem):
        rows = mem.execute("SELECT slug, name, aliases, title, preamble FROM clients ORDER BY slug").fetchall()
        by = {r[0]: r for r in rows}
        assert set(by) == {"acme", "globex", "initech", "initech-br", "soylent", "umbrella-corp"}
        assert by["initech"] == ("initech", "Initech", "[]", None, "")            # bold stripped, name only
        assert by["umbrella-corp"][1] == "Umbrella Corp" and by["umbrella-corp"][3] is None
        assert by["soylent"][1] == "Soylent"
        assert json.loads(by["acme"][2]) == ["Acme Corp"]                        # file client already had it
        assert by["acme"][3] == "Acme"                                           # file client untouched
        assert mem.execute("SELECT count(*) FROM client_sections WHERE client='initech'").fetchone()[0] == 0
        assert "not-imported" not in by                                          # only the first table
        assert rep["index_added"] == 4 and rep["index_skipped"] == 1
        assert rep["index_linked"] == 3      # Acme Corp (alias), Globex (title), `initech` (same slug)
        assert mem.execute("SELECT body FROM kb_docs WHERE path='knowledge/accounts.md'").fetchone()[0] == THREE_COL


def test_name_only_import_is_idempotent_and_never_duplicates(md_folder):
    md_folder.write("knowledge/accounts.md", THREE_COL)
    a = db.dump(imp(md_folder.path)[0])
    b = db.dump(imp(md_folder.path)[0])
    assert a == b


def test_index_name_equal_to_a_file_clients_alias_is_linked_not_added(md_folder):
    md_folder.write("knowledge/accounts.md", "# A\n\n| Account | Evidence |\n|---|---|\n| ACME CORP | x |\n| Acme | y |\n")
    mem, rep = imp(md_folder.path)
    with contextlib.closing(mem):
        assert rep["index_added"] == 0 and rep["index_linked"] == 2
        assert json.loads(mem.execute("SELECT aliases FROM clients WHERE slug='acme'").fetchone()[0]) == ["Acme Corp"]


def test_name_only_clients_resolve_through_the_cli_and_list_filter(cli):
    (cli.root / "knowledge/accounts.md").write_text(THREE_COL)
    cli.repo.commit_all("index")
    (cli.root / "pendencias.md").write_text(
        "## Minhas (Fulano)\n- [ ] #1 2026-11-02 (A) | Umbrella Corp | Call them | —\n")
    (cli.root / "links-seed.txt").unlink()
    assert cli("migrate", "--date", "2026-11-23")[0] == 0
    code, out, _ = cli("client", "umbrella corp")
    assert code == 0 and out["client"]["slug"] == "umbrella-corp" and out["client"]["exists"] is True
    assert [i["id"] for i in out["pending"]] == [1]
    code, out, _ = cli("list", "--client", "umbrella-corp")
    assert [i["id"] for s in out["sections"] for i in s["items"]] == [1]
    code, out, _ = cli("client", "Initech")
    assert out["client"]["slug"] == "initech"
    assert cli("client", "umbrella corp", "--md")[1]["markdown"] == "# Umbrella Corp\n"


def test_leak_patterns_include_name_only_clients(cli):
    from seclib import config, leak
    (cli.root / "knowledge/accounts.md").write_text(THREE_COL)
    assert cli("migrate", "--date", "2026-11-23")[0] == 0
    ctx = config.load_context(str(cli.root))
    assert any("Umbrella Corp" in p or "umbrella" in p.lower() for p in leak.personal_patterns(ctx))
