"""Tests for toggle decisions and prep-cmd tray autostart."""

import unittest
from unittest import mock

from kaguya.core.state import State, toggle_decision


class ToggleDecisionTests(unittest.TestCase):
    def test_streaming_while_remote_always_stops(self):
        # Even with a live session, an active privacy screen toggles off.
        self.assertEqual(toggle_decision(State.STREAMING, True), "stop")
        self.assertEqual(toggle_decision(State.PENDING, True), "stop")

    def test_idle_with_remote_starts(self):
        # The regression: after a mid-stream toggle dropped to IDLE, the client
        # is still connected and must be able to bring the screen back.
        self.assertEqual(toggle_decision(State.IDLE, True), "start")

    def test_idle_without_remote_denies(self):
        self.assertEqual(toggle_decision(State.IDLE, False), "deny")


class AutostartTests(unittest.TestCase):
    def _app_module(self):
        # Import lazily: __main__ pulls in GUI deps that are only installed on
        # the system Python, which is what runs this suite.
        import kaguya.__main__ as m

        return m

    def test_no_autostart_when_already_reachable(self):
        m = self._app_module()
        with mock.patch.object(m.ipc, "signal", return_value=True) as sig, \
             mock.patch.object(m.launch, "launch_main") as launch:
            self.assertTrue(m.signal_with_autostart("/api/stream-start", autostart=True))
        sig.assert_called_once()
        launch.assert_not_called()

    def test_launches_tray_then_retries(self):
        m = self._app_module()
        counter = {"t": 0.0}

        def fake_clock():
            counter["t"] += 0.3
            return counter["t"]

        with mock.patch.object(m.ipc, "signal", return_value=False), \
             mock.patch.object(m.launch, "launch_main", return_value=True) as launch, \
             mock.patch.object(m.ipc, "read_port", return_value=47989), \
             mock.patch.object(m.ipc, "post", return_value=True) as post, \
             mock.patch.object(m.time, "monotonic", side_effect=fake_clock), \
             mock.patch.object(m.time, "sleep"):
            self.assertTrue(m.signal_with_autostart("/api/stream-start", wait_seconds=1.0))
        launch.assert_called_once()
        post.assert_called()

    def test_autostart_disabled_never_launches(self):
        m = self._app_module()
        with mock.patch.object(m.ipc, "signal", return_value=False), \
             mock.patch.object(m.launch, "launch_main") as launch:
            self.assertFalse(m.signal_with_autostart("/api/stream-end", autostart=False))
        launch.assert_not_called()

    def test_launch_failure_reports_false(self):
        m = self._app_module()
        with mock.patch.object(m.ipc, "signal", return_value=False), \
             mock.patch.object(m.launch, "launch_main", return_value=False) as launch:
            self.assertFalse(m.signal_with_autostart("/api/stream-start"))
        launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
