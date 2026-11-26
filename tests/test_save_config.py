"""Config page save must actually persist the chosen DPI target."""

import unittest
from unittest import mock

from kaguya.core.config import Config
from kaguya.__main__ import KaguyaApp


class SaveConfigTest(unittest.TestCase):
    def _app(self) -> KaguyaApp:
        with mock.patch("kaguya.__main__.discover_log_path", return_value=None), \
             mock.patch("kaguya.__main__.SunshineSession"), \
             mock.patch("kaguya.__main__.Overlay"), \
             mock.patch("kaguya.__main__.Hotkey"), \
             mock.patch("kaguya.__main__.monitor.MonitorOffFallback"):
            return KaguyaApp(Config())

    def test_nested_payload_updates_target(self):
        app = self._app()
        with mock.patch("kaguya.__main__.config_mod.save") as save, \
             mock.patch("kaguya.__main__.notify"):
            app._on_save({"dpi": {"target_percent": 125}})
        self.assertEqual(app.config.dpi.target_percent, 125)
        save.assert_called_once()

    def test_flat_legacy_payload_still_works(self):
        app = self._app()
        with mock.patch("kaguya.__main__.config_mod.save"), \
             mock.patch("kaguya.__main__.notify"):
            app._on_save({"target_percent": 200, "method": "monitoroff"})
        self.assertEqual(app.config.dpi.target_percent, 200)
        self.assertEqual(app.config.privacy.method, "monitoroff")

    def test_invalid_target_is_rejected(self):
        app = self._app()
        with mock.patch("kaguya.__main__.config_mod.save"), \
             mock.patch("kaguya.__main__.notify"):
            app._on_save({"dpi": {"target_percent": 137}})
        self.assertEqual(app.config.dpi.target_percent, 100)

    def test_hotkey_restarted_only_when_changed(self):
        app = self._app()
        with mock.patch("kaguya.__main__.config_mod.save"), \
             mock.patch("kaguya.__main__.notify"):
            app._on_save({"hotkey": {"keys": "ctrl+alt+b"}})
            app._on_save({"hotkey": {"keys": "ctrl+f5"}})
        self.assertEqual(app._hotkey.start.call_count, 1)
        self.assertEqual(app.config.hotkey.keys, "ctrl+f5")

    def test_save_failure_notifies_error(self):
        app = self._app()
        with mock.patch("kaguya.__main__.config_mod.save", side_effect=OSError("denied")), \
             mock.patch("kaguya.__main__.notify") as notify:
            app._on_save({"dpi": {"target_percent": 150}})
        self.assertIn("失败", notify.call_args[0][1])


if __name__ == "__main__":
    unittest.main()
