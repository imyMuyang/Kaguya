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

    def test_toggle(self):
        sm = StateMachine(lambda: None, lambda: None)
        sm.toggle()
        self.assertTrue(sm.streaming)
        sm.toggle()
        self.assertFalse(sm.streaming)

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

    def test_toggle_from_pending_stops(self):
        sm = StateMachine(lambda: None, lambda: None)
        sm.arm()
        sm.toggle()
        self.assertIs(sm.state, State.IDLE)

    def test_callback_exception_swallowed(self):
        def boom():
            raise RuntimeError("x")

        sm = StateMachine(boom, boom)
        self.assertTrue(sm.start())  # must not raise
        self.assertTrue(sm.stop())


if __name__ == "__main__":
    unittest.main()