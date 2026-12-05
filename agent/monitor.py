"""
Background monitor daemon that polls the frontmost application every 2 seconds,
records usage data, detects pickups, enforces app blocks, and checks goals.
"""

import fcntl
import os
import time
import signal
import subprocess
import re
import threading
from datetime import datetime, timedelta

from agent.config import (
    BEDTIME_REMINDER_WINDOW_HOURS,
    DEFAULT_IDLE_TIMEOUT_MINUTES,
    MAX_IDLE_TIMEOUT_MINUTES,
    MONITOR_LOCK_FILE,
    PID_FILE,
    POLL_INTERVAL,
    STALL_THRESHOLD_SECONDS,
)
from agent import database as db
from agent import frontmost
from agent.blocker import kill_app
from agent.notifier import notify


def acquire_singleton_lock(path=None):
    """Take the exclusive monitor lock, or return None if another monitor holds it.

    Both the ``./start.sh`` daemon and the menu-bar app record usage; two
    at once would double-count every sample. The lock is an flock on
    ``data/monitor.lock`` and is released when the holder exits. Keep the
    returned file object alive for as long as monitoring should be owned.
    """
    handle = open(path or MONITOR_LOCK_FILE, "a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    handle.seek(0)
    handle.truncate()
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def bedtime_reminder_start(goal, now_dt):
    """Start of the bedtime window containing ``now_dt``, or None.

    The window opens at the bedtime and lasts BEDTIME_REMINDER_WINDOW_HOURS,
    wrapping past midnight, so a 00:30 bedtime no longer reads as "past your
    bedtime" all afternoon and a 23:00 bedtime still applies at 00:15.
    """
    hour = goal.get("bedtime_hour")
    if hour is None:
        return None
    minute = goal.get("bedtime_minute") or 0
    start = now_dt.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
    if start > now_dt:
        start -= timedelta(days=1)
    if now_dt - start <= timedelta(hours=BEDTIME_REMINDER_WINDOW_HOURS):
        return start
    return None


class Monitor:
    def __init__(self):
        self.running = True
        self.current_app = None
        self.session_start = None
        self.was_locked = True  # Assume starts locked
        self.daily_goal_notified = False
        self.last_bedtime_reminder = None
        self.last_date = None
        self.idle_timeout_minutes = DEFAULT_IDLE_TIMEOUT_MINUTES
        self.last_poll_at = None
        self.permission_denied = False
        self.frontmost_pid = None
        self._kill_failures_logged = set()

    def refresh_tracking_settings(self):
        """Refresh monitor settings that can change while the daemon runs."""
        value = db.get_setting("idle_timeout_minutes", str(DEFAULT_IDLE_TIMEOUT_MINUTES))
        try:
            self.idle_timeout_minutes = min(MAX_IDLE_TIMEOUT_MINUTES, max(0, int(value)))
        except (TypeError, ValueError):
            self.idle_timeout_minutes = DEFAULT_IDLE_TIMEOUT_MINUTES

    def get_idle_seconds(self):
        """Return macOS user idle time in seconds, or None if unavailable."""
        try:
            result = subprocess.run(
                ["ioreg", "-c", "IOHIDSystem"],
                capture_output=True,
                text=True,
                timeout=3,
            )
        except (subprocess.TimeoutExpired, OSError):
            return None
        if result.returncode != 0:
            return None
        match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', result.stdout)
        if not match:
            return None
        return int(match.group(1)) / 1_000_000_000

    def apply_idle_filter(self, app_name):
        """Treat the user as inactive when idle past the configured threshold."""
        if not app_name or self.idle_timeout_minutes <= 0:
            return app_name
        idle_seconds = self.get_idle_seconds()
        if idle_seconds is None:
            return app_name
        if idle_seconds >= self.idle_timeout_minutes * 60:
            return None
        return app_name

    def get_frontmost_app(self):
        """Name of the frontmost application; also records its PID."""
        app, denied = frontmost.get_frontmost()
        self.permission_denied = denied
        self.frontmost_pid = app.pid if app else None
        return app.name if app else None

    def _close_session(self, now):
        if self.current_app and self.session_start:
            db.record_session(self.current_app, self.session_start, now)
        self.current_app = None
        self.session_start = None

    def handle_app_change(self, new_app, now):
        """Handle when the frontmost app changes."""
        self._close_session(now)
        self.current_app = new_app
        self.session_start = now

    def check_pickup(self, app_name, now):
        """Detect a pickup (screen was locked, now active)."""
        if self.was_locked and app_name:
            db.record_pickup(now)
            self.was_locked = False
        elif not app_name:
            # Close session if screen locks
            self._close_session(now)
            self.was_locked = True

    def check_blocks(self, app_name, now=None):
        """Quit the app if a rule blocks it. Returns True when it was blocked."""
        if not app_name or not db.is_app_blocked(app_name):
            return False
        self._close_session(now if now is not None else time.time())
        if not kill_app(app_name, pid=self.frontmost_pid):
            key = (app_name, datetime.now().strftime("%Y-%m-%d"))
            if key not in self._kill_failures_logged:
                self._kill_failures_logged.add(key)
                print(f"[Monitor] {app_name} is blocked but could not be quit (no matching process)")
        return True

    def check_goals(self, now):
        """Check daily goals and bedtime reminders."""
        today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")

        # Reset notifications on new day
        if today != self.last_date:
            self.daily_goal_notified = False
            self.last_date = today

        goals = db.get_goals()

        # Daily total goal
        if not self.daily_goal_notified:
            for goal in goals:
                if goal["type"] == "daily_total" and goal["target_minutes"]:
                    total = db.get_daily_total(today)
                    if total >= goal["target_minutes"]:
                        hours = int(goal["target_minutes"] // 60)
                        mins = int(goal["target_minutes"] % 60)
                        time_str = f"{hours}h {mins}m" if hours else f"{mins}m"
                        notify(
                            "Detox - Daily Goal Reached",
                            f"You've hit your {time_str} screen time goal. Consider taking a break!",
                        )
                        self.daily_goal_notified = True
                        break

        # Bedtime: once per bedtime window.
        current_time = datetime.fromtimestamp(now)
        for goal in goals:
            if goal["type"] != "bedtime":
                continue
            window_start = bedtime_reminder_start(goal, current_time)
            if window_start is not None and window_start != self.last_bedtime_reminder:
                self.last_bedtime_reminder = window_start
                notify(
                    "Detox - Bedtime Reminder",
                    "It's past your bedtime! Time to put the screen away and rest.",
                )
                break

    def stop(self):
        """Signal the polling loop to exit on its next iteration."""
        self.running = False

    def is_alive(self):
        """Return whether the monitor loop has polled recently."""
        if not self.running or self.last_poll_at is None:
            return False
        return (time.time() - self.last_poll_at) < STALL_THRESHOLD_SECONDS

    def start_in_thread(self):
        """Start the monitor loop in a daemon thread."""
        thread = threading.Thread(target=self.run, daemon=True, name="detox-monitor")
        thread.start()
        return thread

    def run(self):
        """Main monitoring loop. Returns when ``self.running`` is False."""
        goal_check_counter = 0
        settings_check_counter = 0
        self.refresh_tracking_settings()

        try:
            while self.running:
                now = time.time()
                settings_check_counter += 1
                if settings_check_counter >= 15:
                    self.refresh_tracking_settings()
                    settings_check_counter = 0

                app_name = self.apply_idle_filter(self.get_frontmost_app())

                # Check pickup
                self.check_pickup(app_name, now)

                # Enforce blocks before recording, so a blocked app's last
                # instant in front isn't counted as screen time.
                if app_name and not self.check_blocks(app_name, now):
                    db.record_usage(app_name, now)
                    if app_name != self.current_app:
                        self.handle_app_change(app_name, now)

                # Check goals every 30 seconds (15 polls)
                goal_check_counter += 1
                if goal_check_counter >= 15:
                    self.check_goals(now)
                    goal_check_counter = 0

                self.last_poll_at = now
                time.sleep(POLL_INTERVAL)
        finally:
            self._close_session(time.time())


def run_cli():
    """CLI entrypoint: singleton lock + PID file + signal handlers around ``Monitor.run``."""
    lock = acquire_singleton_lock()
    if lock is None:
        print("[Monitor] Another Detox monitor is already running (menu-bar app or ./start.sh); exiting.")
        return 1

    print(f"[Monitor] Starting (PID {os.getpid()})...")

    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()))

    monitor = Monitor()

    def shutdown(_signum, _frame):
        print("\n[Monitor] Shutting down...")
        monitor.stop()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    try:
        monitor.run()
    finally:
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)
        lock.close()
    return 0


def main():
    db.init_db()
    raise SystemExit(run_cli())


if __name__ == "__main__":
    main()
