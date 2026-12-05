"""Frozen Sunlight days, bedtime windows, the monitor lock, and block ordering."""

from datetime import datetime, timedelta


def _use_temp_db(tmp_path, monkeypatch):
    from agent import cloud, config, database

    db_path = tmp_path / "screentime.db"
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    monkeypatch.setattr(cloud, "is_paired", lambda: False)
    database.init_db()
    return database


def _usage(database, day, app, minutes):
    base = datetime.strptime(day + " 09:00", "%Y-%m-%d %H:%M").timestamp()
    with database.get_db() as conn:
        for i in range(int(minutes * 30)):  # 30 samples per minute at a 2 s poll
            conn.execute(
                "INSERT INTO app_usage (app_name, timestamp, date) VALUES (?, ?, ?)",
                (app, base + i * 2, day),
            )


def test_goal_changes_do_not_rewrite_past_sunlight(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    today = datetime.now()
    two_days_ago = (today - timedelta(days=2)).strftime("%Y-%m-%d")
    _usage(database, two_days_ago, "Slack", 60)
    database.create_goal("daily_total", target_minutes=100)

    first = database.get_rewards_balance()
    # two days ago: 100 - 60 = 40; yesterday (no usage): 100; today: 100 → capped at 120 each
    assert first["sunlight"] == 40 + 100 + 100

    # Raising the goal only changes today.
    database.create_goal("daily_total", target_minutes=1000)
    raised = database.get_rewards_balance()
    assert raised["sunlight"] == 40 + 100 + 120

    # Removing every goal keeps what past days earned.
    for goal in database.get_goals():
        database.delete_goal(goal["id"])
    removed = database.get_rewards_balance()
    assert removed["sunlight"] == 40 + 100
    assert removed["sunlight_today"] == 0


def test_bedtime_window_wraps_midnight():
    from agent.monitor import bedtime_reminder_start

    late = {"bedtime_hour": 23, "bedtime_minute": 0}
    early = {"bedtime_hour": 0, "bedtime_minute": 30}

    assert bedtime_reminder_start(late, datetime(2026, 5, 2, 0, 15)) == datetime(2026, 5, 1, 23, 0)
    assert bedtime_reminder_start(late, datetime(2026, 5, 2, 12, 0)) is None
    assert bedtime_reminder_start(early, datetime(2026, 5, 2, 9, 0)) is None
    assert bedtime_reminder_start(early, datetime(2026, 5, 2, 1, 0)) == datetime(2026, 5, 2, 0, 30)


def test_singleton_lock_blocks_a_second_monitor(tmp_path):
    from agent.monitor import acquire_singleton_lock

    path = tmp_path / "monitor.lock"
    first = acquire_singleton_lock(str(path))
    assert first is not None
    assert acquire_singleton_lock(str(path)) is None
    first.close()
    again = acquire_singleton_lock(str(path))
    assert again is not None
    again.close()


def test_blocked_app_is_quit_and_not_recorded(monkeypatch):
    from agent import monitor

    recorded, sessions, kills = [], [], []

    class FakeDB:
        def is_app_blocked(self, name):
            return name == "YouTube"

        def record_usage(self, name, ts):
            recorded.append(name)

        def record_session(self, name, start, end):
            sessions.append(name)

    monkeypatch.setattr(monitor, "db", FakeDB())
    monkeypatch.setattr(monitor, "kill_app", lambda name, pid=None: kills.append((name, pid)) or True)

    subject = monitor.Monitor()
    subject.current_app = "Slack"
    subject.session_start = 100.0
    subject.frontmost_pid = 777

    assert subject.check_blocks("YouTube", 160.0) is True
    assert kills == [("YouTube", 777)]
    assert sessions == ["Slack"]
    assert recorded == []
    assert subject.current_app is None
