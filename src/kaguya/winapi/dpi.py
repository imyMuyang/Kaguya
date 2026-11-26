"""DPI control replicating the (undocumented) SetDPI technique.

Uses ``GetDisplayConfigBufferSizes`` / ``QueryDisplayConfig`` with
``QDC_ONLY_ACTIVE_PATHS`` and the custom device-info types GET=-3 / SET=-4.

The GET struct must be 0x20 bytes and the SET struct 0x18 bytes; a mismatch means
the OS is incompatible and DPI changes are skipped (never crash).
"""

from __future__ import annotations

import ctypes
import sys
from typing import Optional

from kaguya.core.config import DPI_VALUES
from kaguya.log import get_logger

log = get_logger("dpi")

QDC_ONLY_ACTIVE_PATHS = 0x00000002
DPI_GET = -3
DPI_SET = -4
ERROR_SUCCESS = 0
ERROR_INSUFFICIENT_BUFFER = 122

GET_SIZE = 0x20
SET_SIZE = 0x18


class DpiError(Exception):
    """Raised when the DisplayConfig DPI route is unavailable/incompatible."""


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class DISPLAYCONFIG_DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int32),
        ("size", ctypes.c_uint32),
        ("adapterId", LUID),
        ("id", ctypes.c_uint32),
    ]


class DISPLAYCONFIG_SOURCE_DPI_SCALE_GET(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("minScaleRel", ctypes.c_int32),
        ("curScaleRel", ctypes.c_int32),
        ("maxScaleRel", ctypes.c_int32),
    ]


class DISPLAYCONFIG_SOURCE_DPI_SCALE_SET(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("scaleRel", ctypes.c_int32),
    ]


class _DISPLAYCONFIG_SOURCE_MODE(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_uint32),
        ("height", ctypes.c_uint32),
        ("pixelFormat", ctypes.c_uint32),
        ("position", ctypes.c_int32 * 2),
    ]


class _DISPLAYCONFIG_PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", ctypes.c_uint32),
        ("modeInfoIdx", ctypes.c_uint32),
        ("statusFlags", ctypes.c_uint32),
    ]


class _DISPLAYCONFIG_RATIONAL(ctypes.Structure):
    _fields_ = [
        ("Numerator", ctypes.c_uint32),
        ("Denominator", ctypes.c_uint32),
    ]


class _DISPLAYCONFIG_PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", ctypes.c_uint32),
        ("modeInfoIdx", ctypes.c_uint32),
        ("outputTechnology", ctypes.c_uint32),
        ("rotation", ctypes.c_uint32),
        ("scaling", ctypes.c_uint32),
        ("refreshRate", _DISPLAYCONFIG_RATIONAL),
        ("scanLineOrdering", ctypes.c_uint32),
        ("targetAvailable", ctypes.c_int32),
        ("statusFlags", ctypes.c_uint32),
    ]


class _DISPLAYCONFIG_PATH_INFO(ctypes.Structure):
    _fields_ = [
        ("sourceInfo", _DISPLAYCONFIG_PATH_SOURCE_INFO),
        ("targetInfo", _DISPLAYCONFIG_PATH_TARGET_INFO),
        ("flags", ctypes.c_uint32),
    ]


class _DISPLAYCONFIG_MODE_INFO(ctypes.Structure):
    _fields_ = [
        ("infoType", ctypes.c_uint32),
        ("id", ctypes.c_uint32),
        ("adapterId", LUID),
        ("data", ctypes.c_ubyte * 48),
    ]


def _assert_layouts() -> None:
    if ctypes.sizeof(DISPLAYCONFIG_SOURCE_DPI_SCALE_GET) != GET_SIZE:
        raise DpiError(
            f"GET struct size {ctypes.sizeof(DISPLAYCONFIG_SOURCE_DPI_SCALE_GET):#x} != {GET_SIZE:#x}"
        )
    if ctypes.sizeof(DISPLAYCONFIG_SOURCE_DPI_SCALE_SET) != SET_SIZE:
        raise DpiError(
            f"SET struct size {ctypes.sizeof(DISPLAYCONFIG_SOURCE_DPI_SCALE_SET):#x} != {SET_SIZE:#x}"
        )


def _u32() -> ctypes.POINTER(ctypes.c_uint32):
    return ctypes.POINTER(ctypes.c_uint32)


