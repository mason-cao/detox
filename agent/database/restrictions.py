"""Goals, app and category blocks, the cloud rules mirror, and the block decision."""

from datetime import datetime
from agent.config import PROTECTED_APPS
from agent import schedules

from .core import USAGE_MINUTES_SQL, _cloud_authoritative, get_db
from .pauses import _pause_active


# ── Rule sources ─────────────────────────────────────────────────────────
#
# Unpaired, the dashboard edits and the blocker enforces the local tables.
# Once paired *and* the first rules pull has landed, blocks, category
# blocks and goals come from the cloud_* mirrors instead and the local
# dashboard treats them as read-only. Focus Mode (whitelist_mode plus its
# allowlist) stays a local, per-Mac control in both cases.
#
# Table names below are fixed constants, never user input.

_LOCAL_TABLES = {
    "blocks": "app_blocks",
    "category_blocks": "category_blocks",
    "goals": "goals",
    "settings": "settings",
}
_CLOUD_TABLES = {
    "blocks": "cloud_app_blocks",
    "category_blocks": "cloud_category_blocks",
    "goals": "cloud_goals",
    "settings": "cloud_settings",
}


class RulesManagedError(Exception):
    """Raised when a local rule write is attempted while the cloud owns rules."""


def _rules_managed(conn):
    if not _cloud_authoritative():
        return False
    row = conn.execute(
        "SELECT 1 FROM sync_state WHERE key = 'rules_pulled_at'"
    ).fetchone()
    return row is not None


def rules_cloud_managed():
    """True when blocks, category blocks and goals come from the cloud."""
    with get_db() as conn:
        return _rules_managed(conn)


def _rule_tables(conn):
    return _CLOUD_TABLES if _rules_managed(conn) else _LOCAL_TABLES


def _require_local_rules(conn):
    if _rules_managed(conn):
        raise RulesManagedError()


# ── Goals ────────────────────────────────────────────────────────────────

def get_goals():
    """Active goals from whichever source currently owns rules."""
    with get_db() as conn:
        table = _rule_tables(conn)["goals"]
        rows = conn.execute(f"SELECT * FROM {table} WHERE active = 1").fetchall()
        return [dict(r) for r in rows]


def create_goal(goal_type, target_minutes=None, app_name=None, bedtime_hour=None, bedtime_minute=None):
    with get_db() as conn:
        _require_local_rules(conn)
        if goal_type == "daily_total":
            conn.execute(
                "UPDATE goals SET active = 0 WHERE active = 1 AND type = 'daily_total'"
            )
        elif goal_type == "app_limit" and app_name:
            conn.execute(
                """UPDATE goals SET active = 0
                   WHERE active = 1 AND type = 'app_limit' AND app_name = ?""",
                (app_name,),
            )
        elif goal_type == "bedtime":
            conn.execute(
                "UPDATE goals SET active = 0 WHERE active = 1 AND type = 'bedtime'"
            )
        conn.execute(
            "INSERT INTO goals (type, target_minutes, app_name, bedtime_hour, bedtime_minute) VALUES (?, ?, ?, ?, ?)",
            (goal_type, target_minutes, app_name, bedtime_hour, bedtime_minute),
        )
        return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def delete_goal(goal_id):
    with get_db() as conn:
        _require_local_rules(conn)
        conn.execute("UPDATE goals SET active = 0 WHERE id = ?", (goal_id,))


# ── Blocks ───────────────────────────────────────────────────────────────

def get_blocks():
    """Effective blocks: cloud blocks when paired, plus the local Focus Mode allowlist."""
    with get_db() as conn:
        if not _rules_managed(conn):
            rows = conn.execute("SELECT * FROM app_blocks").fetchall()
            return [dict(r) for r in rows]
        blocks = [dict(r) for r in conn.execute("SELECT * FROM cloud_app_blocks").fetchall()]
        seen = {b["app_name"] for b in blocks}
        for row in conn.execute(
            "SELECT * FROM app_blocks WHERE block_type = 'whitelisted'"
        ).fetchall():
            if row["app_name"] not in seen:
                blocks.append(dict(row))
        return blocks


