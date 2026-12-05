"""Watermark-based sync: no outbox growth, resumable, poison-row tolerant."""

import sqlite3
import uuid


def _use_temp_db(tmp_path, monkeypatch, *, paired=False):
    from agent import cloud, config, database

    db_path = tmp_path / "screentime.db"
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    monkeypatch.setattr(cloud, "is_paired", lambda: paired)
    monkeypatch.setattr(cloud, "token_device_id", lambda: "server-device-id" if paired else None)
    return database


class _Cloud:
    def __init__(self, reject=None, error=None):
        self.calls = []
        self.reject = reject
        self.error = error

    def post_json(self, path, body):
        from agent import cloud

        self.calls.append((path, body))
        if self.error:
            raise self.error
        if self.reject and any(row.get("app_name") == self.reject for row in body["app_usage"]):
            raise cloud.HTTPError("400: row missing 'app_name'", status_code=400)
        return {
            "accepted": {
                "sessions": len(body["sessions"]),
                "app_usage": len(body["app_usage"]),
                "pickups": len(body["pickups"]),
            }
        }


def _patch_post(monkeypatch, stub):
    from agent import cloud

    monkeypatch.setattr(cloud, "post_json", stub.post_json)


def test_init_db_creates_stable_device_id(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)

    database.init_db()
    with database.get_db() as conn:
        first = conn.execute("SELECT value FROM sync_state WHERE key = 'device_id'").fetchone()["value"]
    database.init_db()
    with database.get_db() as conn:
        second = conn.execute("SELECT value FROM sync_state WHERE key = 'device_id'").fetchone()["value"]

    assert uuid.UUID(first).version == 4
    assert second == first


def test_recording_does_not_grow_an_outbox(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    database.init_db()
    for i in range(10):
        database.record_usage("Slack", 1_714_492_800.0 + i)

    with database.get_db() as conn:
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "sync_queue" not in tables
    assert database.get_sync_watermarks() == {"session": 0, "app_usage": 0, "pickup": 0}
    assert len(database.unsynced_rows("app_usage", 0, 100)) == 10


def _seed_legacy_queue(db_path, usage_rows, queued_ids):
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE app_usage (id INTEGER PRIMARY KEY AUTOINCREMENT, app_name TEXT NOT NULL,
                                timestamp REAL NOT NULL, date TEXT NOT NULL);
        CREATE TABLE sync_queue (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
                                 row_id INTEGER NOT NULL, payload_json TEXT NOT NULL,
                                 queued_at REAL NOT NULL, UNIQUE (kind, row_id));
        """
    )
    for i in range(usage_rows):
        conn.execute("INSERT INTO app_usage (app_name, timestamp, date) VALUES ('Slack', ?, '2026-05-01')", (i,))
    for row_id in queued_ids:
        conn.execute("INSERT INTO sync_queue (kind, row_id, payload_json, queued_at) VALUES ('app_usage', ?, '{}', 0)", (row_id,))
    conn.commit()
    conn.close()


def test_legacy_queue_unpaired_starts_from_zero_and_is_dropped(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=False)
    _seed_legacy_queue(database.DB_PATH, usage_rows=5, queued_ids=[3, 4, 5])

    database.init_db()

    with database.get_db() as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'sync_queue'").fetchone() is None
    assert database.get_sync_watermarks()["app_usage"] == 0


def test_legacy_queue_paired_resumes_from_oldest_queued_row(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    _seed_legacy_queue(database.DB_PATH, usage_rows=5, queued_ids=[3, 4, 5])

    database.init_db()

    marks = database.get_sync_watermarks()
    assert marks["app_usage"] == 2
    assert marks["session"] == 0  # no sessions recorded yet


def test_unpaired_flush_sends_nothing(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=False)
    database.init_db()
    database.record_pickup(1_714_493_000.0)
    stub = _Cloud()
    _patch_post(monkeypatch, stub)

    from agent import sync

    assert sync.flush() == {"posted": 0, "pending": 0, "status": "unpaired"}
    assert stub.calls == []


def test_flush_uses_token_device_id_and_advances_watermarks(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    database.init_db()
    database.record_usage("Slack", 1_714_492_800.0)
    database.record_session("Code", 1_714_492_900.0, 1_714_492_960.0)
    database.record_pickup(1_714_493_000.0)
    stub = _Cloud()
    _patch_post(monkeypatch, stub)

    from agent import sync

    result = sync.flush()

    assert result["status"] == "ok"
    assert result["posted"] == 3
    assert result["pending"] == 0
    path, body = stub.calls[0]
    assert path == "/v1/ingest"
    assert body["device_id"] == "server-device-id"
    assert body["app_usage"][0]["app_name"] == "Slack"
    assert "id" not in body["app_usage"][0]
    assert database.get_sync_watermarks() == {"session": 1, "app_usage": 1, "pickup": 1}
    assert sync.flush()["status"] == "idle"
    assert len(stub.calls) == 1


def test_flush_drains_backlog_in_several_batches(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    database.init_db()
    for i in range(35):
        database.record_usage("Slack", 1_714_492_800.0 + i)
    stub = _Cloud()
    _patch_post(monkeypatch, stub)

    from agent import sync

    result = sync.flush(batch_size=10, max_batches=20)

    assert result["posted"] == 35
    assert result["pending"] == 0
    assert len(stub.calls) == 4


def test_rejected_row_is_isolated_and_skipped(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    database.init_db()
    for i in range(8):
        database.record_usage("Bad" if i == 5 else "Slack", 1_714_492_800.0 + i)
    stub = _Cloud(reject="Bad")
    _patch_post(monkeypatch, stub)

    from agent import sync

    result = sync.flush(batch_size=8)

    assert result["status"] == "ok"
    assert result["posted"] == 7
    assert result["skipped"] == 1
    assert result["pending"] == 0
    assert database.get_sync_watermarks()["app_usage"] == 8


def test_server_error_keeps_watermarks(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    database.init_db()
    database.record_usage("Slack", 1_714_492_800.0)

    from agent import cloud, sync

    _patch_post(monkeypatch, _Cloud(error=cloud.HTTPError("server error 500", status_code=500)))

    result = sync.flush()

    assert result["status"] == "error"
    assert result["pending"] == 1
    assert database.get_sync_watermarks()["app_usage"] == 0


def test_auth_failure_reports_repair_needed(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    database.init_db()
    database.record_usage("Slack", 1_714_492_800.0)

    from agent import cloud, sync

    _patch_post(monkeypatch, _Cloud(error=cloud.HTTPError("401: device revoked", status_code=401)))

    result = sync.flush()

    assert result["status"] == "auth_error"
    assert "re-pair" in result["last_error"]
    assert database.get_sync_watermarks()["app_usage"] == 0


def test_token_device_id_reads_unverified_claim(monkeypatch):
    import base64
    import json

    from agent import cloud, keychain

    claims = base64.urlsafe_b64encode(json.dumps({"device_id": "abc-123"}).encode()).decode().rstrip("=")
    monkeypatch.setattr(keychain, "load_jwt", lambda: f"header.{claims}.sig")

    assert cloud.token_device_id() == "abc-123"
