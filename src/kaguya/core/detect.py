"""Port-based session detection (fallback when no prep-cmd argument is given).

Polls the TCP connection table and reports whether any of the configured ports
has an ESTABLISHED connection. The port family is based on 47989 and shifts by a
fixed offset if Sunshine's ``port`` is changed.
"""

from __future__ import annotations

import ctypes
import time
from typing import Iterable, Optional

from kaguya.log import get_logger

log = get_logger("detect")

AF_INET = 2
TCP_TABLE_OWNER_PID_ALL = 5
STATE_ESTABLISHED = 5
LOOPBACK_ADDR = 0x0100007F  # 127.0.0.1 in network byte order

ERROR_INSUFFICIENT_BUFFER = 122
NO_ERROR = 0


class _MIB_TCPROW_OWNER_PID(ctypes.Structure):
    _fields_ = [
        ("dwState", ctypes.c_uint32),
        ("dwLocalAddr", ctypes.c_uint32),
        ("dwLocalPort", ctypes.c_uint32),
        ("dwRemoteAddr", ctypes.c_uint32),
        ("dwRemotePort", ctypes.c_uint32),
        ("dwOwningPid", ctypes.c_uint32),
    ]


class _MIB_TCPTABLE_OWNER_PID(ctypes.Structure):
    _fields_ = [
        ("dwNumEntries", ctypes.c_uint32),
        ("table", _MIB_TCPROW_OWNER_PID * 1),
    ]


def _local_port(raw: int) -> int:
    return ((raw & 0x00FF) << 8) | ((raw & 0xFF00) >> 8)


def _established_ports() -> set[int]:
    size = ctypes.c_uint32(0)
    buf = ctypes.create_string_buffer(1)
    res = ctypes.windll.iphlpapi.GetExtendedTcpTable(
        buf, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0
    )
    if res != ERROR_INSUFFICIENT_BUFFER:
        return set()
    buf = ctypes.create_string_buffer(size.value)
    res = ctypes.windll.iphlpapi.GetExtendedTcpTable(
        buf, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0
    )
    if res != NO_ERROR:
        return set()
    ports: set[int] = set()
    for row in _rows_from_buffer(buf):
        # Ignore loopback/zero remote: those are local web-UI/status calls,
        # not a real Moonlight client connecting over the LAN.
        if row.dwState == STATE_ESTABLISHED and row.dwRemoteAddr not in (0, LOOPBACK_ADDR):
            ports.add(_local_port(row.dwLocalPort))
    return ports


def _rows_from_buffer(buf: ctypes.Array) -> list[_MIB_TCPROW_OWNER_PID]:
    """Return all TCP table rows in ``buf``.

    ``table`` is only a one-element placeholder in the C struct; the real row
    count lives in ``dwNumEntries``. Indexing ``table.table[i]`` past 0 raises
    ``IndexError``, so the variable-length tail must be read through a cast.
    """
    table = ctypes.cast(buf, ctypes.POINTER(_MIB_TCPTABLE_OWNER_PID)).contents
    rows = ctypes.cast(
        ctypes.addressof(table.table), ctypes.POINTER(_MIB_TCPROW_OWNER_PID)
    )
    return [rows[i] for i in range(table.dwNumEntries)]


def established_ports() -> set[int]:
    """Public: currently ESTABLISHED non-loopback local TCP ports."""
    return _established_ports()


def match_ports(ports: Iterable[int]) -> set[int]:
    """Which of ``ports`` currently have an ESTABLISHED non-loopback connection."""
    return _established_ports() & set(ports)


def is_streaming(ports: Iterable[int], timeout: float = 1.5) -> bool:
    """Return True if any port is ESTABLISHED within ``timeout`` seconds."""
    wanted = set(ports)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if _established_ports() & wanted:
                return True
        except Exception:
            log.exception("port detection failed")
        time.sleep(0.25)
    return False