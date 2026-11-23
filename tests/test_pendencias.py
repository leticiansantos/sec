import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
from seclib.pending import Doc, PendingError, Sections  # noqa: E402

def cfg_for(*partners, language="pt-BR"):
    return {"user": {"name": "Fulano", "language": language, "timezone": "America/Sao_Paulo"},
            "partners": [{"key": k, "display": d} for k, d in partners],
            "paths": {"pending": "pendencias.md"}, "schema": 1}


ONE = Sections.from_config(cfg_for(("parceiro", "Parceiro")))
NONE = Sections.from_config(cfg_for())
TWO = Sections.from_config(cfg_for(("parceiro", "Parceiro"), ("outro", "Outro")))

TEXT = """# Pendencias

## Minhas (Fulano)

### Acme
- [ ] #1 2026-11-02 (slack) | Acme › Projeto X | Enviar o código | sexta 2026-11-06 | par #4
- [x] #2 2026-11-03 (manual) | Acme | Revisar arquitetura | — | feito 2026-11-05

### Globex
- [ ] #3 2026-11-04 (print) | Globex | Mandar proposta | 2026-11-30 | fonte DEXAMPLE01
~~- [ ] #6 2026-10-01 (slack) | Globex | Item cancelado | —~~

## Do Parceiro (só acompanhar)

- [ ] #4 2026-11-02 (doc) | Acme › Projeto X | Enviar o código | sexta 2026-11-06 | par #1
- [x] #5 2026-11-01 (doc) | Globex | Ligar para Fulana | — | feito 2026-11-02

Texto livre que não é item.
"""


def doc(text=TEXT, sections=ONE):
    return Doc.parse(text, sections)


def test_roundtrip_byte_exact():
    assert doc().render() == TEXT


@pytest.mark.parametrize("text", ["", "\n", "# x", TEXT.rstrip("\n"), TEXT.replace("\n", "\r\n")])
def test_roundtrip_edge_cases(text):
    assert doc(text).render() == text


def test_owners_and_list_by_section():
    d = doc()
    assert [i.id for i in d.list("user")] == [1, 3]
    assert [i.id for i in d.list("parceiro")] == [4]
    assert [i.id for i in d.list(None, "done")] == [2, 5]
    assert [i.id for i in d.list(None, "struck")] == [6]
    assert [i.id for i in d.list(None, "all")] == [1, 2, 3, 6, 4, 5]  # file order


@pytest.mark.parametrize("sections,text,expected_keys", [
    (NONE, "## Minhas (Fulano)\n- [ ] #1 2026-01-01 (a) | c | w | d\n", ["user"]),
    (TWO, TEXT + "\n## Do Outro\n- [ ] #9 2026-01-01 (a) | c | w | d\n", ["user", "parceiro", "outro"]),
])
def test_zero_one_two_partners(sections, text, expected_keys):
    d = Doc.parse(text, sections)
    assert ["user", *d.counts()["partner_open"]] == expected_keys
    assert d.render() == text


def test_counts():
    assert doc().counts() == {"open": 2, "partner_open": {"parceiro": 1}, "done": 2, "struck": 1}


def test_item_json_shape_and_project_split():
    it = doc().get(1).to_json()
    assert it == {"id": 1, "done": False, "date": "2026-11-02", "origin": "slack", "account": "Acme",
                  "project": "Projeto X", "what": "Enviar o código", "context": "sexta 2026-11-06",
                  "done_date": None, "pair": 4, "source": None, "owner": "user",
                  "subsection": "Acme", "line": 6}
    assert doc().get(2).to_json()["project"] is None


def test_en_titles_recognised():
    t = "## Mine (Fulano)\n- [ ] #1 2026-01-01 (A) | c | w | x\n## From Parceiro (track only)\n"
    d = Doc.parse(t, ONE)
    assert d.get(1).owner == "user" and d.render() == t
    d.add("parceiro", "2026-01-02", "A", "c", "w2")
    assert d.render() == t + "- [ ] #2 2026-01-02 (A) | c | w2 | —\n"


