"""Tests for prep-cmd tray autostart."""

import unittest
from unittest import mock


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
