"""Cross-cutting dependencies for ``/api`` routes.

Resolves the auth header onto ``request.state.user_id`` and validates any
date-shaped query parameters before the handler runs. The Postgres-side
rewards rollup happens on ``/v1/ingest`` writes (see services/rewards.py),
so there is no per-request SQLite call here.
"""

from __future__ import annotations

from fastapi import Request

from .auth import resolve_user_id
from .device_auth import looks_like_device_token
from .errors import ApiError
from .validation import validate_date


_DATE_QUERY_FIELDS = ("date", "week_start", "start", "end")


def api_request_setup(request: Request) -> None:
    # Sync on purpose: FastAPI runs it in the threadpool, so a JWKS fetch
    # inside resolve_user_id can't block the event loop.
    # Device tokens live on a Mac and only drive the agent endpoints under
    # /v1 (ingest, rules, heartbeat, balances). They can't read or change
    # account data, and they can't delete the account.
    if looks_like_device_token(request.headers.get("authorization")):
        raise ApiError("device tokens can't call dashboard endpoints", status_code=403)
    user_id = resolve_user_id(request)
    if not user_id:
        raise ApiError("authentication required", status_code=401)
    request.state.user_id = user_id
    for field_name in _DATE_QUERY_FIELDS:
        value = request.query_params.get(field_name)
        if value is not None:
            validate_date(value, field_name)
