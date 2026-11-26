"""Session supervisor: PENDING activation and watchdog auto-revert.

Timing rules live here instead of in the tray layer so they can be unit-tested
without any Windows GUI dependencies.
"""

from __future__ import annotations

import threading
import time
from contextlib import AbstractContextManager, nullcontext
from _thread import LockType
from typing import Callable, Iterable

from kaguya.core import detect
from kaguya.core.state import State, StateMachine
from kaguya.core.sunshine import SunshineSession
from kaguya.log import get_logger, notify

log = get_logger("supervisor")

PENDING_INTERVAL = 1.0
WATCHDOG_INTERVAL = 2.0

Probe = Callable[[Iterable[int]], bool]


class Supervisor:
    """Poll for a real connection; never revert before one has been seen."""

    def __init__(
        self,
        state: StateMachine,
        ports: Iterable[int],
        *,
        watchdog: bool = True,
        grace_seconds: float = 5,
        probe: Probe | None = None,
        on_auto_stop: Callable[[], None] | None = None,
        on_after_auto_stop: Callable[[], None] | None = None,
        lock: LockType | None = None,
        clock: Callable[[], float] | None = None,
        session: SunshineSession | None = None,
    ) -> None:
        self._state = state
        self._ports = tuple(ports)
        self._watchdog = watchdog
        self._grace = max(0.0, float(grace_seconds))
        self._probe: Probe = probe or self._default_probe
        self._session = session
        self._on_auto_stop = on_auto_stop or self._default_auto_stop
        self._on_after_auto_stop = on_after_auto_stop
        self._lock = lock
        self._clock = clock or time.monotonic
        self._last_state = state.state
        self._armed = False
        self._missing_since: float | None = None

    def _default_probe(self, ports: Iterable[int]) -> bool:
        # TCP ESTABLISHED is only present during the RTSP handshake; Moonlight
        # streams over UDP. A live Sunshine session (log + process) is the
        # authoritative signal, so prefer it when configured.
        if self._session is not None:
            alive = self._session.alive()
            if alive is not None:
                return alive
        return bool(detect.match_ports(ports))

    @staticmethod
    def _default_auto_stop() -> None:
        notify("Kaguya", "检测到远控已结束，自动恢复隐私屏与 DPI")

    @property
    def armed(self) -> bool:
        return self._armed

    def interval(self) -> float:
        """Polling cadence: 1s while pending/idle, 2s while streaming."""
        if self._state.state is State.STREAMING:
            return WATCHDOG_INTERVAL
        return PENDING_INTERVAL

    def run(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            self.tick()
            if stop_event.wait(self.interval()):
                break

    def tick(self) -> None:
        """Run one probe/decision cycle (public for deterministic tests)."""
        state = self._state.state
        if state is not self._last_state:
            # A new session must prove a real connection before the watchdog arms.
            self._reset()
            self._last_state = state

        if state is State.PENDING:
            self._pending_tick()
        elif state is State.STREAMING and self._watchdog:
            self._watchdog_tick()
        else:
            self._reset()

    def _reset(self) -> None:
        self._armed = False
        self._missing_since = None

    def _pending_tick(self) -> None:
        if not self._probe_once():
            self._reset()
            return
        # The ESTABLISHED connection that triggers activation also arms the watchdog.
        self._arm()
        with self._transition_lock():
            self._state.start()
        self._last_state = self._state.state

    def _watchdog_tick(self) -> None:
        if self._probe_once():
            self._arm()
            return
        if not self._armed:
            # Wrong ports / no connection ever seen: never auto-revert.
            return

        now = self._clock()
        if self._missing_since is None:
            self._missing_since = now
        elapsed = now - self._missing_since
        if elapsed >= self._grace:
            log.warning("watchdog: no connection for %.1fs, auto-reverting", elapsed)
            self._on_auto_stop()
            with self._transition_lock():
                self._state.stop()
            self._reset()
            self._last_state = State.IDLE
            if self._on_after_auto_stop is not None:
                self._on_after_auto_stop()

    def _probe_once(self) -> bool:
        try:
            return bool(self._probe(self._ports))
        except Exception:
            log.exception("port probe failed; treating as no connection")
            return False

    def _arm(self) -> None:
        if not self._armed:
            log.info("watchdog armed: connection detected")
        self._armed = True
        self._missing_since = None

    def _transition_lock(self) -> AbstractContextManager[object]:
        if self._lock is not None:
            return self._lock
        return nullcontext()
