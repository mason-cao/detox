"""Device tokens: limited scope, revocation, rules import, timezone, frozen Sunlight."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, text

from api.app.services.timezones import parse_zone


def _user_headers(client) -> dict:
    return {"Authorization": f"Bearer {client.bearer}"}


def _pair(client) -> dict:
    init = client.post("/v1/devices/pair-init", headers=_user_headers(client)).json()
    return client.post(
        "/v1/devices/pair-claim",
        json={"code": init["code"], "device_name": "Test Mac"},
    ).json()


def _device_headers(claim: dict) -> dict:
    return {"Authorization": f"Bearer {claim['api_token']}"}


def _scoped(user_id: str):
    engine = create_engine(os.environ["DETOX_TEST_DATABASE_URL"], future=True)
    conn = engine.connect()
    trans = conn.begin()
    conn.execute(text("SELECT set_config('app.current_user_id', :u, true)"), {"u": user_id})
    return engine, conn, trans


def test_parse_zone_accepts_iana_names_only():
    assert parse_zone("America/Los_Angeles") is not None
    assert parse_zone("Not/AZone") is None
    assert parse_zone(None) is None


def test_device_token_cannot_use_dashboard_or_account_routes(pg_client):
    claim = _pair(pg_client)
    headers = _device_headers(claim)

    assert pg_client.get("/api/dashboard", headers=headers).status_code == 403
    assert pg_client.get("/api/export/full", headers=headers).status_code == 403
    assert pg_client.post(
        "/api/data/delete", headers=headers, json={"confirmation": "DELETE"}
    ).status_code == 403
    assert pg_client.post(
        "/v1/rewards/spend", headers=headers, json={"item_key": "lantern_path"}
    ).status_code == 403

    # The agent endpoints still work.
    assert pg_client.get("/v1/rewards/balances", headers=headers).status_code == 200
    assert pg_client.get("/v1/rules", headers=headers).status_code == 200


def test_revoked_device_token_stops_working(pg_client):
    claim = _pair(pg_client)
    headers = _device_headers(claim)
    assert pg_client.get("/v1/rules", headers=headers).status_code == 200

    resp = pg_client.delete(f"/v1/devices/{claim['device_id']}", headers=_user_headers(pg_client))
    assert resp.status_code == 200

    assert pg_client.get("/v1/rules", headers=headers).status_code == 401
    listed = pg_client.get("/v1/devices", headers=_user_headers(pg_client)).json()
    assert all(d["id"] != claim["device_id"] for d in listed)
    assert pg_client.delete(
        f"/v1/devices/{claim['device_id']}", headers=_user_headers(pg_client)
    ).status_code == 404
    # A device token can't revoke anything.
    other = _pair(pg_client)
    assert pg_client.delete(
        f"/v1/devices/{other['device_id']}", headers=_device_headers(other)
    ).status_code == 403


def test_rules_import_merges_without_overwriting(pg_client):
    user = _user_headers(pg_client)
    pg_client.post("/api/blocks", headers=user, json={"app_name": "YouTube", "daily_limit_minutes": 15})
    pg_client.post("/api/goals", headers=user, json={"type": "daily_total", "target_minutes": 90})
    claim = _pair(pg_client)

    resp = pg_client.post(
        "/v1/rules/import",
        headers=_device_headers(claim),
        json={
            "blocks": [
                {"app_name": "YouTube", "block_type": "blocked", "daily_limit_minutes": None},
                {"app_name": "Reddit", "block_type": "blocked", "daily_limit_minutes": None},
            ],
            "category_blocks": [{"category_name": "Social"}],
            "goals": [
                {"type": "daily_total", "target_minutes": 300},
                {"type": "bedtime", "bedtime_hour": 23, "bedtime_minute": 0},
            ],
            "settings": {"ghost_mode": "1", "whitelist_mode": "1"},
        },
    )
    assert resp.status_code == 200
    assert resp.json()["imported"] == {"blocks": 1, "category_blocks": 1, "goals": 1, "settings": 1}

    rules = pg_client.get("/v1/rules", headers=_device_headers(claim)).json()
    blocks = {b["app_name"]: b["daily_limit_minutes"] for b in rules["blocks"]}
    assert blocks == {"YouTube": 15, "Reddit": None}
    daily = [g for g in rules["goals"] if g["type"] == "daily_total" and g["active"]]
    assert [g["target_minutes"] for g in daily] == [90]
    assert rules["settings"].get("whitelist_mode") is None


def test_ingest_records_agent_timezone(pg_client):
    claim = _pair(pg_client)
    resp = pg_client.post(
        "/v1/ingest",
        headers=_device_headers(claim),
        json={
            "device_id": claim["device_id"],
            "tz": "Pacific/Auckland",
            "sessions": [],
            "app_usage": [],
            "pickups": [],
        },
    )
    assert resp.status_code == 200
    settings = pg_client.get("/api/settings", headers=_user_headers(pg_client)).json()
    assert settings["timezone"] == "Pacific/Auckland"


def test_past_sunlight_is_frozen_when_goals_change(pg_client):
    user_id = pg_client.user_id
    today = datetime.now(tz=timezone.utc).date()
    two_days_ago = (today - timedelta(days=2)).strftime("%Y-%m-%d")
    engine, conn, trans = _scoped(user_id)
    try:
        conn.execute(
            text("INSERT INTO goals (user_id, type, target_minutes, active) VALUES (:u, 'daily_total', 100, 1)"),
            {"u": user_id},
        )
        base = datetime.now(tz=timezone.utc).timestamp()
        for day, samples in ((two_days_ago, 1800), (today.strftime("%Y-%m-%d"), 1)):
            for i in range(samples):  # 1800 samples = 60 minutes
                conn.execute(
                    text("INSERT INTO app_usage (user_id, app_name, timestamp, date) VALUES (:u, 'Slack', :ts, :d)"),
                    {"u": user_id, "ts": base + i, "d": day},
                )
        trans.commit()
    finally:
        conn.close()
        engine.dispose()

    headers = _user_headers(pg_client)
    first = pg_client.get("/v1/rewards/balances", headers=headers).json()
    # 2 days ago: 100 - 60 = 40; yesterday: 100; today: 100 minus one 2 s sample → 99.
    assert first["sunlight"] == 40 + 100 + 99

    pg_client.post("/api/goals", headers=headers, json={"type": "daily_total", "target_minutes": 1000})
    raised = pg_client.get("/v1/rewards/balances", headers=headers).json()
    assert raised["sunlight"] == 40 + 100 + 120
