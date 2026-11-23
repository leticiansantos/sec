#!/usr/bin/env python3
"""sec: command-line helper behind the /sec skill.

Subcommands are contributed by modules in ``seclib/``: any module that
defines ``register(subparsers)`` is imported and asked to add its
subcommands. Each subcommand sets ``func=<callable(args) -> int>`` via
``set_defaults``. See docs/CONTRACTS.md.
"""
from __future__ import annotations

import argparse
import importlib
import pkgutil
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import seclib  # noqa: E402
from seclib import EXIT_ERROR, SecError, emit  # noqa: E402


class _TrackingSubparsers:
    """Wraps argparse's subparsers action to refuse duplicate command names."""

    def __init__(self, action: argparse._SubParsersAction, owners: dict[str, str]):
        self._action = action
        self._owners = owners
        self.current_module = ""

    def add_parser(self, name: str, **kwargs):
        for alias in (name, *kwargs.get("aliases", ())):
            if alias in self._owners:
                raise RuntimeError(
                    f"subcommand {alias!r} registered by both "
                    f"{self._owners[alias]} and {self.current_module}"
                )
            self._owners[alias] = self.current_module
        return self._action.add_parser(name, **kwargs)

    def __getattr__(self, item):
        return getattr(self._action, item)


def discover_modules() -> list[str]:
    """Names of seclib submodules, sorted, private (``_x``) ones skipped."""
    return sorted(
        m.name for m in pkgutil.iter_modules(seclib.__path__) if not m.name.startswith("_")
    )


def build_parser() -> tuple[argparse.ArgumentParser, dict[str, str]]:
    parser = argparse.ArgumentParser(prog="sec.py", description="Helper for the /sec skill.")
    parser.add_argument(
        "--data",
        metavar="DIR",
        help="data folder (overrides SEC_DATA_DIR, CLAUDE_PROJECT_DIR and ~/.config/sec/path)",
    )
    action = parser.add_subparsers(dest="command", metavar="<command>")
    owners: dict[str, str] = {}
    tracker = _TrackingSubparsers(action, owners)
    for name in discover_modules():
        module = importlib.import_module(f"seclib.{name}")
        register = getattr(module, "register", None)
        if callable(register):
            tracker.current_module = name
            register(tracker)
    return parser, owners


def main(argv: list[str] | None = None) -> int:
    parser, _ = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help(sys.stderr)
        return EXIT_ERROR
    try:
        return int(func(args) or 0)
    except SecError as err:
        emit(err.to_json(), sys.stderr)
        return err.exit_code


if __name__ == "__main__":
    sys.exit(main())
