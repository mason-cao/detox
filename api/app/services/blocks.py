"""Blocks + category-blocks service — Postgres-backed."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session


Schedule = tuple  # (days, start, end) from agent.schedules.normalize
_NO_SCHEDULE = (None, None, None)


def list_blocks(session: Session, *, user_id: str) -> list[dict]:
    rows = session.execute(
        text(
            "SELECT app_name, block_type, daily_limit_minutes, "
            "schedule_days, schedule_start, schedule_end "
            "FROM app_blocks WHERE user_id = :user_id ORDER BY app_name"
        ),
        {"user_id": user_id},
    ).all()
    return [
        {
            "app_name": r.app_name,
            "block_type": r.block_type,
            "daily_limit_minutes": r.daily_limit_minutes,
            "schedule_days": r.schedule_days,
            "schedule_start": r.schedule_start,
            "schedule_end": r.schedule_end,
        }
        for r in rows
    ]


def add_block(
    session: Session,
    *,
    user_id: str,
    app_name: str,
    block_type: str,
    daily_limit_minutes: int | None,
    schedule: Schedule = _NO_SCHEDULE,
) -> None:
    days, start, end = schedule
    session.execute(
        text(
            """
            INSERT INTO app_blocks
                (user_id, app_name, block_type, daily_limit_minutes,
                 schedule_days, schedule_start, schedule_end)
            VALUES (:user_id, :app_name, :block_type, :limit, :days, :start, :end)
            ON CONFLICT (user_id, app_name) DO UPDATE
                SET block_type = EXCLUDED.block_type,
                    daily_limit_minutes = EXCLUDED.daily_limit_minutes,
                    schedule_days = EXCLUDED.schedule_days,
                    schedule_start = EXCLUDED.schedule_start,
                    schedule_end = EXCLUDED.schedule_end
            """
        ),
        {
            "user_id": user_id,
            "app_name": app_name,
            "block_type": block_type,
            "limit": daily_limit_minutes,
            "days": days,
            "start": start,
            "end": end,
        },
    )


def remove_block(session: Session, *, user_id: str, app_name: str) -> None:
    session.execute(
        text("DELETE FROM app_blocks WHERE user_id = :user_id AND app_name = :app"),
        {"user_id": user_id, "app": app_name},
    )


def list_category_blocks(session: Session, *, user_id: str) -> list[dict]:
    rows = session.execute(
        text(
            "SELECT id, category_name, active, "
            "schedule_days, schedule_start, schedule_end "
            "FROM category_blocks "
            "WHERE user_id = :user_id AND active = 1 ORDER BY category_name"
        ),
        {"user_id": user_id},
    ).all()
    return [
        {
            "id": r.id,
            "category_name": r.category_name,
            "active": int(r.active or 0),
            "schedule_days": r.schedule_days,
            "schedule_start": r.schedule_start,
            "schedule_end": r.schedule_end,
        }
        for r in rows
    ]


def add_category_block(
    session: Session,
    *,
    user_id: str,
    category_name: str,
    schedule: Schedule = _NO_SCHEDULE,
) -> None:
    days, start, end = schedule
    session.execute(
        text(
            """
            INSERT INTO category_blocks
                (user_id, category_name, active, schedule_days, schedule_start, schedule_end)
            VALUES (:user_id, :name, 1, :days, :start, :end)
            ON CONFLICT (user_id, category_name) DO UPDATE
                SET active = 1,
                    schedule_days = EXCLUDED.schedule_days,
                    schedule_start = EXCLUDED.schedule_start,
                    schedule_end = EXCLUDED.schedule_end
            """
        ),
        {"user_id": user_id, "name": category_name, "days": days, "start": start, "end": end},
    )


def remove_category_block(session: Session, *, user_id: str, category_name: str) -> None:
    session.execute(
        text(
            "UPDATE category_blocks SET active = 0 "
            "WHERE user_id = :user_id AND category_name = :name"
        ),
        {"user_id": user_id, "name": category_name},
    )
