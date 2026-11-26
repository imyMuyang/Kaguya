"""System tray icon (pystray + Pillow)."""

from __future__ import annotations

import threading
import webbrowser
from typing import Any

import pystray
from PIL import Image, ImageDraw

from kaguya.log import get_logger, set_notifier

log = get_logger("tray")


def _icon_image() -> Image.Image:
    img = Image.new("RGB", (64, 64), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((8, 8, 56, 56), outline=(255, 255, 255), width=4)
    draw.text((24, 22), "K", fill=(255, 255, 255))
    return img


def run(app: Any, config: Any) -> None:
    """Build and run the tray icon (blocks the calling thread)."""

    def status_item(item: Any) -> str:
        return f"状态: {app.state_name()}"

    def open_web(item: Any) -> None:
        webbrowser.open(f"http://127.0.0.1:{config.web.port}")

    def toggle(item: Any) -> None:
        app.toggle_async()

    def test_overlay(item: Any) -> None:
        app.test_overlay()

    def quit_app(item: Any) -> None:
        icon.stop()
        app.shutdown()

    menu = pystray.Menu(
        pystray.MenuItem(status_item, None, enabled=False),
        pystray.MenuItem("打开配置页面", open_web),
        pystray.MenuItem("切换隐私屏", toggle),
        pystray.MenuItem("测试隐私屏 (5 秒)", test_overlay),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出", quit_app),
    )
    icon = pystray.Icon("kaguya", _icon_image(), "Kaguya", menu)
    # Let the app terminate the tray after a remote session has been restored.
    app.set_exit_callback(icon.stop)

    def notifier(title: str, message: str) -> None:
        try:
            icon.notify(message, title)
        except Exception:
            log.exception("tray notify failed")

    set_notifier(notifier)
    log.info("tray started")
    icon.run()