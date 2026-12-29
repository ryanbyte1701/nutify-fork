"""Per-target "stale data" auto-recovery for Multi-NUT targets.

Remote NUT servers on small boards (for example a Raspberry Pi Zero W with a
flaky USB link) regularly end up with ``upsd`` answering ``Data stale`` or
``Driver not connected`` until the driver is restarted. When a target opts in,
Nutify watches for that state and, once it has lasted ``stale_after_seconds``,
tries to fix it:

* ``reconnect``      - drop cached state for the target and re-read it once;
* ``driver_reload``  - ask the remote ``upsd`` to restart its driver with
  ``upscmd ... driver.reload-or-exit`` (NUT 2.8+), falling back to
  ``driver.reload``. On Debian / Raspberry Pi OS the ``nut-driver@`` systemd
  unit restarts a driver that exited.

Every step is written to the ``ups_monitor_recovery_log`` table and to the
application log. Settings live in ``ups_monitor_recovery_policy`` (one row per
target); the optional upsd password is encrypted with the same Fernet key
helper used for webhook / SMTP secrets and is never returned by the API.

The module only imports the standard library and the logger at import time so
it can be unit tested without the application database or NUT.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Deque, Dict, List, Optional, Tuple

from core.logger import system_logger as logger


ACTION_RECONNECT = 'reconnect'
ACTION_DRIVER_RELOAD = 'driver_reload'
ACTIONS = (ACTION_RECONNECT, ACTION_DRIVER_RELOAD)

KIND_STALE_DETECTED = 'stale_detected'
KIND_ATTEMPT = 'recovery_attempt'
KIND_SUCCEEDED = 'recovery_succeeded'
KIND_FAILED = 'recovery_failed'
KIND_RECOVERED = 'recovered'
KIND_SKIPPED_COOLDOWN = 'skipped_cooldown'
KIND_SKIPPED_LIMIT = 'skipped_limit'
LOG_KINDS = (
    KIND_STALE_DETECTED, KIND_ATTEMPT, KIND_SUCCEEDED, KIND_FAILED,
    KIND_RECOVERED, KIND_SKIPPED_COOLDOWN, KIND_SKIPPED_LIMIT,
)

DEFAULT_STALE_AFTER = 60
DEFAULT_COOLDOWN = 300
DEFAULT_MAX_PER_HOUR = 4
LOG_ROWS_PER_TARGET = 500
POLICY_CACHE_TTL = 15.0
COMMAND_CACHE_TTL = 3600.0
UPSCMD_TIMEOUT = 20
VERIFY_SECONDS = 20.0
VERIFY_INTERVAL = 3.0

RELOAD_COMMANDS = ('driver.reload-or-exit', 'driver.reload')

LIMITS = {
    'stale_after_seconds': (15, 86400),
    'cooldown_seconds': (30, 86400),
    'max_attempts_per_hour': (1, 60),
}

_USERNAME_RE = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9._@-]{0,63}$')
_STALE_ERROR_MARKERS = (
    'data stale',
    'driver not connected',
    'stale communication',
    'stale state',
)

POLICY_TABLE = 'ups_monitor_recovery_policy'
LOG_TABLE = 'ups_monitor_recovery_log'


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def is_stale_error(error: object) -> bool:
    """Return whether an upsc error means the server has no fresh driver data."""
    normalized = str(error or '').lower()
    return any(marker in normalized for marker in _STALE_ERROR_MARKERS)


def clean_error(error: object, limit: int = 500) -> str:
    """Drop NUT client noise (e.g. 'Init SSL without certificate database')."""
    lines = [
        line.strip() for line in str(error or '').splitlines()
        if line.strip() and 'init ssl without certificate database' not in line.lower()
    ]
    return ' '.join(lines)[:limit]


def build_target_spec(ups_name: str, host: str, port: Optional[int]) -> str:
    host = str(host or '').strip()
    try:
        port_value = int(port or 3493)
    except (TypeError, ValueError):
        port_value = 3493
    if not host:
        return str(ups_name)
    return f'{ups_name}@{host}' if port_value == 3493 else f'{ups_name}@{host}:{port_value}'


def target_snapshot(target) -> Dict[str, object]:
    """Copy the fields recovery needs so no ORM object crosses threads."""
    return {
        'id': int(target.id),
        'name': str(getattr(target, 'name', '') or ''),
        'ups_name': str(getattr(target, 'ups_name', '') or ''),
        'host': str(getattr(target, 'host', '') or ''),
        'port': int(getattr(target, 'port', None) or 3493),
        'command_path': getattr(target, 'command_path', None),
        'nut_mode': str(getattr(target, 'nut_mode', '') or ''),
    }


# ---------------------------------------------------------------------------
# Policy model and validation
# ---------------------------------------------------------------------------

@dataclass
class RecoveryPolicy:
    target_id: int
    enabled: bool = False
    stale_after_seconds: int = DEFAULT_STALE_AFTER
    cooldown_seconds: int = DEFAULT_COOLDOWN
    max_attempts_per_hour: int = DEFAULT_MAX_PER_HOUR
    action: str = ACTION_RECONNECT
    recovery_username: str = ''
    has_password: bool = False
    updated_at: Optional[str] = None
    stored: bool = False

    def to_public_dict(self) -> Dict[str, object]:
        """API representation; the password itself is never included."""
        return {
            'target_id': self.target_id,
            'enabled': self.enabled,
            'stale_after_seconds': self.stale_after_seconds,
            'cooldown_seconds': self.cooldown_seconds,
            'max_attempts_per_hour': self.max_attempts_per_hour,
            'action': self.action,
            'recovery_username': self.recovery_username,
            'has_password': self.has_password,
            'updated_at': self.updated_at,
            'stored': self.stored,
        }


def _validate_int(payload, key, current) -> int:
    if key not in payload:
        return current
    raw = payload.get(key)
    value = None
    if isinstance(raw, int) and not isinstance(raw, bool):
        value = raw
    elif isinstance(raw, float) and raw.is_integer():
        value = int(raw)
    elif isinstance(raw, str) and re.fullmatch(r'\s*\d+\s*', raw):
        value = int(raw)
    if value is None:
        raise ValueError(f'{key} must be an integer')
    minimum, maximum = LIMITS[key]
    if value < minimum or value > maximum:
        raise ValueError(f'{key} must be between {minimum} and {maximum}')
    return value


def validate_policy_payload(payload: Dict[str, object], current: RecoveryPolicy) -> Tuple[Dict[str, object], Optional[str]]:
    """Validate a PUT payload against the current policy.

    Returns ``(values, password_change)`` where ``values`` holds every
    non-secret field and ``password_change`` is ``None`` to keep the stored
    password, ``''`` to clear it, or the new clear-text password.
    """
    if not isinstance(payload, dict):
        raise ValueError('payload must be a JSON object')

    enabled = current.enabled
    if 'enabled' in payload:
        if not isinstance(payload['enabled'], bool):
            raise ValueError('enabled must be true or false')
        enabled = payload['enabled']

    values: Dict[str, object] = {'enabled': enabled}
    for key, attr in (
        ('stale_after_seconds', current.stale_after_seconds),
        ('cooldown_seconds', current.cooldown_seconds),
        ('max_attempts_per_hour', current.max_attempts_per_hour),
    ):
        values[key] = _validate_int(payload, key, attr)

    username = current.recovery_username
    if 'recovery_username' in payload:
        raw_user = payload.get('recovery_username')
        if raw_user is None:
            raw_user = ''
        if not isinstance(raw_user, str):
            raise ValueError('recovery_username must be a string')
        raw_user = raw_user.strip()
        if raw_user and not _USERNAME_RE.match(raw_user):
            raise ValueError('recovery_username may only contain letters, digits, ".", "_", "@" and "-" (max 64)')
        username = raw_user
    values['recovery_username'] = username

    password_change: Optional[str] = None
    if 'recovery_password' in payload and payload.get('recovery_password') is not None:
        raw_password = payload.get('recovery_password')
        if not isinstance(raw_password, str):
            raise ValueError('recovery_password must be a string')
        if len(raw_password) > 128:
            raise ValueError('recovery_password is too long (max 128)')
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_password):
            raise ValueError('recovery_password must not contain control characters')
        password_change = raw_password

    will_have_password = current.has_password if password_change is None else bool(password_change)

    if 'action' in payload:
        action = str(payload.get('action') or '').strip()
        if action not in ACTIONS:
            raise ValueError(f"action must be one of: {', '.join(ACTIONS)}")
    elif current.stored:
        action = current.action
    else:
        # First save: reloading the driver is the useful default once the
        # user hands over an upsd account; otherwise only reconnect.
        action = ACTION_DRIVER_RELOAD if (username and will_have_password) else ACTION_RECONNECT
    values['action'] = action

    if bool(username) != bool(will_have_password) and (username or will_have_password):
        raise ValueError('recovery_username and recovery_password must be set together')

    return values, password_change


def policy_warnings(policy: RecoveryPolicy) -> List[str]:
    warnings = []
    if policy.enabled and policy.action == ACTION_DRIVER_RELOAD and not (policy.recovery_username and policy.has_password):
        warnings.append(
            'Driver reload needs an upsd account with instcmds rights; without one Nutify '
            'will try the credentials from upsmon.conf MONITOR lines, if any.'
        )
    return warnings


# ---------------------------------------------------------------------------
# Encryption (reuses the webhook/SMTP Fernet helper)
# ---------------------------------------------------------------------------

def _fernet():
    from core.db.orm.orm_ups_opt_webhook import get_encryption_key

    return get_encryption_key()


def encrypt_password(value: str) -> bytes:
    return _fernet().encrypt(str(value).encode('utf-8'))


def decrypt_password(value) -> str:
    if not value:
        return ''
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, str):
        value = value.encode('utf-8')
    try:
        return _fernet().decrypt(value).decode('utf-8')
    except Exception as exc:
        logger.warning('Stale recovery: stored upsd password cannot be decrypted (SECRET_KEY changed?): %s', type(exc).__name__)
        return ''


# ---------------------------------------------------------------------------
# Storage (raw SQL so the tables are created idempotently on first use)
# ---------------------------------------------------------------------------

_tables_lock = threading.Lock()
_tables_ready_for: Optional[int] = None


def _engine():
    from .storage_core import _resolve_sql_engine

    engine, _dispose = _resolve_sql_engine()
    return engine


def _text(sql: str):
    from sqlalchemy import text

    return text(sql)


def ensure_recovery_tables(engine=None) -> None:
    """Create the policy and log tables if missing (safe to call repeatedly)."""
    global _tables_ready_for
    engine = engine or _engine()
    if _tables_ready_for == id(engine):
        return
    with _tables_lock:
        if _tables_ready_for == id(engine):
            return
        with engine.begin() as conn:
            conn.execute(_text(
                f"CREATE TABLE IF NOT EXISTS {POLICY_TABLE} ("
                "target_id INTEGER PRIMARY KEY, "
                "enabled BOOLEAN NOT NULL DEFAULT 0, "
                f"stale_after_seconds INTEGER NOT NULL DEFAULT {DEFAULT_STALE_AFTER}, "
                f"cooldown_seconds INTEGER NOT NULL DEFAULT {DEFAULT_COOLDOWN}, "
                f"max_attempts_per_hour INTEGER NOT NULL DEFAULT {DEFAULT_MAX_PER_HOUR}, "
                f"action VARCHAR(20) NOT NULL DEFAULT '{ACTION_RECONNECT}', "
                "recovery_username VARCHAR(64) NOT NULL DEFAULT '', "
                "recovery_password_enc BLOB, "
                "updated_at VARCHAR(40))"
            ))
            conn.execute(_text(
                f"CREATE TABLE IF NOT EXISTS {LOG_TABLE} ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "target_id INTEGER NOT NULL, "
                "timestamp_utc VARCHAR(40) NOT NULL, "
                "kind VARCHAR(32) NOT NULL, "
                "action VARCHAR(20), "
                "detail TEXT, "
                "duration_seconds FLOAT)"
            ))
            conn.execute(_text(
                f"CREATE INDEX IF NOT EXISTS ix_{LOG_TABLE}_target_id "
                f"ON {LOG_TABLE} (target_id, id)"
            ))
        _tables_ready_for = id(engine)


def _row_to_policy(target_id: int, row) -> RecoveryPolicy:
    if row is None:
        return RecoveryPolicy(target_id=int(target_id))
    data = row._mapping
    return RecoveryPolicy(
        target_id=int(target_id),
        enabled=bool(data['enabled']),
        stale_after_seconds=int(data['stale_after_seconds']),
        cooldown_seconds=int(data['cooldown_seconds']),
        max_attempts_per_hour=int(data['max_attempts_per_hour']),
        action=str(data['action']) if data['action'] in ACTIONS else ACTION_RECONNECT,
        recovery_username=str(data['recovery_username'] or ''),
        has_password=bool(data['recovery_password_enc']),
        updated_at=data['updated_at'],
        stored=True,
    )


def load_policy(target_id: int) -> RecoveryPolicy:
    engine = _engine()
    ensure_recovery_tables(engine)
    with engine.connect() as conn:
        row = conn.execute(
            _text(f"SELECT * FROM {POLICY_TABLE} WHERE target_id = :tid"),
            {'tid': int(target_id)},
        ).fetchone()
    return _row_to_policy(target_id, row)


def load_password(target_id: int) -> str:
    engine = _engine()
    ensure_recovery_tables(engine)
    with engine.connect() as conn:
        row = conn.execute(
            _text(f"SELECT recovery_password_enc FROM {POLICY_TABLE} WHERE target_id = :tid"),
            {'tid': int(target_id)},
        ).fetchone()
    return decrypt_password(row[0]) if row else ''


def save_policy(target_id: int, payload: Dict[str, object]) -> RecoveryPolicy:
    """Validate and persist a policy update; returns the stored policy."""
    current = load_policy(target_id)
    values, password_change = validate_policy_payload(payload, current)
    params = dict(values)
    params['tid'] = int(target_id)
    params['enabled'] = 1 if values['enabled'] else 0
    params['updated_at'] = _iso(utc_now())

    password_sql = ''
    if password_change is not None:
        params['pwd'] = encrypt_password(password_change) if password_change else None
        password_sql = ', recovery_password_enc = :pwd'

    engine = _engine()
    with engine.begin() as conn:
        if current.stored:
            conn.execute(_text(
                f"UPDATE {POLICY_TABLE} SET enabled = :enabled, "
                "stale_after_seconds = :stale_after_seconds, cooldown_seconds = :cooldown_seconds, "
                "max_attempts_per_hour = :max_attempts_per_hour, action = :action, "
                f"recovery_username = :recovery_username, updated_at = :updated_at{password_sql} "
                "WHERE target_id = :tid"
            ), params)
        else:
            params.setdefault('pwd', None)
            conn.execute(_text(
                f"INSERT INTO {POLICY_TABLE} (target_id, enabled, stale_after_seconds, cooldown_seconds, "
                "max_attempts_per_hour, action, recovery_username, recovery_password_enc, updated_at) "
                "VALUES (:tid, :enabled, :stale_after_seconds, :cooldown_seconds, :max_attempts_per_hour, "
                ":action, :recovery_username, :pwd, :updated_at)"
            ), params)

    invalidate_policy_cache(target_id)
    clear_command_cache(target_id)
    policy = load_policy(target_id)
    logger.info(
        'Stale recovery policy saved for target_id=%s enabled=%s action=%s stale_after=%ss cooldown=%ss max/h=%s user=%s password=%s',
        target_id, policy.enabled, policy.action, policy.stale_after_seconds, policy.cooldown_seconds,
        policy.max_attempts_per_hour, policy.recovery_username or '-', 'set' if policy.has_password else 'none',
    )
    return policy


def append_log(target_id: int, kind: str, action: Optional[str] = None, detail: str = '',
               duration_seconds: Optional[float] = None, timestamp: Optional[datetime] = None) -> None:
    """Persist one recovery event (and mirror it to the application log)."""
    timestamp = timestamp or utc_now()
    detail = str(detail or '')[:2000]
    log_line = 'Stale recovery [target_id=%s] %s action=%s duration=%s %s'
    log_args = (target_id, kind, action or '-', f'{duration_seconds:.1f}s' if duration_seconds is not None else '-', detail)
    if kind in (KIND_FAILED, KIND_SKIPPED_LIMIT):
        logger.warning(log_line, *log_args)
    else:
        logger.info(log_line, *log_args)
    try:
        engine = _engine()
        ensure_recovery_tables(engine)
        with engine.begin() as conn:
            conn.execute(_text(
                f"INSERT INTO {LOG_TABLE} (target_id, timestamp_utc, kind, action, detail, duration_seconds) "
                "VALUES (:tid, :ts, :kind, :action, :detail, :duration)"
            ), {
                'tid': int(target_id), 'ts': _iso(timestamp), 'kind': kind,
                'action': action, 'detail': detail,
                'duration': round(float(duration_seconds), 3) if duration_seconds is not None else None,
            })
            conn.execute(_text(
                f"DELETE FROM {LOG_TABLE} WHERE target_id = :tid AND id NOT IN ("
                f"SELECT id FROM {LOG_TABLE} WHERE target_id = :tid ORDER BY id DESC LIMIT :keep)"
            ), {'tid': int(target_id), 'keep': LOG_ROWS_PER_TARGET})
    except Exception as exc:
        logger.error('Stale recovery: could not persist log row for target_id=%s: %s', target_id, exc)
    _emit_socket_update(target_id, kind)


def list_log(target_id: int, limit: int = 50) -> List[Dict[str, object]]:
    engine = _engine()
    ensure_recovery_tables(engine)
    with engine.connect() as conn:
        rows = conn.execute(_text(
            f"SELECT id, target_id, timestamp_utc, kind, action, detail, duration_seconds FROM {LOG_TABLE} "
            "WHERE target_id = :tid ORDER BY id DESC LIMIT :limit"
        ), {'tid': int(target_id), 'limit': max(1, min(int(limit), LOG_ROWS_PER_TARGET))}).fetchall()
    return [dict(row._mapping) for row in rows]


def delete_target_recovery_data(target_id: int) -> None:
    try:
        engine = _engine()
        ensure_recovery_tables(engine)
        with engine.begin() as conn:
            conn.execute(_text(f"DELETE FROM {POLICY_TABLE} WHERE target_id = :tid"), {'tid': int(target_id)})
            conn.execute(_text(f"DELETE FROM {LOG_TABLE} WHERE target_id = :tid"), {'tid': int(target_id)})
    except Exception as exc:
        logger.warning('Stale recovery: could not delete data for target_id=%s: %s', target_id, exc)
    invalidate_policy_cache(target_id)
    clear_command_cache(target_id)
    tracker.forget(target_id)


def _emit_socket_update(target_id: int, kind: str) -> None:
    try:
        from core.db.ups.cache import websocket

        if websocket is not None and hasattr(websocket, 'emit'):
            websocket.emit('multi_target_recovery', {'target_id': int(target_id), 'kind': kind})
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Policy cache used on the polling hot path
# ---------------------------------------------------------------------------

_policy_cache: Dict[int, Tuple[RecoveryPolicy, float]] = {}
_policy_cache_lock = threading.Lock()


def invalidate_policy_cache(target_id: Optional[int] = None) -> None:
    with _policy_cache_lock:
        if target_id is None:
            _policy_cache.clear()
        else:
            _policy_cache.pop(int(target_id), None)


def cached_policy(target_id: int) -> RecoveryPolicy:
    now = time.monotonic()
    with _policy_cache_lock:
        cached = _policy_cache.get(int(target_id))
        if cached and now - cached[1] < POLICY_CACHE_TTL:
            return cached[0]
    try:
        policy = load_policy(target_id)
    except Exception as exc:
        logger.debug('Stale recovery: policy unavailable for target_id=%s: %s', target_id, exc)
        policy = RecoveryPolicy(target_id=int(target_id))
    with _policy_cache_lock:
        _policy_cache[int(target_id)] = (policy, now)
    return policy


# ---------------------------------------------------------------------------
# Recovery actions
# ---------------------------------------------------------------------------

@dataclass
class RecoveryResult:
    success: bool
    action: str
    detail: str
    command: Optional[str] = None
    duration_seconds: float = 0.0

    def to_dict(self) -> Dict[str, object]:
        return {
            'success': self.success,
            'action': self.action,
            'detail': self.detail,
            'command': self.command,
            'duration_seconds': round(self.duration_seconds, 3),
        }


_command_cache: Dict[int, Tuple[str, List[str], float]] = {}
_command_cache_lock = threading.Lock()


def clear_command_cache(target_id: Optional[int] = None) -> None:
    with _command_cache_lock:
        if target_id is None:
            _command_cache.clear()
        else:
            _command_cache.pop(int(target_id), None)


def _upscmd_bin() -> str:
    try:
        from core.settings import UPSCMD_BIN

        return UPSCMD_BIN or 'upscmd'
    except Exception:
        return 'upscmd'


def parse_instcmd_list(stdout: str) -> List[str]:
    """Parse ``upscmd -l`` output into a list of command names."""
    commands = []
    for line in str(stdout or '').splitlines():
        stripped = line.strip()
        if not stripped or stripped.lower().startswith('instant commands supported'):
            continue
        name = stripped.split(' - ', 1)[0].strip()
        if name and ' ' not in name:
            commands.append(name)
    return commands


def list_supported_commands(target: Dict[str, object], runner=subprocess.run, use_cache: bool = True) -> Tuple[Optional[List[str]], str]:
    """Return (commands, error). Cached for an hour per target."""
    spec = build_target_spec(target['ups_name'], target['host'], target.get('port'))
    tid = int(target['id'])
    now = time.monotonic()
    if use_cache:
        with _command_cache_lock:
            cached = _command_cache.get(tid)
            if cached and cached[0] == spec and now - cached[2] < COMMAND_CACHE_TTL:
                return list(cached[1]), ''
    cmd = [_upscmd_bin(), '-l', spec]
    try:
        result = runner(cmd, capture_output=True, text=True, timeout=UPSCMD_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, f'upscmd -l timed out after {UPSCMD_TIMEOUT}s'
    except Exception as exc:
        return None, f'upscmd -l failed: {exc}'
    if result.returncode != 0:
        return None, clean_error(result.stderr or result.stdout) or f'upscmd -l exited with {result.returncode}'
    commands = parse_instcmd_list(result.stdout)
    with _command_cache_lock:
        _command_cache[tid] = (spec, list(commands), now)
    return commands, ''


def _fallback_credentials(target: Dict[str, object]) -> Tuple[Optional[str], Optional[str]]:
    try:
        from .target_credentials import load_login

        user, password = load_login(target.get('id'))
        if user and password:
            return user, password
    except Exception:
        pass
    try:
        from core.upscmd import endpoint

        finder = getattr(endpoint, '_monitor_credentials', None)
        if finder is None:
            return None, None
        return finder(str(target['ups_name']), str(target['host']), int(target.get('port') or 3493))
    except Exception:
        return None, None


def run_driver_reload(target: Dict[str, object], username: Optional[str], password: Optional[str],
                      runner=subprocess.run) -> RecoveryResult:
    """Ask the NUT server to restart the target's driver via upscmd."""
    from core.upscmd.endpoint import is_valid_command_name
    from core.nut_client_exec import build_client_command, run_nut_client

    started = time.monotonic()
    spec = build_target_spec(target['ups_name'], target['host'], target.get('port'))

    def done(success, detail, command=None):
        return RecoveryResult(success, ACTION_DRIVER_RELOAD, detail, command, time.monotonic() - started)

    commands, error = list_supported_commands(target, runner=runner)
    if commands is None:
        return done(False, f'Could not list instant commands on {spec}: {error}')

    chosen = next((name for name in RELOAD_COMMANDS if name in commands), None)
    if chosen is None:
        return done(False, (
            f'{spec} does not offer driver.reload-or-exit or driver.reload. The remote NUT is '
            'probably older than 2.8 (or the driver does not support reload). Keep a watchdog on the '
            'NUT server (e.g. "systemctl restart nut-driver@<ups>" when upsc reports Data stale).'
        ))
    if not is_valid_command_name(chosen):
        return done(False, f'Refusing invalid command name {chosen!r}')

    user, pwd = (username or None), (password or None)
    source = 'recovery account'
    if not (user and pwd):
        user, pwd = _fallback_credentials(target)
        source = 'NUT login or upsmon.conf MONITOR credentials'
    if not (user and pwd):
        return done(False, (
            'No upsd account configured for driver reload. Add a user with '
            '"instcmds = driver.reload-or-exit driver.reload" to upsd.users on the NUT server '
            'and enter it in the recovery settings.'
        ))

    # The password goes to upscmd's stdin, never onto its command line.
    rendered = ' '.join(build_client_command(_upscmd_bin(), [spec, chosen], str(user)))
    logger.info('Stale recovery: running %s (%s)', rendered, source)
    try:
        result = run_nut_client(
            _upscmd_bin(), [spec, chosen], str(user), str(pwd), timeout=UPSCMD_TIMEOUT, runner=runner,
        )
    except subprocess.TimeoutExpired:
        return done(False, f'upscmd timed out after {UPSCMD_TIMEOUT}s', rendered)
    except Exception as exc:
        return done(False, f'upscmd failed to start: {exc}', rendered)

    output = clean_error(' '.join(part for part in (result.stdout, result.stderr) if part), 1000)
    output = output.replace(str(pwd), '******') if pwd else output
    if result.returncode != 0 or 'ERR' in output.upper().split():
        hint = ''
        lowered = output.lower()
        if 'access-denied' in lowered or 'access denied' in lowered or 'password' in lowered or 'username' in lowered:
            hint = ' Check the user name/password and that the account in upsd.users has instcmds rights for this command.'
        elif 'cmd-not-supported' in lowered:
            clear_command_cache(target['id'])
        return done(False, f'{chosen} rejected: {output or "exit " + str(result.returncode)}.{hint}', rendered)
    return done(True, f'{chosen} accepted by {spec} ({output or "OK"})', rendered)


