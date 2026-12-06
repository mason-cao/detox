"""Pause with friction, bedtime lock, block schedules, import, week comparison."""

from datetime import datetime

import pytest


def _use_temp_db(tmp_path, monkeypatch, *, paired=False):
    from agent import cloud, config, database

    db_path = tmp_path / "screentime.db"
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    monkeypatch.setattr(cloud, "is_paired", lambda: paired)
    database.init_db()
    return database


# A Wednesday.
WED_10AM = datetime(2026, 12, 2, 10, 0)
WED_8PM = datetime(2026, 12, 2, 20, 0)
SAT_10AM = datetime(2026, 12, 5, 10, 0)


def test_schedules_module():
    from agent import schedules

    assert schedules.normalize(None) == (None, None, None)
    assert schedules.normalize({"days": [4, 0, 0], "start": "09:00", "end": "17:30"}) == ("04", 540, 1050)
    assert schedules.normalize({"days": "56"}) == ("56", None, None)
    with pytest.raises(schedules.ScheduleError):
        schedules.normalize({"days": [7]})
    with pytest.raises(schedules.ScheduleError):
        schedules.normalize({"days": [1], "start": "09:00"})

    # Overnight: Friday 22:00 to 02:00 is active early Saturday, not early Friday.
    fri_night = ("4", 22 * 60, 2 * 60)
    assert schedules.is_active(*fri_night, datetime(2026, 12, 5, 1, 0)) is True
    assert schedules.is_active(*fri_night, datetime(2026, 12, 4, 1, 0)) is False
    assert schedules.describe("01234", 540, 1020) == "Weekdays 09:00-17:00"


