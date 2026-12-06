"""Recording polls, sessions and pickups, and the usage queries behind the dashboard."""

import time
from datetime import datetime, timedelta
from agent.config import (
    POLL_INTERVAL,
    SESSION_GAP_THRESHOLD,
)
from agent import weekly

from .core import USAGE_MINUTES_SQL, get_db


# ── Usage recording ──────────────────────────────────────────────────────

def record_usage(app_name, timestamp=None):
    if timestamp is None:
        timestamp = time.time()
    date = datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d")
    with get_db() as conn:
        conn.execute(
            "INSERT INTO app_usage (app_name, timestamp, date) VALUES (?, ?, ?)",
            (app_name, timestamp, date),
        )


def record_session(app_name, start_time, end_time):
    duration = end_time - start_time
    if duration < 1:
        return
    date = datetime.fromtimestamp(start_time).strftime("%Y-%m-%d")
    with get_db() as conn:
        conn.execute(
            "INSERT INTO sessions (app_name, start_time, end_time, duration_seconds, date) VALUES (?, ?, ?, ?, ?)",
            (app_name, start_time, end_time, duration, date),
        )


def record_pickup(timestamp=None):
    if timestamp is None:
        timestamp = time.time()
    date = datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d")
    with get_db() as conn:
        conn.execute(
            "INSERT INTO pickups (timestamp, date) VALUES (?, ?)",
            (timestamp, date),
        )


# ── Dashboard queries ────────────────────────────────────────────────────


def latest_usage_row():
    """Return the most recent app_usage row as {app_name, timestamp} or None."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT app_name, timestamp FROM app_usage ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    if row is None:
        return None
    return {"app_name": row["app_name"], "timestamp": float(row["timestamp"])}



def get_daily_usage(date):
    """Get total usage per app for a given date in minutes."""
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT u.app_name, {USAGE_MINUTES_SQL} as minutes,
                      COALESCE(c.category, 'Uncategorized') as category
               FROM app_usage u
               LEFT JOIN app_categories c ON u.app_name = c.app_name
               WHERE u.date = ?
               GROUP BY u.app_name ORDER BY minutes DESC""",
            (date,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_hourly_breakdown(date):
    """Get usage per hour for a given date."""
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT CAST(strftime('%H', timestamp, 'unixepoch', 'localtime') AS INTEGER) as hour,
                      {USAGE_MINUTES_SQL} as minutes
               FROM app_usage WHERE date = ?
               GROUP BY hour ORDER BY hour""",
            (date,),
        ).fetchall()
        result = {i: 0 for i in range(24)}
        for r in rows:
            result[r["hour"]] = round(r["minutes"], 1)
        return result


def get_daily_total(date):
    """Get total screen time in minutes for a date."""
    with get_db() as conn:
        row = conn.execute(
            f"SELECT {USAGE_MINUTES_SQL} as minutes FROM app_usage WHERE date = ?",
            (date,),
        ).fetchone()
        return round(row["minutes"], 1) if row else 0


def get_weekly_data(week_start):
    """Get daily totals for a 7-day week starting from week_start."""
    start = datetime.strptime(week_start, "%Y-%m-%d")
    days = []
    for i in range(7):
        d = (start + timedelta(days=i)).strftime("%Y-%m-%d")
        total = get_daily_total(d)
        days.append({"date": d, "minutes": total})
    totals = [d["minutes"] for d in days]
    return {
        "days": days,
        "weekly_total": round(sum(d["minutes"] for d in days), 1),
        "daily_average": round(sum(totals) / len(totals), 1) if totals else 0,
        "shortest_day": round(min(totals), 1) if totals else 0,
        "longest_day": round(max(totals), 1) if totals else 0,
    }


def get_category_breakdown(date):
    """Get usage per category for a given date."""
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT COALESCE(c.category, 'Uncategorized') as category,
                      {USAGE_MINUTES_SQL} as minutes
               FROM app_usage u
               LEFT JOIN app_categories c ON u.app_name = c.app_name
               WHERE u.date = ?
               GROUP BY category ORDER BY minutes DESC""",
            (date,),
        ).fetchall()
        return [dict(r) for r in rows]


# ── Statistics queries ───────────────────────────────────────────────────

