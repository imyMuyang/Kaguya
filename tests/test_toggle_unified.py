"""All manual privacy-screen toggles share one overlay-only path.

Tray menu, hotkey and Web button must not touch the state machine or DPI.
State/DPI are driven exclusively by the Sunshine session lifecycle.
"""

import json
import unittest
import urllib.request
from unittest import mock

from kaguya.core.config import Config
from kaguya.core.state import StateMachine

from tests.test_lock_and_overlay import _make_app


class HotkeyEntryTests(unittest.TestCase):
    def test_hotkey_uses_overlay_only_path(self):
        import kaguya.__main__ as m

        app = _make_app(m)
        with mock.patch.object(app, "toggle_overlay_only_async") as toggle:
            app._on_hotkey()
        toggle.assert_called_once_with()


class TrayEntryTests(unittest.TestCase):
    def test_tray_menu_toggle_uses_overlay_only_path(self):
        from kaguya.tray import app as tray

        fake_app = mock.Mock()
        fake_app.state_name.return_value = "streaming"
        fake_app.privacy_active.return_value = True
        calls = []

        def fake_menu_item(text, action=None, **kwargs):
            calls.append((text, action))
            return object()

        class FakeIcon:
            title = "Kaguya"

            def __init__(self, *args, **kwargs):
                pass

            def run(self):
                pass

            def stop(self):
                pass

            def notify(self, *args, **kwargs):
                pass

            def update_menu(self):
                pass

        with mock.patch.object(tray.pystray, "MenuItem", side_effect=fake_menu_item), \
             mock.patch.object(tray.pystray, "Menu", return_value=object()), \
             mock.patch.object(tray.pystray, "Icon", FakeIcon), \
             mock.patch.object(tray, "_icon_image", return_value=None):
            tray.run(fake_app, Config())

        toggle_actions = [action for text, action in calls if text == "切换隐私屏"]
        self.assertEqual(len(toggle_actions), 1)
        toggle_actions[0](None)
        fake_app.toggle_overlay_only_async.assert_called_once_with()


class WebEntryTests(unittest.TestCase):
    def test_web_toggle_uses_overlay_only_path(self):
        from kaguya.web import server

        fake_app = mock.Mock()
        fake_app.state_name.return_value = "streaming"
        cfg = Config()
        cfg.web.port = 49151
        httpd = server.serve(fake_app, cfg, lambda data: None)
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{cfg.web.port}/api/toggle",
                data=b"",
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                self.assertTrue(json.load(resp)["ok"])
        finally:
            httpd.shutdown()
            httpd.server_close()
        fake_app.toggle_overlay_only_async.assert_called_once_with()


class NoLegacyToggleTests(unittest.TestCase):
    def test_state_machine_exposes_no_toggle_decision_helpers(self):
        import kaguya.__main__ as m
        from kaguya.core import state as state_mod

        self.assertFalse(hasattr(m, "toggle_async"))
        self.assertFalse(hasattr(state_mod, "toggle_decision"))
        self.assertFalse(hasattr(StateMachine, "toggle"))
        # Session-driven transitions remain available.
        for name in ("arm", "start", "stop"):
            self.assertTrue(hasattr(StateMachine, name))


if __name__ == "__main__":
    unittest.main()
