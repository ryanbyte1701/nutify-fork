"""Helpers to normalize incoming UPS event payloads."""

from __future__ import annotations

import re
from typing import Optional, Tuple

from core.db.ups import db as default_db


_EVENT_ALIASES = {
    'ON LINE POWER': 'ONLINE',
    'ONLINE': 'ONLINE',
    'ON BATT': 'ONBATT',
    'ON BATTERY': 'ONBATT',
    'ONBATT': 'ONBATT',
    'LOW BATTERY': 'LOWBATT',
    'LOWBATT': 'LOWBATT',
    'COMMUNICATION RESTORED': 'COMMOK',
    'COMM RESTORED': 'COMMOK',
    'COMMOK': 'COMMOK',
    'COMMUNICATION LOST': 'COMMBAD',
    'COMM LOST': 'COMMBAD',
    'COMMBAD': 'COMMBAD',
    'NO COMMUNICATION': 'NOCOMM',
    'NOCOMM': 'NOCOMM',
    'NO PARENT': 'NOPARENT',
    'NOPARENT': 'NOPARENT',
    'REPLACE BATTERY': 'REPLBATT',
    'REPLBATT': 'REPLBATT',
    'FSD': 'SHUTDOWN',
    'SHUTDOWN': 'SHUTDOWN',
    'OVERLOAD': 'OVER',
    'OVERLOADED': 'OVER',
    'NOT OVERLOADED': 'NOTOVER',
}


def safe_positive_int(value) -> Optional[int]:
    """Parse positive integer, returning None when invalid."""
    try:
        parsed = int(value)
        return parsed if parsed > 0 else None
    except (TypeError, ValueError):
        return None


def normalize_event_type(value) -> str:
    """Normalize UPS event token to canonical code."""
    raw_value = str(value or '').strip()
    if not raw_value:
        return 'UNKNOWN'
    normalized = re.sub(r'[^A-Z0-9]+', ' ', raw_value.upper()).strip()
    return _EVENT_ALIASES.get(normalized, normalized.replace(' ', ''))


def _parse_ups_identity(value) -> Tuple[Optional[str], Optional[str], Optional[int]]:
    normalized = str(value or '').strip()
    if not normalized:
        return None, None, None
    if '@' not in normalized:
        return normalized, None, None

    ups_part, host_part = normalized.split('@', 1)
    ups_name = ups_part.strip() or None
    host_part = host_part.strip()
    if host_part.startswith('['):
        # [IPv6]:port
        host_name, _, rest = host_part[1:].partition(']')
        port = safe_positive_int(rest[1:]) if rest.startswith(':') else None
        return ups_name, (host_name.strip() or None), port
    if ':' not in host_part or host_part.count(':') > 1:
        # No port, or a bare IPv6 address.
        return ups_name, host_part or None, None

    host_name, raw_port = host_part.rsplit(':', 1)
    return ups_name, (host_name.strip() or None), safe_positive_int(raw_port)


_LOOPBACK_HOSTS = {'localhost', '127.0.0.1', '::1', 'ip6-localhost', 'localhost.localdomain'}
_DEFAULT_NUT_PORT = 3493


def _normalize_host(host) -> Optional[str]:
    value = str(host or '').strip().strip('[]').lower()
    if ',' in value:
        value = value.split(',', 1)[0].strip()
    if value in _LOOPBACK_HOSTS:
        # upsmon MONITOR lines use "localhost" while local targets are stored
        # as 127.0.0.1; treat every loopback spelling as the same host.
        return '127.0.0.1'
    return value or None


def _target_port(target) -> int:
    return safe_positive_int(getattr(target, 'port', None)) or _DEFAULT_NUT_PORT


def match_target_id(targets, payload, prefer_first: bool = False) -> Optional[int]:
    """Pick the Multi-NUT target an event payload refers to.

    ``targets`` must be ordered by preference (primary first). ``payload``
    may carry ``target_name``, ``ups`` (``ups@host[:port]``), ``ups_name``,
    ``host`` and ``source_ip``. Ambiguous matches return None unless
    ``prefer_first`` is set, in which case the first candidate wins.
    """
    targets = list(targets or [])
    if not targets or not isinstance(payload, dict):
        return None

    def pick(candidates):
        if len(candidates) == 1 or (candidates and prefer_first):
            return int(candidates[0].id)
        return None

    target_name = str(payload.get('target_name') or '').strip().lower()
    if target_name:
        for target in targets:
            if str(getattr(target, 'name', '')).strip().lower() == target_name:
                return int(target.id)

    parsed_ups_name, parsed_host, parsed_port = _parse_ups_identity(payload.get('ups'))
    ups_name = str(payload.get('ups_name') or parsed_ups_name or '').strip().lower() or None
    host = (
        _normalize_host(payload.get('host'))
        or _normalize_host(parsed_host)
        or _normalize_host(payload.get('source_ip'))
    )

    if ups_name and host:
        same_ups = [
            target for target in targets
            if str(getattr(target, 'ups_name', '')).strip().lower() == ups_name
            and _normalize_host(getattr(target, 'host', None)) == host
        ]
        if parsed_port is not None:
            same_ups = [target for target in same_ups if _target_port(target) == parsed_port]
        elif len(same_ups) > 1:
            # "ups@host" without a port means the default NUT port.
            default_port = [target for target in same_ups if _target_port(target) == _DEFAULT_NUT_PORT]
            same_ups = default_port or same_ups
        if same_ups:
            return int(same_ups[0].id) if len(same_ups) == 1 or prefer_first else None

    if host:
        host_matches = [target for target in targets if _normalize_host(getattr(target, 'host', None)) == host]
        if parsed_port is not None and len(host_matches) > 1:
            host_matches = [target for target in host_matches if _target_port(target) == parsed_port] or host_matches
        matched = pick(host_matches)
        if matched is not None:
            return matched

    if ups_name:
        ups_matches = [target for target in targets if str(getattr(target, 'ups_name', '')).strip().lower() == ups_name]
        matched = pick(ups_matches)
        if matched is not None:
            return matched

    return None


def resolve_target_id_from_payload(active_db, payload, fallback_db=None) -> Optional[int]:
    """Try resolving target_id from target_name / host / ups identity."""
    if not isinstance(payload, dict):
        return None

    db_handle = fallback_db or default_db
    model_space = getattr(active_db, 'ModelClasses', None) or getattr(db_handle, 'ModelClasses', None)
    target_model = getattr(model_space, 'UPSMonitorTarget', None) if model_space is not None else None
    if target_model is None:
        return None

    targets = (
        active_db.session.query(target_model)
        .filter(target_model.enabled.is_(True))
        .order_by(target_model.is_primary.desc(), target_model.id.asc())
        .all()
    )
    if not targets:
        return None

    return match_target_id(targets, payload)
