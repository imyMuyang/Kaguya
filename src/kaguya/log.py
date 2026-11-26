"""Logging, tray-notification and error-dialog plumbing.

Routine messages go to the log and (optionally) a tray balloon; unrecoverable
errors use ``alert()`` to show a modal message box so the user cannot miss them.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from pathlib import Path
from typing import Callable, Optional

Notifier = Callable[[str, str], None]

_notifier: Optional[Notifier] = None
_configured = False


def set_notifier(notifier: Optional[Notifier]) -> None:
    """Register a callable(title, message) used to surface tray balloons."""
    global _notifier
    _notifier = notifier


def notify(title: str, message: str) -> None:
    """Log a user-facing message and forward it to the tray notifier."""
    logging.getLogger("kaguya").info("%s: %s", title, message)
    if _notifier is not None:
        try:
            _notifier(title, message)
        except Exception:  # never let notification failures propagate
            logging.getLogger("kaguya").exception("notify failed")


def alert(title: str, message: str) -> None:
    """Show a modal message box (on a daemon thread so callers never block).

    Used for unrecoverable errors such as the privacy overlay failing to start,
    where silently falling back could expose the desktop during a remote session.
    """
    logging.getLogger("kaguya").error("ALERT %s: %s", title, message)

    def _show() -> None:
        try:
            MB_OK = 0x00000000
            MB_ICONERROR = 0x00000010
            MB_TOPMOST = 0x00040000
            MB_SETFOREGROUND = 0x00010000
            user32 = ctypes.windll.user32
            user32.MessageBoxW(None, message, title, MB_OK | MB_ICONERROR | MB_TOPMOST | MB_SETFOREGROUND)
        except Exception:
            logging.getLogger("kaguya").exception("alert dialog failed")

    threading.Thread(target=_show, name="alert", daemon=True).start()


def setup(log_path: Path) -> None:
    """Configure file logging. Safe to call multiple times."""
    global _configured
    logger = logging.getLogger("kaguya")
    logger.setLevel(logging.INFO)
    if _configured:
        return
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = logging.FileHandler(log_path, encoding="utf-8")
    except OSError:
        handler = logging.NullHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    logger.addHandler(handler)
    logger.propagate = False
    _configured = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"kaguya.{name}")