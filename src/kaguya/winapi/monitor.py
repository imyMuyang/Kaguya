"""Monitor power control (fallback for the privacy screen).

``SendMessage(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)`` turns the
display off; ``-1`` turns it back on.

Uses ``SendMessageTimeout`` with ``SMTO_ABORTIFHUNG`` so a hung/unresponsive
top-level window can never block us (a blocking broadcast here previously left
the display stuck off when the process was killed).
"""

from __future__ import annotations

import ctypes
import threading

from kaguya.log import get_logger

log = get_logger("monitor")

HWND_BROADCAST = 0xFFFF
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170
MONITOR_OFF = 2
MONITOR_ON = -1

SMTO_ABORTIFHUNG = 0x0002
_TIMEOUT_MS = 1000


def _send(power: int) -> None:
    user32 = ctypes.windll.user32
    result = ctypes.c_size_t(0)
    user32.SendMessageTimeoutW(
        HWND_BROADCAST,
        WM_SYSCOMMAND,
        SC_MONITORPOWER,
        power,
        SMTO_ABORTIFHUNG,
        _TIMEOUT_MS,
        ctypes.byref(result),
    )


def off() -> None:
    _send(MONITOR_OFF)
    log.info("monitor off requested")


def on() -> None:
    _send(MONITOR_ON)
    log.info("monitor on requested")


class MonitorOffFallback:
    """Background loop that keeps the display off until stopped."""

    def __init__(self, interval: float = 1.0) -> None:
        self._interval = interval
        self._evt = threading.Event()

    def start(self) -> None:
        self._evt.clear()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while not self._evt.is_set():
            try:
                off()
            except Exception:
                log.exception("monitor off failed")
            self._evt.wait(self._interval)

    def stop(self) -> None:
        self._evt.set()
        try:
            on()
        except Exception:
            log.exception("monitor on failed")