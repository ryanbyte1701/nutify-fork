"""Persistence for per-target time-of-use rate schedules.

The schedule lives in its own small table, created idempotently on first use
so no change to the application bootstrap or ORM registry is required::

    ups_opt_energy_rates(scope_key UNIQUE, target_id, rules_json, updated_at)

``scope_key`` is ``"t:<target_id>"`` for a target or ``"global"`` when no
target is configured.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from core.logger import energy_logger as logger

from .rates import RateValidationError, validate_rate_rules

TABLE_NAME = 'ups_opt_energy_rates'
_CACHE_TTL_SECONDS = 30.0

_setup_lock = threading.Lock()
_setup_done = False
_cache: Dict[str, tuple] = {}
_version = 0


def _db():
    from core.db.ups import db

    return db


def scope_key(target_id: Optional[int]) -> str:
    try:
        numeric = int(target_id) if target_id is not None else None
    except (TypeError, ValueError):
        numeric = None
    return f't:{numeric}' if numeric else 'global'


def ensure_rate_table(session=None) -> None:
    """Create the schedule table if it does not exist (idempotent)."""
    global _setup_done
    if _setup_done and session is None:
        return
    with _setup_lock:
        if _setup_done and session is None:
            return
        active = session if session is not None else _db().session
        active.execute(text(
            f"""
            CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope_key VARCHAR(32) NOT NULL UNIQUE,
                target_id INTEGER NULL,
                rules_json TEXT NOT NULL DEFAULT '[]',
                updated_at VARCHAR(40) NOT NULL
            )
            """
        ))
        active.commit()
        if session is None:
            _setup_done = True


def schedule_version() -> int:
    """Monotonic counter bumped on every save (used to key derived caches)."""
    return _version


def get_rate_rules(target_id: Optional[int], *, session=None, use_cache: bool = True) -> List[Dict[str, Any]]:
    """Return the validated rules for a target scope (empty list if none)."""
    key = scope_key(target_id)
    if use_cache and session is None:
        cached = _cache.get(key)
        if cached and cached[0] > time.monotonic():
            return [dict(rule) for rule in cached[1]]

    rules: List[Dict[str, Any]] = []
    try:
        ensure_rate_table(session)
        active = session if session is not None else _db().session
        row = active.execute(
            text(f'SELECT rules_json FROM {TABLE_NAME} WHERE scope_key = :key'),
            {'key': key},
        ).fetchone()
        if row is not None and row[0]:
            rules = validate_rate_rules(json.loads(row[0]))
    except RateValidationError as exc:
        logger.warning('Stored rate schedule for %s is invalid, ignoring it: %s', key, exc)
        rules = []
    except Exception as exc:
        logger.debug('Could not read rate schedule for %s: %s', key, exc)
        rules = []

    if session is None:
        _cache[key] = (time.monotonic() + _CACHE_TTL_SECONDS, [dict(rule) for rule in rules])
    return rules


def save_rate_rules(target_id: Optional[int], payload: Any, *, session=None) -> List[Dict[str, Any]]:
    """Validate and persist rules for a target scope. Raises RateValidationError."""
    global _version
    rules = validate_rate_rules(payload)
    key = scope_key(target_id)
    ensure_rate_table(session)
    active = session if session is not None else _db().session
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    numeric_target = int(target_id) if key != 'global' else None
    try:
        existing = active.execute(
            text(f'SELECT id FROM {TABLE_NAME} WHERE scope_key = :key'), {'key': key}
        ).fetchone()
        params = {
            'key': key,
            'target_id': numeric_target,
            'rules': json.dumps(rules, separators=(',', ':')),
            'updated': now_iso,
        }
        if existing is None:
            active.execute(text(
                f'INSERT INTO {TABLE_NAME} (scope_key, target_id, rules_json, updated_at) '
                'VALUES (:key, :target_id, :rules, :updated)'
            ), params)
        else:
            active.execute(text(
                f'UPDATE {TABLE_NAME} SET rules_json = :rules, target_id = :target_id, '
                'updated_at = :updated WHERE scope_key = :key'
            ), params)
        active.commit()
    except Exception:
        active.rollback()
        raise
    _cache.pop(key, None)
    _version += 1
    return rules
