"""Server key, enabled events and device subscriptions for Web Push.

Two tables, created on first use:

* ``ups_opt_webpush`` - one row per registered browser. The push address and
  its auth secret are Fernet-encrypted (same key as NUT logins and SMTP).
* ``ups_opt_webpush_settings`` - the server (VAPID) key, encrypted, and the
  events that send a push for each UPS (``target_id``). Its ``target_id``
  column means a deleted UPS's choices go with it (multi_nut.target_purge).
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
import threading
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlsplit

import pytz
from sqlalchemy import text

from core.logger import system_logger as logger

from .crypto import b64decode, generate_private_key, public_key_for

_MAX_DEVICES_PER_USER = 20
_KEY_SETTING = 'server_key'
_EVENTS_SETTING = 'events'

# The server posts to the address supplied by the browser, so only known push
# services are accepted. NUTIFY_WEBPUSH_HOSTS adds others, separated by commas.
_PUSH_HOSTS = (
    'fcm.googleapis.com',
    'push.services.mozilla.com',
    'push.apple.com',
    'notify.windows.com',
)

_schema_lock = threading.Lock()
_schema_ready = False


def _db():
    from core.db.ups import db

    return db


def _ensure_schema() -> None:
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        db = _db()
        db.session.execute(text(
            'CREATE TABLE IF NOT EXISTS ups_opt_webpush ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
            ' user_id INTEGER NOT NULL,'
            ' label VARCHAR(80) NOT NULL,'
            ' endpoint_hash VARCHAR(64) NOT NULL UNIQUE,'
            ' credentials TEXT NOT NULL,'
            ' p256dh VARCHAR(120) NOT NULL,'
            ' created_at VARCHAR(40) NOT NULL,'
            ' last_success_at VARCHAR(40),'
            ' last_error VARCHAR(200))'
        ))
        db.session.execute(text(
            'CREATE TABLE IF NOT EXISTS ups_opt_webpush_settings ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
            ' setting_key VARCHAR(40) NOT NULL,'
            ' target_id INTEGER,'
            ' value TEXT NOT NULL)'
        ))
        db.session.commit()
        _schema_ready = True


def _encrypt(value: str) -> str:
    from core.multi_nut.stale_recovery import encrypt_password

    token = encrypt_password(value)
    return token.decode('ascii') if isinstance(token, bytes) else str(token)


def _decrypt(value: str) -> str:
    from core.multi_nut.stale_recovery import decrypt_password

    return decrypt_password(value.encode('ascii') if isinstance(value, str) else value)


def _now() -> str:
    return datetime.now(pytz.UTC).isoformat()


def _get_setting(key: str, target_id: Optional[int] = None) -> Optional[str]:
    _ensure_schema()
    row = _db().session.execute(
        text('SELECT value FROM ups_opt_webpush_settings WHERE setting_key = :k AND '
             + ('target_id IS NULL' if target_id is None else 'target_id = :t')),
        {'k': key, 't': target_id},
    ).first()
    return row[0] if row else None


def _set_setting(key: str, value: str, target_id: Optional[int] = None) -> None:
    _ensure_schema()
    session = _db().session
    session.execute(
        text('DELETE FROM ups_opt_webpush_settings WHERE setting_key = :k AND '
             + ('target_id IS NULL' if target_id is None else 'target_id = :t')),
        {'k': key, 't': target_id},
    )
    session.execute(
        text('INSERT INTO ups_opt_webpush_settings (setting_key, target_id, value) VALUES (:k, :t, :v)'),
        {'k': key, 't': target_id, 'v': value},
    )
    session.commit()


def server_private_key() -> str:
    """Return the instance key, creating it on first use."""
    stored = _get_setting(_KEY_SETTING)
    if stored:
        try:
            return _decrypt(stored)
        except Exception:
            # Devices are bound to the lost key and have to register again.
            logger.warning('Web Push key cannot be decrypted with the current SECRET_KEY; creating a new one')
            _db().session.execute(text('DELETE FROM ups_opt_webpush'))
            _db().session.commit()
    key = generate_private_key()
    _set_setting(_KEY_SETTING, _encrypt(key))
    return key


def server_public_key() -> str:
    return public_key_for(server_private_key())


def event_types() -> List[str]:
    from core.notifications.event_types import NOTIFICATION_EVENT_TYPES

    return list(NOTIFICATION_EVENT_TYPES)


def _normalize_event(code: str) -> str:
    from core.notifications.cards import normalize_event_code

    return normalize_event_code(code)


def get_enabled_events(target_id: int) -> List[str]:
    try:
        stored = json.loads(_get_setting(_EVENTS_SETTING, int(target_id)) or '[]')
    except ValueError:
        stored = []
    return [code for code in event_types() if isinstance(stored, list) and code in stored]


def set_enabled_events(target_id: int, events: Iterable[str]) -> List[str]:
    known = event_types()
    if not isinstance(events, list) or any(code not in known for code in events):
        raise ValueError('Unknown event type')
    selected = [code for code in known if code in events]
    _set_setting(_EVENTS_SETTING, json.dumps(selected), int(target_id))
    return selected


def is_event_enabled(event_type: str, target_id: int) -> bool:
    return _normalize_event(event_type) in get_enabled_events(target_id)


def _allowed_hosts() -> tuple:
    extra = os.getenv('NUTIFY_WEBPUSH_HOSTS', '')
    return _PUSH_HOSTS + tuple(host.strip().lower() for host in extra.split(',') if host.strip())


def validated_endpoint(value) -> str:
    """Only https push-service addresses: the server posts to whatever the browser sends."""
    endpoint = str(value or '').strip()
    parts = urlsplit(endpoint)
    host = (parts.hostname or '').lower()
    allowed = any(host == item or host.endswith(f'.{item}') for item in _allowed_hosts())
    if parts.scheme != 'https' or parts.username or parts.port not in (None, 443) or not allowed:
        raise ValueError('This browser uses a push service that is not allowed')
    if len(endpoint) > 1000:
        raise ValueError('Invalid push subscription')
    return endpoint


def _endpoint_hash(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode('utf-8')).hexdigest()


def save_subscription(user_id: int, subscription: dict, label: str) -> int:
    """Register the calling browser, or refresh its existing registration."""
    if not isinstance(subscription, dict) or not isinstance(subscription.get('keys'), dict):
        raise ValueError('Invalid push subscription')
    endpoint = validated_endpoint(subscription.get('endpoint'))
    p256dh = str(subscription['keys'].get('p256dh') or '')
    auth = str(subscription['keys'].get('auth') or '')
    try:
        valid_keys = len(b64decode(p256dh)) == 65 and len(b64decode(auth)) == 16
    except ValueError:
        valid_keys = False
    if not valid_keys:
        raise ValueError('Invalid push subscription keys')

    _ensure_schema()
    session = _db().session
    endpoint_hash = _endpoint_hash(endpoint)
    params = {
        'user_id': int(user_id),
        'label': (str(label or '').strip() or 'Browser')[:80],
        'hash': endpoint_hash,
        'credentials': _encrypt(json.dumps({'endpoint': endpoint, 'auth': auth})),
        'p256dh': p256dh,
        'now': _now(),
    }
    existing = session.execute(
        text('SELECT id FROM ups_opt_webpush WHERE endpoint_hash = :hash'), {'hash': endpoint_hash}
    ).first()
    if existing is None:
        count = session.execute(
            text('SELECT COUNT(*) FROM ups_opt_webpush WHERE user_id = :user_id'), {'user_id': int(user_id)}
        ).scalar()
        if count >= _MAX_DEVICES_PER_USER:
            raise ValueError('Too many registered devices; remove one first')
        session.execute(text(
            'INSERT INTO ups_opt_webpush (user_id, label, endpoint_hash, credentials, p256dh, created_at) '
            'VALUES (:user_id, :label, :hash, :credentials, :p256dh, :now)'
        ), params)
    else:
        session.execute(text(
            'UPDATE ups_opt_webpush SET user_id = :user_id, label = :label, credentials = :credentials, '
            'p256dh = :p256dh, last_error = NULL WHERE endpoint_hash = :hash'
        ), params)
    session.commit()
    row = session.execute(
        text('SELECT id FROM ups_opt_webpush WHERE endpoint_hash = :hash'), {'hash': endpoint_hash}
    ).first()
    return int(row[0])


def list_devices(user_id: Optional[int] = None) -> List[Dict[str, object]]:
    """Return the devices of one user, or of everybody when no user is given."""
    _ensure_schema()
    sql = ('SELECT w.id, w.label, COALESCE(u.username, \'\'), w.endpoint_hash, w.created_at, '
           'w.last_success_at, w.last_error FROM ups_opt_webpush w LEFT JOIN orm_login u ON u.id = w.user_id')
    params = {}
    if user_id is not None:
        sql += ' WHERE w.user_id = :user_id'
        params['user_id'] = int(user_id)
    rows = _db().session.execute(text(sql + ' ORDER BY w.id'), params).fetchall()
    return [
        {
            'id': row[0], 'label': row[1], 'username': row[2], 'fingerprint': row[3],
            'created_at': row[4], 'last_success_at': row[5], 'last_error': row[6],
        }
        for row in rows
    ]


def delete_device(device_id: int, user_id: Optional[int] = None) -> bool:
    _ensure_schema()
    sql = 'DELETE FROM ups_opt_webpush WHERE id = :id'
    params = {'id': int(device_id)}
    if user_id is not None:
        sql += ' AND user_id = :user_id'
        params['user_id'] = int(user_id)
    result = _db().session.execute(text(sql), params)
    _db().session.commit()
    return bool(result.rowcount)


def delete_user_devices(user_id: int) -> None:
    """Remove a user's devices when the account is deleted."""
    _ensure_schema()
    _db().session.execute(text('DELETE FROM ups_opt_webpush WHERE user_id = :u'), {'u': int(user_id)})
    _db().session.commit()