def test_add_writes_em_dash_for_empty_context():
    d = doc()
    d.add("user", "2026-11-23", "A", "Acme", "Nova")
    assert "- [ ] #7 2026-11-23 (A) | Acme | Nova | —" in d.render().splitlines()
    d2 = Doc.parse("## Minhas (Fulano)\n- [ ] #1 2026-01-01 (A) | c | w |  \n", ONE)
    assert d2.get(1).context.strip() == "" and d2.check() == []


def test_next_id():
    assert doc().next_id() == 7
    assert Doc.parse("", ONE).next_id() == 1


def test_done_and_reopen_change_exactly_one_line():
    d = doc()
    d.done(1, "2026-11-23")
    out = d.render().splitlines()
    diff = [(a, b) for a, b in zip(TEXT.splitlines(), out) if a != b]
    assert len(diff) == 1 and len(out) == len(TEXT.splitlines())
    assert diff[0][1].startswith("- [x] #1 ") and "feito 2026-11-23" in diff[0][1]
    d.reopen(1)
    assert d.render() == TEXT.replace(" | par #4\n- [x] #2", " | par #4\n- [x] #2")  # back to original


def test_done_twice_and_reopen_open_refused():
    d = doc()
    with pytest.raises(PendingError):
        d.done(2, "2026-11-23")
    with pytest.raises(PendingError):
        d.reopen(1)
    with pytest.raises(PendingError):
        d.done(99, "2026-11-23")


def test_edit_one_line_and_unknown_field():
    d = doc()
    d.edit(3, context="2026-12-15")
    lines = [a for a, b in zip(d.render().splitlines(), TEXT.splitlines()) if a != b]
    assert lines == ["- [ ] #3 2026-11-04 (print) | Globex | Mandar proposta | 2026-12-15 | fonte DEXAMPLE01"]
    with pytest.raises(PendingError):
        d.edit(3, id=7)


def test_add_goes_to_end_of_account_subsection():
    d = doc()
    it = d.add("user", "2026-11-23", "A", "Acme", "Nova tarefa", "2026-12-01")
    assert it.id == 7 and it.owner == "user"
    out = d.render().splitlines()
    i = out.index("- [x] #2 2026-11-03 (manual) | Acme | Revisar arquitetura | — | feito 2026-11-05")
    assert out[i + 1] == "- [ ] #7 2026-11-23 (A) | Acme | Nova tarefa | 2026-12-01"
    assert doc(d.render()).check() == []


def test_add_to_partner_section_and_unknown_account():
    d = doc()
    d.add("parceiro", "2026-11-23", "D", "Initech", "Algo")
    out = d.render().splitlines()
    i = out.index("- [ ] #7 2026-11-23 (D) | Initech | Algo | —")
    assert out[i - 1].startswith("- [x] #5") and out[i + 1] == ""
    # later items keep their line numbers coherent
    d.reopen(5)
    assert "- [ ] #5 2026-11-01 (doc)" in d.render()


def test_add_to_missing_section_refused():
    with pytest.raises(PendingError):
        Doc.parse("# Pendencias\n", ONE).add("user", "2026-11-23", "m", "A", "w")


def test_add_without_trailing_newline():
    t = "## Minhas (Fulano)\n- [ ] #1 2026-01-01 (a) | c | w | d"
    d = Doc.parse(t, ONE)
    d.add("user", "2026-01-02", "a", "c", "w2")
    assert Doc.parse(d.render(), ONE).check() == []
    assert d.render().count("\n") == 3


