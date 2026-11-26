"""SetDpi.exe discovery must prefer a stable copy beside the running exe."""

import sys
import unittest
from pathlib import Path
from unittest import mock

from kaguya.winapi import dpi_fallback as f


class DpiPathTest(unittest.TestCase):
    def test_frozen_prefers_exe_directory(self):
        frozen = mock.Mock(frozen=True, executable="D:/Kaguya/Kaguya.exe")
        frozen._MEIPASS = "C:/Users/hanye/AppData/Local/Temp/_MEI123"
        with mock.patch.object(f, "sys", frozen):
            # Both candidates exist; exe-dir must win.
            with mock.patch.object(Path, "is_file", return_value=True):
                found = f.exe_path()
            self.assertEqual(str(found), "D:\\Kaguya\\SetDpi.exe")

    def test_frozen_falls_back_to_meipass(self):
        frozen = mock.Mock(frozen=True, executable="D:/Kaguya/Kaguya.exe")
        frozen._MEIPASS = "C:/Temp/_MEI123"
        from pathlib import PureWindowsPath

        def fake_is_file(self):
            return "Kaguya" not in str(self)

        with mock.patch.object(f, "sys", frozen):
            with mock.patch.object(Path, "is_file", fake_is_file):
                found = f.exe_path()
        self.assertIn("_MEI123", str(found))
        self.assertTrue(str(found).endswith("SetDpi.exe"))

    def test_returns_exe_dir_even_when_missing_for_clear_error(self):
        frozen = mock.Mock(frozen=True, executable="D:/Kaguya/Kaguya.exe")
        frozen._MEIPASS = "C:/Temp/_MEI123"
        with mock.patch.object(f, "sys", frozen):
            with mock.patch.object(Path, "is_file", return_value=False):
                found = f.exe_path()
        # Stable exe-dir path is reported, not a volatile temp path.
        self.assertEqual(str(found), "D:\\Kaguya\\SetDpi.exe")


if __name__ == "__main__":
    unittest.main()
