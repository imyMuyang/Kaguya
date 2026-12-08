"""Entry point: argument parsing, single instance, signal forwarding, app wiring.

Modes:
  (no args)              run the tray app (main instance)
  --stream-start         prep-cmd: POST to main, exit in milliseconds
  --stream-end           prep-cmd: POST to main, exit in milliseconds
"""

from __future__ import annotations

import argparse
import ctypes
import sys
import threading
import time
from typing import Any, Callable, Optional

from kaguya.core import config as config_mod
from kaguya.core import detect, ipc
from kaguya.core.config import Config, DPI_VALUES, IMAGE_MODES
from kaguya.core.state import State, StateMachine
from kaguya.core.sunshine import SunshineSession, discover_log_path
from kaguya.core.supervisor import Supervisor
from kaguya.log import alert, confirm, get_logger, notify, setup as log_setup
from kaguya.tray import app as tray_app
from kaguya.web import server as web_server
from kaguya.winapi import dpi_awareness, dpi_fallback, launch, lock, monitor
from kaguya.winapi.hotkey import Hotkey
from kaguya.winapi.overlay import Overlay

log = get_logger("main")

_MUTEX_NAME = "Global\\Kaguya"

# A leftover session worth asking about: the client connected well before
# Kaguya started, so this cannot be the normal prep-cmd start sequence.
_RESUME_MIN_SECONDS = 10.0
_RESUME_CHECK_DELAY = 1.5


