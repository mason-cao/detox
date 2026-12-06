"""Sunlight and streak rules, shared by the Mac agent and the cloud API.

Both sides store usage differently (SQLite on the Mac, Postgres in the
cloud) but must score a day the same way, so the scoring lives here and
each side only fetches the numbers.
"""

import calendar
from datetime import datetime, timedelta

from agent.config import DAILY_CAP_SUNLIGHT

# Streak length -> (milestone key, Starshards). Each is awarded once.
MILESTONE_AWARDS = {
    7: ("first_7_streak", 1),
    14: ("first_14_streak", 2),
    30: ("first_30_streak", 5),
}
CLEAN_WEEK_STARSHARDS = 3
CLEAN_MONTH_KEY = "first_clean_month"
CLEAN_MONTH_STARSHARDS = 5


def sunlight_for_day(daily_goal, app_limits, day_minutes, app_minutes):
    """Sunlight for one day: a point per minute left under each goal, capped.

    ``daily_goal``: the daily-total target in minutes, or None.
    ``app_limits``: {app name: target minutes}.
    ``day_minutes``: total minutes used that day.
    ``app_minutes``: {app name: minutes used that day}.
    """
    earned = 0
    if daily_goal is not None:
        earned += max(0, int(daily_goal - day_minutes))
    for app_name, target in app_limits.items():
        earned += max(0, int(target - app_minutes.get(app_name, 0)))
    return min(earned, DAILY_CAP_SUNLIGHT)


def is_streak_day(daily_goal, day_minutes):
    """True/False against the daily goal, or None when there is no goal."""
    if daily_goal is None:
        return None
    return day_minutes <= daily_goal


def date_range(start, end):
    current = datetime.strptime(start, "%Y-%m-%d").date()
    last = datetime.strptime(end, "%Y-%m-%d").date()
    while current <= last:
        yield current.strftime("%Y-%m-%d")
        current += timedelta(days=1)


def is_clean_week(week_start, streak_dates):
    start = datetime.strptime(week_start, "%Y-%m-%d").date()
    return all(
        (start + timedelta(days=i)).strftime("%Y-%m-%d") in streak_dates
        for i in range(7)
    )


def is_clean_month(day, streak_dates):
    last_day = calendar.monthrange(day.year, day.month)[1]
    return all(
        day.replace(day=d).strftime("%Y-%m-%d") in streak_dates
        for d in range(1, last_day + 1)
    )
