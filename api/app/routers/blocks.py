"""Blocks + category-blocks routes — Postgres-backed."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from agent import schedules

from ..body import INVALID_JSON, json_body
from ..db import db_session
from ..dependencies import api_request_setup
from ..errors import ApiError
from ..services import blocks as blocks_service
from ..services import rules as rules_service
from ..validation import (
    optional_positive_int,
    require_json_object,
    require_text,
)

router = APIRouter(
    prefix="/api",
    tags=["blocks"],
    dependencies=[Depends(api_request_setup)],
)

_BLOCK_TYPES = {"blocked", "whitelisted"}


@router.get("/blocks", summary="List active app blocks")
def list_blocks(
    request: Request,
    session: Session = Depends(db_session),
) -> list[dict]:
    return blocks_service.list_blocks(session, user_id=request.state.user_id)


def _schedule(body: dict) -> tuple:
    try:
        return schedules.normalize(body.get("schedule"))
    except schedules.ScheduleError as exc:
        raise ApiError(str(exc)) from None


@router.post("/blocks", status_code=201, summary="Add or update an app block")
def add_block(
    request: Request,
    session: Session = Depends(db_session),
    raw_body: object = Depends(json_body),
) -> dict[str, bool]:
    payload = None if raw_body is INVALID_JSON else raw_body
    body = require_json_object(payload)

    app_name = require_text(body, "app_name")
    block_type = body.get("block_type", "blocked")
    if block_type not in _BLOCK_TYPES:
        raise ApiError("Invalid block_type")
    daily_limit_minutes = optional_positive_int(body, "daily_limit_minutes")
    schedule = _schedule(body) if block_type == "blocked" else (None, None, None)

    blocks_service.add_block(
        session,
        user_id=request.state.user_id,
        app_name=app_name,
        block_type=block_type,
        daily_limit_minutes=daily_limit_minutes,
        schedule=schedule,
    )
    rules_service.bust_for_request(request)
    return {"ok": True}


@router.delete("/blocks/{app_name}", summary="Remove an app block")
def remove_block(
    app_name: str,
    request: Request,
    session: Session = Depends(db_session),
) -> dict[str, bool]:
    blocks_service.remove_block(
        session, user_id=request.state.user_id, app_name=app_name
    )
    rules_service.bust_for_request(request)
    return {"ok": True}


@router.get("/category-blocks", summary="List active category blocks")
def list_category_blocks(
    request: Request,
    session: Session = Depends(db_session),
) -> list[dict]:
    return blocks_service.list_category_blocks(session, user_id=request.state.user_id)


@router.post("/category-blocks", status_code=201, summary="Add a category block")
def add_category_block(
    request: Request,
    session: Session = Depends(db_session),
    raw_body: object = Depends(json_body),
) -> dict[str, bool]:
    payload = None if raw_body is INVALID_JSON else raw_body
    body = require_json_object(payload)
    category_name = require_text(body, "category_name")
    blocks_service.add_category_block(
        session,
        user_id=request.state.user_id,
        category_name=category_name,
        schedule=_schedule(body),
    )
    rules_service.bust_for_request(request)
    return {"ok": True}


@router.delete(
    "/category-blocks/{category_name}",
    summary="Remove a category block",
)
def remove_category_block(
    category_name: str,
    request: Request,
    session: Session = Depends(db_session),
) -> dict[str, bool]:
    blocks_service.remove_category_block(
        session,
        user_id=request.state.user_id,
        category_name=category_name,
    )
    rules_service.bust_for_request(request)
    return {"ok": True}