def run_reconnect(target: Dict[str, object], probe) -> RecoveryResult:
    """Drop cached per-target state and read the UPS once more."""
    started = time.monotonic()
    clear_command_cache(target['id'])
    ok, error = probe(target)
    detail = 'Fresh data received after reconnect' if ok else f'Still no fresh data: {clean_error(error)}'
    return RecoveryResult(ok, ACTION_RECONNECT, detail, None, time.monotonic() - started)


def default_probe(target: Dict[str, object]) -> Tuple[bool, str]:
    from .connection import run_upsc_command

    ok, _payload, error = run_upsc_command(
        ups_name=str(target['ups_name']),
        host=str(target['host']),
        port=target.get('port'),
        command_path=target.get('command_path'),
        timeout=8,
        target_id=target['id'],
    )
    return ok, error


def execute_recovery(target: Dict[str, object], policy: RecoveryPolicy, *, password: Optional[str] = None,
                     manual: bool = False, probe=None, runner=subprocess.run, sleep=time.sleep,
                     verify_seconds: float = VERIFY_SECONDS) -> RecoveryResult:
    """Run the configured action once, logging attempt and outcome."""
    probe = probe or default_probe
    tid = int(target['id'])
    action = policy.action if policy.action in ACTIONS else ACTION_RECONNECT
    started = time.monotonic()
    append_log(tid, KIND_ATTEMPT, action, 'manual' if manual else 'automatic (data stale)')

    try:
        if action == ACTION_DRIVER_RELOAD:
            if password is None and policy.has_password:
                password = load_password(tid)
            result = run_driver_reload(target, policy.recovery_username, password, runner=runner)
            if result.success and verify_seconds > 0:
                deadline = time.monotonic() + verify_seconds
                fresh, last_error = False, ''
                while time.monotonic() < deadline:
                    sleep(VERIFY_INTERVAL)
                    fresh, last_error = probe(target)
                    if fresh:
                        break
                if fresh:
                    result.detail += '; fresh data confirmed'
                else:
                    result.success = False
                    result.detail += f'; data still not fresh after {int(verify_seconds)}s ({clean_error(last_error)})'
        else:
            result = run_reconnect(target, probe)
    except Exception as exc:  # never let a recovery crash its thread silently
        logger.error('Stale recovery crashed for target_id=%s: %s', tid, exc, exc_info=True)
        result = RecoveryResult(False, action, f'Recovery error: {exc}')

    result.duration_seconds = time.monotonic() - started
    append_log(tid, KIND_SUCCEEDED if result.success else KIND_FAILED, action, result.detail,
               duration_seconds=result.duration_seconds)
    return result