def test_scheduled_block_only_applies_inside_its_schedule(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    database.add_block("YouTube", schedule=("01234", 9 * 60, 17 * 60))
    database.add_category_block("Social", schedule=("56", None, None))

    assert database.is_app_blocked("YouTube", now=WED_10AM) is True
    assert database.is_app_blocked("YouTube", now=WED_8PM) is False
    assert database.is_app_blocked("YouTube", now=SAT_10AM) is False
    assert database.is_app_blocked("Instagram", now=SAT_10AM) is True
    assert database.is_app_blocked("Instagram", now=WED_10AM) is False


def test_bedtime_lock_blocks_everything_but_the_allowlist(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    database.create_goal("bedtime", bedtime_hour=23, bedtime_minute=0)
    database.add_block("Notes", block_type="whitelisted")
    database.set_setting("wake_time", "06:30")

    late = datetime(2026, 12, 2, 23, 30)
    early = datetime(2026, 12, 3, 6, 0)
    assert database.is_app_blocked("Safari", now=late) is False  # lock is off by default

    database.set_setting("bedtime_lock", "1")
    assert database.is_app_blocked("Safari", now=late) is True
    assert database.is_app_blocked("Safari", now=early) is True
    assert database.is_app_blocked("Safari", now=datetime(2026, 12, 3, 6, 30)) is False
    assert database.is_app_blocked("Notes", now=late) is False
    assert database.is_app_blocked("Terminal", now=late) is False  # protected


def test_cloud_bedtime_lock_applies_when_paired(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    database.replace_rules_mirror({
        "goals": [{"id": 1, "type": "bedtime", "bedtime_hour": 22, "bedtime_minute": 0}],
        "settings": {"bedtime_lock": "1", "wake_time": "05:00"},
    })
    with database.get_db() as conn:
        conn.execute("INSERT INTO sync_state (key, value) VALUES ('rules_pulled_at', '1')")
    assert database.is_app_blocked("Safari", now=datetime(2026, 12, 2, 23, 0)) is True
    assert database.is_app_blocked("Safari", now=datetime(2026, 12, 3, 5, 0)) is False


def test_pause_needs_a_reason_and_a_wait_that_grows(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    database.add_block("YouTube")
    t0 = datetime(2026, 12, 2, 10, 0).timestamp()

    with pytest.raises(database.PauseError) as err:
        database.request_pause(15, "bored", now_ts=t0)
    assert err.value.code == "reason_too_short"
    with pytest.raises(database.PauseError):
        database.request_pause(45, "need the tutorial video", now_ts=t0)

    state = database.request_pause(15, "need the tutorial video", now_ts=t0)
    assert state["state"] == "waiting"
    assert state["ready_at"] == t0 + 30
    with pytest.raises(database.PauseError) as err:
        database.start_pause(state["id"], now_ts=t0 + 10)
    assert err.value.code == "still_waiting"

    started = database.start_pause(state["id"], now_ts=t0 + 31)
    assert started["state"] == "active"
    now = datetime.fromtimestamp(t0 + 60)
    assert database.is_app_blocked("YouTube", now=now) is False
    after = datetime.fromtimestamp(t0 + 31 + 15 * 60 + 1)
    assert database.is_app_blocked("YouTube", now=after) is True

    # The second pause of the day waits twice as long.
    second = database.request_pause(5, "one more short clip", now_ts=t0 + 2000)
    assert second["ready_at"] == t0 + 2000 + 60

    # Ending early needs no friction.
    database.start_pause(second["id"], now_ts=t0 + 2061)
    ended = database.end_pause(now_ts=t0 + 2100)
    assert ended["state"] == "none"
    assert database.is_app_blocked("YouTube", now=datetime.fromtimestamp(t0 + 2101)) is True


def test_expired_pause_request_cant_start(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    t0 = 1_765_000_000.0
    state = database.request_pause(5, "checking one thing", now_ts=t0)
    with pytest.raises(database.PauseError) as err:
        database.start_pause(state["id"], now_ts=t0 + 30 + 301)
    assert err.value.code in {"expired", "not_found"}


def test_import_merges_without_overwriting_and_stays_local(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    database.record_usage("Slack", 1_765_000_000.0)
    database.add_block("YouTube", daily_limit_minutes=30)
    database.set_setting("idle_timeout_minutes", "9")
    export = database.export_all()

    (tmp_path / "other").mkdir()
    fresh = _use_temp_db(tmp_path / "other", monkeypatch)
    fresh.add_block("YouTube", daily_limit_minutes=60)  # already here: kept
    fresh.record_usage("Slack", 1_765_000_000.0)  # duplicate row: skipped
    fresh.record_usage("Notes", 1_765_000_100.0)
    export["tables"]["app_usage"].append({"app_name": "Mail", "timestamp": 1_765_000_200.0, "date": "2025-12-06"})
    export["tables"]["app_blocks"].append({"app_name": "Reddit", "block_type": "blocked", "daily_limit_minutes": None})

    result = fresh.import_all(export)
    assert result["imported"]["app_usage"] == 1
    assert result["imported"]["app_blocks"] == 1
    assert result["imported"]["settings"] == 1
    blocks = {b["app_name"]: b["daily_limit_minutes"] for b in fresh.get_blocks()}
    assert blocks == {"YouTube": 60, "Reddit": None}
    assert fresh.get_setting("idle_timeout_minutes") == "9"

    # Imported usage isn't queued for the cloud.
    rows = fresh.unsynced_rows("app_usage", 0, 100)
    assert sorted(r["app_name"] for r in rows) == ["Notes", "Slack"]

    with pytest.raises(fresh.ExportFileError):
        fresh.import_all({"version": 2, "tables": {}})


def test_week_comparison(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    with database.get_db() as conn:
        for date, n in (("2026-12-05", 30), ("2026-11-28", 60)):
            for i in range(n):
                conn.execute(
                    "INSERT INTO app_usage (app_name, timestamp, date) VALUES ('Slack', ?, ?)",
                    (1_765_000_000 + i * 2, date),
                )
    body = database.get_week_comparison("2026-12-05")
    assert body["this_week"]["start"] == "2026-11-29"
    assert body["this_week"]["total_minutes"] == 1.0
    assert body["last_week"]["total_minutes"] == 2.0
    assert body["change_percent"] == -50
