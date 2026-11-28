"""Privacy-screen custom image: config, Pillow preparation and Web upload."""

import base64
import io
import json
import tempfile
import tomllib
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from PIL import Image

from kaguya.core import config as config_mod
from kaguya.core.config import Config
from kaguya.winapi import overlay_image


class ImagePreparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def make_image(self, name="test.png", size=(20, 10), color=(255, 0, 0, 255)):
        path = self.dir / name
        Image.new("RGBA", size, color).save(path)
        return path

    def test_resolve_relative_path_under_base(self):
        path = self.make_image("pic.png")
        self.assertEqual(overlay_image.resolve_image_path("pic.png", self.dir), path)

    def test_resolve_absolute_path(self):
        path = self.make_image("abs.png")
        self.assertEqual(overlay_image.resolve_image_path(str(path), self.dir), path)

    def test_resolve_missing_or_blank_is_none(self):
        self.assertIsNone(overlay_image.resolve_image_path("nope.png", self.dir))
        self.assertIsNone(overlay_image.resolve_image_path("", self.dir))

    def test_all_modes_produce_exact_screen_size(self):
        path = self.make_image(size=(20, 10))
        for mode in overlay_image.IMAGE_MODES:
            with self.subTest(mode=mode):
                pixels = overlay_image.prepare_image(path, (40, 30), mode)
                self.assertEqual(len(pixels), 40 * 30 * 4)

    def test_transparent_pixels_are_forced_opaque(self):
        path = self.make_image(size=(10, 10), color=(255, 0, 0, 0))
        pixels = overlay_image.prepare_image(path, (10, 10), "cover")
        self.assertTrue(all(pixels[i + 3] == 255 for i in range(0, len(pixels), 4)))

    def test_unknown_mode_raises(self):
        path = self.make_image()
        with self.assertRaises(overlay_image.ImageError):
            overlay_image.prepare_image(path, (10, 10), "bogus")

    def test_missing_file_raises(self):
        with self.assertRaises(overlay_image.ImageError):
            overlay_image.prepare_image(self.dir / "none.png", (10, 10), "cover")


class ImageConfigTests(unittest.TestCase):
    def test_defaults(self):
        cfg = config_mod._coerce({})
        self.assertEqual(cfg.privacy.image, "")
        self.assertEqual(cfg.privacy.image_mode, "cover")

    def test_coerce_valid_and_reject_invalid_mode(self):
        cfg = config_mod._coerce(
            {"privacy": {"image": "D:/img/a.png", "image_mode": "stretch"}}
        )
        self.assertEqual(cfg.privacy.image, "D:/img/a.png")
        self.assertEqual(cfg.privacy.image_mode, "stretch")
        cfg = config_mod._coerce({"privacy": {"image_mode": "bogus"}})
        self.assertEqual(cfg.privacy.image_mode, "cover")

    def test_windows_path_survives_toml_roundtrip(self):
        cfg = Config()
        cfg.privacy.image = r"D:\images\wallpaper.png"
        cfg.privacy.image_mode = "center"
        text = config_mod._dump(cfg)
        self.assertIn("image = 'D:\\images\\wallpaper.png'", text)
        parsed = tomllib.loads(text)
        self.assertEqual(parsed["privacy"]["image"], r"D:\images\wallpaper.png")
        self.assertEqual(parsed["privacy"]["image_mode"], "center")


class SaveImageTests(unittest.TestCase):
    def make_app(self):
        from kaguya.__main__ import KaguyaApp

        with mock.patch("kaguya.__main__.discover_log_path", return_value=None), \
             mock.patch("kaguya.__main__.SunshineSession"), \
             mock.patch("kaguya.__main__.Overlay") as overlay_cls, \
             mock.patch("kaguya.__main__.Hotkey"), \
             mock.patch("kaguya.__main__.monitor.MonitorOffFallback"):
            app = KaguyaApp(Config())
        app._overlay = overlay_cls.return_value
        app._overlay.is_available.return_value = False
        return app

    def test_save_updates_image_and_mode(self):
        app = self.make_app()
        with mock.patch("kaguya.__main__.config_mod.save") as save, \
             mock.patch("kaguya.__main__.notify"):
            app._on_save(
                {"privacy": {"image": "images/a.png", "image_mode": "center"}}
            )
        self.assertEqual(app.config.privacy.image, "images/a.png")
        self.assertEqual(app.config.privacy.image_mode, "center")
        save.assert_called_once()
        app._overlay.start.assert_not_called()  # overlay was not visible

    def test_visible_overlay_is_rebuilt_after_image_change(self):
        app = self.make_app()
        app._overlay.is_available.return_value = True
        app._overlay.start.return_value = True
        with mock.patch("kaguya.__main__.config_mod.save"), \
             mock.patch("kaguya.__main__.notify"):
            app._on_save({"privacy": {"image": "images/b.png"}})
        app._overlay.stop.assert_called_once()
        app._overlay.start.assert_called_once()

    def test_next_raise_uses_saved_image(self):
        """Regression: a Web save after tray startup must reach the next raise."""
        app = self.make_app()
        app._overlay.start.return_value = True
        with mock.patch("kaguya.__main__.config_mod.save"), \
             mock.patch("kaguya.__main__.notify"):
            app._on_save({"privacy": {"image": "images/new.png", "image_mode": "stretch"}})
        with mock.patch("kaguya.__main__.notify"):
            self.assertTrue(app._raise_overlay())
        kwargs = app._overlay.start.call_args.kwargs
        self.assertEqual(kwargs["image"], "images/new.png")
        self.assertEqual(kwargs["image_mode"], "stretch")

    def test_streaming_entry_uses_saved_image(self):
        app = self.make_app()
        app._overlay.start.return_value = True
        with mock.patch("kaguya.__main__.config_mod.save"), \
             mock.patch("kaguya.__main__.notify"):
            app._on_save({"privacy": {"image": "images/stream.png"}})
        with mock.patch("kaguya.__main__.dpi_fallback.apply", return_value=150), \
             mock.patch("kaguya.__main__.notify"):
            app._enter_streaming()
        self.assertEqual(app._overlay.start.call_args.kwargs["image"], "images/stream.png")


