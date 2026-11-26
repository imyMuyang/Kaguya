"""Global hotkey via RegisterHotKey + a hidden message-only window.

Runs its own GetMessage loop on a dedicated thread. No pywin32.
"""

from __future__ import annotations

import ctypes
import threading
from typing import Callable, Optional

from kaguya.log import get_logger

log = get_logger("hotkey")

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
WM_HOTKEY = 0x0312
WM_CLOSE = 0x0010
HWND_MESSAGE = -3

ERROR_CLASS_ALREADY_EXISTS = 1410

HWND = ctypes.c_void_p
UINT = ctypes.c_uint
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HWND, UINT, WPARAM, LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", UINT),
        ("style", UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", HWND),
        ("hIcon", HWND),
        ("hCursor", HWND),
        ("hbrBackground", HWND),
        ("lpszMenuName", ctypes.c_wchar_p),
        ("lpszClassName", ctypes.c_wchar_p),
        ("hIconSm", HWND),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", HWND),
        ("message", UINT),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", ctypes.c_uint32),
        ("pt_x", ctypes.c_long),
        ("pt_y", ctypes.c_long),
    ]


_keep_alive: list[object] = []

# One configured pair shared by every call. The default c_int signatures
# truncate pointer-sized HWND/HMODULE on 64-bit Windows: GetModuleHandleW
# returned a truncated instance and CreateWindowExW's HWND_MESSAGE parent was
# passed as a 32-bit int, so window creation failed with a misleading error 0
# (ctypes.windll does not populate get_last_error). Explicit signatures fix
# both, and use_last_error makes the real Win32 error visible in logs.
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.DefWindowProcW.argtypes = [HWND, UINT, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = ctypes.c_ushort
user32.CreateWindowExW.argtypes = [
    ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    HWND, HWND, HWND, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = HWND
user32.RegisterHotKey.argtypes = [HWND, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
user32.RegisterHotKey.restype = ctypes.c_int
user32.UnregisterHotKey.argtypes = [HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = ctypes.c_int
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), HWND, ctypes.c_uint, ctypes.c_uint]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.PostMessageW.argtypes = [HWND, ctypes.c_uint, WPARAM, LPARAM]
user32.PostMessageW.restype = ctypes.c_int
user32.DestroyWindow.argtypes = [HWND]
user32.DestroyWindow.restype = ctypes.c_int
user32.PostQuitMessage.argtypes = [ctypes.c_int]
kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
kernel32.GetModuleHandleW.restype = HWND


_HOTKEY_ID = 1


def parse_keys(spec: str) -> Optional[tuple[int, int]]:
    """Parse e.g. ``ctrl+alt+b`` into (modifiers, virtual-key code)."""
    mods = 0
    key: Optional[str] = None
    for part in spec.lower().split("+"):
        part = part.strip()
        if part in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif part == "alt":
            mods |= MOD_ALT
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part in ("win", "super", "meta"):
            mods |= MOD_WIN
        elif part:
            key = part
    if key is None:
        return None
    vk = _vk_for(key)
    if vk is None:
        return None
    return mods, vk


def _vk_for(key: str) -> Optional[int]:
    if len(key) == 1 and key.isalnum():
        return ord(key.upper())
    if key.startswith("f") and key[1:].isdigit():
        n = int(key[1:])
        if 1 <= n <= 24:
            return 0x70 + n - 1
    named = {
        "space": 0x20,
        "enter": 0x0D,
        "tab": 0x09,
        "esc": 0x1B,
        "escape": 0x1B,
        "left": 0x25,
        "up": 0x26,
        "right": 0x27,
        "down": 0x28,
    }
    return named.get(key)


class Hotkey:
    def __init__(self, callback: Callable[[], None]) -> None:
        self._callback = callback
        self._thread: Optional[threading.Thread] = None
        self._hwnd: Optional[int] = None
        self._ready = threading.Event()
        self._class_name = "KaguyaHotkey"
        self._mods = 0
        self._vk = 0
        self._start_ok = False

    def start(self, spec: str) -> bool:
        parsed = parse_keys(spec)
        if parsed is None:
            log.error("invalid hotkey spec: %r", spec)
            return False
        if self._thread is not None:
            self.stop()
        self._mods, self._vk = parsed
        self._ready.clear()
        self._start_ok = False
        self._thread = threading.Thread(target=self._run, name="hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._start_ok

    def stop(self) -> None:
        if self._hwnd is not None:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        if self._thread is not None:
            # WM_CLOSE handler calls PostQuitMessage so the loop exits at once.
            self._thread.join(timeout=3.0)
        self._hwnd = None
        self._thread = None
        self._start_ok = False

    def _run(self) -> None:
        hwnd: Optional[int] = None
        try:
            hinstance = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = WNDPROC(self._wndproc)
            wc.hInstance = hinstance
            wc.lpszClassName = self._class_name
            _keep_alive.append(wc.lpfnWndProc)
            if user32.RegisterClassExW(ctypes.byref(wc)) == 0:
                err = ctypes.get_last_error()
                # The class lives for the process lifetime; stop/start sees 1410.
                if err != ERROR_CLASS_ALREADY_EXISTS:
                    log.error("RegisterClassExW failed: %d", err)
                    return

            hwnd = user32.CreateWindowExW(
                0, self._class_name, "KaguyaHotkey", 0, 0, 0, 0, 0,
                HWND_MESSAGE, None, hinstance, None,
            )
            if not hwnd:
                log.error("CreateWindowExW failed: %d", ctypes.get_last_error())
                return
            self._hwnd = hwnd

            if not user32.RegisterHotKey(hwnd, _HOTKEY_ID, self._mods, self._vk):
                log.error("RegisterHotKey failed: %d", ctypes.get_last_error())
                return
            self._start_ok = True

            msg = MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            log.exception("hotkey thread failed")
        finally:
            if not self._start_ok and hwnd:
                user32.DestroyWindow(hwnd)
            self._hwnd = None
            self._ready.set()

    def _wndproc(self, hwnd, message, wparam, lparam):
        if message == WM_HOTKEY:
            try:
                self._callback()
            except Exception:
                log.exception("hotkey callback failed")
            return 0
        if message == WM_CLOSE:
            user32.UnregisterHotKey(hwnd, _HOTKEY_ID)
            user32.DestroyWindow(hwnd)
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)
