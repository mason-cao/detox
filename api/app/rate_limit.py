"""Fixed-window rate limits backed by Redis.

Best-effort like the rest of the Redis helpers: when Redis is unreachable
the limit is skipped rather than taking the endpoint down.
"""

from __future__ import annotations

import time

from fastapi import Request

from .errors import ApiError
from .redis_client import get_redis, incr_with_expiry


def client_ip(request: Request) -> str:
    """The caller's address as seen by the nearest proxy.

    Railway's edge appends the connecting address to ``X-Forwarded-For``, so
    the last entry is the one a client can't forge; anything before it is
    whatever the client sent.
    """
    forwarded = request.headers.get("x-forwarded-for") or ""
    hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
    if hops:
        return hops[-1]
    return request.client.host if request.client else "unknown"


def enforce(
    request: Request,
    *,
    scope: str,
    ident: str,
    limit: int,
    window_seconds: int = 60,
) -> None:
    if limit <= 0:
        return
    client = get_redis(request.app)
    if client is None:
        return
    bucket = int(time.time()) // window_seconds
    count = incr_with_expiry(
        client,
        f"rl:{scope}:{ident}:{bucket}",
        expiry_seconds=window_seconds + 10,
    )
    if count is not None and count > limit:
        raise ApiError("too many requests, try again shortly", status_code=429)


def limit_pair_claims(request: Request) -> None:
    """FastAPI dependency for ``/v1/devices/pair-claim``.

    A pairing code is 6 characters from a 31-letter alphabet and lives for
    5 minutes, so a per-address limit (plus a global ceiling against
    guessing from many addresses) makes brute force hopeless.
    """
    settings = request.app.state.settings
    enforce(
        request,
        scope="pair-claim",
        ident=client_ip(request),
        limit=settings.pair_claim_rate_limit_per_minute,
    )
    enforce(
        request,
        scope="pair-claim",
        ident="all",
        limit=settings.pair_claim_global_limit_per_minute,
    )
