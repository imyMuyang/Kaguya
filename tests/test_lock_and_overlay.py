"""Tests for auto-lock, web overlay-only toggle and tray state push."""

import unittest
from unittest import mock

from kaguya.core.config import Config
from kaguya.core.state import State, StateMachine


def _make_app(m, *, lock=True, remote=True):
    cfg = Config()
    cfg.privacy.lock_after_stream = lock
    with mock.patch("kaguya.__main__.discover_log_path", return_value=None), \
         mock.patch("kaguya.__main__.SunshineSession"), \
         mock.patch("kaguya.__main__.Overlay") as overlay_cls, \
         mock.patch("kaguya.__main__.Hotkey"), \
         mock.patch("kaguya.__main__.monitor.MonitorOffFallback"):
        app = m.KaguyaApp(cfg)
    app._overlay = overlay_cls.return_value
    app._overlay.is_available.return_value = False
    app._overlay.start.return_value = True
    app._remote_active = mock.Mock(return_value=remote)
    return app


class AutoLockTests(unittest.TestCase):
    def _app_module(self):
        import kaguya.__main__ as m
        return m

    def test_lock_called_when_enabled(self):
        m = self._app_module()
        app = _make_app(m, lock=True)
        with mock.patch("kaguya.__main__.time.sleep"), \
             mock.patch("kaguya.__main__.lock.lock_workstation") as lock_ws, \
             mock.patch("kaguya.__main__.threading.Thread") as thread_cls:
            app._request_exit()
            target = thread_cls.call_args.kwargs.get("target")
            # finish() is the Thread target; execute it inline to assert.
            target()
        lock_ws.assert_called_once()

    def test_lock_skipped_when_disabled(self):
        m = self._app_module()
        app = _make_app(m, lock=False)
        with mock.patch("kaguya.__main__.time.sleep"), \
             mock.patch("kaguya.__main__.lock.lock_workstation") as lock_ws, \
             mock.patch("kaguya.__main__.threading.Thread") as thread_cls:
            app._request_exit()
            thread_cls.call_args.kwargs.get("target")()
        lock_ws.assert_not_called()

    def test_config_roundtrip(self):
        from kaguya.core import config as config_mod
        cfg = config_mod._coerce({"privacy": {"lock_after_stream": False}})
        self.assertFalse(cfg.privacy.lock_after_stream)
        self.assertIn("lock_after_stream = false", config_mod._dump(cfg))
        cfg2 = config_mod._coerce({})
        self.assertTrue(cfg2.privacy.lock_after_stream)

    def test_on_save_updates_flag(self):
        m = self._app_module()
        app = _make_app(m, lock=True)
        with mock.patch.object(m.config_mod, "save"), mock.patch.object(m, "notify"):
            app._on_save({"privacy": {"lock_after_stream": False}})
        self.assertFalse(app.config.privacy.lock_after_stream)


class OverlayOnlyTests(unittest.TestCase):
    def _app_module(self):
        import kaguya.__main__ as m
        return m

    def test_raise_denied_without_remote_alerts(self):
        m = self._app_module()
        app = _make_app(m, remote=False)
        with mock.patch.object(m, "alert") as alert:
            app._toggle_overlay_only()
        app._overlay.start.assert_not_called()
        self.assertIn("未建立远控连接", alert.call_args[0][1])

    def test_overlay_start_failure_alerts(self):
        m = self._app_module()
        app = _make_app(m, remote=True)
        app._overlay.start.return_value = False
        with mock.patch.object(m, "alert") as alert:
            app._toggle_overlay_only()
        self.assertIn("启动失败", alert.call_args[0][1])

    def test_overlay_start_exception_alerts(self):
        m = self._app_module()
        app = _make_app(m, remote=True)
        app._overlay.start.side_effect = RuntimeError("boom")
        with mock.patch.object(m, "alert") as alert:
            app._toggle_overlay_only()  # must not raise
        self.assertIn("启动失败", alert.call_args[0][1])

    def test_raise_with_remote_does_not_touch_state(self):
        m = self._app_module()
        app = _make_app(m, remote=True)
        state_before = app.state.state
        with mock.patch.object(m, "notify"):
            app._toggle_overlay_only()
        app._overlay.start.assert_called_once()
        self.assertIs(app.state.state, state_before)
        self.assertFalse(app._dpi_active)

    def test_lower_existing_overlay(self):
        m = self._app_module()
        app = _make_app(m, remote=True)
        app._overlay.is_available.return_value = True
        with mock.patch.object(m, "notify"):
            app._toggle_overlay_only()
        app._overlay.stop.assert_called_once()
        app._remote_active.assert_not_called()

    def test_monitoroff_raise_and_lower(self):
        m = self._app_module()
        app = _make_app(m, remote=True)
        app.config.privacy.method = "monitoroff"
        with mock.patch.object(m, "notify"):
            app._toggle_overlay_only()
        self.assertTrue(app._monitor_active)
        app._monitor.start.assert_called_once()
        with mock.patch.object(m, "notify"):
            app._toggle_overlay_only()
        self.assertFalse(app._monitor_active)
        app._monitor.stop.assert_called_once()


class StateChangeTests(unittest.TestCase):
    def test_callback_fires_on_each_transition(self):
        seen = []
        sm = StateMachine(lambda: None, lambda: None, on_change=seen.append)
        sm.arm()
        sm.start()
        sm.stop()
        self.assertEqual(seen, [State.PENDING, State.STREAMING, State.IDLE])

    def test_callback_exception_is_swallowed(self):
        def boom(_state):
            raise RuntimeError("x")
        sm = StateMachine(lambda: None, lambda: None, on_change=boom)
        self.assertTrue(sm.start())  # must not raise
        self.assertTrue(sm.stop())

    def test_no_callback_is_safe(self):
        sm = StateMachine(lambda: None, lambda: None)
        self.assertTrue(sm.arm())
        self.assertTrue(sm.start())
        self.assertTrue(sm.stop())

    def test_app_forwards_to_tray_callback(self):
        m = __import__("kaguya.__main__", fromlist=["KaguyaApp"])
        app = _make_app(m)
        seen = []
        app.set_state_change_callback(seen.append)
        app.state.arm()
        self.assertEqual(seen, ["pending"])


if __name__ == "__main__":
    unittest.main()
