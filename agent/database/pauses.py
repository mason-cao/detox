"""Pauses: unlocking blocks for a while, with a reason and a growing wait."""

import time
from datetime import datetime
from agent.config import (
    PAUSE_BASE_WAIT_SECONDS,
    PAUSE_MAX_WAIT_SECONDS,
    PAUSE_MINUTE_CHOICES,
    PAUSE_READY_WINDOW_SECONDS,
    PAUSE_REASON_MIN_CHARS,
)

from .core import get_db


# ── Pauses (unlock with friction) ────────────────────────────────────────


class PauseError(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.message = message
        self.code = code


def _local_day_start(ts):
    day = datetime.fromtimestamp(ts).replace(hour=0, minute=0, second=0, microsecond=0)
    return day.timestamp()


def _pause_active(conn, now_ts):
    row = conn.execute(
        """SELECT 1 FROM pauses
           WHERE started_at IS NOT NULL AND cancelled_at IS NULL
             AND started_at <= ? AND ends_at > ?
           LIMIT 1""",
        (now_ts, now_ts),
    ).fetchone()
    return row is not None


def _pause_wait_seconds(conn, now_ts):
    started_today = conn.execute(
        "SELECT COUNT(*) AS n FROM pauses WHERE started_at >= ?",
        (_local_day_start(now_ts),),
    ).fetchone()["n"]
    return min(PAUSE_BASE_WAIT_SECONDS * (2 ** started_today), PAUSE_MAX_WAIT_SECONDS)


def get_pause_state(now_ts=None):
    """Where the pause flow stands: none, waiting, ready, or active."""
    now_ts = time.time() if now_ts is None else now_ts
    with get_db() as conn:
        active = conn.execute(
            """SELECT * FROM pauses
               WHERE started_at IS NOT NULL AND cancelled_at IS NULL AND ends_at > ?
               ORDER BY id DESC LIMIT 1""",
            (now_ts,),
        ).fetchone()
        if active:
            return {
                "state": "active",
                "id": active["id"],
                "ends_at": active["ends_at"],
                "minutes": active["minutes"],
                "reason": active["reason"],
            }
        pending = conn.execute(
            """SELECT * FROM pauses
               WHERE started_at IS NULL AND cancelled_at IS NULL AND ready_at + ? > ?
               ORDER BY id DESC LIMIT 1""",
            (PAUSE_READY_WINDOW_SECONDS, now_ts),
        ).fetchone()
        next_wait = _pause_wait_seconds(conn, now_ts)
        started_today = conn.execute(
            "SELECT COUNT(*) AS n FROM pauses WHERE started_at >= ?",
            (_local_day_start(now_ts),),
        ).fetchone()["n"]
    base = {
        "next_wait_seconds": next_wait,
        "pauses_today": started_today,
        "minute_choices": list(PAUSE_MINUTE_CHOICES),
        "reason_min_chars": PAUSE_REASON_MIN_CHARS,
    }
    if pending:
        return {
            **base,
            "state": "ready" if now_ts >= pending["ready_at"] else "waiting",
            "id": pending["id"],
            "ready_at": pending["ready_at"],
            "expires_at": pending["ready_at"] + PAUSE_READY_WINDOW_SECONDS,
            "minutes": pending["minutes"],
            "reason": pending["reason"],
        }
    return {**base, "state": "none"}


def request_pause(minutes, reason, now_ts=None):
    """Ask to pause blocking. It can only start after the wait."""
    now_ts = time.time() if now_ts is None else now_ts
    if minutes not in PAUSE_MINUTE_CHOICES:
        raise PauseError(
            "Choose " + ", ".join(str(m) for m in PAUSE_MINUTE_CHOICES) + " minutes.",
            "invalid_minutes",
        )
    reason = (reason or "").strip()
    if len(reason) < PAUSE_REASON_MIN_CHARS:
        raise PauseError(
            f"Say why in at least {PAUSE_REASON_MIN_CHARS} characters.", "reason_too_short"
        )
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if _pause_active(conn, now_ts):
            raise PauseError("Blocking is already paused.", "already_paused")
        conn.execute(
            "UPDATE pauses SET cancelled_at = ? WHERE started_at IS NULL AND cancelled_at IS NULL",
            (now_ts,),
        )
        wait = _pause_wait_seconds(conn, now_ts)
        conn.execute(
            "INSERT INTO pauses (requested_at, ready_at, minutes, reason) VALUES (?, ?, ?, ?)",
            (now_ts, now_ts + wait, minutes, reason[:280]),
        )
    return get_pause_state(now_ts)


def start_pause(pause_id, now_ts=None):
    now_ts = time.time() if now_ts is None else now_ts
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM pauses WHERE id = ? AND started_at IS NULL AND cancelled_at IS NULL",
            (pause_id,),
        ).fetchone()
        if not row:
            raise PauseError("That pause request is gone. Start again.", "not_found")
        if now_ts < row["ready_at"]:
            raise PauseError("Not yet. Finish the wait first.", "still_waiting")
        if now_ts > row["ready_at"] + PAUSE_READY_WINDOW_SECONDS:
            raise PauseError("That request expired. Start again.", "expired")
        conn.execute(
            "UPDATE pauses SET started_at = ?, ends_at = ? WHERE id = ?",
            (now_ts, now_ts + row["minutes"] * 60, pause_id),
        )
    return get_pause_state(now_ts)


def end_pause(now_ts=None):
    """Resume blocking now (no friction), or drop a pending request."""
    now_ts = time.time() if now_ts is None else now_ts
    with get_db() as conn:
        conn.execute(
            "UPDATE pauses SET ends_at = ? WHERE started_at IS NOT NULL AND cancelled_at IS NULL AND ends_at > ?",
            (now_ts, now_ts),
        )
        conn.execute(
            "UPDATE pauses SET cancelled_at = ? WHERE started_at IS NULL AND cancelled_at IS NULL",
            (now_ts,),
        )
    return get_pause_state(now_ts)
