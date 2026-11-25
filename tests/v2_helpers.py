"""Make the shared data fixture a schema-2 folder until conftest ships one (T10)."""
from __future__ import annotations

from pathlib import Path


def to_v2(data_dir: Path) -> Path:
    from seclib import db

    toml = data_dir / "sec.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace("schema = 1", "schema = 2"), encoding="utf-8")
    db.init(data_dir)  # no-op (returns False) when the fixture already ships sec.sql
    return data_dir
