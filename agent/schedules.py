"""Block schedules and time windows, shared by the Mac agent and the API.

A schedule limits a block to some days and hours. It's stored as three
columns:

* ``schedule_days``: weekday digits, Monday = 0 ... Sunday = 6 (``"01234"``
  is Monday to Friday). ``NULL`` means the block always applies.
* ``schedule_start`` / ``schedule_end``: minutes after midnight. Both
  ``NULL`` (or equal) means all day. ``start > end`` runs overnight: the
  days say when it starts, and it carries on past midnight.
"""

import re

_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class ScheduleError(ValueError):
    pass


def _minutes(value, field):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ScheduleError(f"{field} must be a time like 09:00")
    if isinstance(value, int):
        if 0 <= value <= 1440:
            return value
        raise ScheduleError(f"{field} must be between 00:00 and 24:00")
    if isinstance(value, str):
        if value == "24:00":
            return 1440
        match = _TIME_RE.match(value.strip())
        if match:
            return int(match.group(1)) * 60 + int(match.group(2))
    raise ScheduleError(f"{field} must be a time like 09:00")


def normalize(schedule):
    """Validate a schedule from a request body.

    Accepts ``None`` / ``{}`` (always) or ``{"days": [0, 1, ...] or "01234",
    "start": "09:00", "end": "17:00"}``. Returns ``(days, start, end)``
    ready for the three columns.
    """
    if schedule in (None, {}, ""):
        return None, None, None
    if not isinstance(schedule, dict):
        raise ScheduleError("schedule must be an object")
    raw_days = schedule.get("days")
    if isinstance(raw_days, str):
        raw_days = list(raw_days)
    if not isinstance(raw_days, list) or not raw_days:
        raise ScheduleError("schedule needs at least one day")
    days = set()
    for day in raw_days:
        try:
            number = int(day)
        except (TypeError, ValueError):
            raise ScheduleError("schedule days must be 0 (Monday) to 6 (Sunday)") from None
        if isinstance(day, bool) or not 0 <= number <= 6:
            raise ScheduleError("schedule days must be 0 (Monday) to 6 (Sunday)")
        days.add(number)
    start = _minutes(schedule.get("start"), "start")
    end = _minutes(schedule.get("end"), "end")
    if (start is None) != (end is None):
        raise ScheduleError("schedule needs both a start and an end time")
    if start is not None and start == end:
        start = end = None  # same time both ends: all day
    return "".join(str(d) for d in sorted(days)), start, end


def is_active(days, start, end, now):
    """Whether a schedule applies at ``now`` (a naive local datetime)."""
    if not days:
        return True
    weekday = now.weekday()
    minute = now.hour * 60 + now.minute
    today = str(weekday) in days
    if start is None or end is None or start == end:
        return today
    if start < end:
        return today and start <= minute < end
    yesterday = str((weekday - 1) % 7) in days
    return (today and minute >= start) or (yesterday and minute < end)


def in_window(start_minute, end_minute, now):
    """Whether ``now`` is in a daily window that may wrap midnight."""
    if start_minute is None or end_minute is None or start_minute == end_minute:
        return False
    minute = now.hour * 60 + now.minute
    if start_minute < end_minute:
        return start_minute <= minute < end_minute
    return minute >= start_minute or minute < end_minute


def describe(days, start, end):
    """Short human label, e.g. "Mon-Fri 09:00-17:00"."""
    if not days:
        return "Always"
    if days == "01234":
        label = "Weekdays"
    elif days == "56":
        label = "Weekends"
    elif days == "0123456":
        label = "Every day"
    else:
        label = ", ".join(DAY_NAMES[int(d)] for d in days)
    if start is None or end is None:
        return label
    return f"{label} {start // 60:02d}:{start % 60:02d}-{end // 60:02d}:{end % 60:02d}"
