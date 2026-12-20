"""Latest poll per target, kept in memory so the overview is live.

Stored snapshots are minute rollups (up to ~60 s old); the poller records each
successful poll here and the overview prefers it while it's fresh.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional, Tuple

_LOCK = threading.Lock()
_LIVE: Dict[int, Tuple[float, str, Dict[str, Any]]] = {}
MAX_LIVE_AGE = 120.0


def record(target_id: int, timestamp_iso: str, metrics: Optional[Dict[str, Any]], raw: Optional[Dict[str, Any]] = None) -> None:
    readings: Dict[str, Any] = {}
    for key, value in (raw or {}).items():
        readings[str(key).replace('.', '_')] = value
    for key, value in (metrics or {}).items():
        if value is not None:
            readings[str(key)] = value
    with _LOCK:
        _LIVE[int(target_id)] = (time.monotonic(), timestamp_iso, readings)


def latest(target_id: int) -> Optional[Tuple[str, Dict[str, Any]]]:
    with _LOCK:
        entry = _LIVE.get(int(target_id))
    if not entry or time.monotonic() - entry[0] > MAX_LIVE_AGE:
        return None
    return entry[1], dict(entry[2])


def forget(target_id: int) -> None:
    with _LOCK:
        _LIVE.pop(int(target_id), None)
