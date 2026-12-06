"""Settings service — Postgres-backed.

Defaults come from ``agent/config.py``; writes go to the user-scoped
``settings`` row table. RLS remains enabled, and the service also carries
explicit ``user_id`` predicates.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

import re

from agent.config import DEFAULT_SETTINGS, MAX_IDLE_TIMEOUT_MINUTES

from ..errors import ApiError
from .timezones import TIMEZONE_SETTING, TIMEZONE_SOURCE_SETTING, parse_zone

# ``timezone`` is normally reported by the Mac; writing it here pins it
# ("manual") until it's set back to "auto".
_WRITABLE_KEYS = frozenset(DEFAULT_SETTINGS) | {TIMEZONE_SETTING}
_WAKE_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def get_settings(session: Session, *, user_id: str) -> dict[str, str]:
    rows = session.execute(
        text("SELECT key, value FROM settings WHERE user_id = :user_id"),
        {"user_id": user_id},
    ).all()
    overrides = {r[0]: r[1] for r in rows}
    merged = {**DEFAULT_SETTINGS, **overrides}
    merged[TIMEZONE_SOURCE_SETTING] = overrides.get(TIMEZONE_SOURCE_SETTING) or "auto"
    return merged


def set_settings(session: Session, *, user_id: str, payload: dict) -> None:
    for key in payload:
        if key not in _WRITABLE_KEYS:
            raise ApiError(f"Unknown setting: {key}")
    for key, value in payload.items():
        if key == TIMEZONE_SETTING:
            _set_timezone(session, user_id=user_id, value=value)
            continue
        normalized = _normalize_setting(key, value)
        session.execute(
            text(
                """
                INSERT INTO settings (user_id, key, value)
                VALUES (:user_id, :key, :value)
                ON CONFLICT (user_id, key) DO UPDATE SET value = EXCLUDED.value
                """
            ),
            {"user_id": user_id, "key": key, "value": str(normalized)},
        )


def _normalize_setting(key: str, value: object) -> object:
    if key == "idle_timeout_minutes":
        try:
            minutes = int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ApiError("idle_timeout_minutes must be a number") from exc
        if minutes < 0 or minutes > MAX_IDLE_TIMEOUT_MINUTES:
            raise ApiError(
                f"idle_timeout_minutes must be between 0 and {MAX_IDLE_TIMEOUT_MINUTES}"
            )
        return str(minutes)

    if key == "whitelist_mode":
        normalized = str(value).strip().lower()
        if normalized in {"1", "true", "on", "yes"}:
            return "1"
        if normalized in {"0", "false", "off", "no"}:
            return "0"
        raise ApiError("whitelist_mode must be enabled or disabled")

    if key in {"ghost_mode", "bedtime_lock"}:
        normalized = str(value).strip().lower()
        if normalized in {"1", "true", "on", "yes"}:
            return "1"
        if normalized in {"0", "false", "off", "no"}:
            return "0"
        raise ApiError(f"{key} must be enabled or disabled")

    if key == "wake_time":
        text_value = str(value).strip()
        if not _WAKE_TIME_RE.match(text_value):
            raise ApiError("wake_time must be a time like 07:00")
        return text_value

    return value


def _set_timezone(session: Session, *, user_id: str, value: object) -> None:
    """A zone name pins the user's days to it; "auto" follows the Mac again."""
    if value == "auto":
        session.execute(
            text(
                "DELETE FROM settings WHERE user_id = :user_id "
                "AND key IN (:tz, :source)"
            ),
            {"user_id": user_id, "tz": TIMEZONE_SETTING, "source": TIMEZONE_SOURCE_SETTING},
        )
        return
    if parse_zone(value) is None:
        raise ApiError("timezone must be an IANA zone like America/New_York, or auto")
    for key, stored in ((TIMEZONE_SETTING, value), (TIMEZONE_SOURCE_SETTING, "manual")):
        session.execute(
            text(
                """
                INSERT INTO settings (user_id, key, value)
                VALUES (:user_id, :key, :value)
                ON CONFLICT (user_id, key) DO UPDATE SET value = EXCLUDED.value
                """
            ),
            {"user_id": user_id, "key": key, "value": stored},
        )
