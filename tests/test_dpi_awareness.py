"""Tests for process DPI awareness (crisp OS-rendered tray menus)."""

import ctypes
import unittest
from unittest import mock

from kaguya.winapi import dpi_awareness as da


class DpiAwarenessTests(unittest.TestCase):
    def test_v2_applied(self):
        with mock.patch.object(da.ctypes, "WinDLL") as windll:
            u32 = windll.return_value
            u32.SetProcessDpiAwarenessContext.return_value = 1
            self.assertTrue(da.enable())
            u32.SetProcessDpiAwarenessContext.assert_called_once_with(
                da._PER_MONITOR_AWARE_V2
            )

    def test_access_denied_means_already_declared(self):
        with mock.patch.object(da.ctypes, "WinDLL") as windll:
            u32 = windll.return_value
            u32.SetProcessDpiAwarenessContext.return_value = 0
            with mock.patch.object(
                da.ctypes, "get_last_error", return_value=da._ERROR_ACCESS_DENIED
            ):
                self.assertTrue(da.enable())
            u32.SetProcessDPIAware.assert_not_called()

    def test_falls_back_to_system_aware(self):
        with mock.patch.object(da.ctypes, "WinDLL") as windll:
            u32 = windll.return_value
            u32.SetProcessDpiAwarenessContext.return_value = 0
            u32.SetProcessDPIAware.return_value = 1
            with mock.patch.object(da.ctypes, "get_last_error", return_value=87):
                self.assertTrue(da.enable())
            u32.SetProcessDPIAware.assert_called_once_with()

    def test_all_fail_returns_false_without_raising(self):
        with mock.patch.object(da.ctypes, "WinDLL") as windll:
            u32 = windll.return_value
            u32.SetProcessDpiAwarenessContext.return_value = 0
            u32.SetProcessDPIAware.return_value = 0
            with mock.patch.object(da.ctypes, "get_last_error", return_value=87):
                self.assertFalse(da.enable())

    def test_missing_v2_api_uses_fallback(self):
        with mock.patch.object(da.ctypes, "WinDLL") as windll:
            u32 = windll.return_value
            del u32.SetProcessDpiAwarenessContext
            u32.SetProcessDPIAware.return_value = 1
            self.assertTrue(da.enable())
            u32.SetProcessDPIAware.assert_called_once_with()

    def test_exception_is_swallowed(self):
        with mock.patch.object(
            da.ctypes, "WinDLL", side_effect=RuntimeError("boom")
        ):
            self.assertFalse(da.enable())

    def test_the_v2_constant_is_pointer_negative_four(self):
        # c_void_p(-4) is pointer-width; on 64-bit .value is unsigned 2^64-4.
        self.assertIsInstance(da._PER_MONITOR_AWARE_V2, ctypes.c_void_p)
        self.assertEqual(
            da._PER_MONITOR_AWARE_V2.value & 0xFFFFFFFFFFFFFFFF,
            (-4) & 0xFFFFFFFFFFFFFFFF,
        )


class MainWiringTests(unittest.TestCase):
    def test_main_enables_awareness_before_any_window(self):
        import kaguya.__main__ as m

        with mock.patch.object(m.dpi_awareness, "enable") as enable, \
             mock.patch.object(m, "_parse_args", return_value=mock.Mock(
                 stream_start=False, stream_end=False)), \
             mock.patch.object(m, "_acquire_single_instance", return_value=False):
            m.main([])
        enable.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
