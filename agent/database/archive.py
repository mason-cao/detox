"""Export, import and delete-all for the local data."""

import sqlite3
import time
from agent.config import DEFAULT_SETTINGS

from .core import USAGE_MINUTES_SQL, _cloud_authoritative, get_db
from .schema import init_db
from .restrictions import _rules_managed


# ── Export ────────────────────────────────────────────────────────────

def get_export_data(start_date, end_date):
    """Get usage totals between two dates for export."""
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT app_name, date,
                      ROUND({USAGE_MINUTES_SQL}, 1) as minutes
               FROM app_usage
               WHERE date >= ? AND date <= ?
               GROUP BY app_name, date
               ORDER BY date, minutes DESC""",
            (start_date, end_date)
        ).fetchall()
        return [dict(r) for r in rows]


# Tables included in a full export / wiped on delete. Excludes sync_state
# and the cloud_* mirrors, which are derived state that init_db or the rules
# puller rebuilds.
_EXPORTABLE_TABLES = (
    "app_usage",
    "sessions",
    "pickups",
    "app_categories",
    "goals",
    "app_blocks",
    "category_blocks",
    "settings",
    "rewards_ledger",
    "rewards_awards",
    "sunlight_days",
    "pauses",
)


def export_all():
    """Return every user-owned row in the local DB, keyed by table.

    Includes settings (so Ghost Mode salt and other prefs round-trip), but
    excludes sync state and the cloud_* mirrors. The shape is a
    JSON-friendly dict of lists, ordered for diff-stability.
    """
    out = {"version": 1, "tables": {}}
    with get_db() as conn:
        for table in _EXPORTABLE_TABLES:
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            out["tables"][table] = [dict(r) for r in rows]
    return out


class ExportFileError(Exception):
    """An export file that can't be imported."""


_IMPORT_KEYS = {
    "app_usage": ("app_name", "timestamp"),
    "sessions": ("app_name", "start_time"),
    "pickups": ("timestamp",),
}
_IMPORT_COLUMNS = {
    "app_usage": ("app_name", "timestamp", "date"),
    "sessions": ("app_name", "start_time", "end_time", "duration_seconds", "date"),
    "pickups": ("timestamp", "date"),
}


def _import_rows(payload, table):
    rows = payload["tables"].get(table) or []
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ExportFileError(f"'{table}' in the file isn't a list of rows.")
    return rows


