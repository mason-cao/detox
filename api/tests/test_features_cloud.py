"""Cloud side of block schedules, the timezone setting and week comparison."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone


def _user(client) -> dict:
    return {"Authorization": f"Bearer {client.bearer}"}


def _pair(client) -> dict:
    init = client.post("/v1/devices/pair-init", headers=_user(client)).json()
    return client.post("/v1/devices/pair-claim", json={"code": init["code"], "device_name": "Mac"}).json()


def test_scheduled_block_reaches_the_rules_payload(pg_client):
    headers = _user(pg_client)
    resp = pg_client.post(
        "/api/blocks",
        headers=headers,
        json={"app_name": "YouTube", "schedule": {"days": [0, 1, 2, 3, 4], "start": "09:00", "end": "17:00"}},
    )
    assert resp.status_code == 201
    pg_client.post("/api/blocks", headers=headers, json={"app_name": "Reddit"})
    pg_client.post(
        "/api/category-blocks",
        headers=headers,
        json={"category_name": "Games", "schedule": {"days": "56"}},
    )

    claim = _pair(pg_client)
    rules = pg_client.get("/v1/rules", headers={"Authorization": f"Bearer {claim['api_token']}"}).json()
    blocks = {b["app_name"]: b for b in rules["blocks"]}
    assert blocks["YouTube"]["schedule_days"] == "01234"
    assert (blocks["YouTube"]["schedule_start"], blocks["YouTube"]["schedule_end"]) == (540, 1020)
    assert "schedule_days" not in blocks["Reddit"]  # unscheduled rules keep their old shape
    games = next(c for c in rules["category_blocks"] if c["category_name"] == "Games")
    assert games["schedule_days"] == "56" and games["schedule_start"] is None

    listed = pg_client.get("/api/blocks", headers=headers).json()
    assert next(b for b in listed if b["app_name"] == "YouTube")["schedule_end"] == 1020


def test_invalid_schedule_is_rejected(pg_client):
    resp = pg_client.post(
        "/api/blocks",
        headers=_user(pg_client),
        json={"app_name": "YouTube", "schedule": {"days": [9], "start": "09:00", "end": "17:00"}},
    )
    assert resp.status_code == 400


def test_timezone_can_be_pinned_and_unpinned(pg_client):
    headers = _user(pg_client)
    claim = _pair(pg_client)
    device = {"Authorization": f"Bearer {claim['api_token']}"}

    def ingest(tz):
        return pg_client.post(
            "/v1/ingest", headers=device, json={"device_id": claim["device_id"], "tz": tz}
        )

    ingest("America/Los_Angeles")
    settings = pg_client.get("/api/settings", headers=headers).json()
    assert (settings["timezone"], settings["timezone_source"]) == ("America/Los_Angeles", "auto")

    assert pg_client.post("/api/settings", headers=headers, json={"timezone": "Europe/Paris"}).status_code == 200
    ingest("America/Los_Angeles")  # the Mac's report no longer wins
    settings = pg_client.get("/api/settings", headers=headers).json()
    assert (settings["timezone"], settings["timezone_source"]) == ("Europe/Paris", "manual")

    assert pg_client.post("/api/settings", headers=headers, json={"timezone": "auto"}).status_code == 200
    ingest("America/Los_Angeles")
    settings = pg_client.get("/api/settings", headers=headers).json()
    assert (settings["timezone"], settings["timezone_source"]) == ("America/Los_Angeles", "auto")

    assert pg_client.post("/api/settings", headers=headers, json={"timezone": "Mars/Base"}).status_code == 400


def test_settings_reject_unknown_keys_and_validate_bedtime_lock(pg_client):
    headers = _user(pg_client)
    assert pg_client.post("/api/settings", headers=headers, json={"is_admin": "1"}).status_code == 400
    assert pg_client.post("/api/settings", headers=headers, json={"wake_time": "7am"}).status_code == 400
    ok = pg_client.post("/api/settings", headers=headers, json={"bedtime_lock": "on", "wake_time": "06:30"})
    assert ok.status_code == 200
    settings = pg_client.get("/api/settings", headers=headers).json()
    assert (settings["bedtime_lock"], settings["wake_time"]) == ("1", "06:30")


def test_week_comparison(pg_client):
    claim = _pair(pg_client)
    device = {"Authorization": f"Bearer {claim['api_token']}"}
    today = datetime.now(tz=timezone.utc).date()

    def day(offset):
        return (today + timedelta(days=offset)).strftime("%Y-%m-%d")

    base = float(int(time.time() // 60 * 60) - 30 * 86400)
    rows = [
        {"app_name": "Slack", "timestamp": base, "date": day(0), "samples": 30},       # 1 min this week
        {"app_name": "Slack", "timestamp": base + 60, "date": day(-8), "samples": 30},  # 1 min last week
        {"app_name": "Slack", "timestamp": base + 120, "date": day(-9), "samples": 30}, # 1 min last week
    ]
    pg_client.post("/v1/ingest", headers=device, json={"device_id": claim["device_id"], "app_usage": rows})

    body = pg_client.get(f"/api/stats/compare?end={day(0)}", headers=_user(pg_client)).json()
    assert body["this_week"]["total_minutes"] == 1.0
    assert body["last_week"]["total_minutes"] == 2.0
    assert body["change_percent"] == -50
    assert body["apps"] == [
        {"app_name": "Slack", "this_week": 1.0, "last_week": 2.0, "change_minutes": -1.0}
    ]
