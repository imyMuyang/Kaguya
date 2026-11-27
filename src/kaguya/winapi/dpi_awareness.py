"""Declare process DPI awareness so OS-rendered UI stays crisp at scaled DPI.

PyInstaller's generated manifest does not declare DPI awareness, so the process
starts as DPI_UNAWARE. On a 150% display Windows then renders our windows at
100% and bitmap-stretches the result, blurring native popup menus such as the
pystray tray menu. Declaring awareness up front makes Windows render those
menus at real physical pixels instead.

Must be called before any HWND is created (i.e. at the very start of main()).
"""

from __future__ import annotations

import ctypes

from kaguya.log import get_logger

log = get_logger("dpi_awareness")

# DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4 (a pointer-sized value).
_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
_ERROR_ACCESS_DENIED = 5


def enable() -> bool:
    """Best-effort upgrade to per-monitor DPI awareness v2.

    Returns True if the process is DPI-aware afterwards (including the case
    where an external manifest already declared it and the API refuses with
    access denied). Falls back to the older System-DPI-aware API on Windows
    versions predating 1607.
    """
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            if user32.SetProcessDpiAwarenessContext(_PER_MONITOR_AWARE_V2):
                log.info("DPI awareness: PER_MONITOR_AWARE_V2")
                return True
            err = ctypes.get_last_error()
            if err == _ERROR_ACCESS_DENIED:
                # Already declared by a manifest or set earlier - that's fine.
                log.info("DPI awareness already declared externally")
                return True
            log.warning("SetProcessDpiAwarenessContext failed: %d", err)
        # Older Windows: system-wide awareness (still avoids bitmap stretching).
        if hasattr(user32, "SetProcessDPIAware"):
            if user32.SetProcessDPIAware():
                log.info("DPI awareness: SYSTEM (fallback API)")
                return True
            err = ctypes.get_last_error()
            if err == _ERROR_ACCESS_DENIED:
                log.info("DPI awareness already declared externally")
                return True
            log.warning("SetProcessDPIAware failed: %d", err)
    except Exception:
        log.exception("failed to set DPI awareness")
    return False


def current_awareness() -> int:
    """Return 0=unaware, 1=system, 2=per-monitor, -1=query unavailable."""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        ctx = user32.GetThreadDpiAwarenessContext()
        return int(user32.GetAwarenessFromDpiAwarenessContext(ctx))
    except Exception:
        return -1
