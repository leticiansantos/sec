"""sec.py auto-discovers seclib modules and dispatches to their subcommands."""
from __future__ import annotations

import json
import sys

import pytest

import seclib


@pytest.fixture
def fake_module(tmp_path, monkeypatch):
    """Add a temporary seclib module that registers ``hello`` and ``fail``."""
    pkg_extra = tmp_path / "extra"
    pkg_extra.mkdir()
    (pkg_extra / "zz_fake.py").write_text(
        "from seclib import SecError, emit\n"
        "def _hello(args):\n"
        "    emit({'hello': args.name, 'data': args.data})\n"
        "    return 0\n"
        "def _fail(args):\n"
        "    raise SecError('demo-failure', 'it failed', exit_code=1, hint='x')\n"
        "def register(sub):\n"
        "    p = sub.add_parser('hello')\n"
        "    p.add_argument('name')\n"
        "    p.set_defaults(func=_hello)\n"
        "    sub.add_parser('fail').set_defaults(func=_fail)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(seclib, "__path__", [*seclib.__path__, str(pkg_extra)])
    yield
    for name in [m for m in sys.modules if m.startswith("seclib.zz_")]:
        del sys.modules[name]


def _main():
    import importlib

    sec = importlib.import_module("sec")
    return sec


def test_registers_and_dispatches(fake_module, capsys):
    sec = _main()
    assert sec.main(["--data", "/tmp/x", "hello", "Fulano"]) == 0
    assert json.loads(capsys.readouterr().out) == {"hello": "Fulano", "data": "/tmp/x"}


def test_secerror_goes_to_stderr_as_json(fake_module, capsys):
    sec = _main()
    assert sec.main(["fail"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert json.loads(captured.err) == {
        "error": "demo-failure", "message": "it failed", "details": {"hint": "x"},
    }


def test_no_command_prints_help_and_exits_2(capsys):
    sec = _main()
    assert sec.main([]) == 2
    assert "usage" in capsys.readouterr().err


def test_duplicate_subcommand_is_refused(fake_module, tmp_path, monkeypatch):
    dup = tmp_path / "dup"
    dup.mkdir()
    (dup / "zz_dup.py").write_text(
        "def register(sub):\n    sub.add_parser('hello')\n", encoding="utf-8"
    )
    monkeypatch.setattr(seclib, "__path__", [*seclib.__path__, str(dup)])
    sec = _main()
    with pytest.raises(RuntimeError, match="hello"):
        sec.build_parser()


def test_cli_runs_as_script(run_sec):
    proc = run_sec("--help")
    assert proc.returncode == 0
    assert "--data" in proc.stdout


def test_private_modules_are_skipped(tmp_path, monkeypatch):
    priv = tmp_path / "priv"
    priv.mkdir()
    (priv / "_helper.py").write_text("raise RuntimeError('must not import')\n", encoding="utf-8")
    monkeypatch.setattr(seclib, "__path__", [*seclib.__path__, str(priv)])
    sec = _main()
    sec.build_parser()


def test_real_modules_register_without_duplicate_names():
    """Every seclib module loads and no command name is claimed twice (v2: db, kb, clients, ...)."""
    sec = _main()
    _, owners = sec.build_parser()
    assert owners["kb"] == "kb"
    assert owners["client"] == "clients"
    for name, module in (("db", "db"), ("client-new", "clients"), ("client-section", "clients"),
                         ("state", "state"), ("list", "pending")):
        if name in owners:
            assert owners[name] == module, f"{name} owned by {owners[name]}"


def test_kb_subcommands_are_wired(capsys):
    sec = _main()
    with pytest.raises(SystemExit) as exit_info:
        sec.main(["kb", "--help"])
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    for word in ("list", "show", "search", "put"):
        assert word in out
