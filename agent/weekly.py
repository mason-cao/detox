"""Week-over-week comparison, shared by the Mac agent and the cloud API."""

from datetime import datetime, timedelta


def week_bounds(end_date):
    """(this_start, end_date, last_start, last_end) for the 7 days ending ``end_date``."""
    end = datetime.strptime(end_date, "%Y-%m-%d")
    return (
        (end - timedelta(days=6)).strftime("%Y-%m-%d"),
        end_date,
        (end - timedelta(days=13)).strftime("%Y-%m-%d"),
        (end - timedelta(days=7)).strftime("%Y-%m-%d"),
    )


def build_week_comparison(rows, *, this_start, end_date, last_start, last_end, top=8):
    """Shape (date, app, minutes) rows into the week-over-week payload.

    Shared by the Mac dashboard and the cloud API so both show the same numbers.
    """
    def days(start):
        first = datetime.strptime(start, "%Y-%m-%d")
        return [(first + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]

    this_days, last_days = days(this_start), days(last_start)
    per_day = {}
    per_app = {}
    for date, app, minutes in rows:
        per_day[date] = per_day.get(date, 0.0) + minutes
        side = 0 if date >= this_start else 1
        per_app.setdefault(app, [0.0, 0.0])[side] += minutes

    def week(day_list, start, end):
        values = [round(per_day.get(d, 0.0), 1) for d in day_list]
        return {
            "start": start,
            "end": end,
            "total_minutes": round(sum(values), 1),
            "days": [{"date": d, "minutes": v} for d, v in zip(day_list, values)],
        }

    this_week = week(this_days, this_start, end_date)
    last_week = week(last_days, last_start, last_end)
    change = round(this_week["total_minutes"] - last_week["total_minutes"], 1)
    percent = (
        round(change / last_week["total_minutes"] * 100)
        if last_week["total_minutes"] > 0
        else None
    )
    apps = sorted(per_app.items(), key=lambda kv: -max(kv[1]))[:top]
    return {
        "this_week": this_week,
        "last_week": last_week,
        "change_minutes": change,
        "change_percent": percent,
        "apps": [
            {
                "app_name": app,
                "this_week": round(values[0], 1),
                "last_week": round(values[1], 1),
                "change_minutes": round(values[0] - values[1], 1),
            }
            for app, values in apps
        ],
    }
