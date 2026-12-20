"""Delayed notification dispatch with recovery cancellation (#205).

A notification for an event can wait ``delay_seconds`` (per event type and
settings scope, stored in ``ups_opt_notification.delay_seconds``) before it is
sent. When the opposite event arrives first (ONBATT -> ONLINE, COMMBAD ->
COMMOK, OFF -> NOTOFF ...) the pending notification is cancelled, logged as
"suppressed (recovered within Ns)", and the recovery notification is skipped
too, because the user never heard about the outage. The event itself is always
recorded immediately by the callers; only channel delivery is delayed.

Events reach Nutify through two kinds of process:

* the upsmon NOTIFYCMD script (``core/events/ups_notifier.py``), a separate
  short-lived process per event, and
* the long-running web process (``/api/nut_event`` bridge and Multi-NUT
  polling, via ``dispatch_target_event_notifications``).

Pending notifications are therefore persisted in the SQLite table
``ups_notification_pending`` so that a recovery seen by either process can
cancel a notification queued by the other. Delivery is claimed atomically
(``pending`` -> ``sent``), so exactly one process sends it:

* a notifier process keeps itself alive until the due time, then claims and
  sends (upsmon does not wait for NOTIFYCMD children);
* web-process rows are sent by a background sweeper in the web process, which
  also picks up notifier rows whose owner died (after a grace period).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

from .event_types import EVENT_ALIASES

logger = logging.getLogger('nutify.notifications.delay')

MAX_DELAY_SECONDS = 3600
PENDING_TABLE = 'ups_notification_pending'
# A notifier-owned row is only taken over by the web sweeper this long after
# its due time, so a live notifier process always gets to send it itself.
ORPHAN_GRACE_SECONDS = 20
SWEEP_INTERVAL_SECONDS = 1.0
HISTORY_RETENTION_SECONDS = 7 * 24 * 3600

# Recovery event -> outage events whose pending notification it cancels.
RECOVERY_CANCELS: Dict[str, tuple] = {
    'ONLINE': ('ONBATT', 'LOWBATT'),
    'COMMOK': ('COMMBAD', 'NOCOMM'),
    'NOTOFF': ('OFF',),
    'NOTOVER': ('OVER',),
    'NOTALARM': ('ALARM',),
    'NOTBYPASS': ('BYPASS',),
    'NOTCAL': ('CAL',),
}

STATUS_PENDING = 'pending'
STATUS_SENT = 'sent'
STATUS_SUPPRESSED = 'suppressed'
STATUS_EXPIRED = 'expired'


def _normalize_event(value) -> str:
    raw = str(value or '').strip().upper()
    return EVENT_ALIASES.get(raw, raw)


def normalize_delay(value) -> int:
    """Clamp a user supplied delay to 0..MAX_DELAY_SECONDS whole seconds."""
    try:
        seconds = int(float(value))
    except (TypeError, ValueError):
        return 0
    return max(0, min(MAX_DELAY_SECONDS, seconds))


def target_key_for(target_id) -> int:
    """Pending rows are keyed by the real target id (0 when unknown)."""
    try:
        parsed = int(target_id)
    except (TypeError, ValueError):
        return 0
    return parsed if parsed > 0 else 0


@dataclass
class PendingNotification:
    id: int
    target_key: int
    event_type: str
    due_at: float
    created_at: float
    status: str = STATUS_PENDING
    ups_name: str = ''
    origin: str = 'web'
    payload: Dict[str, Any] = field(default_factory=dict)
    note: str = ''


@dataclass
class DelayDecision:
    action: str  # 'dispatch' | 'defer' | 'suppress'
    delay_seconds: int = 0
    pending_id: Optional[int] = None
    cancelled: List[PendingNotification] = field(default_factory=list)
    message: str = ''


class MemoryPendingStore:
    """In-memory store with the same interface as SqlPendingStore (tests)."""

    def __init__(self):
        self._rows: Dict[int, PendingNotification] = {}
        self._next_id = 1
        self._lock = threading.Lock()

    def add(self, item: PendingNotification) -> int:
        with self._lock:
            item.id = self._next_id
            self._next_id += 1
            self._rows[item.id] = item
            return item.id

    def get(self, pending_id: int) -> Optional[PendingNotification]:
        return self._rows.get(int(pending_id))

    def list_pending(self, target_key: int, event_types: Iterable[str]) -> List[PendingNotification]:
        wanted = set(event_types)
        return [row for row in self._rows.values()
                if row.status == STATUS_PENDING and row.target_key == target_key and row.event_type in wanted]

    def transition(self, pending_id: int, to_status: str, note: str = '') -> bool:
        with self._lock:
            row = self._rows.get(int(pending_id))
            if row is None or row.status != STATUS_PENDING:
                return False
            row.status = to_status
            row.note = note
            return True

    def due(self, now: float, origin: Optional[str] = None, grace: float = 0.0) -> List[PendingNotification]:
        return sorted(
            (row for row in self._rows.values()
             if row.status == STATUS_PENDING and row.due_at + grace <= now
             and (origin is None or row.origin == origin)),
            key=lambda row: row.due_at,
        )

    def purge(self, older_than: float) -> int:
        stale = [key for key, row in self._rows.items()
                 if row.status != STATUS_PENDING and row.created_at < older_than]
        for key in stale:
            self._rows.pop(key, None)
        return len(stale)


class SqlPendingStore:
    """SQLite-backed store shared by the notifier process and the web process."""

    def __init__(self, engine):
        self.engine = engine
        self._ensured = False

    def ensure_table(self):
        if self._ensured:
            return
        from sqlalchemy import text

        with self.engine.begin() as conn:
            conn.execute(text(
                f"CREATE TABLE IF NOT EXISTS {PENDING_TABLE} ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "target_key INTEGER NOT NULL DEFAULT 0, "
                "event_type VARCHAR(32) NOT NULL, "
                "ups_name VARCHAR(255) NOT NULL DEFAULT '', "
                "origin VARCHAR(16) NOT NULL DEFAULT 'web', "
                "payload TEXT, "
                "created_at REAL NOT NULL, "
                "due_at REAL NOT NULL, "
                "status VARCHAR(16) NOT NULL DEFAULT 'pending', "
                "note TEXT)"
            ))
            conn.execute(text(
                f"CREATE INDEX IF NOT EXISTS idx_{PENDING_TABLE}_status_due "
                f"ON {PENDING_TABLE}(status, due_at)"
            ))
        self._ensured = True

    @staticmethod
    def _row(row) -> PendingNotification:
        try:
            payload = json.loads(row.payload) if row.payload else {}
        except (TypeError, ValueError):
            payload = {}
        return PendingNotification(
            id=int(row.id), target_key=int(row.target_key or 0), event_type=str(row.event_type),
            due_at=float(row.due_at), created_at=float(row.created_at), status=str(row.status),
            ups_name=str(row.ups_name or ''), origin=str(row.origin or 'web'),
            payload=payload if isinstance(payload, dict) else {}, note=str(row.note or ''),
        )

    def add(self, item: PendingNotification) -> int:
        from sqlalchemy import text

        self.ensure_table()
        with self.engine.begin() as conn:
            result = conn.execute(text(
                f"INSERT INTO {PENDING_TABLE} "
                "(target_key, event_type, ups_name, origin, payload, created_at, due_at, status, note) "
                "VALUES (:target_key, :event_type, :ups_name, :origin, :payload, :created_at, :due_at, :status, '')"
            ), {
                'target_key': int(item.target_key), 'event_type': item.event_type,
                'ups_name': str(item.ups_name or '')[:255], 'origin': item.origin,
                'payload': json.dumps(item.payload or {}, default=str),
                'created_at': float(item.created_at), 'due_at': float(item.due_at),
                'status': STATUS_PENDING,
            })
            item.id = int(result.lastrowid)
        return item.id

    def get(self, pending_id: int) -> Optional[PendingNotification]:
        from sqlalchemy import text

        self.ensure_table()
        with self.engine.connect() as conn:
            row = conn.execute(text(f"SELECT * FROM {PENDING_TABLE} WHERE id = :id"),
                               {'id': int(pending_id)}).fetchone()
        return self._row(row) if row is not None else None

    def list_pending(self, target_key: int, event_types: Iterable[str]) -> List[PendingNotification]:
        from sqlalchemy import bindparam, text

        wanted = sorted(set(event_types))
        if not wanted:
            return []
        self.ensure_table()
        statement = text(
            f"SELECT * FROM {PENDING_TABLE} WHERE status = :status AND target_key = :target_key "
            "AND event_type IN :events ORDER BY due_at"
        ).bindparams(bindparam('events', expanding=True))
        with self.engine.connect() as conn:
            rows = conn.execute(statement, {
                'status': STATUS_PENDING, 'target_key': int(target_key), 'events': wanted,
            }).fetchall()
        return [self._row(row) for row in rows]

    def transition(self, pending_id: int, to_status: str, note: str = '') -> bool:
        from sqlalchemy import text

        self.ensure_table()
        with self.engine.begin() as conn:
            result = conn.execute(text(
                f"UPDATE {PENDING_TABLE} SET status = :to_status, note = :note "
                "WHERE id = :id AND status = :pending"
            ), {'to_status': to_status, 'note': str(note or ''), 'id': int(pending_id),
                'pending': STATUS_PENDING})
            return int(result.rowcount or 0) == 1

    def due(self, now: float, origin: Optional[str] = None, grace: float = 0.0) -> List[PendingNotification]:
        from sqlalchemy import text

        self.ensure_table()
        sql = f"SELECT * FROM {PENDING_TABLE} WHERE status = :status AND due_at + :grace <= :now"
        params = {'status': STATUS_PENDING, 'now': float(now), 'grace': float(grace)}
        if origin is not None:
            sql += " AND origin = :origin"
            params['origin'] = origin
        with self.engine.connect() as conn:
            rows = conn.execute(text(sql + " ORDER BY due_at"), params).fetchall()
        return [self._row(row) for row in rows]

    def purge(self, older_than: float) -> int:
        from sqlalchemy import text

        self.ensure_table()
        with self.engine.begin() as conn:
            result = conn.execute(text(
                f"DELETE FROM {PENDING_TABLE} WHERE status != :pending AND created_at < :cutoff"
            ), {'pending': STATUS_PENDING, 'cutoff': float(older_than)})
            return int(result.rowcount or 0)


class DelayCoordinator:
    """Decides whether an event notification is sent now, later or not at all."""

    def __init__(self, store, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep, log: Optional[logging.Logger] = None):
        self.store = store
        self.clock = clock
        self.sleep = sleep
        self.log = log or logger

    def on_event(self, target_key, event_type, delay_seconds=0, *, ups_name: str = '',
                 origin: str = 'web', payload: Optional[Dict[str, Any]] = None) -> DelayDecision:
        event = _normalize_event(event_type)
        key = target_key_for(target_key)
        now = self.clock()

        cancels = RECOVERY_CANCELS.get(event, ())
        if cancels:
            cancelled = []
            for row in self.store.list_pending(key, cancels):
                elapsed = max(0.0, now - row.created_at)
                note = f"suppressed (recovered within {elapsed:.0f}s by {event})"
                if self.store.transition(row.id, STATUS_SUPPRESSED, note):
                    row.status = STATUS_SUPPRESSED
                    row.note = note
                    cancelled.append(row)
                    self.log.info(
                        "Notification %s for target %s %s", row.event_type, key or 'local', note)
            if cancelled:
                return DelayDecision(
                    action='suppress', cancelled=cancelled,
                    message=f"{event} notification skipped: "
                            f"{', '.join(r.event_type for r in cancelled)} was never notified",
                )

        delay = normalize_delay(delay_seconds)
        if delay <= 0:
            return DelayDecision(action='dispatch')

        if self.store.list_pending(key, (event,)):
            return DelayDecision(action='suppress', delay_seconds=delay,
                                 message=f"{event} notification already pending")

        item = PendingNotification(
            id=0, target_key=key, event_type=event, created_at=now, due_at=now + delay,
            ups_name=str(ups_name or ''), origin=origin, payload=dict(payload or {}),
        )
        pending_id = self.store.add(item)
        self.log.info("Notification %s for target %s delayed by %ss (pending id=%s)",
                      event, key or 'local', delay, pending_id)
        return DelayDecision(action='defer', delay_seconds=delay, pending_id=pending_id)

    def claim(self, pending_id) -> bool:
        """Atomically take a due notification for sending (False if cancelled/taken)."""
        return self.store.transition(pending_id, STATUS_SENT, 'sent after delay')

    def wait_and_claim(self, pending_id, poll_seconds: float = 1.0) -> bool:
        """Block until the pending row is due, then claim it.

        Returns False as soon as the row was suppressed or claimed elsewhere.
        """
        while True:
            row = self.store.get(pending_id)
            if row is None or row.status != STATUS_PENDING:
                if row is not None and row.status == STATUS_SUPPRESSED:
                    self.log.info("Delayed notification %s %s", row.event_type, row.note)
                return False
            remaining = row.due_at - self.clock()
            if remaining <= 0:
                return self.claim(pending_id)
            self.sleep(min(poll_seconds, remaining))

    def take_due(self, origin: Optional[str] = None, grace: float = 0.0) -> List[PendingNotification]:
        """Claim and return every due row (used by the web sweeper)."""
        claimed = []
        for row in self.store.due(self.clock(), origin=origin, grace=grace):
            if self.claim(row.id):
                row.status = STATUS_SENT
                claimed.append(row)
        return claimed


# -- Settings ----------------------------------------------------------------

def _engine():
    from core.db.ups import db

    return db.engine


def ensure_delay_column(engine=None) -> bool:
    """Idempotently add ups_opt_notification.delay_seconds (INTEGER, default 0)."""
    from sqlalchemy import text

    engine = engine or _engine()
    with engine.begin() as conn:
        tables = {row[0] for row in conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}
        if 'ups_opt_notification' not in tables:
            return False
        columns = {row[1] for row in conn.execute(
            text("PRAGMA table_info('ups_opt_notification')")).fetchall()}
        if 'delay_seconds' not in columns:
            conn.execute(text(
                "ALTER TABLE ups_opt_notification ADD COLUMN delay_seconds INTEGER NOT NULL DEFAULT 0"))
            logger.warning("Added missing delay_seconds column on ups_opt_notification")
    return True


def _scope_clause(target_id):
    if target_id is None:
        return "target_id IS NULL", {}
    return "target_id = :target_id", {'target_id': int(target_id)}


def get_delay_seconds(event_type, settings_target_id=None, engine=None) -> int:
    """Delay configured for one event in one settings scope (0 when unset)."""
    from sqlalchemy import text

    engine = engine or _engine()
    clause, params = _scope_clause(settings_target_id)
    params['event_type'] = _normalize_event(event_type)
    try:
        with engine.connect() as conn:
            row = conn.execute(text(
                f"SELECT delay_seconds FROM ups_opt_notification WHERE event_type = :event_type AND {clause}"
            ), params).fetchone()
    except Exception:
        ensure_delay_column(engine)
        return 0
    return normalize_delay(row[0]) if row is not None and row[0] is not None else 0


def get_delay_map(settings_target_id=None, engine=None) -> Dict[str, int]:
    from sqlalchemy import text

    engine = engine or _engine()
    ensure_delay_column(engine)
    clause, params = _scope_clause(settings_target_id)
    with engine.connect() as conn:
        rows = conn.execute(text(
            f"SELECT event_type, delay_seconds FROM ups_opt_notification WHERE {clause}"
        ), params).fetchall()
    return {str(row[0]).upper(): normalize_delay(row[1]) for row in rows if row[0]}


def set_delays(delays: Dict[str, Any], settings_target_id=None, engine=None,
               allowed_events: Optional[Iterable[str]] = None) -> Dict[str, int]:
    """Store delays per event (creates disabled routing rows when missing)."""
    from sqlalchemy import text

    engine = engine or _engine()
    ensure_delay_column(engine)
    allowed = {str(item).upper() for item in allowed_events} if allowed_events else None
    clause, scope_params = _scope_clause(settings_target_id)
    saved = {}
    with engine.begin() as conn:
        for raw_event, raw_delay in (delays or {}).items():
            event = _normalize_event(raw_event)
            if not event or (allowed is not None and event not in allowed):
                continue
            seconds = normalize_delay(raw_delay)
            params = dict(scope_params, event_type=event, delay=seconds)
            result = conn.execute(text(
                f"UPDATE ups_opt_notification SET delay_seconds = :delay "
                f"WHERE event_type = :event_type AND {clause}"
            ), params)
            if int(result.rowcount or 0) == 0:
                conn.execute(text(
                    "INSERT INTO ups_opt_notification (target_id, event_type, enabled, delay_seconds) "
                    "VALUES (:target_id, :event_type, 0, :delay)"
                ), {'target_id': settings_target_id if settings_target_id is None else int(settings_target_id),
                    'event_type': event, 'delay': seconds})
            saved[event] = seconds
    return saved


# -- Process-wide coordinator and web sweeper ----------------------------------

_coordinator: Optional[DelayCoordinator] = None
_coordinator_lock = threading.Lock()
_sweeper_started = False


def get_coordinator() -> DelayCoordinator:
    global _coordinator
    with _coordinator_lock:
        if _coordinator is None:
            _coordinator = DelayCoordinator(SqlPendingStore(_engine()))
        return _coordinator


def _dispatch_pending_row(row: PendingNotification) -> None:
    """Send one claimed row from the web process."""
    from core.multi_nut.notifications import dispatch_target_event_notifications
    from core.multi_nut.storage import get_target_with_policy

    if not row.target_key:
        logger.warning("Delayed %s notification has no target; dropped (id=%s)", row.event_type, row.id)
        return
    target, policy = get_target_with_policy(row.target_key)
    if not target or not policy:
        logger.warning("Delayed %s notification target %s not found; dropped", row.event_type, row.target_key)
        return
    payload = row.payload or {}
    dispatch_target_event_notifications(
        target=target, policy=policy, event_type=row.event_type,
        metrics=payload.get('metrics') if isinstance(payload.get('metrics'), dict) else None,
        reason=str(payload.get('reason') or ''), skip_delay=True,
    )
    logger.info("Sent delayed %s notification for target %s (origin=%s)",
                row.event_type, row.target_key, row.origin)


def sweep_once(coordinator: Optional[DelayCoordinator] = None,
               dispatch: Callable[[PendingNotification], None] = _dispatch_pending_row) -> int:
    coordinator = coordinator or get_coordinator()
    rows = coordinator.take_due(origin='web')
    rows += coordinator.take_due(origin='notifier', grace=ORPHAN_GRACE_SECONDS)
    for row in rows:
        try:
            dispatch(row)
        except Exception as exc:
            logger.error("Delayed notification %s (id=%s) failed: %s", row.event_type, row.id, exc)
    return len(rows)


def ensure_sweeper_started(app=None) -> bool:
    """Start the background loop that sends due notifications (web process only)."""
    global _sweeper_started
    with _coordinator_lock:
        if _sweeper_started:
            return False
        _sweeper_started = True

    if app is None:
        try:
            from flask import current_app

            app = current_app._get_current_object()
        except Exception:
            app = None

    def _loop():
        last_purge = 0.0
        while True:
            try:
                if app is not None:
                    with app.app_context():
                        sweep_once()
                else:
                    sweep_once()
                now = time.time()
                if now - last_purge > 3600:
                    last_purge = now
                    get_coordinator().store.purge(now - HISTORY_RETENTION_SECONDS)
            except Exception as exc:
                logger.debug(f"Delayed notification sweep failed: {exc}")
            time.sleep(SWEEP_INTERVAL_SECONDS)

    socketio = getattr(app, 'socketio', None) if app is not None else None
    if socketio is not None and hasattr(socketio, 'start_background_task'):
        socketio.start_background_task(_loop)
    else:
        threading.Thread(target=_loop, name='nutify-delayed-notifications', daemon=True).start()
    logger.info("Delayed notification sweeper started")
    return True
