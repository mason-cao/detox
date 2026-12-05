"""Inventory rows carry the catalog category so previews match the stalls."""

from __future__ import annotations

import time


def _use_temp_db(tmp_path, monkeypatch):
    from agent import config
    from agent import database

    db_path = tmp_path / "screentime.db"
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    return database


def test_market_inventory_includes_catalog_category(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    database.init_db()
    with database.get_db() as conn:
        for key, currency, amount in (
            ("market_roof_tiles", "sunlight", 120),
            ("tidal_steps", "sunlight", 96),
        ):
            conn.execute(
                """INSERT INTO rewards_ledger
                   (kind, currency, amount, item_key, spend_id, created_at)
                   VALUES ('spend', ?, ?, ?, NULL, ?)""",
                (currency, amount, key, time.time()),
            )

    by_key = {row["item_key"]: row for row in database.get_market_inventory()}
    assert by_key["market_roof_tiles"]["category"] == "building"
    assert by_key["tidal_steps"]["category"] == "map"
