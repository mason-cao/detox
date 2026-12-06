"""Cloud sync watermarks: the highest local row id the cloud has accepted, per kind."""


from .core import get_db


# ── Cloud sync watermarks ────────────────────────────────────────────────
#
# The agent syncs straight from the source tables: for each kind it keeps
# the highest row id the cloud has accepted, and ships rows above it. This
# replaced a per-sample outbox table that grew without bound while the Mac
# was unpaired. Pairing later uploads history from the watermark (0 on a
# fresh install); the api's ingest is idempotent, so a resend is harmless.

SYNC_KINDS = ("session", "app_usage", "pickup")
_SYNC_WATERMARK_KEYS = {
    "session": "sync_watermark_session",
    "app_usage": "sync_watermark_app_usage",
    "pickup": "sync_watermark_pickup",
}
_SYNC_ROWS_SQL = {
    "session": (
        "SELECT id, app_name, start_time, end_time, date FROM sessions "
        "WHERE id > ? AND imported = 0 ORDER BY id LIMIT ?"
    ),
    "app_usage": (
        "SELECT id, app_name, timestamp, date FROM app_usage "
        "WHERE id > ? AND imported = 0 ORDER BY id LIMIT ?"
    ),
    "pickup": (
        "SELECT id, timestamp, date FROM pickups "
        "WHERE id > ? AND imported = 0 ORDER BY id LIMIT ?"
    ),
}
_SYNC_COUNT_SQL = {
    "session": "SELECT COUNT(*) AS n FROM sessions WHERE id > ? AND imported = 0",
    "app_usage": "SELECT COUNT(*) AS n FROM app_usage WHERE id > ? AND imported = 0",
    "pickup": "SELECT COUNT(*) AS n FROM pickups WHERE id > ? AND imported = 0",
}
_SYNC_MAX_ID_SQL = {
    "session": "SELECT MAX(id) AS max_id FROM sessions",
    "app_usage": "SELECT MAX(id) AS max_id FROM app_usage",
    "pickup": "SELECT MAX(id) AS max_id FROM pickups",
}


def get_sync_watermarks():
    keys = tuple(_SYNC_WATERMARK_KEYS.values())
    with get_db() as conn:
        rows = conn.execute(
            "SELECT key, value FROM sync_state WHERE key IN (?, ?, ?)",
            keys,
        ).fetchall()
    stored = {row["key"]: row["value"] for row in rows}
    marks = {}
    for kind, key in _SYNC_WATERMARK_KEYS.items():
        try:
            marks[kind] = int(stored.get(key) or 0)
        except ValueError:
            marks[kind] = 0
    return marks


def set_sync_watermarks(marks):
    with get_db() as conn:
        for kind, value in marks.items():
            conn.execute(
                "INSERT OR REPLACE INTO sync_state (key, value) VALUES (?, ?)",
                (_SYNC_WATERMARK_KEYS[kind], str(int(value))),
            )


def unsynced_rows(kind, after_id, limit):
    """Rows of ``kind`` with id above ``after_id``, oldest first."""
    if limit <= 0:
        return []
    with get_db() as conn:
        rows = conn.execute(_SYNC_ROWS_SQL[kind], (after_id, limit)).fetchall()
    return [dict(row) for row in rows]


def unsynced_count(marks=None):
    marks = marks or get_sync_watermarks()
    with get_db() as conn:
        return sum(
            conn.execute(_SYNC_COUNT_SQL[kind], (marks.get(kind, 0),)).fetchone()["n"]
            for kind in SYNC_KINDS
        )
