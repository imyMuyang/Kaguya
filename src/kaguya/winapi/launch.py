"""Launch the main Kaguya process, including from session 0.

Sunshine's prep-cmd runs as a Windows service in session 0, where a normally
spawned child would stay in session 0 (invisible tray, no interactive desktop).
To place the main process on the interactive desktop we query the active console
session token and use ``CreateProcessAsUser`` with the ``winsta0\\default``
desktop. Falls back to a plain ``CreateProcess`` when already interactive.
"""

from __future__ import annotations

import ctypes
import os
import sys
from typing import Optional

from kaguya.log import get_logger

log = get_logger("launch")

MAXIMUM_ALLOWED = 0x02000000
TOKEN_PRIMARY = 1
SECURITY_IMPERSONATION = 2
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_NEW_PROCESS_GROUP = 0x00000200
DETACHED_PROCESS = 0x00000008
INVALID_SESSION = 0xFFFFFFFF

advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("lpReserved", ctypes.c_wchar_p),
        ("lpDesktop", ctypes.c_wchar_p),
        ("lpTitle", ctypes.c_wchar_p),
        ("dwX", ctypes.c_uint32),
        ("dwY", ctypes.c_uint32),
        ("dwXSize", ctypes.c_uint32),
        ("dwYSize", ctypes.c_uint32),
        ("dwXCountChars", ctypes.c_uint32),
        ("dwYCountChars", ctypes.c_uint32),
        ("dwFillAttribute", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("wShowWindow", ctypes.c_uint16),
        ("cbReserved2", ctypes.c_uint16),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", ctypes.c_void_p),
        ("hStdOutput", ctypes.c_void_p),
        ("hStdError", ctypes.c_void_p),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", ctypes.c_void_p),
        ("hThread", ctypes.c_void_p),
        ("dwProcessId", ctypes.c_uint32),
        ("dwThreadId", ctypes.c_uint32),
    ]


def _launch_as_user(exe: str, args: str) -> bool:
    session = kernel32.WTSGetActiveConsoleSessionId()
    if session == INVALID_SESSION:
        return False
    h_token = ctypes.c_void_p()
    if not wtsapi32.WTSQueryUserToken(session, ctypes.byref(h_token)):
        log.debug("WTSQueryUserToken failed: %d", ctypes.get_last_error())
        return False
    h_new = ctypes.c_void_p()
    ok = advapi32.DuplicateTokenEx(
        h_token, MAXIMUM_ALLOWED, None, SECURITY_IMPERSONATION, TOKEN_PRIMARY,
        ctypes.byref(h_new),
    )
    kernel32.CloseHandle(h_token)
    if not ok:
        log.debug("DuplicateTokenEx failed: %d", ctypes.get_last_error())
        return False

    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(STARTUPINFOW)
    si.lpDesktop = "winsta0\\default"
    pi = PROCESS_INFORMATION()
    cmdline = ctypes.create_unicode_buffer(f'"{exe}" {args}'.strip())
    ok = advapi32.CreateProcessAsUserW(
        h_new, exe, cmdline, None, None, False,
        CREATE_UNICODE_ENVIRONMENT | CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS,
        None, None, ctypes.byref(si), ctypes.byref(pi),
    )
    err = ctypes.get_last_error()
    kernel32.CloseHandle(h_new)
    if not ok:
        log.debug("CreateProcessAsUserW failed: %d", err)
        return False
    kernel32.CloseHandle(pi.hProcess)
    kernel32.CloseHandle(pi.hThread)
    return True


def _launch_plain(exe: str, args: str) -> bool:
    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(STARTUPINFOW)
    pi = PROCESS_INFORMATION()
    cmdline = ctypes.create_unicode_buffer(f'"{exe}" {args}'.strip())
    ok = kernel32.CreateProcessW(
        exe, cmdline, None, None, False,
        CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS,
        None, None, ctypes.byref(si), ctypes.byref(pi),
    )
    if not ok:
        log.debug("CreateProcessW failed: %d", ctypes.get_last_error())
        return False
    kernel32.CloseHandle(pi.hProcess)
    kernel32.CloseHandle(pi.hThread)
    return True


def launch_main(exe: Optional[str] = None, args: str = "") -> bool:
    """Launch the main process on the interactive desktop. Returns success."""
    target = exe or sys.executable
    if _launch_as_user(target, args):
        log.info("launched main via CreateProcessAsUser: %s", target)
        return True
    if _launch_plain(target, args):
        log.info("launched main via CreateProcess: %s", target)
        return True
    log.error("failed to launch main: %s", target)
    return False