"""UPS event duplicate suppression helpers."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
import tempfile
import time
from typing import Optional


DEFAULT_EVENT_DEDUPE_WINDOW_SECONDS = 30
EVENT_RECORD_LOCK_ENV = 'NUTIFY_EVENT_LOCK_PATH'


def event_record_lock_path() -> str:
    """Lock file shared by the app and the upsmon NOTIFYCMD notifier process."""
    override = str(os.environ.get(EVENT_RECORD_LOCK_ENV) or '').strip()
    if override:
        return override
    return os.path.join(tempfile.gettempdir(), 'nutify_event_record.lock')


@contextmanager
def event_record_lock(timeout_seconds: float = 5.0, path: Optional[str] = None):
    """Serialize "check for duplicate, then record" across processes.

    One UPS event can reach Nutify through more than one path (the local
    upsmon NOTIFYCMD notifier, /api/nut_event from a remote bridge script,
    Multi-NUT polling transitions). Each path checks the event table before
    recording and notifying; without a shared lock two processes can both
    see "no duplicate" and both notify. Yields True when the lock is held;
    on any locking problem it yields False and the caller proceeds unlocked.
    """
    try:
        import fcntl
    except ImportError:  # pragma: no cover - non-POSIX platforms
        yield False
        return

    lock_path = path or event_record_lock_path()
    fd = None
    acquired = False
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o666)
        try:
            # The notifier may run as the NUT user while the app runs as root.
            os.chmod(lock_path, 0o666)
        except OSError:
            pass
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except (BlockingIOError, PermissionError):
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
    except OSError:
        acquired = False

    try:
        yield acquired
    finally:
        if fd is not None:
            if acquired:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)


def _normalize_reference_time(value: Optional[datetime]) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def find_recent_duplicate_event(
    *,
    session,
    event_model,
    event_type: str,
    target_id: Optional[int],
    reference_time: Optional[datetime] = None,
    window_seconds: int = DEFAULT_EVENT_DEDUPE_WINDOW_SECONDS,
):
    """Return a recent identical event row for the same target scope, if any."""
    if session is None or event_model is None or not event_type:
        return None

    now_utc = _normalize_reference_time(reference_time)
    lower_bound = now_utc - timedelta(seconds=max(1, int(window_seconds)))
    query = session.query(event_model).filter(
        event_model.event_type == str(event_type).upper(),
        event_model.timestamp_utc >= lower_bound,
    )

    if hasattr(event_model, 'target_id'):
        if target_id is None:
            query = query.filter(event_model.target_id.is_(None))
        else:
            query = query.filter(event_model.target_id == int(target_id))

    return query.order_by(event_model.timestamp_utc.desc()).first()
