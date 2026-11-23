import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
from seclib import SecError, migrate  # noqa: E402
from seclib.pending import Doc, Sections  # noqa: E402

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
@pytest.fixture
def cli(tmp_path, make_git_repo, capsys):
    import json
    import sec
    d = tmp_path / "datadir"
    repo = make_git_repo(d, initial_commit=False)
    repo.write("sec.toml", 'schema = 1\n[user]\nname = "Fulano"\nslack_user = "UEXAMPLE01"\n'
               '[slack]\nself_dm_channel = "DEXAMPLE01"\n[[partners]]\nkey = "parceiro"\n'
               'display = "Parceiro"\n')
    repo.write("pendencias.md", LEGACY)
    repo.write("links-seed.txt", "1 7\n")
    repo.commit_all("init")

    def go(*argv):
        code = sec.main(["--data", str(d), *argv])
        cap = capsys.readouterr()
        return (code, json.loads(cap.out) if cap.out.strip() else None,
                json.loads(cap.err) if cap.err.strip() else None)
    go.path, go.repo = d / "pendencias.md", repo
    return go


def test_cli_dry_run_writes_nothing(cli):
    code, out, _ = cli("migrate", "--dry-run", "--date", "2026-11-23")
    assert code == 0 and out["changed"] and "+- [ ] #1 2026-11-23 (A) | Acme |" in out["diff"]
    assert cli.path.read_text() == LEGACY and cli.repo.git("status", "--porcelain").stdout == ""


def test_cli_migrate_then_noop_and_check_and_undo_ready(cli):
    code, out, _ = cli("migrate", "--date", "2026-11-23")
    assert out["changed"] and out["counts"]["partner_open"] == {"parceiro": 2}
    assert cli("check")[1]["ok"]
    items = {i["id"]: i for s in cli("list", "--all")[1]["sections"] for i in s["items"]}
    assert items[1]["pair"] == 7 and items[7]["pair"] == 1
    code, out, _ = cli("migrate")
    assert out["changed"] is False and out["diff"] == ""
    assert cli.repo.git("status", "--porcelain").stdout.strip() == "M pendencias.md"


def test_cli_missing_explicit_seed(cli):
    code, _, err = cli("migrate", "--seed", "nope.txt")
    assert code == 2 and err["error"] == "seed-not-found"


def test_crlf_file_stays_crlf_byte_for_byte(cli):
    crlf = LEGACY.replace("\n", "\r\n").encode()
    cli.path.write_bytes(crlf)
    code, out, _ = cli("migrate", "--date", "2026-11-23")
    assert code == 0 and out["changed"]
    data = cli.path.read_bytes()
    assert b"\r\n" in data and data.count(b"\n") == data.count(b"\r\n")
    # untouched lines keep their CRLF bytes exactly
    for line in (b"# Pend\xc3\xaancias\r\n", b"Notas livres no topo.\r\n", b"  - sub-bullet stays as is\r\n"):
        assert line in data
    assert cli("migrate")[1]["changed"] is False
    assert cli.path.read_bytes() == data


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


def test_cli_date_is_validated(cli):
    code, _, err = cli("migrate", "--date", "yesterday")
    assert code == 2 and err["error"] == "bad-date" and cli.path.read_text() == LEGACY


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


def test_cli_no_items_exits_1_with_json_error(cli):
    cli.path.write_text("## Rascunho\n- [ ] one\n")
    code, out, err = cli("migrate", "--dry-run")
    assert (code, out, err and err["error"]) == (1, None, "migrate-no-items"), err
    assert err["error"] == "migrate-no-items" and err["details"]["found"] == ["Rascunho"]
    assert cli.path.read_text() == "## Rascunho\n- [ ] one\n"


def test_cli_suffix_file_dry_run_then_real_run(cli):
    cli.path.write_text(LEGACY_SUFFIX)
    (cli.path.parent / "links-seed.txt").unlink()  # the file already carries its own pair
    toml = cli.path.parent / "sec.toml"
    toml.write_text(toml.read_text().replace('name = "Fulano"', 'name = "Fulano da Silva"'))
    code, out, _ = cli("migrate", "--dry-run", "--date", "2026-11-23")
    assert code == 0 and out["changed"] and out["converted"] == 8 and out["headings_rewritten"] == 3
    assert out["counts"] == {"open": 2, "partner_open": {"parceiro": 2}, "done": 4, "struck": 0}
    assert cli.path.read_text() == LEGACY_SUFFIX
    cli("migrate", "--date", "2026-11-23")
    assert cli("check")[1]["ok"]
    assert cli("migrate")[1]["changed"] is False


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


def test_bad_legacy_flags_are_refused(cli):
    code, _, err = cli("migrate", "--legacy-date", "last week")
    assert code == 2 and err["error"] == "bad-date"
    with pytest.raises(SystemExit):                        # argparse: not one of A|D|S|P
        cli("migrate", "--legacy-origin", "Z")


def test_cli_legacy_flags_end_to_end(cli):
    cli.path.write_text(LEGACY_3FIELD)
    (cli.path.parent / "links-seed.txt").unlink()
    code, out, _ = cli("migrate", "--date", "2026-11-23", "--legacy-date", "2026-09-15", "--legacy-origin", "D")
    assert code == 0 and "(D) | Parceiro" not in out["diff"]
    assert "2026-09-15 (D) |" in cli.path.read_text()
    assert cli("check")[1]["ok"]


@pytest.mark.parametrize("text", ALL_LEGACY, ids=["basic", "suffix", "three-field"])
def test_check_is_ok_after_migrate_on_every_legacy_fixture(text, cli):
    cli.path.write_text(text)
    (cli.path.parent / "links-seed.txt").unlink()
    code, out, err = cli("migrate", "--date", "2026-11-23")
    assert code == 0, err
    assert cli("check")[1] == {"ok": True, "problems": []}
    assert cli("migrate")[1]["changed"] is False       # and a second run is a no-op


def test_migrate_fails_loudly_without_writing_when_result_would_not_check(cli):
    # a duplicated id the migration cannot fix -> the result would fail `check`
    text = ("## Minhas (Fulano)\n- [ ] #5 2026-01-01 (A) | Acme | one | —\n"
            "- [ ] #5 2026-01-02 (A) | Acme | two | —\n- [ ] legacy line\n")
    cli.path.write_text(text)
    (cli.path.parent / "links-seed.txt").unlink()
    for argv in (("migrate",), ("migrate", "--dry-run")):
        code, out, err = cli(*argv)
        assert (code, out, err["error"]) == (1, None, "migrate-check-failed")
        assert any("duplicate id #5" in p["problem"] for p in err["details"]["problems"])
    assert cli.path.read_text() == text


def test_noop_on_an_already_failing_file_does_not_fail():
    text = "## Minhas (Fulano)\n- [ ] #5 2026-01-01 (A) | Acme | one | —\n- [ ] #5 2026-01-02 (A) | Acme | two | —\n"
    assert run2(text, CFG)[0] == text   # nothing to migrate: stays a plain no-op (check reports it)
