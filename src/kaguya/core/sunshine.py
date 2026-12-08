"""Sunshine session detection via its log file and process state.

Moonlight carries video over UDP; the RTSP/TCP control connection on port
48010 is only briefly ESTABLISHED during the handshake and is then closed.
Probing TCP alone therefore reports "no connection" throughout a healthy
stream, which makes the watchdog revert the privacy screen and DPI after
``grace_seconds`` -- the exact false positive seen in real sessions.

Sunshine's own log is the authoritative session signal::

    Info: New streaming session started [active sessions: 1]
    Info: CLIENT CONNECTED
    Info: CLIENT DISCONNECTED

The last of those events decides whether a session is active. A session counts
as live only while the Sunshine process is also running, so a crash (where no
``undo`` command fires) is still detected and can be reverted by the watchdog.
"""

from __future__ import annotations

import ctypes
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from kaguya.log import get_logger

log = get_logger("sunshine")

# Only the *last* matching event matters; session start and CLIENT CONNECTED
# both mean "live", disconnect/undo both mean "ended".
SESSION_START_RE = re.compile(
    r"New streaming session started.*active sessions:\s*([1-9]\d*)", re.IGNORECASE
)
CONNECTED_RE = re.compile(r"CLIENT\s+CONNECTED", re.IGNORECASE)
DISCONNECTED_RE = re.compile(r"CLIENT\s+DISCONNECTED", re.IGNORECASE)
UNDO_RE = re.compile(r"Executing Undo Cmd", re.IGNORECASE)
# Sunshine log lines look like "[2026-12-08 15:41:14.040]: Info: ...".
# Older logs may omit the fractional part, so accept both forms.
LINE_TIME_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)\]"
)

TAIL_BYTES = 128 * 1024
PROCESS_NAME = "sunshine.exe"

# Auto-discovery candidates when sunshine.log_path is not configured.
_LOG_CANDIDATES = (
    lambda: os.environ.get("SUNSHINE_LOG"),
    lambda: os.environ.get("PROGRAMDATA")
    and str(Path(os.environ["PROGRAMDATA"]) / "Sunshine" / "sunshine.log"),
    lambda: os.environ.get("ProgramFiles")
    and str(Path(os.environ["ProgramFiles"]) / "Sunshine" / "config" / "sunshine.log"),
    lambda: os.environ.get("ProgramFiles(x86)")
    and str(Path(os.environ["ProgramFiles(x86)"]) / "Sunshine" / "config" / "sunshine.log"),
    lambda: os.environ.get("SUNSHINE_HOME")
    and str(Path(os.environ["SUNSHINE_HOME"]) / "config" / "sunshine.log"),
    lambda: "C:/Sunshine/config/sunshine.log",
    lambda: "D:/Sunshine/config/sunshine.log",
    lambda: "E:/Sunshine/config/sunshine.log",
)

