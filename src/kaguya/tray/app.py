"""System tray icon (pystray + Pillow)."""

from __future__ import annotations

import os
import threading
import webbrowser
from typing import Any

import pystray
from PIL import Image, ImageDraw, ImageFont

from kaguya.log import get_logger, set_notifier

log = get_logger("tray")

_STATE_ZH = {"idle": "空闲", "pending": "等待连接", "streaming": "远控中"}


def format_status(state: str, privacy: bool) -> str:
    """Menu/tooltip text showing both the session state and privacy screen."""
    zh = _STATE_ZH.get(state, state)
    return f"状态: {zh}　隐私屏: {'开启' if privacy else '关闭'}"


def _load_font(size: int) -> ImageFont.ImageFont:
    """Load a crisp Windows UI font, falling back gracefully on other systems."""
    fonts_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for name in ("seguisb.ttf", "segoeui.ttf", "arialbd.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(os.path.join(fonts_dir, name), size)
        except (OSError, ValueError):
            continue
    return ImageFont.load_default()


def _icon_image() -> Image.Image:
    # Render at 4x so the shell's 16/32px downscale keeps the glyph crisp.
    size = 256
    img = Image.new("RGB", (size, size), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((16, 16, size - 16, size - 16), outline=(255, 255, 255), width=12)
    font = _load_font(150)
    box = draw.textbbox((0, 0), "K", font=font)
    x = (size - (box[2] - box[0])) / 2 - box[0]
    y = (size - (box[3] - box[1])) / 2 - box[1]
    draw.text((x, y), "K", font=font, fill=(255, 255, 255))
    return img


def run(app: Any, config: Any) -> None:
    """Build and run the tray icon (blocks the calling thread)."""

    def status_item(item: Any) -> str:
        return format_status(app.state_name(), app.privacy_active())

    def open_web(item: Any) -> None:
        webbrowser.open(f"http://127.0.0.1:{config.web.port}")

    def toggle(item: Any) -> None:
        app.toggle_overlay_only_async()

    def quit_app(item: Any) -> None:
        icon.stop()
        app.shutdown()

    menu = pystray.Menu(
        pystray.MenuItem(status_item, None, enabled=False),
        # pystray fires the default item on a single left-click of the tray
        # icon on Windows. Without this, left-click does nothing and users
        # have to open the context menu first.
        pystray.MenuItem("打开配置页面", open_web, default=True),
        pystray.MenuItem("切换隐私屏", toggle),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出", quit_app),
    )
    icon = pystray.Icon("kaguya", _icon_image(), "Kaguya", menu)
    # Let the app terminate the tray after a remote session has been restored.
    app.set_exit_callback(icon.stop)

    def on_state_change(value: str) -> None:
        # Push-based refresh so the tray keeps up with the web page (which
        # polls every 2s). update_menu re-evaluates status_item; title is the
        # hover tooltip. Also called after manual overlay toggles, which do not
        # change the state machine. Read the live privacy state here rather
        # than trusting the passed state value.
        try:
            privacy = "开启" if app.privacy_active() else "关闭"
            icon.title = f"Kaguya - {_STATE_ZH.get(value, value)} · 隐私屏{privacy}"
            icon.update_menu()
        except Exception:
            log.exception("tray state refresh failed")

    app.set_state_change_callback(on_state_change)

    def notifier(title: str, message: str) -> None:
        try:
            icon.notify(message, title)
        except Exception:
            log.exception("tray notify failed")

    set_notifier(notifier)
    log.info("tray started")
    icon.run()