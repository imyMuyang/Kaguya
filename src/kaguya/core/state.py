"""Global state machine: IDLE -> PENDING -> STREAMING -> IDLE.

PENDING means "prep-cmd fired, waiting for the client to actually connect".
The heavy lifting (overlay, DPI) is injected as callbacks so this module stays
free of winapi imports and can be unit-tested in isolation.
"""

from __future__ import annotations

import threading
from enum import Enum
from typing import Callable

from kaguya.log import get_logger

log = get_logger("state")


class State(Enum):
    IDLE = "idle"
    PENDING = "pending"
    STREAMING = "streaming"


class StateMachine:
    def __init__(
        self,
        on_enter_streaming: Callable[[], None],
        on_enter_idle: Callable[[], None],
        on_change: Callable[[State], None] | None = None,
    ) -> None:
        self._on_streaming = on_enter_streaming
        self._on_idle = on_enter_idle
        self._on_change = on_change
        self._state = State.IDLE
        self._lock = threading.Lock()

    @property
    def state(self) -> State:
        return self._state

    @property
    def streaming(self) -> bool:
        return self._state is State.STREAMING

    @property
    def pending(self) -> bool:
        return self._state is State.PENDING

    def arm(self) -> bool:
        """IDLE -> PENDING. Wait for a real connection before activating."""
        with self._lock:
            if self._state is not State.IDLE:
                return False
            self._state = State.PENDING
        log.info("state -> PENDING (waiting for client)")
        self._notify_change()
        return True

    def start(self) -> bool:
        """PENDING/IDLE -> STREAMING. Idempotent; True if a transition happened."""
        with self._lock:
            if self._state is State.STREAMING:
                return False
            self._state = State.STREAMING
        log.info("state -> STREAMING")
        self._safe(self._on_streaming)
        # Notify only after the privacy screen is actually up, so observers
        # (tray tooltip/menu) never read a stale privacy_active() value.
        self._notify_change()
        return True

    def stop(self) -> bool:
        """Any -> IDLE. Idempotent; True if a transition happened."""
        with self._lock:
            if self._state is State.IDLE:
                return False
            self._state = State.IDLE
        log.info("state -> IDLE")
        self._safe(self._on_idle)
        # Same as start(): report the restored privacy state, not the one
        # still visible before the overlay was torn down.
        self._notify_change()
        return True

    def _notify_change(self) -> None:
        """Tell observers (e.g. the tray icon) that the state changed.

        Called outside ``self._lock`` so a callback may safely query state.
        """
        if self._on_change is not None:
            self._safe(lambda: self._on_change(self._state))

    @staticmethod
    def _safe(fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:
            log.exception("state callback failed")