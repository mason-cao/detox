"""Idempotent ingest of agent-batched sessions / app_usage / pickups.

Each row is inserted with ``ON CONFLICT DO NOTHING`` against the partial
unique indexes added in migration 0003. A replayed batch therefore returns
the same accepted counts as the original — the agent doesn't need to track
acks at the row level, just "did the request succeed".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..errors import ApiError


@dataclass(frozen=True)
class IngestCounts:
    sessions: int = 0
    app_usage: int = 0
    pickups: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "sessions": self.sessions,
            "app_usage": self.app_usage,
            "pickups": self.pickups,
        }


def _date_for(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d")


def _date_from_row(row: dict, timestamp_key: str) -> str:
    value = row.get("date")
    if value is None:
        return _date_for(_require_float(row, timestamp_key))
    if not isinstance(value, str):
        raise ApiError("row has invalid 'date'", status_code=400)
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ApiError("row has invalid 'date'", status_code=400)
    return value


def _require_str(row: dict, key: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value:
        raise ApiError(f"row missing {key!r}", status_code=400)
    return value


def _require_float(row: dict, key: str) -> float:
    value = row.get(key)
    if not isinstance(value, (int, float)):
        raise ApiError(f"row missing numeric {key!r}", status_code=400)
    return float(value)


MAX_SAMPLES_PER_ROW = 120  # a minute is 30 polls; leave room for clock drift


def _require_samples(row: dict) -> int:
    value = row.get("samples", 1)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiError("row has invalid 'samples'", status_code=400)
    if not 1 <= value <= MAX_SAMPLES_PER_ROW:
        raise ApiError("row has invalid 'samples'", status_code=400)
    return value


# One statement per kind: rows go in as parallel arrays through unnest(),
# so a 500-row batch is one round trip instead of 500.


def insert_sessions(
    session: Session,
    *,
    user_id: str,
    device_id: str,
    rows: list[dict],
) -> int:
    if not rows:
        return 0
    names, starts, ends, durations, dates = [], [], [], [], []
    for row in rows:
        start_time = _require_float(row, "start_time")
        end_time = _require_float(row, "end_time")
        names.append(_require_str(row, "app_name"))
        starts.append(start_time)
        ends.append(end_time)
        durations.append(max(end_time - start_time, 0.0))
        dates.append(_date_from_row(row, "start_time"))
    result = session.execute(
        text(
            """
            INSERT INTO sessions
                (user_id, device_id, app_name, start_time, end_time,
                 duration_seconds, date)
            SELECT CAST(:user_id AS uuid), CAST(:device_id AS uuid),
                   t.app_name, t.start_time, t.end_time, t.duration, t.date
            FROM unnest(
                CAST(:names AS text[]),
                CAST(:starts AS double precision[]),
                CAST(:ends AS double precision[]),
                CAST(:durations AS double precision[]),
                CAST(:dates AS text[])
            ) AS t(app_name, start_time, end_time, duration, date)
            ON CONFLICT (user_id, device_id, start_time, app_name)
                WHERE device_id IS NOT NULL
            DO NOTHING
            """
        ),
        {
            "user_id": user_id,
            "device_id": device_id,
            "names": names,
            "starts": starts,
            "ends": ends,
            "durations": durations,
            "dates": dates,
        },
    )
    return result.rowcount or 0


def insert_app_usage(
    session: Session,
    *,
    user_id: str,
    device_id: str,
    rows: list[dict],
) -> int:
    """Insert polls or per-minute buckets.

    A bucket is (app, minute start, number of polls). The agent sends each
    finished minute once, but a retried batch may resend it, so a conflict
    replaces the count rather than adding to it.
    """
    if not rows:
        return 0
    by_key: dict[tuple[float, str], tuple[str, int]] = {}
    for row in rows:
        key = (_require_float(row, "timestamp"), _require_str(row, "app_name"))
        by_key[key] = (_date_from_row(row, "timestamp"), _require_samples(row))
    result = session.execute(
        text(
            """
            INSERT INTO app_usage
                (user_id, device_id, app_name, timestamp, date, samples)
            SELECT CAST(:user_id AS uuid), CAST(:device_id AS uuid),
                   t.app_name, t.ts, t.date, t.samples
            FROM unnest(
                CAST(:names AS text[]),
                CAST(:tss AS double precision[]),
                CAST(:dates AS text[]),
                CAST(:samples AS integer[])
            ) AS t(app_name, ts, date, samples)
            ON CONFLICT (user_id, device_id, timestamp, app_name)
                WHERE device_id IS NOT NULL
            DO UPDATE SET samples = EXCLUDED.samples
                WHERE app_usage.samples IS DISTINCT FROM EXCLUDED.samples
            """
        ),
        {
            "user_id": user_id,
            "device_id": device_id,
            "names": [name for (_ts, name) in by_key],
            "tss": [ts for (ts, _name) in by_key],
            "dates": [value[0] for value in by_key.values()],
            "samples": [value[1] for value in by_key.values()],
        },
    )
    return result.rowcount or 0


def insert_pickups(
    session: Session,
    *,
    user_id: str,
    device_id: str,
    rows: list[dict],
) -> int:
    if not rows:
        return 0
    tss, dates = [], []
    for row in rows:
        tss.append(_require_float(row, "timestamp"))
        dates.append(_date_from_row(row, "timestamp"))
    result = session.execute(
        text(
            """
            INSERT INTO pickups (user_id, device_id, timestamp, date)
            SELECT CAST(:user_id AS uuid), CAST(:device_id AS uuid), t.ts, t.date
            FROM unnest(
                CAST(:tss AS double precision[]),
                CAST(:dates AS text[])
            ) AS t(ts, date)
            ON CONFLICT (user_id, device_id, timestamp)
                WHERE device_id IS NOT NULL
            DO NOTHING
            """
        ),
        {"user_id": user_id, "device_id": device_id, "tss": tss, "dates": dates},
    )
    return result.rowcount or 0


def ingest_batch(
    session: Session,
    *,
    user_id: str,
    device_id: str,
    sessions: list[dict],
    app_usage: list[dict],
    pickups: list[dict],
) -> IngestCounts:
    counts = IngestCounts(
        sessions=insert_sessions(
            session, user_id=user_id, device_id=device_id, rows=sessions
        ),
        app_usage=insert_app_usage(
            session, user_id=user_id, device_id=device_id, rows=app_usage
        ),
        pickups=insert_pickups(
            session, user_id=user_id, device_id=device_id, rows=pickups
        ),
    )
    # Touch last_sync_at so the dashboard's "monitor online" check has a
    # fresh signal — the agent's sync.flush is the canonical heartbeat.
    session.execute(
        text(
            "UPDATE devices SET last_sync_at = now() "
            "WHERE id = :id AND user_id = :user_id"
        ),
        {"id": device_id, "user_id": user_id},
    )
    return counts
