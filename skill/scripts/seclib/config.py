"""Data-folder resolution and ``sec.toml`` loading (CONTRACTS.md §3.1, §4.4).

Fail closed: anything missing, unreadable or invalid raises ``SecError``.
Problem messages name the offending *key*, never its value, so a config
with personal data cannot leak through an error message.
"""
from __future__ import annotations

import copy
import json
import os
import re
import tomllib
import zoneinfo
from pathlib import Path
from typing import Any

from . import EXIT_FINDINGS, Context, SecError, emit

SCHEMA = 2
CONFIG_NAME = "sec.toml"
POINTER_FILE = Path(".config") / "sec" / "path"

# The code repo is the directory that holds ``skill/`` (this file is
# <repo>/skill/scripts/seclib/config.py). Resolved so a symlinked skill
# folder still points at the real repo.
REPO_DIR = Path(__file__).resolve().parents[3]

DEFAULTS: dict[str, Any] = {
    "user": {"timezone": "America/Sao_Paulo", "language": "pt-BR"},
    "slack": {"prefix": "sec", "history_limit": 20},
    "partners": [],
    "pending_doc": {"google_doc_id": ""},
    "paths": {
        "pending": "pendencias.md",
        "accounts": "knowledge/accounts.md",
        "clients": "knowledge/clients",
        "assets": "knowledge/clients/assets",
        "state": "state",
    },
    "screenshots": {"dirs": ["~/Desktop", "~/Downloads"], "max_age_minutes": 30},
}
PARTNER_DEFAULTS = {"role": ""}

_KNOWN = {
    "schema": None,
    "user": {"name", "slack_user", "timezone", "language"},
    "slack": {"self_dm_channel", "prefix", "history_limit"},
    "partners": {"key", "display", "role"},
    "pending_doc": {"google_doc_id"},
    "paths": set(DEFAULTS["paths"]),
    "screenshots": {"dirs", "max_age_minutes"},
}
_SLACK_USER = re.compile(r"^U[A-Z0-9]{8,11}$")
_SLACK_DM = re.compile(r"^D[A-Z0-9]{8,11}$")
_PARTNER_KEY = re.compile(r"^[a-z0-9_-]+$")


# --------------------------------------------------------------- resolution

def _is_inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def _candidates(override: str | None) -> list[tuple[str, str]]:
    if override:
        return [("--data", override)]
    out: list[tuple[str, str]] = []
    for name in ("SEC_DATA_DIR", "CLAUDE_PROJECT_DIR"):
        if os.environ.get(name):
            out.append((name, os.environ[name]))
    pointer = Path.home() / POINTER_FILE
    try:
        text = pointer.read_text(encoding="utf-8").strip()
    except OSError:
        text = ""
    if text:
        out.append(("~/.config/sec/path", text))
    return out


def resolve_data_dir(override: str | None = None) -> tuple[Path, str]:
    """Order: --data, SEC_DATA_DIR, CLAUDE_PROJECT_DIR, ~/.config/sec/path.

    The first candidate that is a directory holding ``sec.toml`` wins. An
    explicit ``--data`` never falls through to the other rules: if it is
    wrong, that is an error (fail closed, no silent switch of data folder). So does a
    set, non-empty ``SEC_DATA_DIR`` (an empty one counts as unset); ``CLAUDE_PROJECT_DIR``
    and the pointer file still fall through.
    """
    tried: list[str] = []
    for source, raw in _candidates(override):
        path = Path(os.path.expanduser(raw))
        tried.append(source)
        if path.is_dir() and (path / CONFIG_NAME).is_file():
            if _is_inside(path, REPO_DIR):
                raise SecError(
                    "data-dir-inside-repo",
                    "the data folder must live outside the code repository",
                    source=source,
                )
            return path.resolve(), source
        if source == "SEC_DATA_DIR":  # set on purpose: never fall through to another folder
            raise SecError(
                "data-dir-not-found",
                f"SEC_DATA_DIR does not point to a folder with {CONFIG_NAME}",
                source=source, tried=raw,
            )
    raise SecError(
        "data-dir-not-found",
        f"no data folder with {CONFIG_NAME} found",
        tried=tried or ["(no rule had a value)"],
    )


