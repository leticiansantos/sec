"""Tests for seclib.config (synthetic values only)."""
from __future__ import annotations

import json
import shutil
import tomllib
from pathlib import Path

import pytest

from seclib import SecError, config

REPO = Path(__file__).resolve().parent.parent
EXAMPLE = REPO / "templates" / "sec.toml.example"

MINIMAL = """\
schema = 1
[user]
name = "Ana Exemplo"
slack_user = "UEXAMPLE01"
[slack]
self_dm_channel = "DEXAMPLE01"
"""


def make_dir(tmp_path: Path, text: str = MINIMAL, name: str = "data") -> Path:
    d = tmp_path / name
    d.mkdir()
    (d / "sec.toml").write_text(text, encoding="utf-8")
    return d


# ---- resolution -----------------------------------------------------------

def test_override_wins_over_env(tmp_path, monkeypatch):
    a, b = make_dir(tmp_path, name="a"), make_dir(tmp_path, name="b")
    monkeypatch.setenv("SEC_DATA_DIR", str(b))
    assert config.resolve_data_dir(str(a)) == (a.resolve(), "--data")


def test_rule_order(tmp_path, monkeypatch):
    env, proj, ptr = (make_dir(tmp_path, name=n) for n in ("env", "proj", "ptr"))
    pointer = Path.home() / ".config" / "sec" / "path"
    pointer.parent.mkdir(parents=True)
    pointer.write_text(str(ptr) + "\n")
    assert config.resolve_data_dir()[1] == "~/.config/sec/path"
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(proj))
    assert config.resolve_data_dir()[1] == "CLAUDE_PROJECT_DIR"
    monkeypatch.setenv("SEC_DATA_DIR", str(env))
    assert config.resolve_data_dir() == (env.resolve(), "SEC_DATA_DIR")


def test_skips_candidate_without_sec_toml(tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    good = make_dir(tmp_path)
    monkeypatch.setenv("SEC_DATA_DIR", str(empty))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(good))
    assert config.resolve_data_dir() == (good.resolve(), "CLAUDE_PROJECT_DIR")


def test_explicit_override_does_not_fall_through(tmp_path, monkeypatch):
    good = make_dir(tmp_path)
    monkeypatch.setenv("SEC_DATA_DIR", str(good))
    with pytest.raises(SecError) as e:
        config.resolve_data_dir(str(tmp_path / "missing"))
    assert e.value.code == "data-dir-not-found"


def test_not_found_lists_rules_only(tmp_path):
    with pytest.raises(SecError) as e:
        config.resolve_data_dir()
    assert e.value.code == "data-dir-not-found"
    assert e.value.exit_code == 2


def test_refuses_data_dir_inside_repo(monkeypatch):
    inside = REPO / "tests" / "_inside_probe"
    inside.mkdir()
    try:
        (inside / "sec.toml").write_text(MINIMAL)
        with pytest.raises(SecError) as e:
            config.resolve_data_dir(str(inside))
        assert e.value.code == "data-dir-inside-repo"
    finally:
        shutil.rmtree(inside)


# ---- load / defaults -------------------------------------------------------

def test_defaults_filled(tmp_path):
    cfg = config.load_config(make_dir(tmp_path))
    assert cfg["user"]["timezone"] == "America/Sao_Paulo"
    assert cfg["user"]["language"] == "pt-BR"
    assert cfg["slack"]["prefix"] == "sec" and cfg["slack"]["history_limit"] == 20
    assert cfg["partners"] == []
    assert cfg["pending_doc"]["google_doc_id"] == ""
    assert cfg["paths"]["assets"] == "knowledge/clients/assets"
    assert cfg["screenshots"]["max_age_minutes"] == 30
    assert all(not d.startswith("~") for d in cfg["screenshots"]["dirs"])


def test_example_template_is_valid():
    raw = tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert config.validate(config.apply_defaults(raw)) == []


def test_partner_role_default(tmp_path):
    text = MINIMAL + '[[partners]]\nkey = "parceiro"\ndisplay = "Fulano"\n'
    assert config.load_config(make_dir(tmp_path, text))["partners"][0]["role"] == ""


def test_load_context(tmp_path):
    d = make_dir(tmp_path)
    ctx = config.load_context(str(d))
    assert ctx.data_dir == d.resolve() and ctx.source == "--data"
    assert ctx.path("pending") == d.resolve() / "pendencias.md"


def test_does_not_mutate_input():
    raw = tomllib.loads(MINIMAL)
    config.apply_defaults(raw)
    assert "paths" not in raw


# ---- validation ------------------------------------------------------------

def problems_for(text: str, tmp_path) -> list[str]:
    with pytest.raises(SecError) as e:
        config.load_config(make_dir(tmp_path, text))
    assert e.value.code == "config-invalid"
    return e.value.details["problems"]


@pytest.mark.parametrize("old,new,needle", [
    ("schema = 1", 'schema = "1"', "schema"),
    ('slack_user = "UEXAMPLE01"', 'slack_user = "xexample01"', "user.slack_user"),
    ('self_dm_channel = "DEXAMPLE01"', 'self_dm_channel = "UEXAMPLE01"', "slack.self_dm_channel"),
    ('name = "Ana Exemplo"', 'name = ""', "user.name"),
    ('name = "Ana Exemplo"', 'name = "Ana Exemplo"\nlanguage = "fr"', "user.language"),
    ('name = "Ana Exemplo"', 'name = "Ana Exemplo"\ntimezone = "Nowhere/Land"', "user.timezone"),
    ("[slack]", "[slack]\nprefix = \"a b\"", "slack.prefix"),
    ("[slack]", "[slack]\nhistory_limit = 0", "slack.history_limit"),
    ("[slack]", "[slack]\nhistory_limit = 201", "slack.history_limit"),
    ("[slack]", "[slack]\nhistory_limit = true", "slack.history_limit"),
    ("[slack]", "[slack]\nprefx = \"x\"", "slack.prefx"),
])
def test_invalid_values(tmp_path, old, new, needle):
    ps = problems_for(MINIMAL.replace(old, new), tmp_path)
    assert any(p.startswith(needle) for p in ps), ps


