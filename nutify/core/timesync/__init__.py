"""NTP clock-drift monitoring.

A container shares the host kernel clock and must not change it, so Nutify
does not *set* the time. Instead it asks one or more NTP servers what time it
is, measures how far the host clock has drifted, and reports that in the UI
and API so a wrong NAS clock (which breaks event times, charts and reports)
is noticed.

Configuration (environment; the UI can override servers/interval/enabled and
those overrides are stored in ``instance/ntp.json``):

NTP_ENABLED          true (default) / false
NTP_SERVERS          comma-separated, default "pool.ntp.org,time.cloudflare.com"
NTP_CHECK_INTERVAL   seconds between checks, default 3600 (min 60)
NTP_MAX_DRIFT_MS     drift that counts as "out of sync", default 2000
"""

from __future__ import annotations

import json
import os
import re
import socket
import struct
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

NTP_EPOCH_OFFSET = 2208988800  # seconds between 1900-01-01 and 1970-01-01
_DEFAULT_SERVERS = ('pool.ntp.org', 'time.cloudflare.com')
_HOST_RE = re.compile(r'^[A-Za-z0-9.\-:\[\]]{1,253}$')

_lock = threading.Lock()
_state: Dict[str, Any] = {
    'last_check': None,
    'last_check_epoch': 0.0,
    'status': 'unknown',  # unknown | ok | drift | error | disabled
    'offset_ms': None,
    'delay_ms': None,
    'server': None,
    'stratum': None,
    'error': None,
}


