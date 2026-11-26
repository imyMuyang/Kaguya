"""DPI control via the bundled third-party SetDpi.exe.

SetDpi.exe usage (from its own help):
  SetDpi.exe <percent|get|value> [monitor index]

``get`` prints "Current Resolution: 150"; ``value`` prints just "150".
We capture the current value before switching so it can be restored exactly.

The binary is vendored at ``<repo>/vendor/SetDpi.exe`` in the source tree and
bundled next to the exe at build time. See ``vendor/README.md``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from kaguya.log import get_logger

log = get_logger("dpi_fallback")

EXE_NAME = "SetDpi.exe"


class DpiFallbackError(Exception):
    """Raised when SetDpi.exe is unavailable or reports a failure."""


def exe_path() -> Path:
    """Locate SetDpi.exe.

    Source tree: ``<repo>/vendor/SetDpi.exe``.

    Onedir bundle: prefer a stable copy next to the running exe (the portable
    deployment, e.g. ``D:\\Kaguya\\SetDpi.exe``); ``_internal`` (exposed as
    ``sys._MEIPASS`` by PyInstaller) is only a fallback. The exe-directory copy
    must win because it is the one shipped/updated with the deployment.
    """
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / EXE_NAME)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / EXE_NAME)
    else:
        candidates.append(Path(__file__).resolve().parents[3] / "vendor" / EXE_NAME)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def _run(*args: str) -> str:
    exe = exe_path()
    if not exe.is_file():
        raise DpiFallbackError(f"{exe} not found")
    try:
        proc = subprocess.run(
            [str(exe), *args],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise DpiFallbackError(f"cannot launch SetDpi.exe: {exc}") from exc
    if proc.returncode != 0:
        raise DpiFallbackError(
            f"SetDpi.exe {args} failed with {proc.returncode}: {proc.stderr.strip()}"
        )
    return (proc.stdout or "").strip()


def current_percent() -> int:
    """Return the current DPI percent reported by SetDpi.exe."""
    raw = _run("value")
    try:
        return int(raw.split()[0])
    except (ValueError, IndexError) as exc:
        raise DpiFallbackError(f"unexpected SetDpi.exe value: {raw!r}") from exc


def apply(target_percent: int) -> int:
    """Switch DPI and return the previous percent for later restore."""
    original = current_percent()
    _run(str(target_percent))
    log.info("SetDpi.exe applied %d (was %d)", target_percent, original)
    return original


def restore(original_percent: int) -> None:
    _run(str(original_percent))
    log.info("SetDpi.exe restored to %d", original_percent)
