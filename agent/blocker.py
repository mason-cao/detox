import os
import signal
import subprocess

from agent.config import PROTECTED_APPS
from agent.notifier import notify


def _terminate_pid(pid):
    try:
        os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _pkill(app_name):
    result = subprocess.run(["pkill", "-x", app_name], capture_output=True)
    return result.returncode == 0


def kill_app(app_name, pid=None):
    """Quit a blocked app and notify the user.

    With a PID (from the frontmost lookup) only that process is signalled,
    so blocking "java" or "Electron" no longer takes down every other
    process that shares the executable name. Without one, falls back to
    ``pkill -x``. Protected apps are never touched.
    """
    if app_name in PROTECTED_APPS:
        return False
    killed = _terminate_pid(pid) if pid else _pkill(app_name)
    if killed:
        notify(
            "Detox - App Blocked",
            f"{app_name} has been closed. Stay focused!",
        )
    return killed
