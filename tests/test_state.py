import unittest

from kaguya.core.state import State, StateMachine


class StateTest(unittest.TestCase):
    def test_transitions(self):
        log = []
        sm = StateMachine(lambda: log.append("start"), lambda: log.append("stop"))
        self.assertIs(sm.state, State.IDLE)
        self.assertTrue(sm.start())
        self.assertIs(sm.state, State.STREAMING)
        self.assertFalse(sm.start())  # idempotent
        self.assertTrue(sm.stop())
        self.assertIs(sm.state, State.IDLE)
        self.assertEqual(log, ["start", "stop"])

    def test_pending_then_start(self):
        log = []
        sm = StateMachine(lambda: log.append("start"), lambda: log.append("stop"))
        self.assertTrue(sm.arm())
        self.assertIs(sm.state, State.PENDING)
        self.assertTrue(sm.pending)
        self.assertFalse(sm.arm())  # only from IDLE
        self.assertTrue(sm.start())  # PENDING -> STREAMING
        self.assertIs(sm.state, State.STREAMING)
        self.assertEqual(log, ["start"])
        self.assertTrue(sm.stop())
        self.assertEqual(log, ["start", "stop"])

    def test_callback_exception_swallowed(self):
        def boom():
            raise RuntimeError("x")

        sm = StateMachine(boom, boom)
        self.assertTrue(sm.start())  # must not raise
        self.assertTrue(sm.stop())


class StateNotificationOrderTest(unittest.TestCase):
    def test_change_notified_after_privacy_side_effects(self):
        # Simulates the tray observer reading privacy_active() in on_change.
        active = False
        seen = []

        def raise_overlay():
            nonlocal active
            active = True

        def tear_down_overlay():
            nonlocal active
            active = False

        def on_change(state):
            seen.append((state, active))

        sm = StateMachine(
            raise_overlay, tear_down_overlay, on_change=on_change
        )
        sm.start()
        sm.stop()
        self.assertEqual(
            seen,
            [(State.STREAMING, True), (State.IDLE, False)],
        )


if __name__ == "__main__":
    unittest.main()