"""Optional upsd login (user name + password) per Multi-NUT target.

Reading a UPS with ``upsc`` never needs a login, but some NUT servers
(UniFi UPS, Synology, a Raspberry Pi with its own ``upsd.users``) only accept
instant commands and variable changes from a named account. This module keeps
that account per target so UPS Commands, UPS Variables and stale-data
recovery use the right login for each server.

The password is encrypted with the same Fernet key as the SMTP/webhook
secrets and is never returned by the API.
"""

from __future__ import annotations

import socket
import threading
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from core.logger import system_logger as logger

TABLE = 'ups_target_credentials'
MAX_USERNAME = 64
MAX_PASSWORD = 128
PROBE_TIMEOUT = 5.0

_lock = threading.Lock()
_ready_for: Optional[int] = None


@dataclass
class TargetCredentials:
    target_id: int
    username: str = ''
    has_password: bool = False
    updated_at: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        """API representation; never includes the password."""
        return {
            'target_id': self.target_id,
            'username': self.username,
            'has_password': self.has_password,
            'configured': bool(self.username and self.has_password),
            'updated_at': self.updated_at,
        }


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

def _engine():
    from .storage_core import _resolve_sql_engine

    engine, _dispose = _resolve_sql_engine()
    return engine


def _text(sql: str):
    from sqlalchemy import text

    return text(sql)


def ensure_table(engine=None) -> None:
    global _ready_for
    engine = engine or _engine()
    if _ready_for == id(engine):
        return
    with _lock:
        if _ready_for == id(engine):
            return
        with engine.begin() as conn:
            conn.execute(_text(
                f"CREATE TABLE IF NOT EXISTS {TABLE} ("
                "target_id INTEGER PRIMARY KEY, "
                "username VARCHAR(64) NOT NULL DEFAULT '', "
                "password_enc BLOB, "
                "updated_at VARCHAR(40))"
            ))
        _ready_for = id(engine)


def _encrypt(value: str) -> bytes:
    from .stale_recovery import encrypt_password

    return encrypt_password(value)


def _decrypt(value) -> str:
    from .stale_recovery import decrypt_password

    return decrypt_password(value)


def load(target_id: int) -> TargetCredentials:
    engine = _engine()
    ensure_table(engine)
    with engine.connect() as conn:
        row = conn.execute(
            _text(f"SELECT username, password_enc, updated_at FROM {TABLE} WHERE target_id = :tid"),
            {'tid': int(target_id)},
        ).fetchone()
    if row is None:
        return TargetCredentials(target_id=int(target_id))
    return TargetCredentials(
        target_id=int(target_id),
        username=str(row[0] or ''),
        has_password=bool(row[1]),
        updated_at=row[2],
    )


def load_login(target_id: Optional[int]) -> Tuple[Optional[str], Optional[str]]:
    """Return (user, password) for the target, or (None, None) if not set."""
    if target_id is None:
        return None, None
    try:
        engine = _engine()
        ensure_table(engine)
        with engine.connect() as conn:
            row = conn.execute(
                _text(f"SELECT username, password_enc FROM {TABLE} WHERE target_id = :tid"),
                {'tid': int(target_id)},
            ).fetchone()
    except Exception as exc:
        logger.debug('Target credentials unavailable for %s: %s', target_id, exc)
        return None, None
    if not row or not row[0] or not row[1]:
        return None, None
    password = _decrypt(row[1])
    if not password:
        return None, None
    return str(row[0]), password


def _clean_text(value: object, field: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f'{field} must be a string')
    if len(value) > limit:
        raise ValueError(f'{field} is too long (max {limit})')
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError(f'{field} must not contain control characters')
    return value


def validate_payload(payload: Dict[str, object], current: TargetCredentials) -> Tuple[str, Optional[str]]:
    """Return (username, password_change).

    ``password_change`` is ``None`` to keep the stored password, ``''`` to
    clear it, or the new password. Sending ``clear: true`` removes both.
    """
    if payload.get('clear'):
        return '', ''
    username = _clean_text(payload.get('username', current.username) or '', 'username', MAX_USERNAME).strip()
    if any(ch.isspace() for ch in username):
        raise ValueError('username must not contain spaces')

    password_change: Optional[str] = None
    if payload.get('password') is not None:
        password_change = _clean_text(payload.get('password'), 'password', MAX_PASSWORD)
        if password_change and any(ch.isspace() for ch in password_change):
            # upsd.users tokens are whitespace separated; a space can never match.
            raise ValueError('password must not contain spaces')

    will_have_password = current.has_password if password_change is None else bool(password_change)
    if username and not will_have_password:
        raise ValueError('Enter a password for this user')
    if will_have_password and not username:
        raise ValueError('Enter the user name for this password')
    return username, password_change


