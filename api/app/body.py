"""Request-body dependency so route handlers can be plain ``def``.

FastAPI runs ``def`` handlers in its threadpool, which is what we want: the
SQLAlchemy client is blocking, and inside an ``async def`` every query would
stall the event loop. Reading the body is the only async step, so it lives
here as an async dependency.
"""

from __future__ import annotations

from fastapi import Request

INVALID_JSON = object()


async def json_body(request: Request) -> object:
    """The parsed JSON body, or ``INVALID_JSON`` if it's missing or malformed."""
    try:
        return await request.json()
    except ValueError:
        return INVALID_JSON
