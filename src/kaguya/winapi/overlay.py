"""Privacy-screen overlay window.

A layered, topmost, click-through, non-activating, tool window that is excluded
from capture via ``WDA_EXCLUDEFROMCAPTURE`` (0x11). It shows either a solid
black fill or a local image drawn through ``UpdateLayeredWindow``, is
re-asserted topmost every 100ms and refuses ``Alt+F4`` (WM_CLOSE). Runs its own
message loop on a dedicated thread.
"""

from __future__ import annotations

import ctypes
import threading
from pathlib import Path
from typing import Optional

from kaguya.log import get_logger, notify
from kaguya.winapi.overlay_image import prepare_image, resolve_image_path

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
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
BI_RGB = 0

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

# Periodic re-topmost: system UI (taskbar, IME candidate, Start menu) can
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


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", ctypes.c_uint32 * 1),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


_keep_alive: list[object] = []

# Window classes that commonly float above a topmost privacy overlay.
_SUPPRESS_CLASSES = (
    "Shell_TrayWnd",       # taskbar
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",   # Start menu / UWP popups / IME candidates
    "Windows.UI.Composition.DesktopWindowContentBridge",
    "IME",
    "CiceroUIWndFrame",
    "MSCTFIME UI",
    "Default IME",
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
user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(RECT)]
user32.GetClassNameW.argtypes = [HWND, ctypes.c_wchar_p, ctypes.c_int]
user32.EnumWindows.argtypes = [ENUMWINDOWS, LPARAM]
user32.UpdateLayeredWindow.argtypes = [
    HWND, HWND, ctypes.POINTER(POINT), ctypes.POINTER(SIZE), HWND,
    ctypes.POINTER(POINT), ctypes.c_uint32, ctypes.POINTER(BLENDFUNCTION),
    ctypes.c_uint32,
]
user32.UpdateLayeredWindow.restype = ctypes.c_int

gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
gdi32.CreateSolidBrush.argtypes = [ctypes.c_uint32]
gdi32.CreateSolidBrush.restype = HWND
gdi32.CreateCompatibleDC.argtypes = [HWND]
gdi32.CreateCompatibleDC.restype = HWND
gdi32.CreateDIBSection.argtypes = [
    HWND, ctypes.POINTER(BITMAPINFO), ctypes.c_uint,
    ctypes.POINTER(ctypes.c_void_p), HWND, ctypes.c_uint,
]
gdi32.CreateDIBSection.restype = HWND
gdi32.SelectObject.argtypes = [HWND, HWND]
gdi32.SelectObject.restype = HWND
gdi32.DeleteObject.argtypes = [HWND]
gdi32.DeleteDC.argtypes = [HWND]

kernel32 = ctypes.WinDLL("kernel32")
kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
kernel32.GetModuleHandleW.restype = HWND


def _suppress_system_windows(own_hwnd: int) -> None:
    """Drop known system popups below the overlay in Z order."""
    buf = ctypes.create_unicode_buffer(256)

    @ENUMWINDOWS
    def callback(hwnd, _lparam):
        if not hwnd or hwnd == own_hwnd:
            return True
        if not user32.IsWindowVisible(hwnd):
            return True
        user32.GetClassNameW(hwnd, buf, 256)
        if buf.value in _SUPPRESS_CLASSES:
            user32.SetWindowPos(
                hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
        return True

    user32.EnumWindows(callback, 0)


def _draw_layered_image(hwnd: int, pixels: bytes, width: int, height: int) -> None:
    """Replace the layered window content with a top-down BGRA bitmap."""
    hdc = gdi32.CreateCompatibleDC(None)
    if not hdc:
        raise OSError(f"CreateCompatibleDC failed: {ctypes.get_last_error()}")
    hbitmap = None
    try:
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down rows match Pillow output
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bits = ctypes.c_void_p()
        hbitmap = gdi32.CreateDIBSection(
            hdc, ctypes.byref(bmi), BI_RGB, ctypes.byref(bits), None, 0
        )
        if not hbitmap or not bits.value:
            raise OSError(f"CreateDIBSection failed: {ctypes.get_last_error()}")
        ctypes.memmove(bits, pixels, len(pixels))
        old = gdi32.SelectObject(hdc, hbitmap)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        # pptDst/psize MUST be explicit. Passing None makes the API compute a
        # zero-size destination in a DPI-aware process: the call still returns
        # TRUE but paints into a 0x0 rect, leaving the overlay fully transparent.
        rect = RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise OSError(f"GetWindowRect failed: {ctypes.get_last_error()}")
        dst = POINT(rect.left, rect.top)
        size = SIZE(width, height)
        src = POINT(0, 0)
        if not user32.UpdateLayeredWindow(
            hwnd, None, ctypes.byref(dst), ctypes.byref(size), hdc,
            ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA,
        ):
            raise OSError(f"UpdateLayeredWindow failed: {ctypes.get_last_error()}")
        if old:
            gdi32.SelectObject(hdc, old)
    finally:
        if hbitmap:
            gdi32.DeleteObject(hbitmap)
        gdi32.DeleteDC(hdc)


class Overlay:
    def __init__(
        self,
        image: str = "",
        image_mode: str = "cover",
        image_dir: Optional[Path] = None,
    ) -> None:
        self._hwnd: Optional[int] = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._class_name = "KaguyaOverlay"
        self._image = image
        self._image_mode = image_mode
        self._image_dir = image_dir

    def is_available(self) -> bool:
        return self._hwnd is not None

    def start(self, image=None, image_mode=None, image_dir=None) -> bool:
        # Config can change via the Web page after this instance was built.
        # Take the latest values on every start so a saved image takes effect
        # the next time the overlay rises, even in a long-running tray process.
        if image is not None:
            self._image = image
        if image_mode is not None:
            self._image_mode = image_mode
        if image_dir is not None:
            self._image_dir = image_dir
        if self._thread is not None:
            return True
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
                # overlay start (after a manual toggle or reconnect) sees
                # 1410. That is fine — reuse the already-registered class.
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
            # Create hidden: a layered window's content must be installed
            # before it becomes visible, otherwise the first frame flashes.
            hwnd = user32.CreateWindowExW(
                ex_style,
                self._class_name,
                "Kaguya",
                WS_POPUP,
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

            image_shown = False
            path = (
                resolve_image_path(self._image, self._image_dir)
                if self._image_dir is not None else None
            )
            if path is not None:
                try:
                    pixels = prepare_image(path, (cx, cy), self._image_mode)
                    _draw_layered_image(hwnd, pixels, cx, cy)
                    image_shown = True
                    log.info("overlay image: %s (%s)", path, self._image_mode)
                except Exception:
                    # A broken image must never leave the desktop exposed:
                    # fall back to solid black and tell the user why.
                    log.exception("overlay image failed; using solid black")
                    notify("Kaguya 隐私屏", "图片加载失败，已改用纯黑遮罩，请查看日志")
            # UpdateLayeredWindow and SetLayeredWindowAttributes are mutually
            # exclusive: mixing them leaves layered content undefined.
            if not image_shown:
                user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
            if not user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
                log.error("SetWindowDisplayAffinity failed: %d", ctypes.get_last_error())
            user32.SetWindowPos(
                hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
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
            _suppress_system_windows(hwnd)
            user32.SetWindowPos(
                hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
            )
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)