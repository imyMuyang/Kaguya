"""Lock the Windows workstation after a remote session ends.

``LockWorkStation`` switches to the secure logon desktop. Per MSDN it is
asynchronous: a nonzero return only means the request was initiated, not that
the screen is already locked. It never blocks waiting for the user to unlock.
"""

from __future__ import annotations

import ctypes

from kaguya.log import get_logger

log = get_logger("lock")


def lock_workstation() -> bool:
    """Request a workstation lock. Returns False if the API call failed.

    Must run on the interactive desktop with a logged-on user; otherwise the
    OS silently ignores the request even though the return value is nonzero.
    """
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.LockWorkStation.argtypes = []
    user32.LockWorkStation.restype = ctypes.c_int
    ok = bool(user32.LockWorkStation())
    if ok:
        log.info("workstation lock requested")
    else:
        log.warning("LockWorkStation failed: %d", ctypes.get_last_error())
    return ok
