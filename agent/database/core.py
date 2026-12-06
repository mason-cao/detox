"""Connections and helpers shared by every database module."""

import sqlite3
import sys
from contextlib import contextmanager
from agent.config import POLL_INTERVAL


USAGE_MINUTES_SQL = f"COUNT(*) * {float(POLL_INTERVAL)} / 60.0"


def _cloud_authoritative():
    """True once the agent is paired and the cloud owns the rewards ledger.

    Phase 4: the cloud is the system of record for Sunlight, Starshards,
    inventory, and milestones once a device is paired. While unpaired this
    helper returns False so the existing local-only market keeps working
    unchanged. Pairing state comes from the Keychain-stored device JWT.
    """
    try:
        from agent import cloud as agent_cloud  # type: ignore
    except ImportError:
        return False
    try:
        return bool(agent_cloud.is_paired())
    except Exception:
        return False


def _db_path():
    """The store's path, read from the package at call time.

    ``agent.database.DB_PATH`` is the one place to change it, which is how the
    tests point the store at a temporary file.
    """
    return sys.modules[__package__].DB_PATH


def get_connection():
    conn = sqlite3.connect(_db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def get_db():
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
