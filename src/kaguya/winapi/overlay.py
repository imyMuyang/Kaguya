"""Privacy-screen overlay window.

A layered, topmost, click-through, non-activating, tool window that is excluded
from capture via ``WDA_EXCLUDEFROMCAPTURE`` (0x11). It is re-asserted topmost
every second and refuses ``Alt+F4`` (WM_CLOSE). Runs its own message loop on a
dedicated thread.
"""

from __future__ import annotations

import ctypes
import threading
from typing import Optional

from kaguya.log import get_logger

log = get_logger("overlay")

WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000

LWA_ALPHA = 0x02
WDA_EXCLUDEFROMCAPTURE = 0x11

HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SW_SHOW = 5

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_TIMER = 0x0113
WM_APP = 0x8000
WM_SETTOPMOST = WM_APP + 1

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

CS_HREDRAW = 0x0002
CS_VREDRAW = 0x0001
IDC_ARROW = 32512
COLOR_WINDOW = 5

ERROR_CLASS_ALREADY_EXISTS = 1410

# Aggressive re-topmost: system UI (taskbar, IME candidate, Start menu) can
# otherwise appear above the privacy screen on the physical display.
TOPMOST_INTERVAL_MS = 100
HWND_NOTOPMOST = -2
SWP_NOZORDER = 0x0004
SWP_SHOWWINDOW = 0x0040
GW_OWNER = 4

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

GWL_EXSTYLE = -20

# Window classes that can float above a topmost privacy overlay on the
# physical display: taskbar, taskbar thumbnail previews, Task View (Win+Tab),
# Start menu and IME candidate popups. Exact names plus prefixes, because UWP
#/DWM popups use generated class names that vary across Windows builds.
_SUPPRESS_CLASSES = frozenset({
    "Shell_TrayWnd",                              # taskbar
    "Shell_SecondaryTrayWnd",
    "TaskListThumbnailWnd",                       # taskbar hover thumbnail
    "MultitaskingViewFrame",                      # Task View (Win+Tab)
    "TaskSwitcherOverlayWnd",
    "Windows.UI.Core.CoreWindow",
    "Windows.UI.Composition.DesktopWindowContentBridge",
    "XamlExplorerHostIslandWindow",
    "IME",
    "CiceroUIWndFrame",
    "MSCTFIME UI",
    "Default IME",
})

_SUPPRESS_CLASS_PREFIXES = (
    "Windows.UI.",
    "Windows.Internal.",
    "Xaml",
)

ENUMWINDOWS = ctypes.WINFUNCTYPE(ctypes.c_bool, HWND, LPARAM)

