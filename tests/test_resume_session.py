"""Startup recovery for a Sunshine session left running after a Kaguya crash."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from kaguya.core.config import Config
from kaguya.core.state import State
from kaguya.core.sunshine import SunshineSession


def write_log(text: str) -> Path:
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".log", delete=False, encoding="utf-8")
    tmp.write(text)
    tmp.close()
    return Path(tmp.name)


class SessionAgeTests(unittest.TestCase):
    def test_connected_for_uses_last_connect_timestamp(self):
        path = write_log(
            "[2026-12-08 15:41:13.602]: Info: New streaming session started [active sessions: 1]\n"
            "[2026-12-08 15:41:14.040]: Info: CLIENT CONNECTED\n"
            "[2026-12-08 16:00:00.000]: Warning: Couldn't discover any IPv4 UPNP devices\n"
        )
        try:
            session = SunshineSession(path, is_running=lambda: True)
            self.assertTrue(session.alive())
            self.assertEqual(
                session.connected_for(datetime(2026, 12, 8, 15, 41, 44, 40_000)),
                30.0,
            )
        finally:
            path.unlink()

    def test_timestamp_without_fraction_is_supported(self):
        path = write_log("[2026-11-26 17:19:07]: Info: CLIENT CONNECTED\n")
        try:
            session = SunshineSession(path, is_running=lambda: True)
            self.assertTrue(session.alive())
            self.assertEqual(
                session.connected_for(datetime(2026, 11, 26, 17, 19, 17)),
                10.0,
            )
        finally:
            path.unlink()

    def test_disconnect_clears_age(self):
        path = write_log(
            "[2026-12-08 15:41:14.040]: Info: CLIENT CONNECTED\n"
            "[2026-12-08 15:42:14.000]: Info: CLIENT DISCONNECTED\n"
        )
        try:
            session = SunshineSession(path, is_running=lambda: True)
            self.assertFalse(session.alive())
            self.assertIsNone(session.connected_for())
        finally:
            path.unlink()

    def test_no_timestamp_yields_no_age(self):
        path = write_log("Info: CLIENT CONNECTED\n")
        try:
            session = SunshineSession(path, is_running=lambda: True)
            self.assertTrue(session.alive())
            self.assertIsNone(session.connected_for())
        finally:
            path.unlink()


def make_app(m, *, alive=True, seconds=60.0, initial_state=State.IDLE):
    cfg = Config()
    with mock.patch("kaguya.__main__.discover_log_path", return_value=None), \
         mock.patch("kaguya.__main__.SunshineSession") as session_cls, \
         mock.patch("kaguya.__main__.Overlay") as overlay_cls, \
         mock.patch("kaguya.__main__.Hotkey"), \
         mock.patch("kaguya.__main__.monitor.MonitorOffFallback"):
        app = m.KaguyaApp(cfg)
    app._overlay = overlay_cls.return_value
    app._overlay.is_available.return_value = False
    app._overlay.start.return_value = True
    session = session_cls.return_value
    session.alive.return_value = alive
    session.connected_for.return_value = seconds
    app.state._state = initial_state
    return app, session


class ResumePromptTests(unittest.TestCase):
    def test_long_leftover_session_asks_and_resumes(self):
        import kaguya.__main__ as m

        app, _ = make_app(m)
        with mock.patch.object(m, "confirm", return_value=True) as ask, \
             mock.patch("kaguya.__main__.dpi_fallback.apply", return_value=150):
            app._offer_session_resume()
        ask.assert_called_once()
        self.assertIs(app.state.state, State.STREAMING)
        app._overlay.start.assert_called_once()

    def test_declining_leaves_state_idle(self):
        import kaguya.__main__ as m

        app, _ = make_app(m)
        with mock.patch.object(m, "confirm", return_value=False), \
             mock.patch("kaguya.__main__.dpi_fallback.apply") as dpi:
            app._offer_session_resume()
        self.assertIs(app.state.state, State.IDLE)
        app._overlay.start.assert_not_called()
        dpi.assert_not_called()

    def test_fresh_session_does_not_prompt(self):
        import kaguya.__main__ as m

        app, _ = make_app(m, seconds=2.0)
        with mock.patch.object(m, "confirm") as ask:
            app._offer_session_resume()
        ask.assert_not_called()
        self.assertIs(app.state.state, State.IDLE)

    def test_inactive_session_does_not_prompt(self):
        import kaguya.__main__ as m

        app, _ = make_app(m, alive=False)
        with mock.patch.object(m, "confirm") as ask:
            app._offer_session_resume()
        ask.assert_not_called()

    def test_missing_age_does_not_prompt(self):
        import kaguya.__main__ as m

        app, _ = make_app(m, seconds=None)
        with mock.patch.object(m, "confirm") as ask:
            app._offer_session_resume()
        ask.assert_not_called()

    def test_already_transitioning_does_not_prompt(self):
        import kaguya.__main__ as m

        app, _ = make_app(m, initial_state=State.PENDING)
        with mock.patch.object(m, "confirm") as ask:
            app._offer_session_resume()
        ask.assert_not_called()
        self.assertIs(app.state.state, State.PENDING)

    def test_session_ending_while_dialog_open_does_not_resume(self):
        import kaguya.__main__ as m

        app, session = make_app(m)

        def answer(*_args):
            session.alive.return_value = False
            return True

        with mock.patch.object(m, "confirm", side_effect=answer), \
             mock.patch("kaguya.__main__.dpi_fallback.apply"):
            app._offer_session_resume()
        self.assertIs(app.state.state, State.IDLE)
        app._overlay.start.assert_not_called()


class ConfirmDialogTests(unittest.TestCase):
    def test_yes_returns_true(self):
        from kaguya.log import confirm

        with mock.patch("ctypes.windll.user32.MessageBoxW", return_value=6) as box:
            self.assertTrue(confirm("t", "m"))
        box.assert_called_once()

    def test_no_returns_false(self):
        from kaguya.log import confirm

        with mock.patch("ctypes.windll.user32.MessageBoxW", return_value=7):
            self.assertFalse(confirm("t", "m"))

    def test_dialog_failure_is_not_fatal(self):
        from kaguya.log import confirm

        with mock.patch("ctypes.windll.user32.MessageBoxW", side_effect=OSError("x")):
            self.assertFalse(confirm("t", "m"))


if __name__ == "__main__":
    unittest.main()