# ---------------------------------------------------------------------------
# Stale tracking state machine
# ---------------------------------------------------------------------------

@dataclass
class _StaleState:
    stale_since: Optional[datetime] = None
    detected_logged: bool = False
    last_error: str = ''
    last_attempt_at: Optional[datetime] = None
    attempts: Deque[datetime] = field(default_factory=deque)
    episode_attempts: int = 0
    cooldown_logged_for: Optional[datetime] = None
    limit_logged_for: Optional[datetime] = None
    running: bool = False


class StaleTracker:
    """Track per-target stale episodes and decide when to recover.

    ``observe`` is called from the polling loop after each poll; it is cheap,
    never blocks on recovery and hands the actual work to ``spawn``.
    """

    def __init__(self, log_fn=None, spawn=None, recover=None, clock=utc_now):
        self._lock = threading.Lock()
        self._states: Dict[int, _StaleState] = {}
        self._run_locks: Dict[int, threading.Lock] = {}
        self.log_fn = log_fn or append_log
        self.spawn = spawn or _spawn_background
        self.recover = recover or execute_recovery
        self.clock = clock

    def _state(self, target_id: int) -> _StaleState:
        state = self._states.get(target_id)
        if state is None:
            state = self._states[target_id] = _StaleState()
        return state

    def run_lock(self, target_id: int) -> threading.Lock:
        with self._lock:
            lock = self._run_locks.get(int(target_id))
            if lock is None:
                lock = self._run_locks[int(target_id)] = threading.Lock()
            return lock

    def forget(self, target_id: int) -> None:
        with self._lock:
            self._states.pop(int(target_id), None)

    def snapshot(self, target_id: int, policy: Optional[RecoveryPolicy] = None) -> Dict[str, object]:
        now = self.clock()
        with self._lock:
            state = self._states.get(int(target_id)) or _StaleState()
            attempts = [ts for ts in state.attempts if (now - ts).total_seconds() < 3600]
            next_allowed = None
            if policy is not None:
                candidates = []
                if state.last_attempt_at:
                    candidates.append(state.last_attempt_at.timestamp() + policy.cooldown_seconds)
                if len(attempts) >= policy.max_attempts_per_hour and attempts:
                    candidates.append(attempts[0].timestamp() + 3600)
                if candidates and max(candidates) > now.timestamp():
                    next_allowed = datetime.fromtimestamp(max(candidates), timezone.utc).isoformat()
            return {
                'stale': state.stale_since is not None,
                'stale_since': _iso(state.stale_since),
                'stale_seconds': round((now - state.stale_since).total_seconds(), 1) if state.stale_since else None,
                'last_error': state.last_error or None,
                'recovery_running': state.running,
                'last_attempt_at': _iso(state.last_attempt_at),
                'attempts_last_hour': len(attempts),
                'next_attempt_allowed_at': next_allowed,
            }

    def observe(self, target: Dict[str, object], *, success: bool, error: object = None,
                policy: Optional[RecoveryPolicy] = None) -> Optional[str]:
        """Feed one poll result. Returns the decision taken (for tests/logs)."""
        tid = int(target['id'])
        now = self.clock()

        if success:
            with self._lock:
                state = self._states.get(tid)
                if state is None or state.stale_since is None:
                    return None
                since, logged, attempts = state.stale_since, state.detected_logged, state.episode_attempts
                state.stale_since = None
                state.detected_logged = False
                state.episode_attempts = 0
                state.last_error = ''
                state.cooldown_logged_for = None
            if not logged:
                return None
            duration = (now - since).total_seconds()
            self.log_fn(tid, KIND_RECOVERED, None,
                        f'Fresh data again after {duration:.0f}s stale ({attempts} recovery attempt(s))',
                        duration_seconds=duration)
            return KIND_RECOVERED

        if not is_stale_error(error):
            # Unreachable host, auth problems, etc.: a driver reload would not
            # help; keep any running episode but do not act on it.
            return None

        policy = policy if policy is not None else cached_policy(tid)

        if not policy.enabled:
            with self._lock:
                self._states.pop(tid, None)
            return None

        events: List[Tuple[str, Optional[str], str]] = []
        decision: Optional[str] = None
        with self._lock:
            state = self._state(tid)
            state.last_error = clean_error(error)
            if state.stale_since is None:
                state.stale_since = now
            stale_for = (now - state.stale_since).total_seconds()
            if stale_for < policy.stale_after_seconds:
                return None
            if not state.detected_logged:
                state.detected_logged = True
                events.append((KIND_STALE_DETECTED, None,
                               f'Data stale for {stale_for:.0f}s: {state.last_error}'))
            while state.attempts and (now - state.attempts[0]).total_seconds() >= 3600:
                state.attempts.popleft()

            if state.running:
                decision = 'running'
            elif state.last_attempt_at and (now - state.last_attempt_at).total_seconds() < policy.cooldown_seconds:
                decision = KIND_SKIPPED_COOLDOWN
                if state.cooldown_logged_for != state.last_attempt_at:
                    state.cooldown_logged_for = state.last_attempt_at
                    remaining = policy.cooldown_seconds - (now - state.last_attempt_at).total_seconds()
                    events.append((KIND_SKIPPED_COOLDOWN, policy.action,
                                   f'Still stale; next attempt allowed in {remaining:.0f}s (cooldown {policy.cooldown_seconds}s)'))
            elif len(state.attempts) >= policy.max_attempts_per_hour:
                decision = KIND_SKIPPED_LIMIT
                if state.limit_logged_for != state.attempts[0]:
                    state.limit_logged_for = state.attempts[0]
                    events.append((KIND_SKIPPED_LIMIT, policy.action,
                                   f'Hourly limit reached ({policy.max_attempts_per_hour} attempts); '
                                   'waiting before trying again'))
            else:
                decision = KIND_ATTEMPT
                state.running = True
                state.last_attempt_at = now
                state.attempts.append(now)
                state.episode_attempts += 1

        for kind, action, detail in events:
            self.log_fn(tid, kind, action, detail, duration_seconds=stale_for if kind == KIND_STALE_DETECTED else None)

        if decision == KIND_ATTEMPT:
            self.spawn(lambda: self._run(target, policy))
        return decision

    def _run(self, target: Dict[str, object], policy: RecoveryPolicy) -> None:
        tid = int(target['id'])
        lock = self.run_lock(tid)
        if not lock.acquire(blocking=False):
            with self._lock:
                self._state(tid).running = False
            return
        try:
            self.recover(target, policy)
        except Exception as exc:
            logger.error('Stale recovery thread failed for target_id=%s: %s', tid, exc, exc_info=True)
        finally:
            lock.release()
            with self._lock:
                self._state(tid).running = False

    def run_manual(self, target: Dict[str, object], policy: RecoveryPolicy, **kwargs) -> RecoveryResult:
        """Run the configured action now (API "Test now"), sharing the per-target lock."""
        tid = int(target['id'])
        lock = self.run_lock(tid)
        if not lock.acquire(blocking=False):
            return RecoveryResult(False, policy.action, 'A recovery is already running for this target')
        try:
            return self.recover(target, policy, manual=True, **kwargs)
        finally:
            lock.release()


_app_ref = None


def _spawn_background(fn: Callable[[], None]) -> None:
    """Run ``fn`` outside the polling loop (a green thread under eventlet)."""
    app = _app_ref
    try:
        from flask import current_app, has_app_context

        if has_app_context():
            app = current_app._get_current_object()
    except Exception:
        pass

    def runner():
        if app is not None:
            with app.app_context():
                fn()
        else:
            fn()

    threading.Thread(target=runner, name='nutify-stale-recovery', daemon=True).start()


tracker = StaleTracker()


def observe_poll_result(target, *, success: bool, error: object = None) -> None:
    """Polling-loop hook. Never raises."""
    try:
        tracker.observe(target_snapshot(target), success=success, error=error)
    except Exception as exc:
        logger.debug('Stale recovery observe failed for target_id=%s: %s', getattr(target, 'id', '?'), exc)