class KaguyaApp:
    def __init__(self, config: Config) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._overlay = Overlay(
            image=config.privacy.image,
            image_mode=config.privacy.image_mode,
            image_dir=config_mod.runtime_dir(),
        )
        self._monitor = monitor.MonitorOffFallback()
        self._monitor_active = False
        self._dpi_active = False
        self._dpi_fallback_original: Optional[int] = None
        self.state = StateMachine(
            self._enter_streaming, self._enter_idle, on_change=self._on_state_change
        )
        # Prefer Sunshine's own session log over the TCP table: Moonlight
        # streams over UDP, so TCP ESTABLISHED vanishes right after handshake.
        log_path = discover_log_path(config.sunshine.log_path)
        self._session = SunshineSession(log_path)
        if log_path is None:
            log.warning("Sunshine log not found; falling back to TCP port probe")
        else:
            log.info("Sunshine session log: %s", log_path)
        self._supervisor = Supervisor(
            self.state,
            config.detect.ports,
            watchdog=config.detect.watchdog,
            grace_seconds=config.detect.grace_seconds,
            lock=self._lock,
            session=self._session,
        )
        self._hotkey = Hotkey(self._on_hotkey)
        self._httpd: Any = None
        self._shutdown = threading.Event()
        self._watchdog_stop = threading.Event()
        # Injected by the tray layer so a completed remote session can stop the
        # icon and let main() return (shutdown() alone cannot stop pystray).
        self._exit_cb: Optional[Callable[[], None]] = None
        # Injected by the tray layer to refresh the menu/tooltip on each state
        # change; the web page polls /api/status, the tray uses this push.
        self._state_change_cb: Optional[Callable[[str], None]] = None
        self._exiting = False
        # Supervisor asks us to quit once watchdog auto-revert has finished.
        self._supervisor._on_after_auto_stop = self._request_exit

    def state_name(self) -> str:
        return self.state.state.value

    def set_state_change_callback(self, cb: Callable[[str], None]) -> None:
        """Register the tray's refresh callback for immediate state updates."""
        self._state_change_cb = cb

    def _on_state_change(self, state: State) -> None:
        self._notify_ui_refresh()

    def _notify_ui_refresh(self) -> None:
        """Refresh the tray after any state OR privacy-screen change.

        The state machine's on_change only fires for IDLE/PENDING/STREAMING.
        The web-only overlay toggle and the 5s test change the privacy screen
        without a state transition, so they call this explicitly.
        """
        if self._state_change_cb is not None:
            try:
                self._state_change_cb(self.state_name())
            except Exception:
                log.exception("ui refresh callback failed")

    def privacy_active(self) -> bool:
        """True when the privacy screen is currently up (either method)."""
        return self._overlay_visible()

    def start(self) -> None:
        # Recover from a previous crash that may have left the display off.
        try:
            monitor.on()
        except Exception:
            log.exception("initial monitor-on failed")
        self._hotkey.start(self.config.hotkey.keys)
        self._httpd = web_server.serve(self, self.config, self._on_save)
        threading.Thread(
            target=self._supervisor.run,
            args=(self._watchdog_stop,),
            name="supervisor",
            daemon=True,
        ).start()
        threading.Thread(
            target=self._delayed_resume_check,
            name="resume-check",
            daemon=True,
        ).start()

    def _delayed_resume_check(self) -> None:
        # Let the tray and web server come up first; the question is modal and
        # must not block either of them.
        time.sleep(_RESUME_CHECK_DELAY)
        self._offer_session_resume()

    def _offer_session_resume(self) -> None:
        """Ask before adopting a Sunshine session that predates this process.

        If Kaguya was killed mid-stream, Sunshine keeps streaming but never
        gets a new prep-cmd, so nobody raises the privacy screen or switches
        DPI. A log signal older than the threshold means this is such a
        leftover rather than a fresh connection waiting for prep-cmd.
        """
        try:
            if self.state.state is not State.IDLE:
                return
            if self._session.alive() is not True:
                return
            seconds = self._session.connected_for()
            if seconds is None or seconds < _RESUME_MIN_SECONDS:
                return
            log.info("existing remote session detected (%.0fs); asking to resume", seconds)
            if not confirm(
                "Kaguya 恢复远控",
                f"检测到远控已连接 {int(seconds)} 秒，可能 Kaguya 曾意外退出。\n"
                "是否恢复远控状态（开启隐私屏并切换缩放）？",
            ):
                log.info("user declined to resume the existing remote session")
                return
            # The modal dialog may have been open for a while; re-check before
            # touching the privacy screen or the user's desktop scale.
            if self.state.state is not State.IDLE or self._session.alive() is not True:
                log.info("session changed while waiting for user; skipping resume")
                return
            with self._lock:
                if self.state.state is State.IDLE:
                    self.state.start()
                    log.info("resumed STREAMING for the existing remote session")
        except Exception:
            log.exception("session resume check failed")

    def _overlay_kwargs(self) -> dict[str, Any]:
        """Latest image settings, read at raise time (Web saves may have changed them)."""
        return {
            "image": self.config.privacy.image,
            "image_mode": self.config.privacy.image_mode,
            "image_dir": config_mod.runtime_dir(),
        }

    def _enter_streaming(self) -> None:
        if self.config.privacy.method == "monitoroff":
            self._monitor.start()
            self._monitor_active = True
        elif not self._overlay.start(**self._overlay_kwargs()):
            # Never silently fall back to monitor-off: an unexpected black
            # screen is worse than a visible error, and auto-revert will still
            # restore any DPI change on stream end.
            log.error("overlay unavailable; privacy screen NOT activated")
            alert(
                "Kaguya 隐私屏失败",
                "隐私屏覆盖层启动失败，本次远控未开启隐私屏。\n"
                "请查看 D:\\Kaguya\\kaguya.log 了解原因。",
            )
        target = self.config.dpi.target_percent
        try:
            self._dpi_fallback_original = dpi_fallback.apply(target)
            self._dpi_active = True
            notify("Kaguya", f"DPI 已切换到 {target}%")
        except dpi_fallback.DpiFallbackError as exc:
            log.error("DPI apply via SetDpi.exe failed: %s", exc)
            notify("Kaguya", f"DPI 切换失败，保持原缩放: {exc}")

    def _enter_idle(self) -> None:
        if self._dpi_active and self.config.dpi.restore:
            if self._dpi_fallback_original is not None:
                try:
                    dpi_fallback.restore(self._dpi_fallback_original)
                except dpi_fallback.DpiFallbackError as exc:
                    log.error("DPI restore via SetDpi.exe failed: %s", exc)
                self._dpi_fallback_original = None
        self._dpi_active = False
        if self._monitor_active:
            self._monitor.stop()
            self._monitor_active = False
        if self._overlay.is_available():
            self._overlay.stop()

    def _on_hotkey(self) -> None:
        self.toggle_overlay_only_async()

    def start_streaming_async(self) -> None:
        # Arm only: the supervisor activates once a real connection appears.
        threading.Thread(target=self._guarded(self.state.arm), daemon=True).start()

    def stop_streaming_async(self, exit_after: bool = False) -> None:
        """Stop the session and restore privacy/DPI.

        ``exit_after`` is set only for an explicit Sunshine undo. Manual overlay
        toggles never touch the state machine, so revealing the desktop mid-session
        leaves the session alive.
        """
        def run() -> None:
            with self._lock:
                try:
                    self.state.stop()  # synchronous: restores DPI + privacy screen
                except Exception:
                    log.exception("stop transition failed")
            if exit_after:
                self._request_exit()

        threading.Thread(target=run, daemon=True).start()

    def set_exit_callback(self, cb: Callable[[], None]) -> None:
        """Register the tray's icon.stop so we can terminate main() cleanly."""
        self._exit_cb = cb

    def _request_exit(self) -> None:
        """Quit the tray after restoration has completed (idempotent)."""
        if self._exiting:
            return
        self._exiting = True
        log.info("remote session finished; restoring done, exiting Kaguya")
        # Let the in-flight /api/stream-end response reach Sunshine's undo
        # before we stop the HTTP server and the icon.
        def finish() -> None:
            time.sleep(0.4)
            # Lock while we still own the interactive desktop. LockWorkStation
            # is asynchronous and returns immediately, so this cannot delay
            # the tray shutdown. Restoration has already completed by now.
            if self.config.privacy.lock_after_stream:
                try:
                    lock.lock_workstation()
                except Exception:
                    log.exception("workstation lock failed")
            cb = self._exit_cb
            if cb is not None:
                try:
                    cb()
                except Exception:
                    log.exception("exit callback failed")
            self.shutdown()

        threading.Thread(target=finish, name="exit", daemon=True).start()

    def _remote_active(self) -> bool:
        """True when a real remote session is currently live.

        Sunshine's session log is authoritative; fall back to a TCP probe only
        when no log is available. Never derives from our own state, because a
        toggle-off mid-stream leaves state IDLE while the client stays connected.
        """
        if self._session is not None:
            alive = self._session.alive()
            if alive is not None:
                return alive
        try:
            return bool(detect.match_ports(self.config.detect.ports))
        except Exception:
            log.exception("remote probe failed")
            return False

    def _overlay_visible(self) -> bool:
        """True if the privacy screen is currently up (either method)."""
        if self.config.privacy.method == "monitoroff":
            return self._monitor_active
        return self._overlay.is_available()

    def toggle_overlay_only_async(self) -> None:
        """Toggle just the privacy screen (tray / hotkey / Web share this path).

        Deliberately bypasses the state machine and DPI so a user can hide or
        reveal the desktop during a session without changing the scaling.
        State and DPI are driven only by the Sunshine session lifecycle.
        Opening still requires a live remote session.
        """
        threading.Thread(target=self._toggle_overlay_only, daemon=True).start()

    def _toggle_overlay_only(self) -> None:
        with self._lock:
            if self._overlay_visible():
                self._lower_overlay()
                notify("Kaguya", "遮罩已关闭（缩放与状态不变）")
                self._notify_ui_refresh()
                return
        # Opening is forbidden outside a real session. Probe outside the lock.
        if not self._remote_active():
            alert(
                "Kaguya 隐私屏",
                "未建立远控连接，无法开启隐私屏。\n"
                "请先启动远控串流，再尝试开启。",
            )
            return
        with self._lock:
            # Re-check under the lock in case a state transition raced us.
            if self._overlay_visible():
                return
            started = self._raise_overlay()
        if not started:
            alert(
                "Kaguya 隐私屏失败",
                "隐私屏覆盖层启动失败，未能开启隐私屏。\n"
                "请查看 D:\\Kaguya\\kaguya.log 了解原因。",
            )
            return
        self._notify_ui_refresh()

    def _raise_overlay(self) -> bool:
        # Any failure is reported to the caller so it can show a modal dialog;
        # never leave the user guessing why the privacy screen did not appear.
        try:
            if self.config.privacy.method == "monitoroff":
                self._monitor.start()
                self._monitor_active = True
                return True
            if not self._overlay.start(**self._overlay_kwargs()):
                log.error("overlay unavailable for manual raise")
                return False
            return True
        except Exception:
            log.exception("manual overlay raise failed")
            return False

    def _lower_overlay(self) -> None:
        if self.config.privacy.method == "monitoroff":
            if self._monitor_active:
                self._monitor.stop()
                self._monitor_active = False
        elif self._overlay.is_available():
            self._overlay.stop()

    def _guarded(self, fn):
        def runner() -> None:
            with self._lock:
                try:
                    fn()
                except Exception:
                    log.exception("transition failed")

        return runner

    def _on_save(self, data: dict[str, Any]) -> None:
        # Accept the nested payload used by /api/status and the current page,
        # but also the old flat payload from a cached pre-fix page.
        def section(name: str, key: str) -> Any:
            nested = data.get(name)
            if isinstance(nested, dict) and key in nested:
                return nested[key]
            return data.get(key)

        target = section("dpi", "target_percent")
        if isinstance(target, int) and not isinstance(target, bool) and target in DPI_VALUES:
            self.config.dpi.target_percent = target
        method = section("privacy", "method")
        if method in ("overlay", "monitoroff"):
            self.config.privacy.method = method
        image_changed = False
        image = section("privacy", "image")
        if isinstance(image, str) and image.strip() != self.config.privacy.image:
            self.config.privacy.image = image.strip()
            image_changed = True
        image_mode = section("privacy", "image_mode")
        if image_mode in IMAGE_MODES and image_mode != self.config.privacy.image_mode:
            self.config.privacy.image_mode = image_mode
            image_changed = True
        lock_after = section("privacy", "lock_after_stream")
        if isinstance(lock_after, bool):
            self.config.privacy.lock_after_stream = lock_after
        keys = section("hotkey", "keys")
        if isinstance(keys, str) and keys:
            changed = keys != self.config.hotkey.keys
            self.config.hotkey.keys = keys
            if changed:
                self._hotkey.stop()
                self._hotkey.start(keys)
        try:
            config_mod.save(self.config)
        except OSError:
            log.exception("failed to save config")
            notify("Kaguya", "配置保存失败，请查看日志")
            return
        # Rebuild a visible overlay so an image change takes effect at once,
        # instead of only on the next remote session.
        if image_changed and self.config.privacy.method == "overlay" and self._overlay.is_available():
            with self._lock:
                self._overlay.stop()
                if not self._raise_overlay():
                    notify("Kaguya", "遮罩图片已保存，但重建失败；请手动开关遮罩重试")
        lock_hint = "远控结束后锁屏：开" if self.config.privacy.lock_after_stream else "远控结束后锁屏：关"
        image_hint = "，遮罩图片下次开罩生效" if self.config.privacy.image else ""
        notify(
            "Kaguya",
            f"配置已保存，目标缩放 {self.config.dpi.target_percent}%（下次远控生效）；{lock_hint}{image_hint}",
        )

    def shutdown(self) -> None:
        if self._shutdown.is_set():
            return
        self._shutdown.set()
        self._watchdog_stop.set()
        with self._lock:
            try:
                self.state.stop()
            except Exception:
                log.exception("shutdown transition failed")
        self._hotkey.stop()
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
            except Exception:
                log.exception("http shutdown failed")


