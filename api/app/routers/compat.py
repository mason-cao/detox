"""Postgres-backed parity routes for the deployed dashboard.

These mirror the Flask agent's read-side endpoints that the local Isle
dashboard expects: ``/api/dashboard/now``, ``/api/changelog``,
``/api/stats/{daily,weekly}``, ``/api/status``, ``/api/rewards/*``, and
the market catalog. Writes that don't make sense on the cloud (focus
mode toggles, cards generation) return graceful no-ops or 501 stubs.
"""

from __future__ import annotations

import time
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from agent.config import (
    CHANGELOG_ENTRIES,
    MARKET_CATALOG,
    POLL_INTERVAL,
    SESSION_GAP_THRESHOLD,
)

from ..body import INVALID_JSON, json_body
from ..db import db_session
from ..dependencies import api_request_setup
from ..errors import ApiError
from ..services import rewards as rewards_service
from ..services import rules as rules_service
from ..services.timezones import user_now, user_today, user_tz
from ..validation import (
    require_json_object,
    require_text,
    validate_date,
)


router = APIRouter(
    prefix="/api",
    tags=["compat"],
    dependencies=[Depends(api_request_setup)],
)


# ── Dashboard auxiliaries ────────────────────────────────────────────


@router.get("/dashboard/now", summary="Latest tracked app for the user")
def dashboard_now(
    request: Request,
    session: Session = Depends(db_session),
) -> dict[str, object]:
    row = session.execute(
        text(
            "SELECT app_name, timestamp FROM app_usage "
            "WHERE user_id = :user_id "
            "ORDER BY timestamp DESC LIMIT 1"
        ),
        {"user_id": request.state.user_id},
    ).one_or_none()
    if row is None:
        return {"app_name": None, "since_unix": None}
    return {"app_name": row.app_name, "since_unix": int(row.timestamp)}


@router.get("/changelog", summary="What's-new entries")
async def changelog() -> list[dict]:
    return [dict(entry) for entry in CHANGELOG_ENTRIES]


_MONITOR_FRESH_SECONDS = 15 * 60  # one /v1/ingest cycle is 5 min, allow 3×


@router.get("/status", summary="Aggregate monitor status across the user's devices")
def status(
    request: Request,
    session: Session = Depends(db_session),
) -> dict[str, object]:
    """Returns ``monitor_running`` based on whether any paired device has
    posted to ``/v1/ingest`` recently. The agent flushes every 5 min, so
    a 15-min freshness window covers a missed cycle without false alarms.
    """
    row = session.execute(
        text(
            "SELECT MAX(last_sync_at) AS last_sync "
            "FROM devices WHERE user_id = :user_id"
        ),
        {"user_id": request.state.user_id},
    ).one_or_none()

    last_sync = row.last_sync if row and row.last_sync else None
    is_fresh = False
    if last_sync is not None:
        delta = datetime.now(tz=last_sync.tzinfo).timestamp() - last_sync.timestamp()
        is_fresh = delta < _MONITOR_FRESH_SECONDS

    return {
        "monitor_running": is_fresh,
        "last_sync_at": last_sync.isoformat() if last_sync else None,
        "last_poll_at": int(time.time()),
        "permission_denied": False,
    }


# ── Statistics ───────────────────────────────────────────────────────


def _daily_total(session: Session, *, user_id: str, date: str) -> float:
    row = session.execute(
        text(
            f"SELECT COALESCE(SUM(samples), 0) * {float(POLL_INTERVAL)} / 60.0 AS minutes "
            "FROM app_usage WHERE user_id = :user_id AND date = :d"
        ),
        {"user_id": user_id, "d": date},
    ).one()
    return round(float(row[0] or 0), 1)