def import_all(payload):
    """Merge a file from ``export_all`` back in. Nothing existing is overwritten.

    * Usage (app_usage, sessions, pickups): rows not already here are added
      and flagged ``imported`` so they stay on this Mac. Uploading them could
      double count history the cloud already has from an earlier install.
    * Categories, blocks, category blocks and goals: added when missing.
      Skipped while the cloud owns the rules.
    * Settings: restored only where this Mac still has the default. The
      Ghost Mode salt only if there isn't one, so hashes keep matching.
    * Rewards: Sunlight days and awards when missing; purchases only into an
      empty ledger. Skipped while the cloud owns rewards.

    Returns counts per table, plus a list of what was skipped and why.
    """
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ExportFileError("This isn't a Detox full export (version 1).")
    if not isinstance(payload.get("tables"), dict):
        raise ExportFileError("The file has no tables.")

    counts = {}
    skipped = []
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")

        for table, key_cols in _IMPORT_KEYS.items():
            cols = _IMPORT_COLUMNS[table]
            existing = {
                tuple(r) for r in conn.execute(f"SELECT {', '.join(key_cols)} FROM {table}").fetchall()
            }
            new_rows = []
            for row in _import_rows(payload, table):
                try:
                    values = tuple(row[c] for c in cols)
                except KeyError as exc:
                    raise ExportFileError(f"A row in '{table}' is missing {exc}.") from None
                key = tuple(row[c] for c in key_cols)
                if key in existing:
                    continue
                existing.add(key)
                new_rows.append(values)
            conn.executemany(
                f"INSERT INTO {table} ({', '.join(cols)}, imported) "
                f"VALUES ({', '.join('?' for _ in cols)}, 1)",
                new_rows,
            )
            counts[table] = len(new_rows)

        before = conn.total_changes
        for row in _import_rows(payload, "app_categories"):
            if row.get("app_name") and row.get("category"):
                conn.execute(
                    "INSERT OR IGNORE INTO app_categories (app_name, category) VALUES (?, ?)",
                    (row["app_name"], row["category"]),
                )
        counts["app_categories"] = conn.total_changes - before

        if _rules_managed(conn):
            skipped.append("Rules: this Mac's rules come from the cloud while it's paired.")
        else:
            before = conn.total_changes
            for row in _import_rows(payload, "app_blocks"):
                if not row.get("app_name") or row.get("block_type") not in ("blocked", "whitelisted"):
                    continue
                conn.execute(
                    """INSERT OR IGNORE INTO app_blocks
                       (app_name, block_type, daily_limit_minutes,
                        schedule_days, schedule_start, schedule_end)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        row["app_name"],
                        row["block_type"],
                        row.get("daily_limit_minutes"),
                        row.get("schedule_days"),
                        row.get("schedule_start"),
                        row.get("schedule_end"),
                    ),
                )
            counts["app_blocks"] = conn.total_changes - before

            before = conn.total_changes
            for row in _import_rows(payload, "category_blocks"):
                if not row.get("category_name") or not row.get("active", 1):
                    continue
                conn.execute(
                    """INSERT OR IGNORE INTO category_blocks
                       (category_name, active, schedule_days, schedule_start, schedule_end)
                       VALUES (?, 1, ?, ?, ?)""",
                    (
                        row["category_name"],
                        row.get("schedule_days"),
                        row.get("schedule_start"),
                        row.get("schedule_end"),
                    ),
                )
            counts["category_blocks"] = conn.total_changes - before

            added = 0
            for row in _import_rows(payload, "goals"):
                if not row.get("active", 1) or row.get("type") not in ("daily_total", "app_limit", "bedtime"):
                    continue
                clash = conn.execute(
                    """SELECT 1 FROM goals WHERE active = 1 AND type = ?
                       AND (type <> 'app_limit' OR app_name IS ?)""",
                    (row["type"], row.get("app_name")),
                ).fetchone()
                if clash:
                    continue
                conn.execute(
                    """INSERT INTO goals (type, target_minutes, app_name, bedtime_hour, bedtime_minute)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        row["type"],
                        row.get("target_minutes"),
                        row.get("app_name"),
                        row.get("bedtime_hour"),
                        row.get("bedtime_minute"),
                    ),
                )
                added += 1
            counts["goals"] = added

        restored = 0
        current = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
        for row in _import_rows(payload, "settings"):
            key, value = row.get("key"), row.get("value")
            if not isinstance(key, str) or value is None:
                continue
            if key == "ghost_mode_salt":
                if not current.get(key):
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value))
                    )
                    restored += 1
            elif key in DEFAULT_SETTINGS and current.get(key) == DEFAULT_SETTINGS[key] != str(value):
                conn.execute("UPDATE settings SET value = ? WHERE key = ?", (str(value), key))
                restored += 1
        counts["settings"] = restored

        if _cloud_authoritative():
            skipped.append("Rewards: the cloud keeps Sunlight and Starshards while this Mac is paired.")
        else:
            before = conn.total_changes
            for row in _import_rows(payload, "sunlight_days"):
                if row.get("date") and isinstance(row.get("earned"), int):
                    conn.execute(
                        "INSERT OR IGNORE INTO sunlight_days (date, earned, finalized_at) VALUES (?, ?, ?)",
                        (row["date"], row["earned"], row.get("finalized_at") or time.time()),
                    )
            counts["sunlight_days"] = conn.total_changes - before

            before = conn.total_changes
            for row in _import_rows(payload, "rewards_awards"):
                try:
                    conn.execute(
                        """INSERT OR IGNORE INTO rewards_awards
                           (kind, detail, currency, amount, awarded_for_date, awarded_at)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (
                            row["kind"], row["detail"], row.get("currency", "starshard"),
                            row["amount"], row["awarded_for_date"], row["awarded_at"],
                        ),
                    )
                except (KeyError, sqlite3.IntegrityError):
                    continue
            counts["rewards_awards"] = conn.total_changes - before

            ledger = _import_rows(payload, "rewards_ledger")
            has_ledger = conn.execute("SELECT 1 FROM rewards_ledger LIMIT 1").fetchone()
            if ledger and has_ledger:
                skipped.append("Purchases: this Mac already has Market history, so the file's was left out.")
                counts["rewards_ledger"] = 0
            else:
                new_ids = {}
                added = 0
                for row in sorted(ledger, key=lambda r: (r.get("kind") != "spend", r.get("id") or 0)):
                    try:
                        spend_id = new_ids.get(row.get("spend_id")) if row.get("spend_id") else None
                        if row.get("kind") == "refund" and spend_id is None:
                            continue
                        cur = conn.execute(
                            """INSERT INTO rewards_ledger
                               (kind, currency, amount, item_key, spend_id, created_at)
                               VALUES (?, ?, ?, ?, ?, ?)""",
                            (row["kind"], row["currency"], row["amount"], row["item_key"],
                             spend_id, row["created_at"]),
                        )
                    except (KeyError, sqlite3.IntegrityError):
                        continue
                    new_ids[row.get("id")] = cur.lastrowid
                    added += 1
                counts["rewards_ledger"] = added

    return {"imported": counts, "skipped": skipped}


def delete_all_data():
    """Wipe every user-owned row, then re-seed the defaults init_db creates.

    Called by ``/api/data/delete``. Truncates the same tables that
    ``export_all`` covers plus the cloud mirrors so there's nothing stale
    after the wipe. The agent's ``device_id`` in
    sync_state is preserved so a paired user does not have to re-pair
    after a local reset; tearing down the pairing itself is a separate
    flow (sign out + delete on the cloud).
    """
    with get_db() as conn:
        for table in _EXPORTABLE_TABLES:
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM cloud_app_blocks")
        conn.execute("DELETE FROM cloud_category_blocks")
        conn.execute("DELETE FROM cloud_goals")
        conn.execute("DELETE FROM cloud_settings")
        conn.execute(
            "DELETE FROM sync_state WHERE key NOT IN ('device_id')"
        )
    init_db()