def test_check_reports_broken_and_inconsistent():
    bad = TEXT + "- [ ] #8 sem formato\n"
    assert any("malformed" in p and "line" in p for p in doc(bad).check())
    dup = TEXT.replace("#3 ", "#1 ", 1)
    assert any("duplicate id #1" in p for p in doc(dup).check())
    nolink = TEXT.replace(" | par #1\n", "\n")
    assert any("not linked back" in p for p in doc(nolink).check())
    nodate = TEXT.replace(" | feito 2026-11-05", "")
    assert any("without a 'feito' date" in p for p in doc(nodate).check())
    outside = "- [ ] #1 2026-01-01 (a) | c | w | d\n"
    assert any("outside any known section" in p for p in doc(outside).check())
    assert doc().check() == []


# ---- CLI through sec.py with a synthetic data folder
@pytest.fixture
def cli(tmp_path, make_git_repo, capsys):
    import json
    import sec
    d = tmp_path / "datadir"
    repo = make_git_repo(d, initial_commit=False)
    repo.write("sec.toml", 'schema = 1\n[user]\nname = "Fulano"\nslack_user = "UEXAMPLE01"\n'
               '[slack]\nself_dm_channel = "DEXAMPLE01"\n[[partners]]\nkey = "parceiro"\n'
               'display = "Parceiro"\n')
    repo.write("pendencias.md", TEXT)
    repo.commit_all("init")

    def run(*argv):
        code = sec.main(["--data", str(d), *argv])
        cap = capsys.readouterr()
        return (code, json.loads(cap.out) if cap.out.strip() else None,
                json.loads(cap.err) if cap.err.strip() else None)
    run.path = d / "pendencias.md"
    run.repo = repo
    return run


def test_cli_next_id_counts_check(cli):
    assert cli("next-id")[1] == {"id": 7}
    assert cli("counts")[1]["partner_open"] == {"parceiro": 1}
    assert cli("check")[1] == {"ok": True, "problems": []}


def test_cli_done_reopen_is_one_line_diff_and_roundtrips(cli):
    code, out, _ = cli("done", "1", "--date", "2026-11-23")
    assert code == 0 and out["item"]["done"] and out["item"]["done_date"] == "2026-11-23"
    assert cli.repo.git("diff", "--numstat").stdout.split()[:2] == ["1", "1"]
    cli("reopen", "1")
    assert cli.path.read_text() == TEXT
    assert cli("done", "2")[2]["error"] == "pending-error"


def test_cli_add_pairs_both_ways_and_edit(cli):
    code, out, _ = cli("add", "--owner", "parceiro", "--origin", "D", "--account", "Acme",
                       "--what", "Algo", "--pair", "3", "--date", "2026-11-23")
    assert out["item"]["id"] == 7 and out["item"]["pair"] == 3 and out["item"]["owner"] == "parceiro"
    assert cli("check")[1]["ok"]
    code, out, _ = cli("edit", "7", "--context", "sexta")
    assert out["before"]["context"] == "—" and out["item"]["context"] == "sexta"
    assert cli("add", "--owner", "nope", "--origin", "A", "--account", "A", "--what", "w")[2]["error"] == "unknown-owner"


def test_cli_list_sections_order_and_filters(cli):
    out = cli("list")[1]["sections"]
    assert [s["owner"] for s in out] == ["user", "parceiro"]
    assert out[0]["title"] == "Minhas (Fulano)"
    assert [i["id"] for i in out[0]["items"]] == [1, 3]
    assert [i["id"] for i in cli("list", "--client", "globex", "--all")[1]["sections"][0]["items"]] == [3, 6]
    assert [i["id"] for i in cli("list", "--done")[1]["sections"][1]["items"]] == [5]


def test_cli_check_fails_on_broken_line(cli):
    cli.path.write_text(TEXT + "- [ ] #8 quebrado\n")
    code, out, _ = cli("check")
    assert code == 1 and not out["ok"] and out["problems"][0]["line"] == TEXT.count("\n") + 1


def test_cli_write_refuses_old_schema(cli):
    toml = cli.path.parent / "sec.toml"
    toml.write_text(toml.read_text().replace("schema = 1", "schema = 0"))
    code, _, err = cli("done", "1")
    assert code == 2 and err["error"] in ("upgrade-required", "config-invalid")