def save(target_id: int, payload: Dict[str, object]) -> TargetCredentials:
    from .stale_recovery import _iso, utc_now  # same timestamp format as recovery

    current = load(target_id)
    username, password_change = validate_payload(payload, current)
    engine = _engine()
    with engine.begin() as conn:
        if not username and password_change == '':
            conn.execute(_text(f"DELETE FROM {TABLE} WHERE target_id = :tid"), {'tid': int(target_id)})
        else:
            params = {'tid': int(target_id), 'username': username, 'updated_at': _iso(utc_now())}
            exists = conn.execute(
                _text(f"SELECT 1 FROM {TABLE} WHERE target_id = :tid"), {'tid': int(target_id)}
            ).fetchone()
            if exists:
                password_sql = ''
                if password_change is not None:
                    params['pwd'] = _encrypt(password_change) if password_change else None
                    password_sql = ', password_enc = :pwd'
                conn.execute(_text(
                    f"UPDATE {TABLE} SET username = :username, updated_at = :updated_at{password_sql} "
                    "WHERE target_id = :tid"
                ), params)
            else:
                params['pwd'] = _encrypt(password_change) if password_change else None
                conn.execute(_text(
                    f"INSERT INTO {TABLE} (target_id, username, password_enc, updated_at) "
                    "VALUES (:tid, :username, :pwd, :updated_at)"
                ), params)
    stored = load(target_id)
    logger.info('NUT login for target_id=%s saved: user=%s password=%s',
                target_id, stored.username or '-', 'set' if stored.has_password else 'none')
    return stored


def delete(target_id: int) -> None:
    try:
        engine = _engine()
        ensure_table(engine)
        with engine.begin() as conn:
            conn.execute(_text(f"DELETE FROM {TABLE} WHERE target_id = :tid"), {'tid': int(target_id)})
    except Exception as exc:
        logger.debug('Could not delete credentials for target %s: %s', target_id, exc)


# ---------------------------------------------------------------------------
# Login test (NUT network protocol, changes nothing on the server)
# ---------------------------------------------------------------------------

def probe_login(host: str, port: int, ups_name: str, username: str, password: str,
                timeout: float = PROBE_TIMEOUT, connect=socket.create_connection) -> Dict[str, object]:
    """Check a upsd login without running a command or changing a value.

    1. ``SET VAR <ups> nutify.logincheck 0``: upsd checks the account before
       it looks the variable up, so ``ERR VAR-NOT-SUPPORTED`` means the login
       works and may change settings. Nothing is written.
    2. Otherwise ``LOGIN <ups>`` (what upsmon does), followed by ``LOGOUT``:
       ``OK`` means a valid monitor account.
    """
    def session(commands):
        replies = []
        sock = connect((host, int(port)), timeout)
        try:
            sock.settimeout(timeout)
            stream = sock.makefile('rwb')
            for command in [f'USERNAME {username}', f'PASSWORD {password}', *commands]:
                stream.write((command + '\n').encode('utf-8'))
                stream.flush()
                replies.append(stream.readline().decode('utf-8', 'replace').strip())
            try:
                stream.write(b'LOGOUT\n')
                stream.flush()
            except OSError:
                pass
        finally:
            sock.close()
        return replies

    try:
        replies = session([f'SET VAR {ups_name} nutify.logincheck 0'])
    except OSError as exc:
        return {'success': False, 'level': 'unreachable', 'message': f'Could not reach {host}:{port}: {exc}'}

    if len(replies) < 3 or not replies[0].startswith('OK') or not replies[1].startswith('OK'):
        return {'success': False, 'level': 'error',
                'message': f'Unexpected reply from the NUT server: {" / ".join(replies) or "none"}'}
    set_reply = replies[2]
    if 'UNKNOWN-UPS' in set_reply:
        return {'success': False, 'level': 'error', 'message': f'The NUT server does not know a UPS called "{ups_name}".'}
    if 'VAR-NOT-SUPPORTED' in set_reply or 'READONLY' in set_reply:
        return {'success': True, 'level': 'settings',
                'message': 'Login accepted. This account can change UPS settings.'}

    try:
        replies = session([f'LOGIN {ups_name}'])
    except OSError as exc:
        return {'success': False, 'level': 'unreachable', 'message': f'Could not reach {host}:{port}: {exc}'}
    if len(replies) >= 3 and replies[2].startswith('OK'):
        return {'success': True, 'level': 'monitor',
                'message': 'Login accepted as a monitor account. It cannot change UPS settings; '
                           'instant commands depend on its instcmds list.'}
    return {'success': False, 'level': 'denied',
            'message': 'Login rejected: wrong user name or password, or the account has no rights on this UPS.'}