def _enumerate_paths() -> list[_DISPLAYCONFIG_PATH_INFO]:
    user32 = ctypes.windll.user32
    num_paths = ctypes.c_uint32(0)
    num_modes = ctypes.c_uint32(0)
    res = user32.GetDisplayConfigBufferSizes(
        QDC_ONLY_ACTIVE_PATHS, ctypes.byref(num_paths), ctypes.byref(num_modes)
    )
    if res != ERROR_SUCCESS:
        raise DpiError(f"GetDisplayConfigBufferSizes failed: {res}")
    paths = (_DISPLAYCONFIG_PATH_INFO * num_paths.value)()
    modes = (_DISPLAYCONFIG_MODE_INFO * max(num_modes.value, 1))()
    # currentTopologyId must be NULL unless QDC_DATABASE_CURRENT is set.
    res = user32.QueryDisplayConfig(
        QDC_ONLY_ACTIVE_PATHS,
        ctypes.byref(num_paths),
        paths,
        ctypes.byref(num_modes),
        modes,
        None,
    )
    if res != ERROR_SUCCESS:
        raise DpiError(f"QueryDisplayConfig failed: {res}")
    return [paths[i] for i in range(num_paths.value)]


def _get_scale(adapter: LUID, source_id: int) -> tuple[int, int, int]:
    user32 = ctypes.windll.user32
    req = DISPLAYCONFIG_SOURCE_DPI_SCALE_GET()
    req.header.type = DPI_GET
    req.header.size = GET_SIZE
    req.header.adapterId = adapter
    req.header.id = source_id
    res = user32.DisplayConfigGetDeviceInfo(ctypes.byref(req))
    if res != ERROR_SUCCESS:
        raise DpiError(f"DisplayConfigGetDeviceInfo failed: {res}")
    return req.minScaleRel, req.curScaleRel, req.maxScaleRel


def _set_scale(adapter: LUID, source_id: int, scale_rel: int) -> None:
    user32 = ctypes.windll.user32
    req = DISPLAYCONFIG_SOURCE_DPI_SCALE_SET()
    req.header.type = DPI_SET
    req.header.size = SET_SIZE
    req.header.adapterId = adapter
    req.header.id = source_id
    req.scaleRel = scale_rel
    res = user32.DisplayConfigSetDeviceInfo(ctypes.byref(req))
    if res != ERROR_SUCCESS:
        raise DpiError(f"DisplayConfigSetDeviceInfo failed: {res}")


_originals: list[tuple[LUID, int, int]] = []


def _luid_copy(src: LUID) -> LUID:
    return LUID(src.LowPart, src.HighPart)


def _recommended_index(min_scale_rel: int) -> int:
    min_abs = abs(min_scale_rel)
    if min_abs >= len(DPI_VALUES):
        raise DpiError(f"minScaleRel {min_scale_rel} out of range")
    return min_abs


def apply(target_percent: int) -> bool:
    """Switch all active-path DPis to ``target_percent``. Returns success."""
    if target_percent not in DPI_VALUES:
        raise DpiError(f"target {target_percent} not in {DPI_VALUES}")
    _assert_layouts()
    target_idx = DPI_VALUES.index(target_percent)
    global _originals
    _originals = []
    paths = _enumerate_paths()
    for index, path in enumerate(paths):
        src = path.sourceInfo
        adapter = _luid_copy(src.adapterId)
        min_rel, cur, _ = _get_scale(adapter, src.id)
        rec_idx = _recommended_index(min_rel)
        scale_rel = target_idx - rec_idx
        _originals.append((adapter, src.id, cur))
        _set_scale(adapter, src.id, scale_rel)
        if index == 0:
            _write_applied_dpi(target_percent)
    log.info("DPI applied: target=%d paths=%d", target_percent, len(paths))
    return True


def restore() -> bool:
    """Restore the original per-source curScaleRel values."""
    if not _originals:
        return False
    _assert_layouts()
    for adapter, source_id, cur in _originals:
        try:
            _set_scale(adapter, source_id, cur)
        except DpiError:
            log.exception("failed to restore DPI for source %d", source_id)
    _originals = []
    log.info("DPI restored")
    return True


def _write_applied_dpi(percent: int) -> None:
    if not sys.platform.startswith("win"):
        return
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Control Panel\Desktop\WindowMetrics",
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            winreg.SetValueEx(key, "AppliedDPI", 0, winreg.REG_DWORD, int(percent * 0.96))
    except OSError:
        log.exception("failed to write AppliedDPI")