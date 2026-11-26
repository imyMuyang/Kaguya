"""Hotkey window setup must be pointer-safe and report real failures."""

import ctypes
import unittest
from unittest import mock

from kaguya.winapi import hotkey as h


class HotkeySignatureTest(unittest.TestCase):
    def test_create_window_signature_uses_pointer_size(self):
        # The reported bug: unconfigured c_int signature truncated the
        # 64-bit HWND_MESSAGE parent (-3) and the returned HWND.
        self.assertIs(h.user32.CreateWindowExW.restype, h.HWND)
        self.assertIs(h.user32.CreateWindowExW.argtypes[8], h.HWND)  # hWndParent
        self.assertIs(h.kernel32.GetModuleHandleW.restype, h.HWND)
        self.assertIs(h.user32.RegisterHotKey.argtypes[0], h.HWND)

    def test_message_parent_converts_to_full_width(self):
        # -3 must survive as 0xFFFF...FD, not 0x00000000FFFFFFFD (the
        # truncation the old unconfigured c_int signature caused).
        self.assertEqual(
            ctypes.c_void_p(h.HWND_MESSAGE).value,
            0xFFFFFFFFFFFFFFFD,
        )


class HotkeyLifecycleTest(unittest.TestCase):
    def _fake_window(self, reg_class=1, create=12345, reg_hotkey=1, last_error=0):
        """Patch the Win32 layer; return a context manager with mocked calls."""
        return (
            mock.patch.object(h.user32, "RegisterClassExW", return_value=reg_class),
            mock.patch.object(h.ctypes, "get_last_error", return_value=last_error),
            mock.patch.object(h.user32, "CreateWindowExW", return_value=create),
            mock.patch.object(h.user32, "RegisterHotKey", return_value=reg_hotkey),
            mock.patch.object(h.user32, "UnregisterHotKey", return_value=1),
            mock.patch.object(h.user32, "GetMessageW", return_value=0),
        )

    def test_create_failure_sets_not_ready(self):
        hk = h.Hotkey(lambda: None)
        patches = self._fake_window(create=0, last_error=1400)
        with patches[0], patches[1], patches[2], patches[3]:
            self.assertFalse(hk.start("ctrl+alt+b"))

    def test_class_already_exists_is_tolerated(self):
        hk = h.Hotkey(lambda: None)
        patches = self._fake_window(reg_class=0, last_error=1410)
        with patches[0], patches[1], patches[2], patches[3]:
            self.assertTrue(hk.start("ctrl+alt+b"))

    def test_register_hotkey_failure_returns_false(self):
        hk = h.Hotkey(lambda: None)
        patches = self._fake_window(reg_hotkey=0, last_error=1409)
        with patches[0], patches[1], patches[2], patches[3]:
            self.assertFalse(hk.start("ctrl+alt+b"))

    def test_stop_posts_wm_close(self):
        hk = h.Hotkey(lambda: None)
        hk._hwnd = 12345
        with mock.patch.object(h.user32, "PostMessageW") as post:
            hk.stop()
        post.assert_called_once_with(12345, h.WM_CLOSE, 0, 0)

    def test_wndproc_close_quits_message_loop(self):
        # WM_CLOSE must post WM_QUIT, otherwise GetMessageW blocks forever and
        # stop() has to wait out its 3s join timeout.
        hk = h.Hotkey(lambda: None)
        with mock.patch.object(h.user32, "UnregisterHotKey") as unreg, \
             mock.patch.object(h.user32, "DestroyWindow") as destroy, \
             mock.patch.object(h.user32, "PostQuitMessage") as quit_msg:
            self.assertEqual(hk._wndproc(999, h.WM_CLOSE, 0, 0), 0)
        unreg.assert_called_once_with(999, 1)
        destroy.assert_called_once_with(999)
        quit_msg.assert_called_once_with(0)


if __name__ == "__main__":
    unittest.main()