# ---- shared synthetic fixtures (T3)
FIX = Path(__file__).resolve().parent / "fixtures"


def _fixture_cases():
    import tomllib
    cases = [("data/sec.toml", "data/pendencias.md"),
             ("variants/sec-0-partners.toml", "variants/pendencias-0-partners.md"),
             ("variants/sec-2-partners.toml", "variants/pendencias-2-partners.md")]
    out = []
    for toml, md in cases:
        raw = tomllib.loads((FIX / toml).read_text(encoding="utf-8"))
        cfg = cfg_for(*[(p["key"], p["display"]) for p in raw.get("partners", [])],
                      language=raw.get("user", {}).get("language", "pt-BR"))
        cfg["user"]["name"] = raw["user"]["name"]
        out.append(pytest.param(cfg, (FIX / md).read_text(encoding="utf-8"), id=md))
    return out


@pytest.mark.parametrize("cfg,text", _fixture_cases())
def test_fixtures_roundtrip_and_check(cfg, text):
    from seclib.pending import parse, render
    d = parse(text, cfg)
    assert render(d) == text
    assert d.check() == []
    assert d.items and all(i.owner is not None for i in d.items)


def test_fixture_data_counts_pair_and_concluidas():
    cfg, text = _fixture_cases()[0].values
    d = Doc.parse(text, Sections.from_config(cfg))
    assert len(d.items) == 9
    assert d.get(4).pair == 7 and d.get(7).pair == 4
    assert d.get(9).owner == "user" and d.get(9).done
    assert d.get(5).source == "slack ts=1700000000.000100"
    assert {i.origin for i in d.items} == {"A", "D", "S", "P"}
    assert d.counts()["partner_open"] == {cfg["partners"][0]["key"]: 2}


def test_fixture_two_partners_have_one_section_each(cli):
    cfg, text = _fixture_cases()[2].values
    d = Doc.parse(text, Sections.from_config(cfg))
    owners = {i.owner for i in d.items}
    assert owners >= {p["key"] for p in cfg["partners"]}
    assert set(d.counts()["partner_open"]) == {p["key"] for p in cfg["partners"]}


@pytest.mark.parametrize("bad", ["two\nlines", "a | b", "cr\rhere"])
def test_invalid_field_refused_and_file_unchanged(cli, bad):
    before = cli.path.read_text()
    for argv in (("add", "--origin", "A", "--account", "Acme", "--what", bad),
                 ("add", "--origin", "A", "--account", "Acme", "--what", "ok", "--context", bad),
                 ("edit", "1", "--what", bad)):
        code, _, err = cli(*argv)
        assert code == 2 and err["error"] == "invalid-field"
    assert cli.path.read_text() == before


@pytest.mark.parametrize("ch", ["\x00", "\x01", "\x0b", "\x0c", "\x1b", "\x1f", "\x7f", "\r", "\n"])
def test_library_refuses_control_chars_but_allows_tab(ch):
    from seclib import SecError
    d = doc()
    with pytest.raises(SecError) as e:
        d.add("user", "2026-11-23", "A", "Acme", f"a{ch}b")
    assert e.value.code == "invalid-field"
    with pytest.raises(SecError):
        d.edit(1, context=f"x{ch}")
    assert d.render() == TEXT
    d.add("user", "2026-11-23", "A", "Acme", "a\tb")
    assert "a\tb" in d.render()


def test_cli_crlf_file_keeps_crlf_bytes(cli):
    crlf = TEXT.replace("\n", "\r\n").encode()
    cli.path.write_bytes(crlf)
    assert cli("done", "1", "--date", "2026-11-23")[0] == 0
    after = cli.path.read_bytes()
    assert after.count(b"\n") == after.count(b"\r\n")
    cli("reopen", "1")
    assert cli.path.read_bytes() == crlf
