import sqlite3

import pytest

from agent import database
from agent.database import schema


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "screentime.db"
    monkeypatch.setattr(database, "DB_PATH", str(path))
    # Never ask the real Keychain whether this Mac is paired.
    monkeypatch.setattr(schema, "_cloud_authoritative", lambda: False)
    return path


def _version(path):
    with sqlite3.connect(path) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def _columns(path, table):
    with sqlite3.connect(path) as conn:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _make_unversioned_db(path):
    """The shape a database had before block schedules, the imported flag and
    watermarks: fake ``__category__`` blocks and a sync_queue outbox."""
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE app_usage (id INTEGER PRIMARY KEY AUTOINCREMENT,
                app_name TEXT NOT NULL, timestamp REAL NOT NULL, date TEXT NOT NULL);
            CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT,
                app_name TEXT NOT NULL, start_time REAL NOT NULL, end_time REAL NOT NULL,
                duration_seconds REAL NOT NULL, date TEXT NOT NULL);
            CREATE TABLE pickups (id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL NOT NULL, date TEXT NOT NULL);
            CREATE TABLE app_blocks (app_name TEXT PRIMARY KEY,
                block_type TEXT NOT NULL DEFAULT 'blocked', daily_limit_minutes INTEGER);
            CREATE TABLE sync_state (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE sync_queue (id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL, row_id INTEGER NOT NULL);

            INSERT INTO app_usage (app_name, timestamp, date) VALUES
                ('Safari', 1.0, '2026-12-01'), ('Safari', 3.0, '2026-12-01');
            INSERT INTO app_blocks (app_name, block_type) VALUES
                ('__category__Social', 'blocked'), ('YouTube', 'blocked');
            INSERT INTO sync_queue (kind, row_id) VALUES ('app_usage', 1), ('app_usage', 2);
            """
        )


def test_fresh_database_gets_every_migration(db_path):
    database.init_db()

    assert _version(db_path) == schema.SCHEMA_VERSION
    assert {"schedule_days", "schedule_start", "schedule_end"} <= _columns(db_path, "app_blocks")
    assert "imported" in _columns(db_path, "app_usage")
    assert database.get_sync_watermarks() == {kind: 0 for kind in database.SYNC_KINDS}


def test_unversioned_database_is_upgraded_in_place(db_path):
    _make_unversioned_db(db_path)

    database.init_db()

    assert _version(db_path) == schema.SCHEMA_VERSION
    with sqlite3.connect(db_path) as conn:
        blocks = [r[0] for r in conn.execute("SELECT app_name FROM app_blocks")]
        categories = [r[0] for r in conn.execute("SELECT category_name FROM category_blocks")]
        queue = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'sync_queue'"
        ).fetchone()
        usage = conn.execute("SELECT COUNT(*) FROM app_usage WHERE imported = 0").fetchone()[0]
    assert blocks == ["YouTube"]
    assert categories == ["Social"]
    assert queue is None
    assert usage == 2  # existing rows keep their data and default to not imported
    assert "schedule_days" in _columns(db_path, "category_blocks")


def test_database_already_upgraded_without_a_version_replays_safely(db_path):
    database.init_db()
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA user_version = 0")  # as left by the unversioned upgrades

    database.init_db()
    database.init_db()

    assert _version(db_path) == schema.SCHEMA_VERSION


def test_newer_database_is_left_alone(db_path, caplog):
    database.init_db()
    with sqlite3.connect(db_path) as conn:
        conn.execute(f"PRAGMA user_version = {schema.SCHEMA_VERSION + 3}")

    database.init_db()

    assert _version(db_path) == schema.SCHEMA_VERSION + 3
    assert "newer than this build" in caplog.text


def test_failed_step_rolls_back_and_keeps_the_last_good_version(db_path, monkeypatch):
    database.init_db()
    applied = schema.SCHEMA_VERSION

    def add_then_fail(conn):
        conn.execute("ALTER TABLE goals ADD COLUMN note TEXT")
        raise RuntimeError("boom")

    monkeypatch.setattr(schema, "_MIGRATIONS", schema._MIGRATIONS + ((applied + 1, add_then_fail),))
    monkeypatch.setattr(schema, "SCHEMA_VERSION", applied + 1)

    with pytest.raises(RuntimeError):
        database.init_db()

    assert _version(db_path) == applied
    assert "note" not in _columns(db_path, "goals")