def add_block(app_name, block_type="blocked", daily_limit_minutes=None, schedule=None):
    """Add or replace a block. ``schedule`` is ``(days, start, end)`` or None."""
    days, start, end = schedule if schedule and block_type != "whitelisted" else (None, None, None)
    with get_db() as conn:
        if block_type != "whitelisted":
            _require_local_rules(conn)
        conn.execute(
            """INSERT OR REPLACE INTO app_blocks
               (app_name, block_type, daily_limit_minutes, schedule_days, schedule_start, schedule_end)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (app_name, block_type, daily_limit_minutes, days, start, end),
        )


def remove_block(app_name):
    with get_db() as conn:
        if _rules_managed(conn):
            # Only the local Focus Mode allowlist is editable while paired.
            local = conn.execute(
                "SELECT block_type FROM app_blocks WHERE app_name = ?", (app_name,)
            ).fetchone()
            if not local or local["block_type"] != "whitelisted":
                raise RulesManagedError()
        conn.execute("DELETE FROM app_blocks WHERE app_name = ?", (app_name,))


def get_category_blocks():
    with get_db() as conn:
        if _rules_managed(conn):
            rows = conn.execute(
                """SELECT NULL AS id, category_name, active,
                          schedule_days, schedule_start, schedule_end
                   FROM cloud_category_blocks
                   WHERE active = 1
                   ORDER BY category_name"""
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT id, category_name, active,
                          schedule_days, schedule_start, schedule_end
                   FROM category_blocks
                   WHERE active = 1
                   ORDER BY category_name"""
            ).fetchall()
        return [dict(r) for r in rows]


def add_category_block(category_name, schedule=None):
    days, start, end = schedule or (None, None, None)
    with get_db() as conn:
        _require_local_rules(conn)
        conn.execute(
            """INSERT INTO category_blocks
               (category_name, active, schedule_days, schedule_start, schedule_end)
               VALUES (?, 1, ?, ?, ?)
               ON CONFLICT(category_name) DO UPDATE SET
                   active = 1,
                   schedule_days = excluded.schedule_days,
                   schedule_start = excluded.schedule_start,
                   schedule_end = excluded.schedule_end""",
            (category_name, days, start, end),
        )


def remove_category_block(category_name):
    with get_db() as conn:
        _require_local_rules(conn)
        conn.execute(
            "UPDATE category_blocks SET active = 0 WHERE category_name = ?",
            (category_name,),
        )


def get_local_rules_for_import():
    """The local rule set, shaped for ``POST /v1/rules/import`` at pairing.

    Focus Mode state and its allowlist stay on the Mac, so only real blocks,
    active category blocks, active goals and the portable settings go up.
    """
    with get_db() as conn:
        blocks = [
            dict(r) for r in conn.execute(
                """SELECT app_name, block_type, daily_limit_minutes,
                          schedule_days, schedule_start, schedule_end
                   FROM app_blocks WHERE block_type = 'blocked'"""
            ).fetchall()
        ]
        category_blocks = [
            dict(r)
            for r in conn.execute(
                """SELECT category_name, schedule_days, schedule_start, schedule_end
                   FROM category_blocks WHERE active = 1"""
            ).fetchall()
        ]
        goals = [
            dict(r) for r in conn.execute(
                """SELECT type, target_minutes, app_name, bedtime_hour, bedtime_minute
                   FROM goals WHERE active = 1"""
            ).fetchall()
        ]
        settings = {
            r["key"]: r["value"]
            for r in conn.execute(
                "SELECT key, value FROM settings WHERE key IN ('idle_timeout_minutes', 'ghost_mode')"
            ).fetchall()
        }
    return {
        "blocks": blocks,
        "category_blocks": category_blocks,
        "goals": goals,
        "settings": settings,
    }