def _env_bool(name: str, default: bool) -> bool:
    raw = str(os.getenv(name, '') or '').strip().lower()
    if not raw:
        return default
    return raw in {'1', 'true', 'yes', 'on'}


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(str(os.getenv(name, '') or '').strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


def _overrides_path() -> Optional[str]:
    try:
        from core.settings import INSTANCE_PATH

        return os.path.join(INSTANCE_PATH, 'ntp.json')
    except Exception:
        return None


def _load_overrides() -> Dict[str, Any]:
    path = _overrides_path()
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def sanitize_servers(values: Any) -> List[str]:
    if isinstance(values, str):
        values = values.split(',')
    servers: List[str] = []
    for item in values or []:
        host = str(item or '').strip()
        if host and _HOST_RE.match(host) and host not in servers:
            servers.append(host)
    return servers[:5]


def get_config() -> Dict[str, Any]:
    overrides = _load_overrides()
    env_servers = sanitize_servers(os.getenv('NTP_SERVERS', '')) or list(_DEFAULT_SERVERS)
    servers = sanitize_servers(overrides.get('servers')) or env_servers
    enabled = overrides.get('enabled')
    if not isinstance(enabled, bool):
        enabled = _env_bool('NTP_ENABLED', True)
    try:
        interval = int(overrides.get('interval_seconds') or 0)
    except (TypeError, ValueError):
        interval = 0
    if interval <= 0:
        interval = _env_int('NTP_CHECK_INTERVAL', 3600, 60, 86400)
    interval = max(60, min(86400, interval))
    return {
        'enabled': enabled,
        'servers': servers,
        'interval_seconds': interval,
        'max_drift_ms': _env_int('NTP_MAX_DRIFT_MS', 2000, 50, 600000),
        'source': 'ui' if overrides else 'environment',
    }


def save_config(enabled: Any = None, servers: Any = None, interval_seconds: Any = None) -> Dict[str, Any]:
    path = _overrides_path()
    if not path:
        raise RuntimeError('Instance path is not available')
    data = _load_overrides()
    if isinstance(enabled, bool):
        data['enabled'] = enabled
    if servers is not None:
        cleaned = sanitize_servers(servers)
        if not cleaned:
            raise ValueError('Provide at least one valid NTP server hostname or IP')
        data['servers'] = cleaned
    if interval_seconds is not None:
        try:
            data['interval_seconds'] = max(60, min(86400, int(interval_seconds)))
        except (TypeError, ValueError) as exc:
            raise ValueError('interval_seconds must be a number of seconds') from exc
    tmp_path = f'{path}.tmp'
    with open(tmp_path, 'w', encoding='utf-8') as handle:
        json.dump(data, handle)
    os.replace(tmp_path, path)
    return get_config()


def query_ntp(server: str, timeout: float = 2.0) -> Dict[str, float]:
    """One SNTP (RFC 4330) request. Returns offset/delay in ms and stratum."""
    port = 123
    host = server
    if host.startswith('[') and ']' in host:
        rest = host[host.index(']') + 1:]
        host = host[1:host.index(']')]
        if rest.startswith(':') and rest[1:].isdigit():
            port = int(rest[1:])
    elif host.count(':') == 1:
        name, _, maybe_port = host.partition(':')
        if maybe_port.isdigit():
            host, port = name, int(maybe_port)
    infos = socket.getaddrinfo(host, port, 0, socket.SOCK_DGRAM)
    family, _, _, _, address = infos[0]
    packet = bytearray(48)
    packet[0] = 0x23  # LI=0, VN=4, Mode=3 (client)
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        t1 = time.time()
        transmit = t1 + NTP_EPOCH_OFFSET
        struct.pack_into('!II', packet, 40, int(transmit), int((transmit % 1) * 2**32))
        sock.sendto(bytes(packet), address)
        data, _ = sock.recvfrom(512)
        t4 = time.time()

    if len(data) < 48:
        raise ValueError('short NTP reply')
    mode = data[0] & 0x7
    stratum = data[1]
    if mode not in (4, 5) or stratum == 0:
        raise ValueError('server sent kiss-of-death or invalid mode')

    def _ts(offset: int) -> float:
        seconds, fraction = struct.unpack_from('!II', data, offset)
        return seconds - NTP_EPOCH_OFFSET + fraction / 2**32

    t2 = _ts(32)  # receive
    t3 = _ts(40)  # transmit
    offset = ((t2 - t1) + (t3 - t4)) / 2
    delay = (t4 - t1) - (t3 - t2)
    return {'offset_ms': offset * 1000.0, 'delay_ms': max(0.0, delay * 1000.0), 'stratum': float(stratum)}


def check_now() -> Dict[str, Any]:
    config = get_config()
    now_iso = datetime.now(timezone.utc).isoformat()
    if not config['enabled']:
        with _lock:
            _state.update({'status': 'disabled', 'error': None, 'last_check': now_iso, 'last_check_epoch': time.time()})
        return get_status()

    errors = []
    for server in config['servers']:
        try:
            result = query_ntp(server)
        except Exception as exc:  # network blocked, DNS, timeout ...
            errors.append(f'{server}: {exc}')
            continue
        drifted = abs(result['offset_ms']) > config['max_drift_ms']
        with _lock:
            _state.update({
                'last_check': now_iso,
                'last_check_epoch': time.time(),
                'status': 'drift' if drifted else 'ok',
                'offset_ms': round(result['offset_ms'], 1),
                'delay_ms': round(result['delay_ms'], 1),
                'stratum': int(result['stratum']),
                'server': server,
                'error': None,
            })
        return get_status()

    with _lock:
        _state.update({
            'last_check': now_iso,
            'last_check_epoch': time.time(),
            'status': 'error',
            'server': None,
            'error': '; '.join(errors)[:500] or 'No NTP server configured',
        })
    return get_status()


def get_status(refresh_if_stale: bool = False) -> Dict[str, Any]:
    config = get_config()
    with _lock:
        age = time.time() - float(_state.get('last_check_epoch') or 0)
    if refresh_if_stale and config['enabled'] and age > config['interval_seconds']:
        return check_now()
    with _lock:
        snapshot = dict(_state)
    snapshot.pop('last_check_epoch', None)
    if not config['enabled']:
        snapshot['status'] = 'disabled'
    snapshot['config'] = config
    snapshot['system_time_utc'] = datetime.now(timezone.utc).isoformat()
    return snapshot


def start_background_checks(spawn=None) -> None:
    """Run an initial check and then re-check on the configured interval."""

    def _loop():
        while True:
            try:
                get_status(refresh_if_stale=True)
            except Exception:
                pass
            time.sleep(60)

    if spawn is not None:
        spawn(_loop)
    else:
        threading.Thread(target=_loop, name='nutify-ntp', daemon=True).start()
