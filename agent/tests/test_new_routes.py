"""Local API routes for pause, import, week comparison, schedules and settings."""

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch):
    from agent import cloud, config, database, server

    db_path = tmp_path / "screentime.db"
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    monkeypatch.setattr(cloud, "is_paired", lambda: False)
    monkeypatch.setattr(server, "get_frontmost_app_name", lambda: "YouTube")
    database.init_db()
    server.app.config["TESTING"] = True
    return server.app.test_client()


def test_pause_routes(client):
    assert client.get("/api/pause").get_json()["state"] == "none"
    short = client.post("/api/pause/request", json={"minutes": 15, "reason": "meh"})
    assert short.status_code == 400 and short.get_json()["code"] == "reason_too_short"

    state = client.post("/api/pause/request", json={"minutes": 15, "reason": "watching a lecture"}).get_json()
    assert state["state"] == "waiting"
    early = client.post("/api/pause/start", json={"id": state["id"]})
    assert early.status_code == 409 and early.get_json()["code"] == "still_waiting"

    status = client.get("/api/status").get_json()
    assert status["pause"]["state"] == "waiting"
    assert client.post("/api/pause/end").get_json()["state"] == "none"


def test_scheduled_block_outside_its_hours_needs_no_confirmation(client, monkeypatch):
    from agent import server

    monkeypatch.setattr(server, "schedule_active_now", lambda schedule: schedule is None)
    resp = client.post(
        "/api/blocks",
        json={"app_name": "YouTube", "schedule": {"days": [5, 6]}},
    )
    assert resp.status_code == 201
    blocks = client.get("/api/blocks").get_json()
    assert blocks[0]["schedule_days"] == "56"

    bad = client.post("/api/blocks", json={"app_name": "Reddit", "schedule": {"days": []}})
    assert bad.status_code == 400 and bad.get_json()["code"] == "invalid_schedule"


def test_settings_accept_bedtime_lock_and_wake_time(client):
    assert client.post("/api/settings", json={"bedtime_lock": "on", "wake_time": "06:45"}).status_code == 200
    settings = client.get("/api/settings").get_json()
    assert (settings["bedtime_lock"], settings["wake_time"]) == ("1", "06:45")
    assert client.post("/api/settings", json={"wake_time": "25:00"}).status_code == 400


def test_import_and_compare_routes(client):
    export = client.get("/api/export/full").get_json()
    export["tables"]["app_usage"] = [{"app_name": "Mail", "timestamp": 1_765_000_000.0, "date": "2025-12-06"}]
    resp = client.post("/api/import", json=export)
    assert resp.status_code == 200
    assert resp.get_json()["imported"]["app_usage"] == 1

    bad = client.post("/api/import", json={"tables": {}})
    assert bad.status_code == 400 and bad.get_json()["code"] == "invalid_export"

    compare = client.get("/api/stats/compare?end=2025-12-06").get_json()
    assert compare["this_week"]["total_minutes"] == pytest.approx(0.0, abs=0.1)
    assert client.get("/api/stats/compare?end=nope").status_code == 400
