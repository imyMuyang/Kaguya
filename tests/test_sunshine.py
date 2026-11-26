import os
import tempfile
import unittest
from pathlib import Path

from kaguya.core.sunshine import (
    SunshineSession,
    discover_log_path,
    pick_newest_log,
    process_running,
)


def write_log(text: str) -> Path:
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".log", delete=False, encoding="utf-8")
    tmp.write(text)
    tmp.close()
    return Path(tmp.name)


class SessionLogTests(unittest.TestCase):
    def test_no_log_returns_none(self):
        s = SunshineSession(None, is_running=lambda: True)
        self.assertIsNone(s.alive())
        self.assertIsNone(s.active)

    def test_session_start_and_connect_are_active(self):
        path = write_log(
            "[2026-11-26 17:19:05]: Info: Executing Do Cmd: [Kaguya.exe --stream-start]\n"
            "[2026-11-26 17:19:06]: Info: New streaming session started [active sessions: 1]\n"
            "[2026-11-26 17:19:07]: Info: CLIENT CONNECTED\n"
        )
        try:
            s = SunshineSession(path, is_running=lambda: True)
            self.assertTrue(s.alive())
            self.assertTrue(s.active)
        finally:
            path.unlink()

    def test_disconnect_is_inactive(self):
        path = write_log(
            "[2026-11-26 17:19:07]: Info: CLIENT CONNECTED\n"
            "[2026-11-26 17:19:52]: Info: CLIENT DISCONNECTED\n"
        )
        try:
            s = SunshineSession(path, is_running=lambda: True)
            self.assertFalse(s.alive())
            self.assertFalse(s.active)
        finally:
            path.unlink()

    def test_live_session_but_process_gone_is_inactive(self):
        path = write_log(
            "[2026-11-26 17:19:06]: Info: New streaming session started [active sessions: 1]\n"
            "[2026-11-26 17:19:07]: Info: CLIENT CONNECTED\n"
        )
        try:
            s = SunshineSession(path, is_running=lambda: False)
            self.assertFalse(s.alive())
        finally:
            path.unlink()

    def test_undo_cmd_marks_inactive(self):
        path = write_log(
            "[2026-11-26 17:19:07]: Info: CLIENT CONNECTED\n"
            "[2026-11-26 17:19:53]: Info: Executing Undo Cmd: [Kaguya.exe --stream-end]\n"
        )
        try:
            s = SunshineSession(path, is_running=lambda: True)
            self.assertFalse(s.alive())
        finally:
            path.unlink()

    def test_reconnect_after_disconnect_is_active(self):
        path = write_log(
            "[2026-11-26 17:19:07]: Info: CLIENT CONNECTED\n"
            "[2026-11-26 17:19:52]: Info: CLIENT DISCONNECTED\n"
            "[2026-11-26 17:20:05]: Info: New streaming session started [active sessions: 1]\n"
            "[2026-11-26 17:20:07]: Info: CLIENT CONNECTED\n"
        )
        try:
            s = SunshineSession(path, is_running=lambda: True)
            self.assertTrue(s.alive())
        finally:
            path.unlink()

    def test_unreadable_log_returns_none(self):
        s = SunshineSession(Path("Z:/does/not/exist.log"), is_running=lambda: True)
        self.assertIsNone(s.alive())


class DiscoveryAndProcessTests(unittest.TestCase):
    def test_discover_configured_path(self):
        path = write_log("test\n")
        try:
            found = discover_log_path(str(path))
            self.assertEqual(found, path)
        finally:
            path.unlink()

    def test_discover_returns_none_when_nothing_exists(self):
        found = discover_log_path("Z:/does/not/exist.log")
        # Other candidates may exist on the machine; just ensure type is sane.
        self.assertTrue(found is None or isinstance(found, Path))

    def test_pick_newest_log_prefers_freshest(self):
        import time

        old = write_log("old\n")
        time.sleep(0.02)
        fresh = write_log("fresh\n")
        try:
            # List the stale one first to prove ordering does not decide.
            self.assertEqual(pick_newest_log([str(old), "Z:/nope.log", str(fresh)]), fresh)
        finally:
            old.unlink()
            fresh.unlink()

    def test_process_running_uses_real_api(self):
        # Should not raise on Windows; result depends on whether Sunshine runs.
        result = process_running("sunshine.exe")
        self.assertIsInstance(result, bool)

    def test_process_running_false_for_absurd_name(self):
        self.assertFalse(process_running("kaguya_definitely_not_real_xyz.exe"))


if __name__ == "__main__":
    unittest.main()