# One configured instance shared by every call. On 64-bit Windows the default
# ctypes signatures truncate HWND/LPARAM (pointer-sized) values to c_int, which
# makes DefWindowProcW/CreateWindowExW raise OverflowError and silently break
# the window procedure. Explicit signatures avoid that.
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.DefWindowProcW.argtypes = [HWND, UINT, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = ctypes.c_ushort
user32.CreateWindowExW.restype = HWND
user32.CreateWindowExW.argtypes = [
    ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    HWND, HWND, HWND, ctypes.c_void_p,
]
user32.LoadCursorW.argtypes = [HWND, ctypes.c_uint32]
user32.LoadCursorW.restype = HWND
user32.SetWindowPos.argtypes = [
    HWND, HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint
]
user32.SetLayeredWindowAttributes.argtypes = [
    HWND, ctypes.c_uint32, ctypes.c_ubyte, ctypes.c_uint32
]
user32.SetWindowDisplayAffinity.argtypes = [HWND, ctypes.c_uint32]
user32.SetTimer.argtypes = [HWND, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), HWND, ctypes.c_uint, ctypes.c_uint]
user32.PostMessageW.argtypes = [HWND, ctypes.c_uint, WPARAM, LPARAM]
user32.DestroyWindow.argtypes = [HWND]
user32.IsWindowVisible.argtypes = [HWND]
user32.GetClassNameW.argtypes = [HWND, ctypes.c_wchar_p, ctypes.c_int]
user32.EnumWindows.argtypes = [ENUMWINDOWS, LPARAM]
user32.GetWindowLongW.argtypes = [HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long

gdi32 = ctypes.WinDLL("gdi32")
gdi32.CreateSolidBrush.argtypes = [ctypes.c_uint32]
gdi32.CreateSolidBrush.restype = HWND

kernel32 = ctypes.WinDLL("kernel32")
kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
kernel32.GetModuleHandleW.restype = HWND


def should_suppress(class_name: str, ex_style: int) -> bool:
    """Whether a top-level window can float above the privacy overlay.

    DWM-composed previews (taskbar thumbnails, Task View) often report as
    invisible, so visibility is deliberately not consulted here. Known popup
    classes match by exact name or prefix; as a catch-all, any window that is
    itself topmost is suppressed so nothing can stack above the black screen.
    """
    if not class_name:
        return False
    if class_name in _SUPPRESS_CLASSES:
        return True
    if class_name.startswith(_SUPPRESS_CLASS_PREFIXES):
        return True
    return bool(ex_style & WS_EX_TOPMOST)


def _suppress_system_windows(own_hwnd: int) -> None:
    """Drop system popups and other topmost windows below the overlay."""
    buf = ctypes.create_unicode_buffer(256)

    @ENUMWINDOWS
    def callback(hwnd, _lparam):
        if not hwnd or hwnd == own_hwnd:
            return True
        user32.GetClassNameW(hwnd, buf, 256)
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if should_suppress(buf.value, ex_style):
            user32.SetWindowPos(
                hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
        return True

    user32.EnumWindows(callback, 0)


class Overlay:
    def __init__(self) -> None:
        self._hwnd: Optional[int] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._class_name = "KaguyaOverlay"
        self._aggressive = True

    def is_available(self) -> bool:
        return self._hwnd is not None

    def start(self, *, aggressive: bool = True) -> bool:
        if self._thread is not None:
            return True
        self._aggressive = aggressive
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="overlay", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._hwnd is not None

    def stop(self) -> None:
        if self._hwnd is not None:
            user32.PostMessageW(self._hwnd, WM_SETTOPMOST, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        self._hwnd = None
        self._thread = None

    def _run(self) -> None:
        hinstance = kernel32.GetModuleHandleW(None)

        try:
            brush = gdi32.CreateSolidBrush(0x000000)
            _keep_alive.append(brush)

            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.style = CS_HREDRAW | CS_VREDRAW
            wc.lpfnWndProc = WNDPROC(self._wndproc)
            wc.hInstance = hinstance
            wc.hCursor = user32.LoadCursorW(None, IDC_ARROW)
            wc.hbrBackground = brush
            wc.lpszClassName = self._class_name
            _keep_alive.append(wc.lpfnWndProc)
            if user32.RegisterClassExW(ctypes.byref(wc)) == 0:
                err = ctypes.get_last_error()
                # The class persists for the life of the process, so a second
                # overlay start (after a 5s test, or reconnect) sees 1417. That
                # is fine — just reuse the already-registered class.
                if err != ERROR_CLASS_ALREADY_EXISTS:
                    log.error("RegisterClassExW failed: %d", err)
                    return

            x = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
            y = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
            cx = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
            cy = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)

            ex_style = (
                WS_EX_TOPMOST
                | WS_EX_TRANSPARENT
                | WS_EX_TOOLWINDOW
                | WS_EX_LAYERED
                | WS_EX_NOACTIVATE
            )
            hwnd = user32.CreateWindowExW(
                ex_style,
                self._class_name,
                "Kaguya",
                WS_POPUP | WS_VISIBLE,
                x,
                y,
                cx,
                cy,
                None,
                None,
                hinstance,
                None,
            )
            if not hwnd:
                log.error("CreateWindowExW failed: %d", ctypes.get_last_error())
                return
            self._hwnd = hwnd

            user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
            if not user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
                log.error("SetWindowDisplayAffinity failed: %d", ctypes.get_last_error())
            user32.SetWindowPos(
                hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
            )
            user32.SetTimer(hwnd, 1, TOPMOST_INTERVAL_MS, None)

            msg = MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            self._hwnd = None
        finally:
            self._ready.set()

    def _wndproc(self, hwnd, message, wparam, lparam):
        if message == WM_CLOSE:
            return 0
        if message == WM_SETTOPMOST:
            user32.DestroyWindow(hwnd)
            return 0
        if message == WM_TIMER:
            # Only push system popups down during a real remote session. Doing
            # so during the 5s test can disturb Sunshine's capture and drop the
            # client; the test only needs a plain topmost overlay.
            if self._aggressive:
                _suppress_system_windows(hwnd)
            user32.SetWindowPos(
                hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
            )
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)