def _usage_runs(rows) -> tuple[float, float, dict[str, float]]:
    """Longest continuous use, longest gap, and seconds per app.

    Rows are either single polls (``samples == 1``) or per-minute buckets
    starting on the minute. A bucket only says how many polls landed in that
    minute, not when, so the gap after it counts as continuous use as long as
    it fits in the part of the minute the bucket doesn't account for. Single
    polls keep the original rule: a gap over ``SESSION_GAP_THRESHOLD``
    seconds ends the run.
    """
    longest_session = longest_detox = 0.0
    most_used: dict[str, float] = {}
    run_start = covered_until = None
    slack = tail = 0.0
    for row in rows:
        ts = float(row.timestamp)
        samples = int(getattr(row, "samples", 1) or 1)
        span = samples * POLL_INTERVAL
        most_used[row.app_name] = most_used.get(row.app_name, 0.0) + span
        if run_start is None:
            run_start = ts
        else:
            gap = ts - covered_until
            if gap > slack:
                longest_session = max(longest_session, covered_until - run_start + tail)
                longest_detox = max(longest_detox, gap)
                run_start = ts
        if samples > 1:
            end, row_slack, row_tail = ts + span, SESSION_GAP_THRESHOLD + 60 - span, 0.0
        else:
            end, row_slack, row_tail = ts, SESSION_GAP_THRESHOLD, POLL_INTERVAL
        if covered_until is None or end >= covered_until:
            covered_until, slack, tail = end, row_slack, row_tail
    if run_start is not None:
        longest_session = max(longest_session, covered_until - run_start + tail)
    return longest_session, longest_detox, most_used


@router.get("/stats/daily", summary="Daily statistics")
def stats_daily(
    request: Request,
    date: str | None = Query(default=None),
    session: Session = Depends(db_session),
) -> dict[str, object]:
    selected = validate_date(date or user_today(session, user_id=request.state.user_id))
    tz = user_tz(session, user_id=request.state.user_id)

    pickup_rows = session.execute(
        text(
            "SELECT timestamp FROM pickups "
            "WHERE user_id = :user_id AND date = :d ORDER BY timestamp"
        ),
        {"user_id": request.state.user_id, "d": selected},
    ).all()
    pickups = len(pickup_rows)
    first_pickup = (
        datetime.fromtimestamp(pickup_rows[0].timestamp, tz=tz).strftime("%I:%M %p")
        if pickups
        else None
    )
    last_pickup = (
        datetime.fromtimestamp(pickup_rows[-1].timestamp, tz=tz).strftime("%I:%M %p")
        if pickups
        else None
    )

    total_minutes = _daily_total(
        session, user_id=request.state.user_id, date=selected
    )
    checking_every = (
        round(total_minutes / pickups, 0) if pickups and total_minutes else 0
    )

    usage_rows = session.execute(
        text(
            "SELECT timestamp, app_name, samples FROM app_usage "
            "WHERE user_id = :user_id AND date = :d ORDER BY timestamp, app_name"
        ),
        {"user_id": request.state.user_id, "d": selected},
    ).all()
    longest_session, longest_detox, most_used = _usage_runs(usage_rows)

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


@router.get("/stats/weekly", summary="Weekly statistics")
def stats_weekly(
    request: Request,
    week_start: str | None = Query(default=None),
    session: Session = Depends(db_session),
) -> dict[str, object]:
    from datetime import timedelta

    if week_start is None:
        today = user_now(session, user_id=request.state.user_id)
        monday = today - timedelta(days=today.weekday())
        selected = monday.strftime("%Y-%m-%d")
    else:
        selected = validate_date(week_start, "week_start")

    start = datetime.strptime(selected, "%Y-%m-%d")
    days = []
    for i in range(7):
        d = (start + timedelta(days=i)).strftime("%Y-%m-%d")
        days.append(
            {
                "date": d,
                "minutes": _daily_total(
                    session, user_id=request.state.user_id, date=d
                ),
            }
        )
    totals = [d["minutes"] for d in days]
    return {
        "days": days,
        "weekly_total": round(sum(totals), 1),
        "daily_average": round(sum(totals) / len(totals), 1) if totals else 0,
        "shortest_day": round(min(totals), 1) if totals else 0,
        "longest_day": round(max(totals), 1) if totals else 0,
    }