def replace_rules_mirror(payload):
    """Replace cloud_* mirror tables with the contents of a /v1/rules payload.

    Called by the rules puller whenever the api returns a fresh body. The
    mirror is the single source of truth the blocker reads when the device
    is paired, so the four tables are wiped and rewritten in one
    transaction to keep the blocker from seeing a half-applied snapshot.
    """
    blocks = payload.get("blocks") or []
    category_blocks = payload.get("category_blocks") or []
    goals = payload.get("goals") or []
    settings_dict = payload.get("settings") or {}

    with get_db() as conn:
        conn.execute("DELETE FROM cloud_app_blocks")
        conn.execute("DELETE FROM cloud_category_blocks")
        conn.execute("DELETE FROM cloud_goals")
        conn.execute("DELETE FROM cloud_settings")

        for row in blocks:
            conn.execute(
                "INSERT OR REPLACE INTO cloud_app_blocks "
                "(app_name, block_type, daily_limit_minutes, "
                " schedule_days, schedule_start, schedule_end) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    row.get("app_name"),
                    row.get("block_type") or "blocked",
                    row.get("daily_limit_minutes"),
                    row.get("schedule_days"),
                    row.get("schedule_start"),
                    row.get("schedule_end"),
                ),
            )

        for row in category_blocks:
            active = row.get("active")
            if active is None:
                active = True
            conn.execute(
                "INSERT OR REPLACE INTO cloud_category_blocks "
                "(category_name, active, schedule_days, schedule_start, schedule_end) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    row.get("category_name"),
                    1 if active else 0,
                    row.get("schedule_days"),
                    row.get("schedule_start"),
                    row.get("schedule_end"),
                ),
            )

        for row in goals:
            active = row.get("active")
            if active is None:
                active = True
            conn.execute(
                "INSERT OR REPLACE INTO cloud_goals "
                "(id, type, target_minutes, app_name, bedtime_hour, bedtime_minute, active) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    row.get("id"),
                    row.get("type"),
                    row.get("target_minutes"),
                    row.get("app_name"),
                    row.get("bedtime_hour"),
                    row.get("bedtime_minute"),
                    1 if active else 0,
                ),
            )

        for key, value in settings_dict.items():
            conn.execute(
                "INSERT OR REPLACE INTO cloud_settings (key, value) VALUES (?, ?)",
                (key, str(value) if value is not None else None),
            )


def clear_rules_mirror():
    """Wipe the cloud_* mirrors and the puller's etag. Used on sign-out."""
    with get_db() as conn:
        conn.execute("DELETE FROM cloud_app_blocks")
        conn.execute("DELETE FROM cloud_category_blocks")
        conn.execute("DELETE FROM cloud_goals")
        conn.execute("DELETE FROM cloud_settings")
        conn.execute(
            "DELETE FROM sync_state WHERE key IN ('rules_etag', 'rules_pulled_at')"
        )


def _setting_enabled(conn, table, key):
    row = conn.execute(f"SELECT value FROM {table} WHERE key = ?", (key,)).fetchone()
    return bool(row) and row["value"] == "1"


def _effective_setting(conn, key, managed):
    """Cloud value while the cloud owns rules (if it set one), else local."""
    if managed:
        row = conn.execute("SELECT value FROM cloud_settings WHERE key = ?", (key,)).fetchone()
        if row and row["value"] is not None:
            return row["value"]
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def _parse_hhmm(value, default):
    try:
        hours, minutes = str(value).split(":")
        total = int(hours) * 60 + int(minutes)
        return total if 0 <= total < 1440 else default
    except (TypeError, ValueError):
        return default


def _bedtime_lock_window(conn, managed):
    """(start, end) minutes of tonight's lock, or None when the lock is off."""
    lock_on = _setting_enabled(conn, "settings", "bedtime_lock") or (
        managed and _setting_enabled(conn, "cloud_settings", "bedtime_lock")
    )
    if not lock_on:
        return None
    goals = _CLOUD_TABLES["goals"] if managed else _LOCAL_TABLES["goals"]
    goal = conn.execute(
        f"""SELECT bedtime_hour, bedtime_minute FROM {goals}
            WHERE active = 1 AND type = 'bedtime' AND bedtime_hour IS NOT NULL
            ORDER BY id DESC LIMIT 1"""
    ).fetchone()
    if not goal:
        return None
    start = int(goal["bedtime_hour"]) * 60 + int(goal["bedtime_minute"] or 0)
    end = _parse_hhmm(_effective_setting(conn, "wake_time", managed), 7 * 60)
    return start, end


