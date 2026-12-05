"""Local dashboard API guards: origin checks, settings allowlist, rule confirmations."""

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch):
    from agent import cloud, config, database, server

    db_path = tmp_path / "screentime.db"
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    monkeypatch.setattr(cloud, "is_paired", lambda: False)
    monkeypatch.setattr(server, "get_frontmost_app_name", lambda: "Google Chrome")
    database.init_db()
    server.app.config["TESTING"] = True
    return server.app.test_client()


def test_foreign_host_header_is_rejected(client):
    response = client.get("/api/settings", headers={"Host": "attacker.example:5050"})
    assert response.status_code == 403


def test_cross_origin_writes_are_rejected(client):
    response = client.post(
        "/api/focus-mode/enable",
        headers={"Origin": "https://attacker.example"},
    )
    assert response.status_code == 403

    response = client.post("/api/focus-mode/disable", headers={"Origin": "http://localhost:5050"})
    assert response.status_code == 200


def test_settings_hide_internal_keys_and_reject_unknown(client):
    from agent import database

    database.set_setting("ghost_mode_salt", "secret")

    assert "ghost_mode_salt" not in client.get("/api/settings").get_json()
    response = client.post("/api/settings", json={"ghost_mode_salt": "x"})
    assert response.status_code == 400
    assert database.get_setting("ghost_mode_salt") == "secret"


def test_protected_app_block_is_refused(client):
    response = client.post("/api/blocks", json={"app_name": "Terminal"})
    assert response.status_code == 400
    assert response.get_json()["code"] == "protected_app"


def test_blocking_the_app_in_use_needs_confirmation(client):
    response = client.post("/api/blocks", json={"app_name": "Google Chrome"})
    assert response.status_code == 409
    assert response.get_json()["code"] == "confirm_required"

    response = client.post("/api/blocks", json={"app_name": "Google Chrome", "confirm": True})
    assert response.status_code == 201


def test_category_block_that_closes_current_app_needs_confirmation(client):
    response = client.post("/api/category-blocks", json={"category_name": "Productivity"})
    assert response.status_code == 409
    assert response.get_json()["code"] == "confirm_required"

    assert client.post("/api/category-blocks", json={"category_name": "Social"}).status_code == 201


def test_rule_writes_return_cloud_managed_when_paired(client, monkeypatch):
    from agent import cloud, database

    monkeypatch.setattr(cloud, "is_paired", lambda: True)
    with database.get_db() as conn:
        conn.execute("INSERT INTO sync_state (key, value) VALUES ('rules_pulled_at', '1')")

    response = client.post("/api/goals", json={"type": "daily_total", "target_minutes": 60})
    assert response.status_code == 409
    assert response.get_json()["code"] == "cloud_managed"
    assert client.get("/api/status").get_json()["rules_source"] == "cloud"