class OverlayRefreshTests(unittest.TestCase):
    def test_start_overrides_stale_config(self):
        from kaguya.winapi.overlay import Overlay

        ov = Overlay(image="", image_mode="cover", image_dir=None)
        with mock.patch.object(ov, "_run"), mock.patch.object(ov._ready, "wait"):
            ov.start(image="D:/img/x.png", image_mode="center", image_dir=Path("D:/img"))
        self.assertEqual(ov._image, "D:/img/x.png")
        self.assertEqual(ov._image_mode, "center")
        self.assertEqual(ov._image_dir, Path("D:/img"))


class LayeredDrawTests(unittest.TestCase):
    def test_draw_passes_explicit_destination_rect_and_size(self):
        from kaguya.winapi import overlay as ov_mod

        hwnd = 0x1234
        rect = ov_mod.RECT(10, 20, 810, 620)

        def fill_rect(h, ptr):
            ptr._obj.left, ptr._obj.top = rect.left, rect.top
            ptr._obj.right, ptr._obj.bottom = rect.right, rect.bottom
            return 1

        with mock.patch.object(ov_mod.user32, "GetWindowRect", side_effect=fill_rect) as gwr, \
             mock.patch.object(ov_mod.user32, "UpdateLayeredWindow", return_value=1) as ulw, \
             mock.patch.object(ov_mod.gdi32, "CreateCompatibleDC", return_value=0x1), \
             mock.patch.object(ov_mod.gdi32, "CreateDIBSection", return_value=(0x2, 0x3)), \
             mock.patch.object(ov_mod.gdi32, "SelectObject", return_value=0), \
             mock.patch.object(ov_mod.gdi32, "DeleteObject"), \
             mock.patch.object(ov_mod.gdi32, "DeleteDC"), \
             mock.patch.object(ov_mod.ctypes, "memmove"):
            # CreateDIBSection fills the byref(bits) pointer; emulate with side effect.
            def fill_bits(hdc, bmi, usage, bits_ptr, hsection, offset):
                bits_ptr._obj.value = 0x9999
                return 0x2
            ov_mod.gdi32.CreateDIBSection.side_effect = fill_bits
            ov_mod._draw_layered_image(hwnd, bytes([0, 0, 255, 255]) * (40 * 30), 40, 30)

        gwr.assert_called_once()
        args = ulw.call_args.args
        # args: hwnd, hdcDst, pptDst, psize, hdcSrc, pptSrc, crKey, pblend, flags
        self.assertIsNotNone(args[2], "pptDst must be explicit, not None")
        self.assertIsNotNone(args[3], "psize must be explicit, not None")
        dst = args[2]._obj
        size = args[3]._obj
        self.assertEqual((dst.x, dst.y), (rect.left, rect.top))
        self.assertEqual((size.cx, size.cy), (40, 30))


class WebImageTests(unittest.TestCase):
    class App:
        def state_name(self):
            return "idle"

        def privacy_active(self):
            return False

        def toggle_overlay_only_async(self):
            pass

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.patcher = mock.patch(
            "kaguya.web.server.config_mod.runtime_dir", return_value=self.dir
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_status_exposes_image_fields(self):
        from kaguya.web import server

        cfg = Config()
        cfg.web.port = 49143
        cfg.privacy.image = "images/x.png"
        cfg.privacy.image_mode = "stretch"
        httpd = server.serve(self.App(), cfg, lambda data: None)
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{cfg.web.port}/api/status", timeout=3
            ) as resp:
                status = json.load(resp)
            self.assertEqual(status["config"]["privacy"]["image"], "images/x.png")
            self.assertEqual(status["config"]["privacy"]["image_mode"], "stretch")
        finally:
            httpd.shutdown()

    def test_upload_saves_image_and_returns_relative_path(self):
        from kaguya.web import server

        cfg = Config()
        cfg.web.port = 49144
        httpd = server.serve(self.App(), cfg, lambda data: None)
        try:
            buf = io.BytesIO()
            Image.new("RGB", (12, 8), (0, 128, 255)).save(buf, format="PNG")
            payload = json.dumps(
                {
                    "name": "my.wallpaper.png",
                    "data": base64.b64encode(buf.getvalue()).decode(),
                }
            ).encode()
            req = urllib.request.Request(
                f"http://127.0.0.1:{cfg.web.port}/api/image",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                out = json.load(resp)
            self.assertEqual(out["path"], "images/my.wallpaper.png")
            self.assertTrue((self.dir / "images" / "my.wallpaper.png").is_file())
        finally:
            httpd.shutdown()

    def test_upload_rejects_non_image(self):
        from kaguya.web import server

        cfg = Config()
        cfg.web.port = 49145
        httpd = server.serve(self.App(), cfg, lambda data: None)
        try:
            payload = json.dumps(
                {"name": "bad.png", "data": base64.b64encode(b"nope").decode()}
            ).encode()
            req = urllib.request.Request(
                f"http://127.0.0.1:{cfg.web.port}/api/image",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=3)
            self.assertEqual(ctx.exception.code, 400)
        finally:
            httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