@router.get("/stats/compare", summary="This week against last week")
def stats_compare(
    request: Request,
    end: str | None = Query(default=None),
    session: Session = Depends(db_session),
) -> dict[str, object]:
    from agent import weekly

    end_date = validate_date(end or user_today(session, user_id=request.state.user_id), "end")
    this_start, _end, last_start, last_end = weekly.week_bounds(end_date)
    rows = session.execute(
        text(
            f"SELECT date, app_name, COALESCE(SUM(samples), 0) * {float(POLL_INTERVAL)} / 60.0 AS minutes "
            "FROM app_usage WHERE user_id = :user_id AND date >= :start AND date <= :end "
            "GROUP BY date, app_name"
        ),
        {"user_id": request.state.user_id, "start": last_start, "end": end_date},
    ).all()
    return weekly.build_week_comparison(
        [(r.date, r.app_name, float(r.minutes or 0)) for r in rows],
        this_start=this_start,
        end_date=end_date,
        last_start=last_start,
        last_end=last_end,
    )


# ── Rewards (read) ───────────────────────────────────────────────────


@router.get("/rewards/balance", summary="Current sunlight + starshard balance")
def rewards_balance(
    request: Request,
    session: Session = Depends(db_session),
) -> dict:
    balance = rewards_service.get_balances(session, user_id=request.state.user_id)
    return balance.as_dict()


@router.get("/rewards/awards", summary="Milestone history")
def rewards_awards(
    request: Request,
    session: Session = Depends(db_session),
) -> list[dict]:
    return rewards_service.list_milestones(session, user_id=request.state.user_id)


# ── Market (catalog + inventory) ──────────────────────────────────────


@router.get("/market/catalog", summary="Static market catalog")
async def market_catalog() -> list[dict]:
    return [dict(item) for item in MARKET_CATALOG]


@router.get("/market/inventory", summary="Owned market items")
def market_inventory(
    request: Request,
    session: Session = Depends(db_session),
) -> list[dict]:
    return rewards_service.list_inventory(
        session, user_id=request.state.user_id
    )


@router.post("/market/buy", summary="Spend on a market item")
def market_buy(
    request: Request,
    session: Session = Depends(db_session),
    raw_body: object = Depends(json_body),
) -> dict[str, object]:
    payload = None if raw_body is INVALID_JSON else raw_body
    body = require_json_object(payload)
    item_key = require_text(body, "item_key")
    balance = rewards_service.spend_item(
        session, user_id=request.state.user_id, item_key=item_key
    )
    return {"balance": balance.as_dict()}


@router.post("/market/refund", summary="Refund a previously-bought item")
def market_refund(
    request: Request,
    session: Session = Depends(db_session),
    raw_body: object = Depends(json_body),
) -> dict[str, object]:
    payload = None if raw_body is INVALID_JSON else raw_body
    body = require_json_object(payload)
    inventory_id = require_text(body, "inventory_id")
    balance = rewards_service.refund_inventory(
        session, user_id=request.state.user_id, inventory_id=inventory_id
    )
    return {"balance": balance.as_dict()}


# ── Focus mode + cards (cloud no-ops) ────────────────────────────────


@router.post("/focus-mode/enable", summary="Focus Mode starts on the Mac")
async def focus_mode_enable() -> dict[str, bool]:
    # Enabling needs the Mac's frontmost app (it stays allowed), so it can
    # only start from the menu-bar dashboard on that Mac.
    raise ApiError(
        "Focus Mode starts from the dashboard on your Mac.",
        status_code=409,
    )


@router.post("/focus-mode/disable", summary="Turn off Focus Mode")
def focus_mode_disable(
    request: Request,
    session: Session = Depends(db_session),
) -> dict[str, bool]:
    session.execute(
        text(
            "INSERT INTO settings (user_id, key, value) VALUES (:uid, 'whitelist_mode', '0') "
            "ON CONFLICT (user_id, key) DO UPDATE SET value = EXCLUDED.value"
        ),
        {"uid": request.state.user_id},
    )
    rules_service.bust_for_request(request)
    return {"ok": True}


@router.post("/cards/generate", summary="Card generation not available on cloud")
async def cards_generate() -> dict[str, str]:
    raise ApiError("card generation only runs on the local agent", status_code=501)