def bedtime_lock_active(now=None):
    now = now or datetime.now()
    with get_db() as conn:
        window = _bedtime_lock_window(conn, _rules_managed(conn))
    return bool(window) and schedules.in_window(window[0], window[1], now)


def _row_schedule_active(row, now):
    return schedules.is_active(
        row["schedule_days"], row["schedule_start"], row["schedule_end"], now
    )


def _allowlisted(conn, app_name, managed):
    for table in ("app_blocks", "cloud_app_blocks") if managed else ("app_blocks",):
        allowed = conn.execute(
            f"SELECT 1 FROM {table} WHERE app_name = ? AND block_type = 'whitelisted'",
            (app_name,),
        ).fetchone()
        if allowed:
            return True
    return False


def is_app_blocked(app_name, now=None):
    """Check if an app should be blocked right now.

    In order:

    * Protected apps (recovery tools and macOS itself) are never blocked.
    * An active pause lifts every restriction until it ends.
    * Focus Mode (local, or the cloud's while paired) blocks everything but
      its allowlist, the union of both sides'.
    * The bedtime lock does the same between bedtime and wake time.
    * Then blocks, app limits and category blocks from the current rule
      source (see ``_rules_managed``); a scheduled block only counts inside
      its schedule.
    """
    if not app_name or app_name in PROTECTED_APPS:
        return False
    now = now or datetime.now()

    with get_db() as conn:
        if _pause_active(conn, now.timestamp()):
            return False

        managed = _rules_managed(conn)
        tables = _CLOUD_TABLES if managed else _LOCAL_TABLES

        focus_mode = _setting_enabled(conn, "settings", "whitelist_mode") or (
            managed and _setting_enabled(conn, "cloud_settings", "whitelist_mode")
        )
        if focus_mode:
            return not _allowlisted(conn, app_name, managed)

        window = _bedtime_lock_window(conn, managed)
        if window and schedules.in_window(window[0], window[1], now):
            return not _allowlisted(conn, app_name, managed)

        today_usage_value = None

        def today_usage():
            nonlocal today_usage_value
            if today_usage_value is None:
                today = now.strftime("%Y-%m-%d")
                row = conn.execute(
                    f"SELECT {USAGE_MINUTES_SQL} as minutes FROM app_usage WHERE app_name = ? AND date = ?",
                    (app_name, today),
                ).fetchone()
                today_usage_value = round(row["minutes"], 1) if row else 0
            return today_usage_value

        def over_goal_limit():
            goal_limit = conn.execute(
                f"""SELECT target_minutes FROM {tables["goals"]}
                   WHERE active = 1
                     AND type = 'app_limit'
                     AND app_name = ?
                     AND target_minutes IS NOT NULL
                   ORDER BY target_minutes ASC
                   LIMIT 1""",
                (app_name,),
            ).fetchone()
            return bool(
                goal_limit
                and today_usage() >= goal_limit["target_minutes"]
            )

        block = conn.execute(
            f"SELECT * FROM {tables['blocks']} WHERE app_name = ?", (app_name,)
        ).fetchone()
        if block and block["block_type"] == "whitelisted":
            return False
        if block and _row_schedule_active(block, now):
            if block["daily_limit_minutes"] is not None:
                return today_usage() >= block["daily_limit_minutes"] or over_goal_limit()
            return True

        if over_goal_limit():
            return True

        cat = conn.execute(
            "SELECT category FROM app_categories WHERE app_name = ?", (app_name,)
        ).fetchone()
        if cat:
            cat_block = conn.execute(
                f"""SELECT schedule_days, schedule_start, schedule_end
                    FROM {tables['category_blocks']}
                    WHERE category_name = ? AND active = 1""",
                (cat["category"],),
            ).fetchone()
            if cat_block and _row_schedule_active(cat_block, now):
                return True

        return False


def apps_in_category(category_name):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT app_name FROM app_categories WHERE category = ?", (category_name,)
        ).fetchall()
        return {r["app_name"] for r in rows}


# ── Categories ───────────────────────────────────────────────────────────

def get_categories():
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM app_categories ORDER BY category, app_name").fetchall()
        return [dict(r) for r in rows]


def set_category(app_name, category):
    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_categories (app_name, category) VALUES (?, ?)",
            (app_name, category),
        )