# ------------------------------------------------------------ load/validate

def apply_defaults(raw: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``raw`` with every optional key filled in.

    Tolerant of wrong shapes (they are left alone for ``validate`` to report).
    """
    cfg = copy.deepcopy(raw)
    for section, defaults in DEFAULTS.items():
        if section == "partners":
            if isinstance(cfg.get("partners"), list):
                cfg["partners"] = [
                    {**PARTNER_DEFAULTS, **p} if isinstance(p, dict) else p
                    for p in cfg["partners"]
                ]
            else:
                cfg.setdefault("partners", [])
            continue
        table = cfg.setdefault(section, {})
        if isinstance(table, dict):
            for key, value in defaults.items():
                table.setdefault(key, copy.deepcopy(value))
    shots = cfg.get("screenshots")
    if isinstance(shots, dict) and isinstance(shots.get("dirs"), list):
        shots["dirs"] = [
            os.path.expanduser(d) if isinstance(d, str) else d for d in shots["dirs"]
        ]
    return cfg


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _safe_relative(value: Any) -> bool:
    if not _nonempty_str(value):
        return False
    p = Path(value)
    return not p.is_absolute() and ".." not in p.parts and not value.startswith("~")


def validate(cfg: dict[str, Any]) -> list[str]:
    """Problems found in a config with defaults applied. Empty means valid.

    Messages name keys only, never values.
    """
    problems: list[str] = []

    def table(name: str) -> dict[str, Any]:
        value = cfg.get(name)
        if not isinstance(value, dict):
            problems.append(f"{name}: must be a table")
            return {}
        return value

    for key in cfg:
        if key not in _KNOWN:
            problems.append(f"{key}: unknown key")
    if not _is_int(cfg.get("schema")):
        problems.append("schema: required integer")
    elif cfg["schema"] != SCHEMA:
        problems.append(f"schema: must be {SCHEMA} for this tool version")

    user = table("user")
    _unknown(problems, "user", user)
    if not _nonempty_str(user.get("name")):
        problems.append("user.name: required non-empty string")
    if not (isinstance(user.get("slack_user"), str) and _SLACK_USER.match(user["slack_user"])):
        problems.append("user.slack_user: required, format U + 8-11 uppercase letters/digits")
    tz = user.get("timezone")
    try:
        if not _nonempty_str(tz):
            raise ValueError
        zoneinfo.ZoneInfo(tz)
    except (ValueError, zoneinfo.ZoneInfoNotFoundError, OSError):
        problems.append("user.timezone: not a valid IANA time zone name")
    if user.get("language") not in ("pt-BR", "en"):
        problems.append("user.language: must be 'pt-BR' or 'en'")

    slack = table("slack")
    _unknown(problems, "slack", slack)
    if not (isinstance(slack.get("self_dm_channel"), str)
            and _SLACK_DM.match(slack["self_dm_channel"])):
        problems.append("slack.self_dm_channel: required, format D + 8-11 uppercase letters/digits")
    prefix = slack.get("prefix")
    if not _nonempty_str(prefix) or re.search(r"\s", prefix):
        problems.append("slack.prefix: must be non-empty without whitespace")
    limit = slack.get("history_limit")
    if not _is_int(limit) or not 1 <= limit <= 200:
        problems.append("slack.history_limit: integer between 1 and 200")

    partners = cfg.get("partners")
    if not isinstance(partners, list):
        problems.append("partners: must be an array of tables")
    else:
        seen: set[str] = set()
        for i, p in enumerate(partners):
            where = f"partners[{i}]"
            if not isinstance(p, dict):
                problems.append(f"{where}: must be a table")
                continue
            _unknown(problems, where, p)
            key = p.get("key")
            if not (isinstance(key, str) and _PARTNER_KEY.match(key)):
                problems.append(f"{where}.key: required, lowercase letters, digits, '_' or '-'")
            elif key in seen:
                problems.append(f"{where}.key: duplicated")
            else:
                seen.add(key)
            if not _nonempty_str(p.get("display")):
                problems.append(f"{where}.display: required non-empty string")
            if not isinstance(p.get("role"), str):
                problems.append(f"{where}.role: must be a string")

    doc = table("pending_doc")
    _unknown(problems, "pending_doc", doc)
    if not isinstance(doc.get("google_doc_id"), str):
        problems.append("pending_doc.google_doc_id: must be a string")

    paths = table("paths")
    _unknown(problems, "paths", paths)
    for key in DEFAULTS["paths"]:
        if not _safe_relative(paths.get(key)):
            problems.append(f"paths.{key}: must be a relative path without '..'")

    shots = table("screenshots")
    _unknown(problems, "screenshots", shots)
    dirs = shots.get("dirs")
    if not isinstance(dirs, list) or not all(_nonempty_str(d) for d in dirs):
        problems.append("screenshots.dirs: must be a list of non-empty strings")
    age = shots.get("max_age_minutes")
    if not _is_int(age) or age <= 0:
        problems.append("screenshots.max_age_minutes: integer greater than 0")
    return problems


def _unknown(problems: list[str], name: str, table: dict[str, Any]) -> None:
    known = _KNOWN.get(name.split("[")[0])
    if isinstance(known, set):
        for key in table:
            if key not in known:
                problems.append(f"{name}.{key}: unknown key")


def _check_schema(raw: dict[str, Any]) -> None:
    """Older data needs ``upgrade``; newer data needs a newer tool. Both come
    before any other problem so the skill can branch on them."""
    found = raw.get("schema")
    if isinstance(found, int) and not isinstance(found, bool):
        if found < SCHEMA:
            raise SecError("upgrade-required", "sec.toml schema is older than this tool",
                           **{"from": found, "to": SCHEMA})
        if found > SCHEMA:
            raise SecError("tool-too-old", "sec.toml schema is newer than this tool",
                           found=found, supported=SCHEMA)


def _read(data_dir: Path, *, schema_gate: bool = True) -> tuple[dict[str, Any], list[str]]:
    path = data_dir / CONFIG_NAME
    try:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
    except FileNotFoundError:
        return {}, [f"{CONFIG_NAME}: not found"]
    except tomllib.TOMLDecodeError as exc:
        return {}, [f"{CONFIG_NAME}: invalid TOML ({exc})"]
    except OSError:
        return {}, [f"{CONFIG_NAME}: cannot be read"]
    if schema_gate:
        _check_schema(raw)
    cfg = apply_defaults(raw)
    problems = validate(cfg)
    if not schema_gate:  # a version skew is reported by the caller, not as a config problem
        problems = [p for p in problems if not p.startswith("schema: must be")]
    return cfg, problems


def load_config(data_dir: Path) -> dict[str, Any]:
    cfg, problems = _read(Path(data_dir))
    if problems:
        raise SecError("config-invalid", f"{CONFIG_NAME} has problems",
                       problems=problems)
    return cfg


def load_context(override: str | None = None) -> Context:
    data_dir, source = resolve_data_dir(override)
    return Context(data_dir=data_dir, config=load_config(data_dir), source=source)


def load_context_lenient(override: str | None = None) -> tuple[Context, str | None]:
    """Like ``load_context`` but tolerant of a schema skew, for the leak guard only.

    The guard must keep protecting personal values when the hook's code and the data folder are
    on different schema versions; blocking every commit would be worse. Everything else is
    still validated (invalid TOML, missing keys, unknown keys fail closed). Returns
    ``(context, skew)`` with ``skew`` = ``"older"`` | ``"newer"`` | ``None`` (data vs this tool).
    """
    data_dir, source = resolve_data_dir(override)
    cfg, problems = _read(data_dir, schema_gate=False)
    if problems:
        raise SecError("config-invalid", f"{CONFIG_NAME} has problems", problems=problems)
    found = cfg.get("schema")
    skew = None
    if isinstance(found, int) and not isinstance(found, bool) and found != SCHEMA:
        skew = "older" if found < SCHEMA else "newer"
    return Context(data_dir=data_dir, config=cfg, source=source), skew


# --------------------------------------------------------------------- CLI

def lock_status(data_dir: Path) -> dict[str, str]:
    """``ok`` | ``missing`` | ``diverged``: the data-folder lock against the template."""
    from . import lock  # noqa: PLC0415  (lock imports config)

    return lock.status(data_dir)


def _cmd_where(args) -> int:
    data_dir, source = resolve_data_dir(args.data)
    emit({
        "data_dir": str(data_dir),
        "source": source,
        "config_path": str(data_dir / CONFIG_NAME),
        "repo_dir": str(REPO_DIR),
        "lock": lock_status(data_dir),
    })
    return 0


def _cmd_config_check(args) -> int:
    data_dir, _ = resolve_data_dir(args.data)
    _, problems = _read(data_dir)
    emit({"ok": not problems, "problems": problems})
    return EXIT_FINDINGS if problems else 0


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def render_toml(values: dict[str, Any]) -> str:
    """``sec.toml`` text for the keys a person chooses (the rest stays default)."""
    lines = [f"schema = {SCHEMA}", "", "[user]", f"name = {_toml_str(values['name'])}",
             f"slack_user = {_toml_str(values['slack_user'])}",
             f"timezone = {_toml_str(values['timezone'])}",
             f"language = {_toml_str(values['language'])}", "", "[slack]",
             f"self_dm_channel = {_toml_str(values['dm_channel'])}",
             f"prefix = {_toml_str(values['prefix'])}"]
    for partner in values["partners"]:
        lines += ["", "[[partners]]", f"key = {_toml_str(partner['key'])}",
                  f"display = {_toml_str(partner['display'])}"]
        if partner.get("role"):
            lines.append(f"role = {_toml_str(partner['role'])}")
    lines += ["", "[pending_doc]", f"google_doc_id = {_toml_str(values['doc_id'])}", ""]
    return "\n".join(lines)


def init_config(data_dir: Path, values: dict[str, Any]) -> Path:
    """Write a validated ``sec.toml`` into ``data_dir``; never overwrites."""
    data_dir = Path(data_dir)
    if not data_dir.is_dir():
        raise SecError("data-dir-not-found", "the data folder does not exist")
    if _is_inside(data_dir, REPO_DIR):
        raise SecError("data-dir-inside-repo", "the data folder must live outside the code repository")
    target = data_dir / CONFIG_NAME
    if target.exists():
        raise SecError("config-exists", f"{CONFIG_NAME} already exists; not overwritten")
    text = render_toml(values)
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise SecError("config-invalid", "the values cannot be written as TOML",
                       problems=[str(exc)]) from exc
    problems = validate(apply_defaults(raw))
    if problems:
        raise SecError("config-invalid", "the values are not valid", problems=problems)
    target.write_text(text, encoding="utf-8")
    return target


def _parse_partner(spec: str) -> dict[str, str]:
    key, _, rest = spec.partition(":")
    display, _, role = rest.partition(":")
    return {"key": key, "display": display, "role": role}


def _cmd_config_init(args) -> int:
    if not args.data:
        raise SecError("usage", "config init needs --data DIR (global option, before the command)")
    values = {"name": args.name, "slack_user": args.slack_user, "dm_channel": args.dm_channel,
              "timezone": args.timezone, "language": args.language, "prefix": args.prefix,
              "doc_id": args.doc_id, "partners": [_parse_partner(p) for p in args.partner]}
    path = init_config(Path(os.path.expanduser(args.data)), values)
    emit({"path": str(path), "created": True})
    return 0


def register(subparsers) -> None:
    where = subparsers.add_parser("where", help="show the resolved data folder and lock status")
    where.set_defaults(func=_cmd_where)
    cfg = subparsers.add_parser("config", help="configuration commands")
    sub = cfg.add_subparsers(dest="config_command", required=True)
    check = sub.add_parser("check", help="validate sec.toml")
    check.set_defaults(func=_cmd_config_check)
    init = sub.add_parser("init", help="write a new sec.toml into the --data folder")
    init.add_argument("--name", required=True)
    init.add_argument("--slack-user", required=True)
    init.add_argument("--dm-channel", required=True)
    init.add_argument("--timezone", default=DEFAULTS["user"]["timezone"])
    init.add_argument("--language", default=DEFAULTS["user"]["language"])
    init.add_argument("--prefix", default=DEFAULTS["slack"]["prefix"])
    init.add_argument("--doc-id", default="")
    init.add_argument("--partner", action="append", default=[], metavar="KEY:DISPLAY[:ROLE]")
    init.set_defaults(func=_cmd_config_init)
