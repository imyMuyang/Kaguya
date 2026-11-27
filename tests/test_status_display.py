"""Tests for privacy-screen status display (tray + web) and crisp icon."""

import json
import unittest
import urllib.request
from unittest import mock

from PIL import ImageFont

from kaguya.core.config import Config


def _make_app(m, *, remote=True, overlay_available=False):
    cfg = Config()
    with mock.patch("kaguya.__main__.discover_log_path", return_value=None), \
         mock.patch("kaguya.__main__.SunshineSession"), \
         mock.patch("kaguya.__main__.Overlay") as overlay_cls, \
         mock.patch("kaguya.__main__.Hotkey"), \
         mock.patch("kaguya.__main__.monitor.MonitorOffFallback"):
        app = m.KaguyaApp(cfg)
    app._overlay = overlay_cls.return_value
    app._overlay.is_available.return_value = overlay_available
    app._overlay.start.return_value = True
    app._remote_active = mock.Mock(return_value=remote)
    return app


class TrayTextTests(unittest.TestCase):
    def test_format_status_shows_both_state_and_privacy(self):
        from kaguya.tray.app import format_status

        self.assertEqual(format_status("idle", False), "状态: 空闲　隐私屏: 关闭")
        self.assertEqual(format_status("idle", True), "状态: 空闲　隐私屏: 开启")
        self.assertEqual(format_status("pending", False), "状态: 等待连接　隐私屏: 关闭")
        self.assertEqual(format_status("streaming", True), "状态: 远控中　隐私屏: 开启")

    def test_format_status_falls_back_to_raw_value(self):
        from kaguya.tray.app import format_status

        self.assertEqual(format_status("weird", False), "状态: weird　隐私屏: 关闭")


class IconTests(unittest.TestCase):
    def test_icon_is_high_resolution(self):
        from kaguya.tray.app import _icon_image

        img = _icon_image()
        self.assertEqual(img.size, (256, 256))

    def test_loads_truetype_font_on_windows(self):
        from kaguya.tray.app import _load_font

        font = _load_font(150)
        self.assertIsInstance(font, ImageFont.FreeTypeFont)


class PrivacyStatusTests(unittest.TestCase):
    def test_privacy_active_matches_overlay_visibility(self):
        import kaguya.__main__ as m

        app = _make_app(m, overlay_available=True)
        self.assertTrue(app.privacy_active())
        app._overlay.is_available.return_value = False
        self.assertFalse(app.privacy_active())

    def test_monitoroff_privacy_active_uses_flag(self):
        import kaguya.__main__ as m

        app = _make_app(m)
        app.config.privacy.method = "monitoroff"
        self.assertFalse(app.privacy_active())
        app._monitor_active = True
        self.assertTrue(app.privacy_active())

    def test_overlay_toggle_refreshes_ui_without_state_change(self):
        import kaguya.__main__ as m

        app = _make_app(m, remote=True)
        seen = []
        app.set_state_change_callback(seen.append)
        state_before = app.state.state
        with mock.patch.object(m, "notify"):
            app._toggle_overlay_only()
        self.assertIs(app.state.state, state_before)
        self.assertEqual(seen, ["idle"])  # pushed despite no state transition

    def test_ui_refresh_callback_exception_is_swallowed(self):
        import kaguya.__main__ as m

        app = _make_app(m)
        app.set_state_change_callback(lambda _v: (_ for _ in ()).throw(RuntimeError("x")))
        app._notify_ui_refresh()  # must not raise


class WebStatusTests(unittest.TestCase):
    def test_status_api_exposes_privacy_active(self):
        from kaguya.web import server

        class App:
            def state_name(self):
                return "streaming"

            def privacy_active(self):
                return True

            def toggle_overlay_only_async(self):
                pass

        cfg = Config()
        cfg.web.port = 49141
        httpd = server.serve(App(), cfg, lambda data: None)
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{cfg.web.port}/api/status", timeout=3
            ) as resp:
                status = json.load(resp)
            self.assertIs(status["privacy_active"], True)
            self.assertEqual(status["state"], "streaming")
        finally:
            httpd.shutdown()

    def test_status_api_defaults_to_false_for_legacy_app(self):
        from kaguya.web import server

        class App:
            def state_name(self):
                return "idle"

            def toggle_overlay_only_async(self):
                pass

        cfg = Config()
        cfg.web.port = 49142
        httpd = server.serve(App(), cfg, lambda data: None)
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{cfg.web.port}/api/status", timeout=3
            ) as resp:
                status = json.load(resp)
            self.assertIs(status["privacy_active"], False)
        finally:
            httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
