"""User-scoped rules read model + ETag computation.

The agent polls ``GET /v1/rules`` every 30 s with ``If-None-Match`` so an
unchanged rules set returns ``304 Not Modified`` and avoids round-tripping
the full payload. The etag is a SHA-256 of the canonical JSON of the
payload, truncated to 16 hex chars — content-addressable, so we don't need
``updated_at`` columns on every table.

Redis-backed caching: the etag is stored under
``rules:etag:<user_id>`` for 30 s so a 304 short-circuits before we touch
the database. ``invalidate_etag`` busts that key on every rule write.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import redis_client


def etag_cache_key(user_id: str) -> str:
    return f"rules:etag:{user_id}"


def _schedule_fields(days, start, end) -> dict[str, Any]:
    """Schedule columns for the payload; left out when the rule always applies.

    Leaving them out keeps the etag of unscheduled rule sets unchanged, so
    Macs don't refetch everything after this field was added.
    """
    if not days:
        return {}
    return {"schedule_days": days, "schedule_start": start, "schedule_end": end}


def _import_schedule(row: dict) -> tuple:
    """A schedule from an agent's import row; invalid ones import as always."""
    from agent import schedules

    days = row.get("schedule_days")
    if not days:
        return None, None, None
    try:
        return schedules.normalize(
            {"days": days, "start": row.get("schedule_start"), "end": row.get("schedule_end")}
        )
    except schedules.ScheduleError:
        return None, None, None


def get_rules_payload(session: Session, *, user_id: str) -> dict[str, Any]:
    """Return the user's blocks, category blocks, goals, and settings.

    RLS is still enabled at the database layer, but the application also
    carries explicit ``user_id`` predicates so development and test roles
    cannot accidentally bypass tenant isolation.
    """
    blocks = [
        {
            "app_name": row[0],
            "block_type": row[1],
            "daily_limit_minutes": row[2],
            **_schedule_fields(row[3], row[4], row[5]),
        }
        for row in session.execute(
            text(
                "SELECT app_name, block_type, daily_limit_minutes, "
                "schedule_days, schedule_start, schedule_end "
                "FROM app_blocks WHERE user_id = :user_id ORDER BY app_name"
            ),
            {"user_id": user_id},
        ).all()
    ]

    category_blocks = [
        {"category_name": row[0], "active": bool(row[1]), **_schedule_fields(row[2], row[3], row[4])}
        for row in session.execute(
            text(
                "SELECT category_name, active, schedule_days, schedule_start, schedule_end "
                "FROM category_blocks "
                "WHERE user_id = :user_id AND active = 1 ORDER BY category_name"
            ),
            {"user_id": user_id},
        ).all()
    ]

    goals = [
        {
            "id": row[0],
            "type": row[1],
            "target_minutes": row[2],
            "app_name": row[3],
            "bedtime_hour": row[4],
            "bedtime_minute": row[5],
            "active": bool(row[6]) if row[6] is not None else True,
        }
        for row in session.execute(
            text(
                "SELECT id, type, target_minutes, app_name, "
                "bedtime_hour, bedtime_minute, active "
                "FROM goals WHERE user_id = :user_id ORDER BY id"
            ),
            {"user_id": user_id},
        ).all()
    ]

    settings_dict = {
        row[0]: row[1]
        for row in session.execute(
            text("SELECT key, value FROM settings WHERE user_id = :user_id ORDER BY key"),
            {"user_id": user_id},
        ).all()
    }

    return {
        "blocks": blocks,
        "category_blocks": category_blocks,
        "goals": goals,
        "settings": settings_dict,
    }


