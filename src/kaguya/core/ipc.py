"""Loopback HTTP client + port-discovery file.

The prep-cmd child process (session 0) reads the port from the discovery file and
POSTs to ``http://127.0.0.1:<port>/api/...`` then exits immediately.
"""

from __future__ import annotations

import urllib.request
from pathlib import Path
from typing import Optional

from kaguya.core.config import port_file_path
from kaguya.log import get_logger

log = get_logger("ipc")

LOCALHOST = "127.0.0.1"


def write_port(port: int) -> Path:
    path = port_file_path()
    tmp = path.with_suffix(".port.tmp")
    tmp.write_text(str(port), encoding="utf-8")
    tmp.replace(path)
    return path


def read_port() -> Optional[int]:
    path = port_file_path()
    try:
        text = path.read_text(encoding="utf-8").strip()
        return int(text)
    except (OSError, ValueError):
        return None


def post(port: int, path: str, timeout: float = 2.0, quiet: bool = False) -> bool:
    """POST to the local API. Returns True on 2xx."""
    url = f"http://{LOCALHOST}:{port}{path}"
    req = urllib.request.Request(url, data=b"", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        if quiet:
            log.debug("ipc post to %s failed", url)
        else:
            log.exception("ipc post to %s failed", url)
        return False


def signal(path: str, timeout: float = 2.0) -> bool:
    """Read the port file and POST a signal. Used by the prep-cmd entrypoint."""
    port = read_port()
    if port is None:
        log.error("port discovery file missing; main process not running?")
        return False
    return post(port, path, timeout=timeout)