"""Table creation and versioned migrations for the local SQLite store.

``init_db()`` creates the base tables, applies every numbered migration the
database hasn't had yet, then seeds defaults. The applied version is kept in
SQLite's ``PRAGMA user_version``.

To change the schema, append a step to ``_MIGRATIONS`` with the next number;
never edit a step that has shipped. Every step must also be safe on a
database that already has its change: databases made before versioning
(version 0) went through the old unversioned upgrades, so they replay all
steps once.
"""

import logging
import sqlite3
import uuid
from agent.config import (
    DEFAULT_CATEGORIES,
    DEFAULT_SETTINGS,
)

from .core import _cloud_authoritative, _db_path, get_db
from .watermarks import SYNC_KINDS, _SYNC_MAX_ID_SQL, _SYNC_WATERMARK_KEYS

log = logging.getLogger(__name__)


# Tables as of the first versioned release. Later changes are migrations.
_BASE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS app_usage (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        app_name TEXT NOT NULL,
        timestamp REAL NOT NULL,
        date TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_app_usage_date ON app_usage(date);
    CREATE INDEX IF NOT EXISTS idx_app_usage_app_date ON app_usage(app_name, date);

    CREATE TABLE IF NOT EXISTS sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        app_name TEXT NOT NULL,
        start_time REAL NOT NULL,
        end_time REAL NOT NULL,
        duration_seconds REAL NOT NULL,
        date TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_sessions_date ON sessions(date);
    CREATE INDEX IF NOT EXISTS idx_sessions_app_date ON sessions(app_name, date);

    CREATE TABLE IF NOT EXISTS pickups (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp REAL NOT NULL,
        date TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_pickups_date ON pickups(date);

    CREATE TABLE IF NOT EXISTS app_categories (
        app_name TEXT PRIMARY KEY,
        category TEXT NOT NULL DEFAULT 'Uncategorized'
    );

    CREATE TABLE IF NOT EXISTS goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        type TEXT NOT NULL,
        target_minutes INTEGER,
        app_name TEXT,
        bedtime_hour INTEGER,
        bedtime_minute INTEGER,
        active INTEGER DEFAULT 1
    );

    CREATE TABLE IF NOT EXISTS app_blocks (
        app_name TEXT PRIMARY KEY,
        block_type TEXT NOT NULL DEFAULT 'blocked',
        daily_limit_minutes INTEGER
    );

    CREATE TABLE IF NOT EXISTS category_blocks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category_name TEXT NOT NULL UNIQUE,
        active INTEGER NOT NULL DEFAULT 1
    );

    CREATE INDEX IF NOT EXISTS idx_category_blocks_active ON category_blocks(active);

    CREATE TABLE IF NOT EXISTS pauses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        requested_at REAL NOT NULL,
        ready_at REAL NOT NULL,
        minutes INTEGER NOT NULL,
        reason TEXT NOT NULL,
        started_at REAL,
        ends_at REAL,
        cancelled_at REAL
    );

    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    );

    CREATE TABLE IF NOT EXISTS sync_state (
        key TEXT PRIMARY KEY,
        value TEXT
    );

    CREATE TABLE IF NOT EXISTS rewards_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL CHECK (kind IN ('spend', 'refund')),
        currency TEXT NOT NULL CHECK (currency IN ('sunlight', 'starshard')),
        amount INTEGER NOT NULL,
        item_key TEXT NOT NULL,
        spend_id INTEGER,
        created_at REAL NOT NULL,
        FOREIGN KEY (spend_id) REFERENCES rewards_ledger(id)
    );

    CREATE INDEX IF NOT EXISTS idx_rewards_ledger_kind ON rewards_ledger(kind);
    CREATE INDEX IF NOT EXISTS idx_rewards_ledger_item ON rewards_ledger(item_key);

    CREATE TABLE IF NOT EXISTS rewards_awards (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL CHECK (kind IN ('streak_day', 'clean_week', 'milestone')),
        detail TEXT NOT NULL,
        currency TEXT NOT NULL DEFAULT 'starshard',
        amount INTEGER NOT NULL,
        awarded_for_date TEXT NOT NULL,
        awarded_at REAL NOT NULL,
        UNIQUE (kind, detail, awarded_for_date)
    );

    CREATE INDEX IF NOT EXISTS idx_rewards_awards_date ON rewards_awards(awarded_for_date);

    -- Sunlight earned per finished day, frozen when the day closes so
    -- later goal edits only change today and the future.
    CREATE TABLE IF NOT EXISTS sunlight_days (
        date TEXT PRIMARY KEY,
        earned INTEGER NOT NULL,
        finalized_at REAL NOT NULL
    );

    CREATE TABLE IF NOT EXISTS cloud_app_blocks (
        app_name TEXT PRIMARY KEY,
        block_type TEXT NOT NULL DEFAULT 'blocked',
        daily_limit_minutes INTEGER
    );

    CREATE TABLE IF NOT EXISTS cloud_category_blocks (
        category_name TEXT PRIMARY KEY,
        active INTEGER NOT NULL DEFAULT 1
    );

    CREATE TABLE IF NOT EXISTS cloud_goals (
        id INTEGER PRIMARY KEY,
        type TEXT NOT NULL,
        target_minutes INTEGER,
        app_name TEXT,
        bedtime_hour INTEGER,
        bedtime_minute INTEGER,
        active INTEGER DEFAULT 1
    );

    CREATE TABLE IF NOT EXISTS cloud_settings (
        key TEXT PRIMARY KEY,
        value TEXT
    );
