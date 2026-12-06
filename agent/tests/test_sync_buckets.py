"""Per-minute usage buckets, used once the server says it supports them."""


def _use_temp_db(tmp_path, monkeypatch):
    from agent import cloud, config, database

    db_path = tmp_path / "screentime.db"
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    monkeypatch.setattr(cloud, "is_paired", lambda: True)
    monkeypatch.setattr(cloud, "token_device_id", lambda: "server-device-id")
    database.init_db()
    return database


def _poll(database, app, ts):
    with database.get_db() as conn:
        conn.execute(
            "INSERT INTO app_usage (app_name, timestamp, date) VALUES (?, ?, '2026-12-05')",
            (app, ts),
        )


class _Cloud:
    def __init__(self, features=("usage_buckets",)):
        self.bodies = []
        self.features = list(features)

    def post_json(self, path, body):
        self.bodies.append(body)
        return {"accepted": {"sessions": 0, "app_usage": len(body["app_usage"]), "pickups": 0},
                "features": self.features}


MINUTE = 1_765_000_020  # a minute boundary


def test_raw_rows_until_the_server_advertises_buckets(tmp_path, monkeypatch):
    from agent import cloud, sync

    database = _use_temp_db(tmp_path, monkeypatch)
    for i in range(3):
        _poll(database, "Slack", MINUTE + i * 2)
    stub = _Cloud()
    monkeypatch.setattr(cloud, "post_json", stub.post_json)

    sync.flush()
    assert len(stub.bodies[0]["app_usage"]) == 3  # first contact: one row per poll
    assert "usage_buckets" in sync._server_features()


def test_finished_minutes_are_sent_as_buckets(tmp_path, monkeypatch):
    from agent import sync

    database = _use_temp_db(tmp_path, monkeypatch)
    sync._remember_features(["usage_buckets"])
    for i in range(30):
        _poll(database, "Slack" if i < 20 else "Notes", MINUTE + i * 2)
    for i in range(5):  # the minute still in progress
        _poll(database, "Slack", MINUTE + 60 + i * 2)

    marks = database.get_sync_watermarks()
    batch = sync._next_batch(marks, 500, now=MINUTE + 80)
    payloads = sorted((p["app_name"], p["samples"]) for _k, _id, p in batch)
    assert payloads == [("Notes", 10), ("Slack", 20)]
    assert all(int(p["timestamp"]) == MINUTE for _k, _id, p in batch)
    # The watermark stops at the last poll of the finished minute.
    assert max(row_id for _k, row_id, _p in batch) == 30

    # After the settle margin the second minute goes too.
    marks["app_usage"] = 30
    later = sync._next_batch(marks, 500, now=MINUTE + 140)
    assert [(p["app_name"], p["samples"]) for _k, _id, p in later] == [("Slack", 5)]


def test_retry_resends_identical_buckets_and_late_polls_get_their_own(tmp_path, monkeypatch):
    from agent import sync

    database = _use_temp_db(tmp_path, monkeypatch)
    sync._remember_features(["usage_buckets"])
    for i in range(10):
        _poll(database, "Slack", MINUTE + i * 2)
    marks = database.get_sync_watermarks()
    first = sync._next_batch(marks, 500, now=MINUTE + 120)
    again = sync._next_batch(marks, 500, now=MINUTE + 120)
    assert first == again

    _poll(database, "Slack", MINUTE + 58)  # written after the minute was sent
    marks["app_usage"] = 10
    late = sync._next_batch(marks, 500, now=MINUTE + 120)
    assert late[0][2]["samples"] == 1
    assert late[0][2]["timestamp"] != first[0][2]["timestamp"]


def test_a_truncated_read_holds_back_its_last_minute(tmp_path, monkeypatch):
    from agent import sync

    database = _use_temp_db(tmp_path, monkeypatch)
    monkeypatch.setattr(sync, "_ROWS_PER_BUCKET", 1)
    rows = [
        {"id": 1, "app_name": "A", "timestamp": MINUTE, "date": "d"},
        {"id": 2, "app_name": "A", "timestamp": MINUTE + 60, "date": "d"},
    ]
    items = sync._usage_buckets(rows, now=MINUTE + 600, truncated=True, room=5, ghost_salt=None)
    assert [last_id for last_id, _p in items] == [1]


def test_bucket_limit_cuts_at_a_minute_boundary():
    from agent import sync

    rows = [
        {"id": i + 1, "app_name": f"App{i}", "timestamp": MINUTE + (i // 2) * 60, "date": "d"}
        for i in range(6)
    ]
    items = sync._usage_buckets(rows, now=MINUTE + 600, truncated=False, room=3, ghost_salt=None)
    # Three minutes of two apps each; only whole minutes fit in 3 slots.
    assert [p["app_name"] for _id, p in items] == ["App0", "App1"]


def test_ghost_mode_hashes_bucket_names(tmp_path, monkeypatch):
    from agent import privacy, sync

    database = _use_temp_db(tmp_path, monkeypatch)
    sync._remember_features(["usage_buckets"])
    database.set_setting("ghost_mode", "1")
    _poll(database, "Slack", MINUTE)
    batch = sync._next_batch(database.get_sync_watermarks(), 500, now=MINUTE + 120)
    name = batch[0][2]["app_name"]
    assert name != "Slack"
    assert name == privacy.hash_app_name("Slack", privacy.get_or_create_salt())


def test_features_are_tied_to_the_server(tmp_path, monkeypatch):
    from agent import sync

    _use_temp_db(tmp_path, monkeypatch)
    sync._remember_features(["usage_buckets"])
    assert "usage_buckets" in sync._server_features()
    monkeypatch.setattr(sync, "CLOUD_API_BASE", "https://other.example")
    assert sync._server_features() == set()