def compute_etag(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f'W/"{digest[:16]}"'


def invalidate_etag(app, user_id: str | None) -> None:
    """Bust the cached etag for ``user_id`` so the next pull recomputes."""
    if not user_id:
        return
    client = redis_client.get_redis(app)
    if client is None:
        return
    redis_client.cache_delete(client, etag_cache_key(user_id))


def bust_for_request(request) -> None:
    """Convenience: bust the etag for whoever made this request."""
    user_id = getattr(request.state, "user_id", None)
    invalidate_etag(request.app, user_id)


_GOAL_TYPES = {"daily_total", "app_limit", "bedtime"}
_IMPORTABLE_SETTINGS = {"idle_timeout_minutes", "ghost_mode"}


def _positive_int_or_none(value: Any) -> int | None:
    if value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def import_rules(session: Session, *, user_id: str, payload: dict[str, Any]) -> dict[str, int]:
    """Merge a newly paired Mac's local rules into the account.

    Anything the account already has wins: existing blocks and category
    blocks are kept, a goal type the account already has an active goal for
    is skipped, and settings already set in the cloud are left alone. Focus
    Mode isn't imported; it stays a per-Mac control.
    """
    imported = {"blocks": 0, "category_blocks": 0, "goals": 0, "settings": 0}

    for row in payload.get("blocks") or []:
        if not isinstance(row, dict):
            continue
        app_name = row.get("app_name")
        if not isinstance(app_name, str) or not app_name.strip():
            continue
        days, start, end = _import_schedule(row)
        result = session.execute(
            text(
                """
                INSERT INTO app_blocks
                    (user_id, app_name, block_type, daily_limit_minutes,
                     schedule_days, schedule_start, schedule_end)
                VALUES (:user_id, :app_name, 'blocked', :limit, :days, :start, :end)
                ON CONFLICT (user_id, app_name) DO NOTHING
                """
            ),
            {
                "user_id": user_id,
                "app_name": app_name.strip(),
                "limit": _positive_int_or_none(row.get("daily_limit_minutes")),
                "days": days,
                "start": start,
                "end": end,
            },
        )
        imported["blocks"] += result.rowcount or 0

    for row in payload.get("category_blocks") or []:
        name = row.get("category_name") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name.strip():
            continue
        days, start, end = _import_schedule(row)
        result = session.execute(
            text(
                """
                INSERT INTO category_blocks
                    (user_id, category_name, active, schedule_days, schedule_start, schedule_end)
                VALUES (:user_id, :name, 1, :days, :start, :end)
                ON CONFLICT (user_id, category_name) DO NOTHING
                """
            ),
            {"user_id": user_id, "name": name.strip(), "days": days, "start": start, "end": end},
        )
        imported["category_blocks"] += result.rowcount or 0

    for row in payload.get("goals") or []:
        if not isinstance(row, dict) or row.get("type") not in _GOAL_TYPES:
            continue
        goal_type = row["type"]
        app_name = row.get("app_name") if goal_type == "app_limit" else None
        target = _positive_int_or_none(row.get("target_minutes"))
        bedtime_hour = row.get("bedtime_hour")
        bedtime_minute = row.get("bedtime_minute") or 0
        if goal_type in {"daily_total", "app_limit"} and target is None:
            continue
        if goal_type == "app_limit" and not (isinstance(app_name, str) and app_name.strip()):
            continue
        if goal_type == "bedtime":
            try:
                bedtime_hour, bedtime_minute = int(bedtime_hour), int(bedtime_minute)
            except (TypeError, ValueError):
                continue
            if not (0 <= bedtime_hour <= 23 and 0 <= bedtime_minute <= 59):
                continue
        else:
            bedtime_hour = bedtime_minute = None

        exists = session.execute(
            text(
                "SELECT 1 FROM goals WHERE user_id = :user_id AND active = 1 "
                "AND type = :type AND app_name IS NOT DISTINCT FROM :app_name LIMIT 1"
            ),
            {"user_id": user_id, "type": goal_type, "app_name": app_name},
        ).first()
        if exists:
            continue
        session.execute(
            text(
                """
                INSERT INTO goals
                    (user_id, type, target_minutes, app_name, bedtime_hour, bedtime_minute, active)
                VALUES (:user_id, :type, :target, :app_name, :hour, :minute, 1)
                """
            ),
            {
                "user_id": user_id,
                "type": goal_type,
                "target": target,
                "app_name": app_name,
                "hour": bedtime_hour,
                "minute": bedtime_minute,
            },
        )
        imported["goals"] += 1

    settings = payload.get("settings") or {}
    if isinstance(settings, dict):
        for key, value in settings.items():
            if key not in _IMPORTABLE_SETTINGS or value is None:
                continue
            result = session.execute(
                text(
                    """
                    INSERT INTO settings (user_id, key, value) VALUES (:user_id, :key, :value)
                    ON CONFLICT (user_id, key) DO NOTHING
                    """
                ),
                {"user_id": user_id, "key": key, "value": str(value)},
            )
            imported["settings"] += result.rowcount or 0

    return imported
