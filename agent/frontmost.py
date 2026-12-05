"""Resolve the frontmost macOS application.

``lsappinfo`` (ships with macOS) is the primary source: it reports the
front app's executable path, PID and bundle id from any thread, needs no
Accessibility permission, and is much cheaper than an AppleScript round
trip. The executable name matches what System Events reports as the
process name, so recorded app names stay continuous with older data.

System Events via ``osascript`` remains the fallback. It needs the
Accessibility permission and does not give us a PID.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from typing import Optional, Tuple

LSAPPINFO = "/usr/bin/lsappinfo"
SYSTEM_EVENTS_SCRIPT = (
    'tell application "System Events" to get name of first process whose frontmost is true'
)

_EXECUTABLE_RE = re.compile(r'executable path="([^"]+)"')
_PID_RE = re.compile(r"\bpid = (\d+)")
_BUNDLE_RE = re.compile(r'bundleID="([^"]+)"')
_NAME_RE = re.compile(r'^"([^"]+)" ASN:', re.MULTILINE)


@dataclass(frozen=True)
class FrontmostApp:
    name: str
    pid: Optional[int] = None
    bundle_id: Optional[str] = None


def parse_lsappinfo(output: str) -> Optional[FrontmostApp]:
    """Parse ``lsappinfo info`` output into a FrontmostApp."""
    executable = _EXECUTABLE_RE.search(output)
    if executable:
        name = os.path.basename(executable.group(1))
    else:
        display = _NAME_RE.search(output)
        if not display:
            return None
        name = display.group(1)
    if not name:
        return None
    pid_match = _PID_RE.search(output)
    bundle_match = _BUNDLE_RE.search(output)
    return FrontmostApp(
        name=name,
        pid=int(pid_match.group(1)) if pid_match else None,
        bundle_id=bundle_match.group(1) if bundle_match else None,
    )


def from_lsappinfo() -> Optional[FrontmostApp]:
    if not os.path.exists(LSAPPINFO):
        return None
    try:
        front = subprocess.run(
            [LSAPPINFO, "front"], capture_output=True, text=True, timeout=3
        )
        asn = front.stdout.strip()
        if front.returncode != 0 or not asn.startswith("ASN:"):
            return None
        info = subprocess.run(
            [
                LSAPPINFO, "info",
                "-only", "name",
                "-only", "pid",
                "-only", "executablepath",
                "-only", "bundleid",
                asn,
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if info.returncode != 0:
        return None
    return parse_lsappinfo(info.stdout)


def from_system_events() -> Tuple[Optional[FrontmostApp], bool]:
    """Return (app, permission_denied) using System Events."""
    try:
        result = subprocess.run(
            ["osascript", "-e", SYSTEM_EVENTS_SCRIPT],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None, False
    if result.returncode == 0 and result.stdout.strip():
        return FrontmostApp(name=result.stdout.strip()), False
    return None, "assistive access" in result.stderr.lower()


def get_frontmost() -> Tuple[Optional[FrontmostApp], bool]:
    """Return (frontmost app or None, accessibility_permission_denied)."""
    app = from_lsappinfo()
    if app is not None:
        return app, False
    return from_system_events()


def get_frontmost_name() -> Optional[str]:
    app, _denied = get_frontmost()
    return app.name if app else None
