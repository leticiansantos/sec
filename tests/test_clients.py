import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "scripts"))
from seclib import SecError, clients  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "data"
ACCOUNTS = (FIX / "knowledge" / "accounts.md").read_text(encoding="utf-8")
ACME = (FIX / "knowledge" / "clients" / "acme.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("name,slug", [("Acme", "acme"), ("  Açaí Ltda. ", "acai-ltda"),
                                       ("Grupo São João / BR", "grupo-sao-joao-br"), ("", "")])
def test_slugify(name, slug):
    assert clients.slugify(name) == slug


@pytest.mark.parametrize("name", ["Acme", "ACME", "acme corp", "  Acme   Corp ", "acme"])
def test_resolve_by_name_alias_and_slug_case_insensitive(name):
    r = clients.resolve(name, ACCOUNTS)
    assert r == {"slug": "acme", "name": "Acme", "path": "knowledge/clients/acme.md", "exists": True}


def test_resolve_accent_insensitive():
    idx = "| Account | Slug | Aliases | File |\n|---|---|---|---|\n| Açaí | acai | Açai SA | knowledge/clients/acai.md |\n"
    assert clients.resolve("ACAI", idx)["slug"] == "acai"
    assert clients.resolve("açai sa", idx)["exists"]


def test_resolve_unknown_gives_would_be_slug():
    r = clients.resolve("Initech Brasil", ACCOUNTS)
    assert r == {"slug": "initech-brasil", "name": "Initech Brasil",
                 "path": "knowledge/clients/initech-brasil.md", "exists": False}


def test_resolve_with_empty_index():
    assert clients.resolve("Acme", "")["exists"] is False


def test_candidates_for_typo_and_partial():
    assert [c["slug"] for c in clients.candidates("Acmee", ACCOUNTS)] == ["acme"]
    assert [c["slug"] for c in clients.candidates("Globex Corporation", ACCOUNTS)] == ["globex"]
    assert clients.candidates("Initech", ACCOUNTS) == []


def test_log_head_newest_first_and_limited():
    assert clients.log_head(ACME, 1) == ["- 2026-11-15: Kickoff date still open _(fonte: chat)_"]
    assert len(clients.log_head(ACME)) == 2
    assert clients.log_head("# X\n") == []


def test_check_client_fixtures_ok():
    assert clients.check_client(ACME) == []
    assert clients.check_client((FIX / "knowledge" / "clients" / "globex.md").read_text()) == []


@pytest.mark.parametrize("text,needle", [
    ("Aliases: x\n## People\n| a | b | c | d |\n## Log\n", "title"),
    ("# X\n## People\n| a | b | c | d |\n## Log\n", "Aliases"),
    ("# X\nAliases: x\n## Log\n", "People"),
    ("# X\nAliases: x\n## People\n| a | b | c |\n## Log\n", "4 columns"),
    ("# X\nAliases: x\n## People\n\n## Log\n", "no table"),
    ("# X\nAliases: x\n## People\n| a | b | c | d |\n", "Log"),
])
def test_check_client_reports(text, needle):
    assert any(needle in p for p in clients.check_client(text))


# ---- CLI
@pytest.fixture
def cli(tmp_path, make_git_repo, capsys):
    import sec
    d = tmp_path / "datadir"
    shutil.copytree(FIX, d)
    make_git_repo(d)

    def go(*argv):
        code = sec.main(["--data", str(d), *argv])
        cap = capsys.readouterr()
        return code, json.loads(cap.out) if cap.out.strip() else None
    return go


def test_cli_known_client_with_pending_and_log(cli):
    code, out = cli("client", "acme corp")
    assert code == 0 and out["client"]["slug"] == "acme" and out["client"]["exists"]
    ids = [i["id"] for i in out["pending"]]
    assert ids == [1, 2, 4, 7, 8]       # open items of both owners; done #3 excluded
    assert len(out["log_head"]) == 2 and out["log_head"][0].startswith("- 2026-11-15")


def test_cli_unknown_client_returns_candidates(cli):
    code, out = cli("client", "Acmee")
    assert out["client"] is None and [c["slug"] for c in out["candidates"]] == ["acme"]
    assert cli("client", "Initech") == (0, {"client": None, "candidates": []})


def test_cli_listed_but_file_missing(cli, tmp_path):
    (tmp_path / "datadir/knowledge/clients/globex.md").unlink()
    out = cli("client", "Globex")[1]
    assert out["client"]["exists"] is False and out["log_head"] == []


def test_ambiguous_alias_is_not_resolved_to_the_first_match(cli, tmp_path):
    acc = tmp_path / "datadir/knowledge/accounts.md"
    acc.write_text(acc.read_text() + "| Acme Labs | acme-labs | ACME | knowledge/clients/acme-labs.md |\n")
    code, out = cli("client", "ACME")
    assert out["client"] is None and sorted(c["slug"] for c in out["candidates"]) == ["acme", "acme-labs"]
    with pytest.raises(SecError) as e:
        clients.resolve("ACME", acc.read_text())
    assert e.value.code == "ambiguous-client"
    assert clients.find("ACME", acc.read_text()) is None
    assert cli("client", "acme corp")[1]["client"]["slug"] == "acme"


def test_candidates_need_three_chars():
    assert clients.candidates("Ac", ACCOUNTS) == [] and clients.candidates("", ACCOUNTS) == []


@pytest.mark.parametrize("file", ["../secret.md", "/etc/passwd", "knowledge/clients/../../x.md",
                                  "knowledge/other/acme.md"])
def test_index_paths_must_stay_in_clients_dir(file):
    idx = f"| Account | Slug | Aliases | File |\n|---|---|---|---|\n| Acme | acme |  | {file} |\n"
    with pytest.raises(SecError) as e:
        clients.resolve("Acme", idx)
    assert e.value.code == "invalid-path"


def test_cli_refuses_escaping_index_path(cli, tmp_path):
    acc = tmp_path / "datadir/knowledge/accounts.md"
    acc.write_text(acc.read_text().replace("knowledge/clients/acme.md", "../../outside.md"))
    assert cli("client", "Acme") == (2, None)  # main() turns the SecError into exit 2


@pytest.mark.parametrize("name", ["", "   ", "!!!", "—"])
def test_name_without_slug_is_invalid(name, cli):
    with pytest.raises(SecError) as e:
        clients.resolve(name, ACCOUNTS)
    assert e.value.code == "invalid-name"
    assert cli("client", name) == (2, None)
