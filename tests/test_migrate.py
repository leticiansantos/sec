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


def test_item_with_pipe_is_skipped_not_corrupted():
    new, info = run("## Minhas (Fulano)\n- [ ] a | b\n- [ ] ok\n")
    assert info["skipped"] == 1 and "- [ ] a | b" in new and "#1 " in new


def test_lines_outside_known_sections_untouched():
    text = "## Rascunho\n- [ ] not mine\n"
    assert run(text)[0] == text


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
