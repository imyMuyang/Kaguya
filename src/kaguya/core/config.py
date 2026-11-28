"""TOML configuration load/save with portable-directory fallback.

The preferred location is ``config.toml`` next to the executable (portable).
If that directory is not writable (e.g. Program Files), fall back to
``%APPDATA%\\Kaguya\\config.toml`` and surface a tray notification.
"""

from __future__ import annotations

import os
import sys
import tempfile
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from kaguya.log import get_logger, notify

log = get_logger("config")

DPI_VALUES = [100, 125, 150, 175, 200, 225, 250, 300, 350, 400, 450, 500]
IMAGE_MODES = ("cover", "center", "stretch")
DEFAULT_PORT = 47989
PORT_FILE_NAME = "kaguya.port"


@dataclass
class WebConfig:
    port: int = DEFAULT_PORT


@dataclass
class HotkeyConfig:
    keys: str = "ctrl+alt+b"


@dataclass
class DpiConfig:
    target_percent: int = 100
    restore: bool = True


@dataclass
class PrivacyConfig:
    method: str = "overlay"
    image: str = ""
    # How the image is drawn on the overlay: fill+crop, centered at natural
    # size, or stretched to the full virtual screen. Empty image => solid black.
    image_mode: str = "cover"
    # Lock the Windows workstation after a remote session ends and the
    # privacy screen/DPI have been restored. Enabled by default.
    lock_after_stream: bool = True


@dataclass
class DetectConfig:
    ports: list[int] = field(default_factory=lambda: [47989, 47998, 48010])
    watchdog: bool = True
    grace_seconds: int = 5


@dataclass
class SunshineConfig:
    log_path: str = ""


@dataclass
class Config:
    web: WebConfig = field(default_factory=WebConfig)
    hotkey: HotkeyConfig = field(default_factory=HotkeyConfig)
    dpi: DpiConfig = field(default_factory=DpiConfig)
    privacy: PrivacyConfig = field(default_factory=PrivacyConfig)
    detect: DetectConfig = field(default_factory=DetectConfig)
    sunshine: SunshineConfig = field(default_factory=SunshineConfig)


def _base_dir() -> Path:
    """Directory that holds config.toml (exe dir when frozen, else repo root)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


def _is_writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".kaguya_w", delete=True):
            return True
    except OSError:
        return False


def runtime_dir() -> Path:
    """Writable directory for config, logs and the port-discovery file."""
    base = _base_dir()
    if _is_writable(base):
        return base
    fallback = Path(os.environ.get("APPDATA", Path.home())) / "Kaguya"
    fallback.mkdir(parents=True, exist_ok=True)
    notify("Kaguya", f"便携目录不可写，配置回退到 {fallback}")
    return fallback


def config_path() -> Path:
    return runtime_dir() / "config.toml"


def port_file_path() -> Path:
    return runtime_dir() / PORT_FILE_NAME


def log_file_path() -> Path:
    return runtime_dir() / "kaguya.log"


def _coerce(raw: dict[str, Any]) -> Config:
    cfg = Config()
    web = raw.get("web", {})
    if isinstance(web, dict) and isinstance(web.get("port"), int):
        cfg.web = WebConfig(port=web["port"])
    hotkey = raw.get("hotkey", {})
    if isinstance(hotkey, dict) and isinstance(hotkey.get("keys"), str):
        cfg.hotkey = HotkeyConfig(keys=hotkey["keys"])
    dpi = raw.get("dpi", {})
    if isinstance(dpi, dict):
        target = dpi.get("target_percent")
        if isinstance(target, int) and target in DPI_VALUES:
            cfg.dpi.target_percent = target
        if isinstance(dpi.get("restore"), bool):
            cfg.dpi.restore = dpi["restore"]
    privacy = raw.get("privacy", {})
    if isinstance(privacy, dict):
        method = privacy.get("method")
        if method in ("overlay", "monitoroff"):
            cfg.privacy.method = method
        if isinstance(privacy.get("image"), str):
            cfg.privacy.image = privacy["image"]
        mode = privacy.get("image_mode")
        if mode in IMAGE_MODES:
            cfg.privacy.image_mode = mode
        if isinstance(privacy.get("lock_after_stream"), bool):
            cfg.privacy.lock_after_stream = privacy["lock_after_stream"]
    detect = raw.get("detect", {})
    if isinstance(detect, dict):
        ports = detect.get("ports")
        if isinstance(ports, list) and all(isinstance(p, int) for p in ports) and ports:
            cfg.detect = DetectConfig(ports=list(ports))
        if isinstance(detect.get("watchdog"), bool):
            cfg.detect.watchdog = detect["watchdog"]
        grace = detect.get("grace_seconds")
        if isinstance(grace, int) and grace >= 0:
            cfg.detect.grace_seconds = grace
    sunshine = raw.get("sunshine", {})
    if isinstance(sunshine, dict) and isinstance(sunshine.get("log_path"), str):
        cfg.sunshine = SunshineConfig(log_path=sunshine["log_path"])
    return cfg


def load() -> Config:
    path = config_path()
    if not path.exists():
        return Config()
    try:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
        return _coerce(raw)
    except (OSError, tomllib.TOMLDecodeError):
        log.exception("failed to load config, using defaults")
        notify("Kaguya", "配置读取失败，已使用默认配置")
        return Config()


def _toml_str(value: str) -> str:
    """Quote a string for TOML, keeping Windows backslashes intact.

    TOML basic strings treat ``\\`` as an escape, so a path like
    ``D:\\img\\a.png`` would fail to parse. Prefer a literal string (single
    quotes), which has no escapes, and fall back to an escaped basic string
    only when the value itself contains a quote or a newline.
    """
    if "'" not in value and "\n" not in value and "\r" not in value:
        return "'" + value + "'"
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )
    return '"' + escaped + '"'


def _dump(cfg: Config) -> str:
    lines = [
        "[web]",
        f"port = {cfg.web.port}",
        "",
        "[hotkey]",
        f"keys = {_toml_str(cfg.hotkey.keys)}",
        "",
        "[dpi]",
        f"target_percent = {cfg.dpi.target_percent}",
        f"restore = {str(cfg.dpi.restore).lower()}",
        "",
        "[privacy]",
        f"method = {_toml_str(cfg.privacy.method)}",
        f"image = {_toml_str(cfg.privacy.image)}",
        f"image_mode = {_toml_str(cfg.privacy.image_mode)}",
        f"lock_after_stream = {str(cfg.privacy.lock_after_stream).lower()}",
        "",
        "[detect]",
        "ports = [" + ", ".join(str(p) for p in cfg.detect.ports) + "]",
        f"watchdog = {str(cfg.detect.watchdog).lower()}",
        f"grace_seconds = {cfg.detect.grace_seconds}",
        "",
        "[sunshine]",
        f"log_path = {_toml_str(cfg.sunshine.log_path)}",
        "",
    ]
    return "\n".join(lines)


def save(cfg: Config) -> Path:
    path = config_path()
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(_dump(cfg), encoding="utf-8")
    os.replace(tmp, path)
    return path


def with_port(cfg: Config, port: int) -> Config:
    return replace(cfg, web=replace(cfg.web, port=port))