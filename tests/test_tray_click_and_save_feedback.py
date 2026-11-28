"""Tray left-click opens the console; saving shows visible feedback."""

import unittest
from unittest import mock

from kaguya.core.config import Config


class TrayDefaultItemTests(unittest.TestCase):
    def test_open_web_item_is_default(self):
        from kaguya.tray import app as tray_app

        class App:
            def state_name(self):
                return "idle"

            def privacy_active(self):
                return False

            def toggle_overlay_only_async(self):
                pass

            def set_exit_callback(self, cb):
                pass

            def set_state_change_callback(self, cb):
                pass

        captured = []

        class FakeMenu:
            SEPARATOR = object()

            def __init__(self, *items):
                captured.extend(items)

            def __iter__(self):
                return iter(())

            def __bool__(self):
                return True

        real_item = tray_app.pystray.MenuItem

        def recording_item(text, action, **kwargs):
            item = real_item(text, action, **kwargs)
            captured.append(("item", text, kwargs.get("default", False)))
            return item

        fake_icon = mock.MagicMock()
        with mock.patch.object(tray_app.pystray, "Menu", FakeMenu), \
             mock.patch.object(tray_app.pystray, "MenuItem", side_effect=recording_item), \
             mock.patch.object(tray_app.pystray, "Icon", return_value=fake_icon), \
             mock.patch.object(tray_app, "set_notifier"):
            tray_app.run(App(), Config())

        defaults = [c for c in captured if isinstance(c, tuple) and c[2] is True]
        self.assertEqual(len(defaults), 1, "exactly one default menu item expected")
        self.assertEqual(defaults[0][1], "打开配置页面")


class SaveFeedbackTests(unittest.TestCase):
    def test_page_has_save_toast_feedback(self):
        from kaguya.web.server import _INDEX

        self.assertIn('id="toast"', _INDEX)
        self.assertIn("配置已保存", _INDEX)
        self.assertIn("保存失败", _INDEX)
        self.assertIn("toast(", _INDEX)

    def test_save_shows_toast_on_success(self):
        from kaguya.web.server import _INDEX

        # The save() function must call toast() after a successful POST.
        save_fn = _INDEX.split("async function save(){", 1)[1].split("\n}", 1)[0]
        self.assertIn("toast('✓ 配置已保存')", save_fn)


class ChineseUiTests(unittest.TestCase):
    def test_no_verbose_subtitle(self):
        from kaguya.web.server import _INDEX

        self.assertNotIn("配置隐私保护与远程串流偏好", _INDEX)
        self.assertNotIn("subtitle", _INDEX)

    def test_options_are_chinese(self):
        from kaguya.web.server import _INDEX

        self.assertIn('value="overlay">屏幕遮罩', _INDEX)
        self.assertIn('value="monitoroff">关闭显示器', _INDEX)
        self.assertIn('value="cover">铺满裁剪<', _INDEX)
        self.assertIn('value="center">居中原尺寸<', _INDEX)
        self.assertIn('value="stretch">拉伸填满<', _INDEX)

    def test_states_are_translated_in_page(self):
        from kaguya.web.server import _INDEX

        self.assertIn("idle:'空闲'", _INDEX)
        self.assertIn("pending:'等待连接'", _INDEX)
        self.assertIn("streaming:'远控中'", _INDEX)


if __name__ == "__main__":
    unittest.main()
