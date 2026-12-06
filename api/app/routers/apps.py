"""Apps routes — Postgres-backed."""

from __future__ import annotations


from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from ..body import INVALID_JSON, json_body
from ..db import db_session
from ..dependencies import api_request_setup
from ..errors import ApiError
from ..services import apps as apps_service
from ..services.timezones import user_today
from ..validation import (
    require_json_object,
    require_text,
    validate_date,
)

router = APIRouter(
    prefix="/api",
    tags=["apps"],
    dependencies=[Depends(api_request_setup)],
)

_VALID_PERIODS = {"week", "month"}


@router.get("/apps", summary="List tracked apps")
def list_apps(
    request: Request,
    session: Session = Depends(db_session),
) -> list[dict]:
    return apps_service.list_apps(session, user_id=request.state.user_id)


@router.get("/app-suggestions", summary="Suggest app names for autocomplete")
def app_suggestions(
    request: Request,
    session: Session = Depends(db_session),
) -> list[str]:
    return apps_service.app_suggestions(session, user_id=request.state.user_id)


@router.get("/apps/{app_name}", summary="App usage detail")
def app_detail(
    app_name: str,
    request: Request,
    date: str | None = Query(default=None),
    period: str = Query(default="week"),
    session: Session = Depends(db_session),
) -> dict:
    if period not in _VALID_PERIODS:
        raise ApiError("Invalid period. Use week or month")
    selected_date = validate_date(date or user_today(session, user_id=request.state.user_id))
    return apps_service.app_detail(
        session,
        user_id=request.state.user_id,
        app_name=app_name,
        date=selected_date,
        period=period,
    )


@router.get("/categories", summary="List app categories")
def list_categories(
    request: Request,
    session: Session = Depends(db_session),
) -> list[dict]:
    return apps_service.list_categories(session, user_id=request.state.user_id)


@router.post("/categories", summary="Set an app's category")
def set_category(
    request: Request,
    session: Session = Depends(db_session),
    raw_body: object = Depends(json_body),
) -> dict[str, bool]:
    payload = None if raw_body is INVALID_JSON else raw_body
    body = require_json_object(payload)
    app_name = require_text(body, "app_name")
    category = require_text(body, "category")
    apps_service.set_category(
        session,
        user_id=request.state.user_id,
        app_name=app_name,
        category=category,
    )
    return {"ok": True}