def test_old_schema_needs_upgrade(tmp_path):
    d = make_dir(tmp_path, MINIMAL.replace("schema = 1", "schema = 0") + "[bogus]\nx = 1\n")
    with pytest.raises(SecError) as e:
        config.load_config(d)
    assert e.value.code == "upgrade-required"        # before any config-invalid problem
    assert e.value.details == {"from": 0, "to": 1}


def test_newer_schema_means_tool_too_old(tmp_path):
    d = make_dir(tmp_path, MINIMAL.replace("schema = 1", "schema = 7"))
    with pytest.raises(SecError) as e:
        config.load_config(d)
    assert e.value.code == "tool-too-old"
    assert e.value.details == {"found": 7, "supported": 1}


def test_cli_config_check_reports_schema_errors(tmp_path, run_sec):
    d = make_dir(tmp_path, MINIMAL.replace("schema = 1", "schema = 0"))
    r = run_sec("--data", str(d), "config", "check")
    assert r.returncode == 2 and json.loads(r.stderr)["error"] == "upgrade-required"


def test_missing_required(tmp_path):
    ps = problems_for("schema = 1\n", tmp_path)
    for key in ("user.name", "user.slack_user", "slack.self_dm_channel"):
        assert any(p.startswith(key) for p in ps)


@pytest.mark.parametrize("key", ["pending", "accounts", "clients", "assets", "state"])
@pytest.mark.parametrize("bad", ["../x", "/abs/x", "a/../../x", "~/x", ""])
def test_paths_must_stay_relative(tmp_path, key, bad):
    ps = problems_for(MINIMAL + f'[paths]\n{key} = "{bad}"\n', tmp_path)
    assert any(p.startswith(f"paths.{key}") for p in ps)


def test_partner_rules(tmp_path):
    text = MINIMAL + (
        '[[partners]]\nkey = "Bad Key"\ndisplay = "A"\n'
        '[[partners]]\nkey = "ok"\ndisplay = ""\n'
        '[[partners]]\nkey = "ok"\ndisplay = "B"\n'
    )
    ps = problems_for(text, tmp_path)
    assert any("partners[0].key" in p for p in ps)
    assert any("partners[1].display" in p for p in ps)
    assert any("partners[2].key: duplicated" in p for p in ps)


def test_screenshots_rules(tmp_path):
    ps = problems_for(MINIMAL + "[screenshots]\nmax_age_minutes = 0\ndirs = [1]\n", tmp_path)
    assert any(p.startswith("screenshots.max_age_minutes") for p in ps)
    assert any(p.startswith("screenshots.dirs") for p in ps)


def test_invalid_toml_and_missing_file(tmp_path):
    assert problems_for("schema = = 1", tmp_path)[0].startswith("sec.toml: invalid TOML")
    assert config._read(tmp_path / "nope")[1] == ["sec.toml: not found"]


def test_wrong_shapes_do_not_crash(tmp_path):
    ps = problems_for('schema = 1\nuser = "x"\nslack = 3\npartners = "p"\npaths = []\n', tmp_path)
    assert any(p.startswith("user:") for p in ps)
    assert any(p.startswith("partners:") for p in ps)


def test_problems_never_echo_values(tmp_path):
    text = MINIMAL.replace("UEXAMPLE01", "uSECRETVALUE99").replace("DEXAMPLE01", "dSECRETCHAN88")
    joined = json.dumps(problems_for(text, tmp_path))
    assert "SECRETVALUE" not in joined and "SECRETCHAN" not in joined


# ---- CLI -------------------------------------------------------------------

def test_cli_where(tmp_path, run_sec):
    d = make_dir(tmp_path)
    r = run_sec("--data", str(d), "where")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["data_dir"] == str(d.resolve()) and out["source"] == "--data"
    assert out["config_path"].endswith("sec.toml")
    assert out["repo_dir"] == str(REPO)
    assert out["lock"]["status"] == "missing"


def test_cli_where_lock_states(tmp_path, run_sec, make_git_repo):
    from seclib import lock

    d = make_dir(tmp_path)
    make_git_repo(d, initial_commit=False)
    path = d / ".claude" / "settings.local.json"
    path.parent.mkdir()
    path.write_text("{}")
    assert json.loads(run_sec("--data", str(d), "where").stdout)["lock"]["status"] == "diverged"
    path.write_text(json.dumps(lock.render(d)))
    assert json.loads(run_sec("--data", str(d), "where").stdout)["lock"]["status"] == "ok"


def test_cli_where_error_is_json_on_stderr(run_sec, tmp_path):
    r = run_sec("--data", str(tmp_path / "nope"), "where")
    assert r.returncode == 2
    assert json.loads(r.stderr)["error"] == "data-dir-not-found"


def test_cli_config_check(tmp_path, run_sec):
    good = make_dir(tmp_path, name="good")
    r = run_sec("--data", str(good), "config", "check")
    assert r.returncode == 0 and json.loads(r.stdout) == {"ok": True, "problems": []}
    bad = make_dir(tmp_path, MINIMAL.replace("name = \"Ana Exemplo\"", "name = \"\""), name="bad")
    r = run_sec("--data", str(bad), "config", "check")
    out = json.loads(r.stdout)
    assert r.returncode == 1 and out["ok"] is False and out["problems"]
