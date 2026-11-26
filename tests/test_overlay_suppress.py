"""System popups must be suppressed so they cannot float above the overlay."""

import unittest

from kaguya.winapi import overlay as o


class SuppressTest(unittest.TestCase):
    def test_taskbar_thumbnail_exact(self):
        self.assertTrue(o.should_suppress("TaskListThumbnailWnd", 0))

    def test_task_view_exact(self):
        self.assertTrue(o.should_suppress("MultitaskingViewFrame", 0))
        self.assertTrue(o.should_suppress("TaskSwitcherOverlayWnd", 0))

    def test_uwp_prefix_match(self):
        # Generated DWM/UWP class names vary by Windows build.
        self.assertTrue(o.should_suppress("Windows.UI.Composition.DesktopWindowContentBridge2", 0))
        self.assertTrue(o.should_suppress("Windows.Internal.PreviewHost", 0))
        self.assertTrue(o.should_suppress("XamlExplorerHostIslandWindow_5", 0))

    def test_topmost_catch_all(self):
        # Any topmost window is suppressed even with an unknown class name.
        self.assertTrue(o.should_suppress("SomeUnknownClass", o.WS_EX_TOPMOST))

    def test_ordinary_window_not_suppressed(self):
        self.assertFalse(o.should_suppress("Notepad", 0))
        self.assertFalse(o.should_suppress("Chrome_WidgetWin_1", 0))

    def test_empty_class_not_suppressed(self):
        self.assertFalse(o.should_suppress("", o.WS_EX_TOPMOST))

    def test_exact_class_set_is_hashable(self):
        self.assertIn("Shell_TrayWnd", o._SUPPRESS_CLASSES)


if __name__ == "__main__":
    unittest.main()