def _acquire_single_instance() -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def _parse_args(argv: Optional[list[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="kaguya", add_help=True)
    parser.add_argument("--stream-start", action="store_true")
    parser.add_argument("--stream-end", action="store_true")
    return parser.parse_args(argv)


def signal_with_autostart(
    path: str,
    *,
    autostart: bool = True,
    wait_seconds: float = 12.0,
    sleep_fn=time.sleep,
    clock=time.monotonic,
) -> bool:
    """Deliver a prep-cmd signal, starting the tray first if it is not running.

    Sunshine treats a non-zero prep-cmd exit as a failed stream start, so a
    missing tray used to abort the session. When ``autostart`` is set we launch
    the main process on the interactive desktop, wait for its port file/API,
    then retry the signal. ``--stream-end`` does not autostart: with no tray
    there is nothing to revert, so it reports success immediately.
    """
    if ipc.signal(path):
        return True
    if not autostart:
        log.warning("signal %s failed and autostart disabled", path)
        return False

    log.info("main process unreachable; launching tray before %s", path)
    if not launch.launch_main():
        log.error("could not auto-launch tray for %s", path)
        return False

    deadline = clock() + wait_seconds
    while clock() < deadline:
        sleep_fn(0.25)
        port = ipc.read_port()
        if port is not None and ipc.post(port, path, timeout=1.0, quiet=True):
            log.info("signal %s delivered after tray autostart", path)
            return True
    log.error("tray did not become ready in %.1fs for %s", wait_seconds, path)
    return False


def main(argv: Optional[list[str]] = None) -> int:
    # Must run before any HWND exists: otherwise OS-rendered popup menus (the
    # tray menu) get bitmap-stretched at 150% scaling and the text looks blurry.
    dpi_awareness.enable()
    args = _parse_args(argv)
    if args.stream_start or args.stream_end:
        log_setup(config_mod.log_file_path())
        path = "/api/stream-start" if args.stream_start else "/api/stream-end"
        ok = signal_with_autostart(path, autostart=args.stream_start)
        if not ok:
            port = ipc.read_port()
            if port is None:
                log.error("signal %s failed: port file missing and autostart did not help", path)
            else:
                log.error("signal %s failed: cannot reach main on 127.0.0.1:%d", path, port)
        return 0 if ok else 1

    if not _acquire_single_instance():
        log.info("another instance is running; exiting")
        return 0

    config = config_mod.load()
    log_setup(config_mod.log_file_path())
    log.info("Kaguya starting")
    log.info("DPI awareness = %d (2=per-monitor, 0=unaware)", dpi_awareness.current_awareness())
    app = KaguyaApp(config)
    app.start()
    try:
        tray_app.run(app, config)
    finally:
        app.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())