def get_daily_stats(date):
    """Get detailed daily statistics."""
    with get_db() as conn:
        # Pickups
        pickups = conn.execute(
            "SELECT COUNT(*) as count FROM pickups WHERE date = ?", (date,)
        ).fetchone()["count"]

        # Pickup times
        pickup_rows = conn.execute(
            "SELECT timestamp FROM pickups WHERE date = ? ORDER BY timestamp",
            (date,),
        ).fetchall()

        first_pickup = None
        last_pickup = None
        if pickup_rows:
            first_pickup = datetime.fromtimestamp(pickup_rows[0]["timestamp"]).strftime("%I:%M %p")
            last_pickup = datetime.fromtimestamp(pickup_rows[-1]["timestamp"]).strftime("%I:%M %p")

        # Total usage
        total_minutes = get_daily_total(date)

        # Checking frequency
        checking_every = 0
        if pickups > 0 and total_minutes > 0:
            checking_every = round(total_minutes / pickups, 0)

        # Raw usage samples include the currently active session, unlike
        # closed session rows which are only written on app changes/shutdown.
        usage_rows = conn.execute(
            """SELECT timestamp, app_name
               FROM app_usage WHERE date = ?
               ORDER BY timestamp""",
            (date,),
        ).fetchall()

        longest_session = 0
        longest_detox = 0
        most_used = {}
        run_start = None
        previous_timestamp = None

        for row in usage_rows:
            timestamp = row["timestamp"]
            app = row["app_name"]
            most_used[app] = most_used.get(app, 0) + POLL_INTERVAL

            if run_start is None:
                run_start = timestamp
            elif previous_timestamp is not None:
                gap = timestamp - previous_timestamp
                if gap > SESSION_GAP_THRESHOLD:
                    longest_session = max(
                        longest_session,
                        previous_timestamp - run_start + POLL_INTERVAL,
                    )
                    run_start = timestamp
                    if gap > longest_detox:
                        longest_detox = gap

            previous_timestamp = timestamp

        if run_start is not None and previous_timestamp is not None:
            longest_session = max(
                longest_session,
                previous_timestamp - run_start + POLL_INTERVAL,
            )

        most_used_app = max(most_used, key=most_used.get) if most_used else None

        return {
            "pickups_count": pickups,
            "checking_every_minutes": int(checking_every),
            "longest_detox_minutes": round(longest_detox / 60, 0),
            "continuous_use_minutes": round(longest_session / 60, 0),
            "first_pickup": first_pickup,
            "last_pickup": last_pickup,
            "most_used_app": most_used_app,
            "total_minutes": total_minutes,
        }


def get_weekly_stats(week_start):
    """Get weekly statistics."""
    return get_weekly_data(week_start)


# ── App queries ──────────────────────────────────────────────────────────

def get_all_apps():
    """Get all tracked apps with total usage and categories."""
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT u.app_name,
                      COALESCE(c.category, 'Uncategorized') as category,
                      {USAGE_MINUTES_SQL} as total_minutes
               FROM app_usage u
               LEFT JOIN app_categories c ON u.app_name = c.app_name
               GROUP BY u.app_name
               ORDER BY total_minutes DESC"""
        ).fetchall()
        return [dict(r) for r in rows]


def get_app_usage(app_name, date):
    """Get hourly breakdown for a specific app on a date."""
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT CAST(strftime('%H', timestamp, 'unixepoch', 'localtime') AS INTEGER) as hour,
                      {USAGE_MINUTES_SQL} as minutes
               FROM app_usage WHERE app_name = ? AND date = ?
               GROUP BY hour ORDER BY hour""",
            (app_name, date),
        ).fetchall()
        result = {i: 0 for i in range(24)}
        for r in rows:
            result[r["hour"]] = round(r["minutes"], 1)
        return result


def get_app_total(app_name, date):
    """Get total usage for an app on a specific date in minutes."""
    with get_db() as conn:
        row = conn.execute(
            f"SELECT {USAGE_MINUTES_SQL} as minutes FROM app_usage WHERE app_name = ? AND date = ?",
            (app_name, date),
        ).fetchone()
        return round(row["minutes"], 1) if row else 0


def get_app_daily_totals(app_name, days=7, end_date=None):
    """Get daily totals for an app over the N days ending on end_date."""
    with get_db() as conn:
        end = datetime.strptime(end_date, "%Y-%m-%d") if end_date else datetime.now()
        result = []
        for i in range(days - 1, -1, -1):
            d = (end - timedelta(days=i)).strftime("%Y-%m-%d")
            row = conn.execute(
                f"SELECT {USAGE_MINUTES_SQL} as minutes FROM app_usage WHERE app_name = ? AND date = ?",
                (app_name, d),
            ).fetchone()
            result.append({"date": d, "minutes": round(row["minutes"], 1)})
        return result


def get_app_total_today(app_name):
    """Get today's total usage for an app in minutes."""
    today = datetime.now().strftime("%Y-%m-%d")
    return get_app_total(app_name, today)


def get_week_comparison(end_date, top=8):
    """The 7 days ending ``end_date`` against the 7 days before them."""
    this_start, _end, last_start, last_end = weekly.week_bounds(end_date)
    with get_db() as conn:
        rows = conn.execute(
            f"""SELECT date, app_name, {USAGE_MINUTES_SQL} AS minutes
                FROM app_usage WHERE date >= ? AND date <= ?
                GROUP BY date, app_name""",
            (last_start, end_date),
        ).fetchall()
    return weekly.build_week_comparison(
        [(r["date"], r["app_name"], float(r["minutes"] or 0)) for r in rows],
        this_start=this_start, end_date=end_date, last_start=last_start, last_end=last_end, top=top,
    )
