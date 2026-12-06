"""Rule sources, protected apps, and the paired-mode switch-over."""

import pytest


def _use_temp_db(tmp_path, monkeypatch, *, paired=False):
    from agent import cloud, config, database

    db_path = tmp_path / "screentime.db"
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    monkeypatch.setattr(cloud, "is_paired", lambda: paired)
    database.init_db()
    return database


def _mark_rules_pulled(database):
    with database.get_db() as conn:
        conn.execute("INSERT OR REPLACE INTO sync_state (key, value) VALUES ('rules_pulled_at', '1')")


def test_protected_apps_are_never_blocked(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    database.add_block("Terminal")
    database.add_category_block("Utilities")  # Finder, System Settings, Activity Monitor
    database.set_setting("whitelist_mode", "1")

    for app in ("Terminal", "Finder", "System Settings", "Activity Monitor", "loginwindow"):
        assert database.is_app_blocked(app) is False
    assert database.is_app_blocked("Calculator") is True  # focus mode, not allowlisted


def test_category_block_still_blocks_regular_apps(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    database.add_category_block("Social")

    assert database.is_app_blocked("Instagram") is True
    assert database.is_app_blocked("Notes") is False


def test_paired_without_a_pull_keeps_enforcing_local_rules(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    database.add_block("YouTube")

    assert database.rules_cloud_managed() is False
    assert database.is_app_blocked("YouTube") is True


def test_after_first_pull_the_mirror_is_the_source(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    database.add_block("YouTube")
    database.add_block("Slack", block_type="whitelisted")
    database.replace_rules_mirror({"blocks": [{"app_name": "Discord", "block_type": "blocked"}]})
    _mark_rules_pulled(database)

    assert database.rules_cloud_managed() is True
    assert database.is_app_blocked("YouTube") is False
    assert database.is_app_blocked("Discord") is True
    names = {b["app_name"]: b["block_type"] for b in database.get_blocks()}
    assert names == {"Discord": "blocked", "Slack": "whitelisted"}


def test_rule_writes_are_refused_while_cloud_managed(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    _mark_rules_pulled(database)

    with pytest.raises(database.RulesManagedError):
        database.add_block("YouTube")
    with pytest.raises(database.RulesManagedError):
        database.add_category_block("Social")
    with pytest.raises(database.RulesManagedError):
        database.create_goal("daily_total", target_minutes=60)

    # Focus Mode's allowlist stays local and editable.
    database.add_block("Safari", block_type="whitelisted")
    database.remove_block("Safari")


def test_focus_mode_on_in_cloud_or_locally(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch, paired=True)
    database.replace_rules_mirror({
        "blocks": [{"app_name": "Notion", "block_type": "whitelisted"}],
        "settings": {"whitelist_mode": "1"},
    })
    _mark_rules_pulled(database)

    assert database.is_app_blocked("Notion") is False
    assert database.is_app_blocked("Slack") is True


def test_local_rules_export_for_import(tmp_path, monkeypatch):
    database = _use_temp_db(tmp_path, monkeypatch)
    database.add_block("YouTube", daily_limit_minutes=30)
    database.add_block("Safari", block_type="whitelisted")
    database.add_category_block("Social")
    database.create_goal("daily_total", target_minutes=120)

    payload = database.get_local_rules_for_import()

    assert [b["app_name"] for b in payload["blocks"]] == ["YouTube"]
    assert payload["category_blocks"] == [
        {"category_name": "Social", "schedule_days": None, "schedule_start": None, "schedule_end": None}
    ]
    assert payload["goals"][0]["type"] == "daily_total"
    assert set(payload["settings"]) == {"idle_timeout_minutes", "ghost_mode"}


def test_kill_app_targets_pid_and_skips_protected(monkeypatch):
    from agent import blocker

    killed = []
    monkeypatch.setattr(blocker.os, "kill", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(blocker, "_pkill", lambda name: pytest.fail("pkill should not run"))
    monkeypatch.setattr(blocker, "notify", lambda *a, **k: None)

    assert blocker.kill_app("java", pid=4242) is True
    assert killed == [4242]
    assert blocker.kill_app("Finder", pid=1) is False
    assert killed == [4242]


def test_parse_lsappinfo_uses_executable_name():
    from agent.frontmost import parse_lsappinfo

    output = (
        '"Antigravity IDE" ASN:0x0-0x3eb3eb: (in front) \n'
        '    bundleID="com.google.antigravity-ide"\n'
        '    bundle path=[ NULL ] \n'
        '    executable path="/Applications/Antigravity IDE.app/Contents/MacOS/Electron"\n'
        '    pid = 41396 !cgsConnection\n'
    )
    app = parse_lsappinfo(output)

    assert app.name == "Electron"
    assert app.pid == 41396
    assert app.bundle_id == "com.google.antigravity-ide"
