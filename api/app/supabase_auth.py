"""Verify Supabase Auth JWTs against the project's JWKS.

The api never speaks to Supabase per request — at most every hour the JWKS
document is fetched once, cached in-memory, and used to verify the user's
JWT locally. We accept whichever asymmetric algorithm the Supabase project
publishes (ES256, EdDSA, or RS256) by reading ``alg`` from the matching
JWK rather than hardcoding one. The signed ``sub`` claim is the user's
UUID, which the rest of the request lifecycle uses to scope row-level
security.
"""

from __future__ import annotations

import threading
import time
from typing import Final

import httpx
import jwt
from fastapi import Request

from .config import Settings
from .errors import ApiError

_JWKS_TTL_SECONDS: Final = 3600
# After a key rotation, tokens arrive signed with a kid we haven't cached.
# Refetch for those, but at most this often so junk kids can't hammer Supabase.
_JWKS_MIN_REFETCH_SECONDS: Final = 60
_ALLOWED_ALGS: Final = ("RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "EdDSA")

_cache_lock = threading.Lock()
_cached_jwks: dict | None = None
_cached_at: float = 0.0


def _fetch_jwks(url: str) -> dict:
    with httpx.Client(timeout=5.0) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.json()


def _get_jwks(url: str, *, refresh: bool = False) -> dict:
    """Cached JWKS. ``refresh`` refetches unless the cache is under a minute old.

    Runs in FastAPI's threadpool (all auth dependencies are sync), so the
    blocking fetch never stalls the event loop.
    """
    global _cached_jwks, _cached_at
    with _cache_lock:
        age = time.time() - _cached_at
        fresh_enough = age < (_JWKS_MIN_REFETCH_SECONDS if refresh else _JWKS_TTL_SECONDS)
        if _cached_jwks and fresh_enough:
            return _cached_jwks
        _cached_jwks = _fetch_jwks(url)
        _cached_at = time.time()
        return _cached_jwks


def _has_kid(jwks: dict, token: str) -> bool:
    try:
        kid = jwt.get_unverified_header(token).get("kid")
    except jwt.PyJWTError:
        return True  # malformed; let decode report it
    return any(jwk.get("kid") == kid for jwk in jwks.get("keys", []))


def expected_issuer(settings: Settings) -> str | None:
    """Supabase signs ``iss`` as ``https://<project>.supabase.co/auth/v1``.

    ``SUPABASE_JWT_ISSUER`` wins; otherwise it's derived from the JWKS URL
    (the keys come from the same auth server), then from ``SUPABASE_URL``.
    """
    if settings.supabase_jwt_issuer:
        return settings.supabase_jwt_issuer.rstrip("/")
    jwks_url = settings.supabase_jwt_jwks_url or ""
    marker = "/auth/v1"
    if marker in jwks_url:
        return jwks_url[: jwks_url.index(marker) + len(marker)]
    if settings.supabase_url:
        return settings.supabase_url.rstrip("/") + marker
    return None


def _reset_cache_for_tests() -> None:
    """Test-only: clear the JWKS cache so monkeypatched fetchers take effect."""
    global _cached_jwks, _cached_at
    with _cache_lock:
        _cached_jwks = None
        _cached_at = 0.0


def _signing_key_and_alg(token: str, jwks: dict):
    """Find the JWK whose ``kid`` matches the token header. Returns (PyJWK, alg).

    PyJWT's ``PyJWK`` wrapper handles RSA / EC / OKP key materials uniformly,
    so we don't have to branch on ``kty`` here. We do read ``alg`` from the
    JWK so ``jwt.decode`` is told the right algorithm; if the JWK omits it,
    we fall back to the token header's ``alg`` (still constrained to the
    asymmetric whitelist below).
    """
    header = jwt.get_unverified_header(token)
    kid = header.get("kid")
    for jwk in jwks.get("keys", []):
        if jwk.get("kid") == kid:
            alg = jwk.get("alg") or header.get("alg")
            if alg not in _ALLOWED_ALGS:
                raise ApiError(f"unsupported alg: {alg}", status_code=401)
            return jwt.PyJWK(jwk).key, alg
    raise ApiError("unknown signing key", status_code=401)


def resolve_supabase_user_id(request: Request) -> str:
    settings: Settings = request.app.state.settings
    if not settings.supabase_jwt_jwks_url:
        raise ApiError("supabase auth not configured", status_code=500)

    header = (request.headers.get("authorization") or "").strip()
    if not header.lower().startswith("bearer "):
        raise ApiError("missing bearer token", status_code=401)
    token = header.split(" ", 1)[1].strip()

    jwks = _get_jwks(settings.supabase_jwt_jwks_url)
    if not _has_kid(jwks, token):
        jwks = _get_jwks(settings.supabase_jwt_jwks_url, refresh=True)
    issuer = expected_issuer(settings)
    try:
        key, alg = _signing_key_and_alg(token, jwks)
        claims = jwt.decode(
            token,
            key=key,
            algorithms=[alg],
            audience=settings.supabase_jwt_audience,
            issuer=issuer,
            options={"require": ["exp", "sub"] + (["iss"] if issuer else [])},
        )
    except jwt.PyJWTError as exc:
        raise ApiError(f"invalid token: {exc}", status_code=401)

    sub = claims.get("sub")
    if not sub:
        raise ApiError("token missing sub claim", status_code=401)
    return sub
