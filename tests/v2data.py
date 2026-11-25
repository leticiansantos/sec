"""Helper for core tests: build a synthetic v2 data folder (sec.toml + empty sec.db/sec.sql)."""
from __future__ import annotations

from pathlib import Path

from seclib import db

TOML = """schema = 2

[user]
name = "Fulano"
slack_user = "UEXAMPLE01"
timezone = "America/Sao_Paulo"
language = "pt-BR"

[slack]
self_dm_channel = "DEXAMPLE01"
prefix = "sec"
history_limit = 20

[[partners]]
key = "parceiro"
display = "Parceiro"
role = "Account executive"

[pending_doc]
google_doc_id = ""

[paths]
pending = "pendencias.md"
accounts = "knowledge/accounts.md"
clients = "knowledge/clients"
assets = "knowledge/clients/assets"
state = "state"

[screenshots]
dirs = ["~/Desktop"]
max_age_minutes = 30
"""


def make_v2(root: Path, toml: str = TOML) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "sec.toml").write_text(toml, encoding="utf-8")
    db.init(root)
    return root


def add_item(conn, id_, owner="user", **kw):
    row = dict(done=0, struck=0, archived=0, date="2026-11-02", origin="A", account="Acme",
               project=None, what="Do it", context="—", done_date=None, pair=None,
               source=None, subsection=None)
    row.update(kw)
    cols = ["id", "owner", *row]
    conn.execute(f"INSERT INTO items({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                 (id_, owner, *row.values()))