"""


def init_db():
    with get_db() as conn:
        conn.executescript(_BASE_SCHEMA)
        dropped_queue_rows = _apply_migrations(conn)

        conn.execute(
            "INSERT OR IGNORE INTO sync_state (key, value) VALUES ('device_id', ?)",
            (str(uuid.uuid4()),),
        )

        # Seed default categories
        for app_name, category in DEFAULT_CATEGORIES.items():
            conn.execute(
                "INSERT OR IGNORE INTO app_categories (app_name, category) VALUES (?, ?)",
                (app_name, category),
            )

        # Seed default settings without overwriting user preferences.
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )

    if dropped_queue_rows:
        # Reclaim the space the old per-sample outbox used.
        vacuum = sqlite3.connect(_db_path(), timeout=10, isolation_level=None)
        try:
            vacuum.execute("VACUUM")
        finally:
            vacuum.close()


def schema_version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _apply_migrations(conn):
    """Run each migration newer than the database, one transaction per step.

    Returns how many old sync_queue rows were dropped, so the caller can VACUUM.
    """
    current = schema_version(conn)
    if current > SCHEMA_VERSION:
        log.warning(
            "database schema version %s is newer than this build (%s); not migrating",
            current, SCHEMA_VERSION,
        )
        return 0

    dropped = 0
    for version, step in _MIGRATIONS:
        if version <= current:
            continue
        conn.commit()
        # IMMEDIATE takes the write lock now, so the monitor and the server
        # can't both apply the same step.
        conn.execute("BEGIN IMMEDIATE")
        try:
            if schema_version(conn) >= version:  # the other process got here first
                conn.rollback()
                continue
            dropped += step(conn) or 0
            conn.execute(f"PRAGMA user_version = {int(version)}")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return dropped


_USAGE_TABLES = ("app_usage", "sessions", "pickups")
_SCHEDULED_TABLES = ("app_blocks", "category_blocks", "cloud_app_blocks", "cloud_category_blocks")
_SCHEDULE_COLUMNS = {
    "schedule_days": "TEXT",
    "schedule_start": "INTEGER",
    "schedule_end": "INTEGER",
}


def _ensure_columns(conn, table, columns):
    """Add any missing columns (SQLite has no ADD COLUMN IF NOT EXISTS)."""
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, sql_type in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")


# ── Migrations ───────────────────────────────────────────────────────────
#
# No executescript() in a step: it commits, which would end the step's
# transaction early.

def _migrate_legacy_category_blocks(conn):
    """Category blocks used to be fake ``__category__<Name>`` app blocks."""
    conn.execute(
        """
        INSERT OR IGNORE INTO category_blocks (category_name, active)
        SELECT substr(app_name, 13), 1
        FROM app_blocks
        WHERE app_name GLOB '__category__*'
          AND block_type = 'blocked'
        """
    )
    conn.execute("DELETE FROM app_blocks WHERE app_name GLOB '__category__*'")


def _add_block_schedules(conn):
    for table in _SCHEDULED_TABLES:
        _ensure_columns(conn, table, _SCHEDULE_COLUMNS)


def _add_imported_flag(conn):
    # Rows restored from an export stay local (see import_all).
    for table in _USAGE_TABLES:
        _ensure_columns(conn, table, {"imported": "INTEGER NOT NULL DEFAULT 0"})


def _migrate_sync_queue_to_watermarks(conn):
    """One-time move from the old sync_queue outbox to watermarks.

    Unpaired installs start from 0 so pairing later uploads full history.
    Paired installs resume from the oldest row still queued, or from the
    newest row when nothing was pending. Returns the number of queue rows
    dropped (so the caller can VACUUM).
    """
    ready = conn.execute(
        "SELECT 1 FROM sync_state WHERE key = 'sync_watermarks_ready'"
    ).fetchone()
    if ready:
        return 0

    has_queue = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sync_queue'"
    ).fetchone() is not None
    queued_min = {}
    queued_rows = 0
    if has_queue:
        for row in conn.execute(
            "SELECT kind, MIN(row_id) AS min_id, COUNT(*) AS n FROM sync_queue GROUP BY kind"
        ).fetchall():
            queued_min[row["kind"]] = int(row["min_id"])
            queued_rows += int(row["n"])

    paired = _cloud_authoritative()
    for kind in SYNC_KINDS:
        if not paired:
            mark = 0
        elif kind in queued_min:
            mark = queued_min[kind] - 1
        else:
            mark = conn.execute(_SYNC_MAX_ID_SQL[kind]).fetchone()["max_id"] or 0
        conn.execute(
            "INSERT OR REPLACE INTO sync_state (key, value) VALUES (?, ?)",
            (_SYNC_WATERMARK_KEYS[kind], str(int(mark))),
        )

    if has_queue:
        conn.execute("DROP TABLE sync_queue")
    conn.execute(
        "INSERT OR REPLACE INTO sync_state (key, value) VALUES ('sync_watermarks_ready', '1')"
    )
    return queued_rows


_MIGRATIONS = (
    (1, _migrate_legacy_category_blocks),
    (2, _add_block_schedules),
    (3, _add_imported_flag),
    (4, _migrate_sync_queue_to_watermarks),
)
SCHEMA_VERSION = _MIGRATIONS[-1][0]
