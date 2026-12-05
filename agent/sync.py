"""Ship locally recorded rows to the cloud's ``POST /v1/ingest`` endpoint.

Rows are read straight from ``sessions`` / ``app_usage`` / ``pickups``
above a per-kind watermark (see ``agent.database``), sent in batches, and
the watermarks only move after the api accepts a batch. The api's inserts
are idempotent, so replaying after a crash or a partial failure is safe.

A batch the api rejects as malformed (400/413/422) is split in half and
retried until the offending row is isolated and skipped, so one bad row
can no longer stall sync forever. Auth failures stop the flush and ask the
user to re-pair.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Callable

from agent import cloud
from agent import database as db
from agent import privacy
from agent.config import (
    CLOUD_INGEST_BATCH_ROWS,
    CLOUD_MAX_BATCHES_PER_FLUSH,
    CLOUD_PUSH_INTERVAL_SECONDS,
)

_POISON_STATUSES = {400, 413, 422}
_AUTH_STATUSES = {401, 403}
_PAYLOAD_KEYS = {
    "session": "sessions",
    "app_usage": "app_usage",
    "pickup": "pickups",
}


class _AuthRejected(Exception):
    pass


def device_id():
    """The device id the cloud knows this Mac by.

    That's the ``device_id`` claim in the device JWT; the local sync_state
    uuid is only a fallback for an unpaired install.
    """
    token_device = cloud.token_device_id()
    if token_device:
        return token_device
    with db.get_db() as conn:
        row = conn.execute(
            "SELECT value FROM sync_state WHERE key = 'device_id'"
        ).fetchone()
        return row["value"] if row else ""


def pending_count():
    if not cloud.is_paired():
        return 0
    return db.unsynced_count()


def local_timezone() -> str | None:
    """IANA name of the Mac's timezone (e.g. ``America/Los_Angeles``)."""
    try:
        target = os.path.realpath("/etc/localtime")
    except OSError:
        return None
    marker = "zoneinfo/"
    if marker not in target:
        return None
    return target.split(marker, 1)[1] or None


def _set_state(conn, key: str, value: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO sync_state (key, value) VALUES (?, ?)",
        (key, value),
    )


def _record_status(status: str, last_error: str | None = None) -> None:
    with db.get_db() as conn:
        _set_state(conn, "last_push_status", status)
        if status == "ok":
            _set_state(conn, "last_push_success_at", str(time.time()))
            _set_state(conn, "last_push_error", "")
        elif last_error is not None:
            _set_state(conn, "last_push_error", last_error)


def _row_payload(kind: str, row: dict, ghost_salt: str | None) -> dict:
    payload = {key: value for key, value in row.items() if key != "id"}
    if ghost_salt is not None and isinstance(payload.get("app_name"), str):
        payload["app_name"] = privacy.hash_app_name(payload["app_name"], ghost_salt)
    return payload


def _next_batch(marks: dict, batch_size: int):
    """Up to ``batch_size`` (kind, id, payload) tuples above the watermarks."""
    ghost_salt = privacy.get_or_create_salt() if privacy.is_enabled() else None
    batch = []
    for kind in db.SYNC_KINDS:
        room = batch_size - len(batch)
        if room <= 0:
            break
        for row in db.unsynced_rows(kind, marks[kind], room):
            batch.append((kind, int(row["id"]), _row_payload(kind, row, ghost_salt)))
    return batch


def _body(device: str, rows) -> dict:
    body = {
        "device_id": device,
        "sessions": [],
        "app_usage": [],
        "pickups": [],
    }
    tz = local_timezone()
    if tz:
        body["tz"] = tz
    for kind, _row_id, payload in rows:
        body[_PAYLOAD_KEYS[kind]].append(payload)
    return body


def _send(device: str, rows) -> tuple[int, int]:
    """Post ``rows``; returns (accepted, skipped). Raises on non-poison errors."""
    try:
        resp = cloud.post_json("/v1/ingest", _body(device, rows))
    except cloud.HTTPError as exc:
        if exc.status_code in _AUTH_STATUSES:
            raise _AuthRejected(str(exc)) from exc
        if exc.status_code not in _POISON_STATUSES:
            raise
        if len(rows) == 1:
            kind, row_id, _payload = rows[0]
            print(f"[Sync] Skipping {kind} row {row_id} rejected by the api: {exc}")
            return 0, 1
        mid = len(rows) // 2
        left = _send(device, rows[:mid])
        right = _send(device, rows[mid:])
        return left[0] + right[0], left[1] + right[1]

    accepted = resp.get("accepted") if isinstance(resp, dict) else None
    if isinstance(accepted, dict):
        return sum(int(v or 0) for v in accepted.values()), 0
    return len(rows), 0


def flush(
    batch_size: int = CLOUD_INGEST_BATCH_ROWS,
    max_batches: int = CLOUD_MAX_BATCHES_PER_FLUSH,
) -> dict:
    """Ship pending rows, up to ``max_batches`` batches. Returns a status dict."""
    if not cloud.is_paired():
        return {"posted": 0, "pending": 0, "status": "unpaired"}

    device = device_id()
    marks = db.get_sync_watermarks()
    posted = 0
    skipped = 0
    sent_any = False

    for _ in range(max_batches):
        batch = _next_batch(marks, batch_size)
        if not batch:
            break
        try:
            accepted, dropped = _send(device, batch)
        except _AuthRejected as exc:
            message = f"{exc} (re-pair this Mac)"
            _record_status("auth_error", last_error=message)
            return {
                "posted": posted,
                "pending": db.unsynced_count(marks),
                "status": "auth_error",
                "last_error": message,
            }
        except cloud.HTTPError as exc:
            _record_status("error", last_error=str(exc))
            return {
                "posted": posted,
                "pending": db.unsynced_count(marks),
                "status": "error",
                "last_error": str(exc),
            }

        for kind, row_id, _payload in batch:
            if row_id > marks[kind]:
                marks[kind] = row_id
        db.set_sync_watermarks(marks)
        posted += accepted
        skipped += dropped
        sent_any = True

    _record_status("ok")
    result = {
        "posted": posted,
        "pending": db.unsynced_count(marks),
        "status": "ok" if sent_any else "idle",
    }
    if skipped:
        result["skipped"] = skipped
    return result


class SyncPusher:
    """Background thread that calls ``flush`` on a fixed cadence."""

    def __init__(
        self,
        *,
        interval_seconds: float = CLOUD_PUSH_INTERVAL_SECONDS,
        on_result: Callable[[dict], None] | None = None,
    ):
        self._interval = float(interval_seconds)
        self._on_result = on_result
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="detox-sync-pusher"
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                result = flush()
            except Exception as exc:  # pragma: no cover - defensive
                result = {"status": "error", "last_error": str(exc)}
            if self._on_result:
                try:
                    self._on_result(result)
                except Exception:
                    pass
            self._stop.wait(self._interval)


def last_push_status() -> dict:
    """Snapshot of the most recent flush, for the menubar."""
    with db.get_db() as conn:
        rows = conn.execute(
            "SELECT key, value FROM sync_state "
            "WHERE key IN ('last_push_status','last_push_success_at','last_push_error')"
        ).fetchall()
    state = {row["key"]: row["value"] for row in rows}
    return {
        "status": state.get("last_push_status") or "idle",
        "last_success_at": state.get("last_push_success_at"),
        "last_error": state.get("last_push_error") or "",
        "pending": pending_count(),
    }