def load_recipients(device_id: Optional[int] = None) -> List[Dict[str, object]]:
    """Return delivery data for the devices of active users."""
    from core.auth import is_auth_disabled

    _ensure_schema()
    sql = 'SELECT w.id, w.p256dh, w.credentials FROM ups_opt_webpush w'
    if not is_auth_disabled():
        sql += ' JOIN orm_login u ON u.id = w.user_id AND u.is_active = 1'
    params = {}
    if device_id is not None:
        sql += ' WHERE w.id = :id'
        params['id'] = int(device_id)
    recipients = []
    for row in _db().session.execute(text(sql), params).fetchall():
        try:
            credentials = json.loads(_decrypt(row[2]))
        except Exception:
            logger.warning('Web Push device id=%s cannot be decrypted and is skipped', row[0])
            continue
        recipients.append({'id': row[0], 'p256dh': row[1], **credentials})
    return recipients


def record_delivery(device_id: int, *, error: Optional[str] = None, expired: bool = False) -> None:
    _ensure_schema()
    session = _db().session
    if expired:
        session.execute(text('DELETE FROM ups_opt_webpush WHERE id = :id'), {'id': int(device_id)})
    elif error:
        session.execute(text('UPDATE ups_opt_webpush SET last_error = :e WHERE id = :id'),
                        {'e': error[:200], 'id': int(device_id)})
    else:
        session.execute(text('UPDATE ups_opt_webpush SET last_success_at = :t, last_error = NULL WHERE id = :id'),
                        {'t': _now(), 'id': int(device_id)})
    session.commit()
