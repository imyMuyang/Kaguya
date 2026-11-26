import logging
import unittest

# Probe failures are an expected input in these tests; keep their tracebacks
# out of the test output.
logging.getLogger("kaguya.supervisor").setLevel(logging.CRITICAL)

from kaguya.core.state import State, StateMachine
from kaguya.core.supervisor import PENDING_INTERVAL, WATCHDOG_INTERVAL, Supervisor


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ScriptedProbe:
    """Replays results; the last result is repeated for later calls."""

    def __init__(self, *results: bool) -> None:
        self.results = list(results)
        self.calls = 0

    def __call__(self, ports) -> bool:
        result = self.results[min(self.calls, len(self.results) - 1)]
        self.calls += 1
        return result


class RaisingProbe:
    def __init__(self, succeed_first: bool = False) -> None:
        self.calls = 0
        self.succeed_first = succeed_first

    def __call__(self, ports) -> bool:
        self.calls += 1
        if self.succeed_first and self.calls == 1:
            return True
        raise RuntimeError("port table unavailable")


class FakeEvent:
    def __init__(self, stops_after: int) -> None:
        self.calls = 0
        self.stops_after = stops_after
        self.timeouts: list[float] = []

    def is_set(self) -> bool:
        return self.calls >= self.stops_after

    def wait(self, timeout: float) -> bool:
        self.timeouts.append(timeout)
        self.calls += 1
        return self.calls >= self.stops_after


def make(probe, *, watchdog: bool = True, grace: float = 5, clock=None):
    events: list[str] = []
    sm = StateMachine(lambda: events.append("start"), lambda: events.append("stop"))
    auto: list[str] = []
    sup = Supervisor(
        sm,
        [47989],
        watchdog=watchdog,
        grace_seconds=grace,
        probe=probe,
        on_auto_stop=lambda: auto.append("auto"),
        clock=clock or FakeClock(),
    )
    return sm, sup, events, auto


class SupervisorTest(unittest.TestCase):
    def test_pending_waits_for_real_connection(self):
        sm, sup, events, _ = make(ScriptedProbe(False, False, True))
        sm.arm()
        sup.tick()
        self.assertIs(sm.state, State.PENDING)
        self.assertFalse(sup.armed)
        sup.tick()
        self.assertIs(sm.state, State.PENDING)
        sup.tick()
        self.assertIs(sm.state, State.STREAMING)
        self.assertTrue(sup.armed)
        self.assertEqual(events, ["start"])

    def test_no_auto_revert_before_first_connection(self):
        """Wrong ports / no client ever seen: watchdog stays unarmed."""
        clock = FakeClock()
        sm, sup, events, auto = make(ScriptedProbe(False), clock=clock)
        sm.start()
        for _ in range(8):  # 16s elapsed, far beyond grace=5
            clock.advance(2)
            sup.tick()
        self.assertIs(sm.state, State.STREAMING)
        self.assertFalse(sup.armed)
        self.assertEqual(auto, [])
        self.assertEqual(events, ["start"])

    def test_auto_revert_after_grace_without_connection(self):
        clock = FakeClock()
        sm, sup, events, auto = make(ScriptedProbe(True, False), clock=clock)
        sm.start()
        sup.tick()  # first ESTABLISHED -> armed
        self.assertTrue(sup.armed)
        for _ in range(3):
            clock.advance(2)
            sup.tick()
        self.assertIs(sm.state, State.STREAMING)  # only 4s missing so far
        self.assertEqual(auto, [])
        clock.advance(2)
        sup.tick()  # 6s missing >= grace=5
        self.assertIs(sm.state, State.IDLE)
        self.assertEqual(auto, ["auto"])
        self.assertEqual(events, ["start", "stop"])
        self.assertFalse(sup.armed)

    def test_connection_recovery_restarts_grace(self):
        clock = FakeClock()
        probe = ScriptedProbe(True, False, True, False)
        sm, sup, _, auto = make(probe, grace=3, clock=clock)
        sm.start()
        sup.tick()  # t=0 armed
        clock.advance(2)
        sup.tick()  # t=2 missing
        clock.advance(2)
        sup.tick()  # t=4 live again -> timer reset
        clock.advance(2)
        sup.tick()  # t=6 missing again
        clock.advance(2)
        sup.tick()  # t=8 missing 2s < grace
        self.assertIs(sm.state, State.STREAMING)
        clock.advance(2)
        sup.tick()  # t=10 missing 4s >= grace
        self.assertIs(sm.state, State.IDLE)
        self.assertEqual(auto, ["auto"])

    def test_pending_does_not_activate_on_probe_error(self):
        sm, sup, events, auto = make(RaisingProbe())
        sm.arm()
        for _ in range(4):
            sup.tick()
        self.assertIs(sm.state, State.PENDING)
        self.assertEqual(events, [])
        self.assertEqual(auto, [])

    def test_probe_error_after_arming_counts_as_missing(self):
        clock = FakeClock()
        sm, sup, _, auto = make(RaisingProbe(succeed_first=True), clock=clock)
        sm.start()
        sup.tick()  # armed by the one successful probe
        for _ in range(4):
            clock.advance(2)
            sup.tick()
        self.assertIs(sm.state, State.IDLE)
        self.assertEqual(auto, ["auto"])

    def test_stream_end_from_pending_goes_idle(self):
        sm, sup, events, _ = make(ScriptedProbe(False))
        sm.arm()
        sup.tick()
        sm.stop()
        sup.tick()
        self.assertIs(sm.state, State.IDLE)
        self.assertEqual(events, ["stop"])

    def test_watchdog_disabled_never_reverts(self):
        clock = FakeClock()
        sm, sup, _, auto = make(ScriptedProbe(False), watchdog=False, clock=clock)
        sm.start()
        for _ in range(5):
            clock.advance(2)
            sup.tick()
        self.assertIs(sm.state, State.STREAMING)
        self.assertEqual(auto, [])

    def test_after_auto_stop_fires_after_restore(self):
        """on_after_auto_stop must run once state is back to IDLE (restored)."""
        clock = FakeClock()
        sm = StateMachine(lambda: None, lambda: events.append("stop"))
        events: list[str] = []
        order: list[str] = []
        sup = Supervisor(
            sm,
            [47989],
            probe=ScriptedProbe(True, False),
            on_auto_stop=lambda: order.append("auto"),
            on_after_auto_stop=lambda: (order.append("after"), events.append("state")),
            clock=clock,
        )
        sm.start()
        sup.tick()  # arm (probe True)
        sup.tick()  # first miss -> start grace timer
        clock.advance(6)
        sup.tick()  # grace exceeded -> auto stop
        self.assertIs(sm.state, State.IDLE)
        self.assertEqual(order, ["auto", "after"])
        # state.stop() (the restore) ran before the after callback
        self.assertEqual(events.index("stop"), 0)
        self.assertEqual(events[-1], "state")

    def test_polling_intervals(self):
        sm, sup, _, _ = make(ScriptedProbe(False))
        sm.arm()
        self.assertEqual(sup.interval(), PENDING_INTERVAL)
        event = FakeEvent(stops_after=3)
        sup.run(event)
        self.assertEqual(event.timeouts, [1.0, 1.0, 1.0])

        sm.start()
        self.assertEqual(sup.interval(), WATCHDOG_INTERVAL)
        event = FakeEvent(stops_after=2)
        sup.run(event)
        self.assertEqual(event.timeouts, [2.0, 2.0])


if __name__ == "__main__":
    unittest.main()
