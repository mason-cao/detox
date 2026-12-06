import os

import pytest


@pytest.fixture(autouse=True)
def _temp_db(tmp_path, monkeypatch):
    """Keep /api/status off the real data/screentime.db."""
    from agent import cloud, config, database

    db_path = tmp_path / "screentime.db"
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    monkeypatch.setattr(cloud, "is_paired", lambda: False)
    database.init_db()


def test_status_ignores_unrelated_live_pid(tmp_path, monkeypatch):
    from agent import server

    pid_file = tmp_path / "monitor.pid"
    pid_file.write_text(str(os.getpid()))
    monkeypatch.setattr(server, "PID_FILE", str(pid_file))

    response = server.app.test_client().get("/api/status")

    assert response.status_code == 200
    assert response.get_json()["monitor_running"] is False


def test_status_uses_in_process_monitor_provider(tmp_path, monkeypatch):
    from agent import server

    missing_pid_file = tmp_path / "monitor.pid"
    monkeypatch.setattr(server, "PID_FILE", str(missing_pid_file))

    server.set_monitor_status_provider(lambda: True)
    try:
        response = server.app.test_client().get("/api/status")
    finally:
        server.set_monitor_status_provider(None)

    assert response.status_code == 200
    assert response.get_json()["monitor_running"] is True


def test_policy_docs_are_served_from_configured_docs_dir(tmp_path, monkeypatch):
    from agent import server

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "privacy.md").write_text("# Privacy\n")
    monkeypatch.setattr(server, "DOCS_DIR", str(docs_dir))

    response = server.app.test_client().get("/docs/privacy.md")

    assert response.status_code == 200
    assert response.text == "# Privacy\n"