# --- lightweight PROCESSENTRY32W process-name enumeration (no pywin32) -----
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("cntUsage", ctypes.c_uint32),
        ("th32ProcessID", ctypes.c_uint32),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", ctypes.c_uint32),
        ("cntThreads", ctypes.c_uint32),
        ("th32ParentProcessID", ctypes.c_uint32),
        ("pcPriClassBase", ctypes.c_int32),
        ("dwFlags", ctypes.c_uint32),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def process_running(name: str = PROCESS_NAME) -> bool:
    """Return True if a process with ``name`` exists (Windows Toolhelp32)."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.c_void_p(kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0))
    if handle.value is None or handle.value == INVALID_HANDLE_VALUE:
        log.debug("CreateToolhelp32Snapshot failed: %d", ctypes.get_last_error())
        return False
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(handle, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == name.lower():
                return True
            ok = kernel32.Process32NextW(handle, ctypes.byref(entry))
        return False
    finally:
        kernel32.CloseHandle(handle)


def pick_newest_log(paths: list[str]) -> Optional[Path]:
    """Return the most recently modified existing file from ``paths``.

    Multiple Sunshine installs can leave stale logs behind (e.g. an old one in
    Program Files and the active one on D:). Only the freshest file reflects
    the current session, so pick by mtime instead of candidate order.
    """
    seen: set[str] = set()
    best: Optional[Path] = None
    best_mtime = -1.0
    for candidate in paths:
        normalized = str(candidate)
        if normalized in seen:
            continue
        seen.add(normalized)
        path = Path(candidate).expanduser()
        try:
            if not path.is_file():
                continue
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime > best_mtime:
            best, best_mtime = path, mtime
    return best


def discover_log_path(configured: str = "") -> Optional[Path]:
    """Return the freshest Sunshine log, or None.

    An explicitly configured path wins if it exists; otherwise auto-discovery
    chooses the most recently modified candidate.
    """
    if configured:
        explicit = Path(configured).expanduser()
        try:
            if explicit.is_file():
                return explicit
        except OSError:
            pass
    candidates: list[str] = []
    for make in _LOG_CANDIDATES:
        try:
            value = make()
        except (OSError, KeyError, TypeError):
            value = None
        if value:
            candidates.append(str(value))
    return pick_newest_log(candidates)


class SunshineSession:
    """Track the active state of the current Sunshine streaming session.

    ``alive()`` returns ``True`` while a session is active and Sunshine is
    running, ``False`` when the log shows the session ended or Sunshine is
    gone, and ``None`` when no usable log exists (caller should fall back to
    port probing).
    """

    def __init__(
        self,
        log_path: Optional[Path] = None,
        *,
        is_running: Optional[Callable[[], bool]] = None,
    ) -> None:
        self._log_path = log_path
        self._is_running = is_running or process_running
        self._active: Optional[bool] = None
        self._active_since: Optional[datetime] = None

    @property
    def log_path(self) -> Optional[Path]:
        return self._log_path

    @property
    def active(self) -> Optional[bool]:
        """Whether the log currently shows a live session (None = no signal)."""
        return self._active

    def refresh(self) -> Optional[bool]:
        """Re-read the log tail and update ``active``. Cheap enough for 1-2s."""
        if self._log_path is None:
            self._active = None
            self._active_since = None
            return None
        try:
            with self._log_path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - TAIL_BYTES), os.SEEK_SET)
                tail = fh.read().decode("utf-8", errors="replace")
        except OSError as exc:
            log.warning("cannot read Sunshine log %s: %s", self._log_path, exc)
            self._active = None
            self._active_since = None
            return None

        active: Optional[bool] = None
        active_since: Optional[datetime] = None
        for line in tail.splitlines():
            stamp = LINE_TIME_RE.match(line)
            when: Optional[datetime] = None
            if stamp is not None:
                value = stamp.group(1)
                fmt = "%Y-%m-%d %H:%M:%S.%f" if "." in value else "%Y-%m-%d %H:%M:%S"
                try:
                    when = datetime.strptime(value, fmt)
                except ValueError:
                    when = None
            if SESSION_START_RE.search(line) or CONNECTED_RE.search(line):
                active = True
                if when is not None:
                    active_since = when
            elif DISCONNECTED_RE.search(line) or UNDO_RE.search(line):
                active = False
                active_since = None
        self._active = active
        self._active_since = active_since
        return active

    def alive(self) -> Optional[bool]:
        """True only if the log shows a live session *and* Sunshine is running."""
        active = self.refresh()
        if active is None:
            return None
        if not active:
            return False
        try:
            running = self._is_running()
        except Exception:
            log.exception("sunshine process check failed")
            return False
        if not running:
            log.warning("Sunshine session active in log but process is gone")
            return False
        return True

    def connected_for(self, now: Optional[datetime] = None) -> Optional[float]:
        """Seconds since the last connect/session-start event, if available.

        Call after ``alive()`` returned True: this only reports the age of the
        *log* signal and does not re-check the process. Returns None when the
        log shows no active session or carries no parseable timestamp.
        """
        if self._active is not True or self._active_since is None:
            return None
        now = now or datetime.now()
        return max(0.0, (now - self._active_since).total_seconds())
