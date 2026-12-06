"""Per-user local dates.

The agent stamps every row with the Mac's *local* date, so "today" and
"yesterday" on the server must be the user's local days too, not UTC.
The agent reports its IANA zone on each ingest (``tz``); it's stored in the
user's settings under ``timezone``. Users without one fall back to UTC.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.orm import Session

TIMEZONE_SETTING = "timezone"
# "manual" once the user picks a zone in the dashboard; the Mac's reports
# are ignored until they switch back to automatic.
TIMEZONE_SOURCE_SETTING = "timezone_source"


def parse_zone(name: object) -> ZoneInfo | None:
    if not isinstance(name, str) or not name or len(name) > 64:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def user_tz(session: Session, *, user_id: str) -> tzinfo:
    row = session.execute(
        text("SELECT value FROM settings WHERE user_id = :uid AND key = :key"),
        {"uid": user_id, "key": TIMEZONE_SETTING},
    ).first()
    return (parse_zone(row[0]) if row else None) or timezone.utc


def user_now(session: Session, *, user_id: str) -> datetime:
    return datetime.now(tz=user_tz(session, user_id=user_id))


def user_today(session: Session, *, user_id: str) -> str:
    return user_now(session, user_id=user_id).strftime("%Y-%m-%d")


def user_yesterday(session: Session, *, user_id: str) -> str:
    return (user_now(session, user_id=user_id) - timedelta(days=1)).strftime("%Y-%m-%d")


def remember_zone(session: Session, *, user_id: str, name: object) -> bool:
    """Store the agent-reported zone if valid and changed. Returns True if written.

    Skipped when the user has pinned a zone by hand.
    """
    if parse_zone(name) is None:
        return False
    pinned = session.execute(
        text("SELECT 1 FROM settings WHERE user_id = :uid AND key = :key AND value = 'manual'"),
        {"uid": user_id, "key": TIMEZONE_SOURCE_SETTING},
    ).first()
    if pinned:
        return False
    result = session.execute(
        text(
            """
            INSERT INTO settings (user_id, key, value)
            VALUES (:uid, :key, :value)
            ON CONFLICT (user_id, key) DO UPDATE SET value = EXCLUDED.value
            WHERE settings.value IS DISTINCT FROM EXCLUDED.value
            """
        ),
        {"uid": user_id, "key": TIMEZONE_SETTING, "value": name},
    )
    return (result.rowcount or 0) > 0
