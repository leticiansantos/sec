import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
from seclib.pending import Doc, PendingError, Sections  # noqa: E402

ONE = Sections("Minhas (Fulano)", {"parceiro": "Do Parceiro"})
NONE = Sections("Minhas (Fulano)")
TWO = Sections("Minhas (Fulano)", {"parceiro": "Do Parceiro", "outro": "Do Outro"})

TEXT = """# Pendencias

## Minhas (Fulano)

### Acme
- [ ] #1 2026-11-02 (slack) | Acme › Projeto X | Enviar o código | sexta 2026-11-06 | par #4
- [x] #2 2026-11-03 (manual) | Acme | Revisar arquitetura |  | feito 2026-11-05

### Globex
- [ ] #3 2026-11-04 (print) | Globex | Mandar proposta | 2026-11-30 | fonte DEXAMPLE01
~~- [ ] #6 2026-10-01 (slack) | Globex | Item cancelado |  ~~

## Do Parceiro

- [ ] #4 2026-11-02 (doc) | Acme › Projeto X | Enviar o código | sexta 2026-11-06 | par #1
- [x] #5 2026-11-01 (doc) | Globex | Ligar para Fulana |  | feito 2026-11-02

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
    assert list(d.counts())[:-1] == expected_keys
    assert d.render() == text


def test_counts():
    c = doc().counts()
    assert c["user"] == {"open": 2, "done": 1, "struck": 1}
    assert c["parceiro"] == {"open": 1, "done": 1, "struck": 0}
    assert c["total"] == {"open": 3, "done": 2, "struck": 1}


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
    d.edit(3, due="2026-12-15")
    lines = [a for a, b in zip(d.render().splitlines(), TEXT.splitlines()) if a != b]
    assert lines == ["- [ ] #3 2026-11-04 (print) | Globex | Mandar proposta | 2026-12-15 | fonte DEXAMPLE01"]
    with pytest.raises(PendingError):
        d.edit(3, id=7)


def test_add_goes_to_end_of_account_subsection():
    d = doc()
    it = d.add("user", "2026-11-23", "manual", "Acme", "Nova tarefa", "2026-12-01")
    assert it.id == 7 and it.owner == "user"
    out = d.render().splitlines()
    i = out.index("- [x] #2 2026-11-03 (manual) | Acme | Revisar arquitetura |  | feito 2026-11-05")
    assert out[i + 1] == "- [ ] #7 2026-11-23 (manual) | Acme | Nova tarefa | 2026-12-01"
    assert doc(d.render()).check() == []


def test_add_to_partner_section_and_unknown_account():
    d = doc()
    d.add("parceiro", "2026-11-23", "doc", "Initech", "Algo")
    out = d.render().splitlines()
    i = out.index("- [ ] #7 2026-11-23 (doc) | Initech | Algo | ")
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
