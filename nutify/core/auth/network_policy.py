"""Request-level network policy: login toggle, LAN allowlist and origin checks.

Environment variables (all optional):

AUTH_ENABLED
    ``true`` (default) requires the Nutify login. ``false`` turns login off,
    which is meant for a trusted home/lab LAN only. The legacy
    ``DISABLE_AUTH=true`` flag still works and means the same as
    ``AUTH_ENABLED=false``.

AUTH_DISABLED_ALLOWED_NETWORKS
    Comma-separated CIDRs that may use Nutify while login is off. Defaults to
    loopback and the private/link-local ranges. Anyone else gets 403, so a
    port that is accidentally exposed to the internet is not an open door.
    Set to ``any`` to skip this check (not recommended).

TRUSTED_PROXIES
    Comma-separated CIDRs of reverse proxies whose ``X-Forwarded-For`` header
    may be used to find the real client address. Empty by default, which
    means the TCP peer address is always used.

NUTIFY_ALLOWED_ORIGINS
    Extra origins (``https://nutify.example.com``) allowed to send
    state-changing requests. The request's own host is always allowed.
    ``SOCKETIO_ALLOWED_ORIGINS`` is also honoured.
"""

from __future__ import annotations

import ipaddress
import os
from functools import lru_cache
from typing import Iterable, Optional, Tuple
from urllib.parse import urlsplit

from flask import jsonify, request

_TRUE = {'1', 'true', 'yes', 'on'}
_FALSE = {'0', 'false', 'no', 'off'}

DEFAULT_LAN_NETWORKS = (
    '127.0.0.0/8',
    '10.0.0.0/8',
    '172.16.0.0/12',
    '192.168.0.0/16',
    '169.254.0.0/16',
    '100.64.0.0/10',  # CGNAT / Tailscale
    '::1/128',
    'fc00::/7',
    'fe80::/10',
)

_SAFE_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS', 'TRACE'})

# Endpoints called by NUT/notifier scripts, not browsers. They carry their own
# token and are never sent with an Origin header by those clients.
_ORIGIN_EXEMPT_PATHS = frozenset({'/api/nut_event', '/internal/ws_event'})


def _env(name: str) -> str:
    return str(os.getenv(name, '') or '').strip()


def auth_enabled() -> bool:
    """Return False when login has been turned off via the environment."""
    if _env('DISABLE_AUTH').lower() in _TRUE:
        return False
    value = _env('AUTH_ENABLED').lower()
    if value in _FALSE:
        return False
    return True


@lru_cache(maxsize=8)
def _parse_networks(raw: str) -> Tuple[ipaddress._BaseNetwork, ...]:
    networks = []
    for item in raw.split(','):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _allowed_networks() -> Optional[Tuple[ipaddress._BaseNetwork, ...]]:
    raw = _env('AUTH_DISABLED_ALLOWED_NETWORKS')
    if raw.lower() in {'any', '*', 'all'}:
        return None
    return _parse_networks(raw or ','.join(DEFAULT_LAN_NETWORKS))


def _ip_in(ip_text: str, networks: Iterable[ipaddress._BaseNetwork]) -> bool:
    try:
        address = ipaddress.ip_address(str(ip_text or '').strip().strip('[]'))
    except ValueError:
        return False
    if getattr(address, 'ipv4_mapped', None):
        address = address.ipv4_mapped
    return any(address in network for network in networks if address.version == network.version)


def client_ip() -> str:
    """Best-effort client address, honouring X-Forwarded-For only from trusted proxies."""
    peer = str(request.remote_addr or '').strip()
    trusted = _parse_networks(_env('TRUSTED_PROXIES'))
    if not trusted or not _ip_in(peer, trusted):
        return peer

    forwarded = [part.strip() for part in str(request.headers.get('X-Forwarded-For') or '').split(',') if part.strip()]
    # Walk from the nearest hop back, skipping our own trusted proxies.
    for hop in reversed(forwarded):
        if not _ip_in(hop, trusted):
            return hop
    return forwarded[0] if forwarded else peer


def _host_only(value: str) -> str:
    value = str(value or '').strip().lower()
    if not value:
        return ''
    if '://' not in value:
        value = f'//{value}'
    try:
        parts = urlsplit(value)
    except ValueError:
        return ''
    return (parts.netloc or '').strip()


def _peer_is_trusted_proxy() -> bool:
    trusted = _parse_networks(_env('TRUSTED_PROXIES'))
    return bool(trusted) and _ip_in(str(request.remote_addr or ''), trusted)


def _allowed_origin_hosts() -> set:
    hosts = set()
    headers = [request.host]
    if _peer_is_trusted_proxy():
        headers.append(request.headers.get('X-Forwarded-Host', ''))
    for header in headers:
        for item in str(header or '').split(','):
            host = _host_only(item)
            if host:
                hosts.add(host)
    for env_name in ('NUTIFY_ALLOWED_ORIGINS', 'SOCKETIO_ALLOWED_ORIGINS'):
        for item in _env(env_name).split(','):
            host = _host_only(item)
            if host:
                hosts.add(host)
    return hosts


def _strip_default_port(host: str) -> str:
    for suffix in (':80', ':443'):
        if host.endswith(suffix):
            return host[: -len(suffix)]
    return host


def is_cross_site_request() -> bool:
    """True when a browser sent a state-changing request from another site."""
    if request.method in _SAFE_METHODS:
        return False
    if request.path in _ORIGIN_EXEMPT_PATHS:
        return False

    source = request.headers.get('Origin') or request.headers.get('Referer') or ''
    if not source:
        # Non-browser clients (curl, scripts) do not send Origin; browsers
        # always do on cross-origin POST/PUT/DELETE.
        return False
    if source.strip().lower() == 'null':
        return True

    origin_host = _strip_default_port(_host_only(source))
    if not origin_host:
        return True
    allowed = {_strip_default_port(host) for host in _allowed_origin_hosts()}
    return origin_host not in allowed


_LOCAL_SUFFIXES = ('.local', '.lan', '.home', '.home.arpa', '.internal', '.localdomain', '.localhost')


def _split_host(value: str) -> str:
    """Hostname part of a Host header, lower-case, without port or brackets."""
    host = str(value or '').strip().lower()
    if host.startswith('['):
        return host[1:host.index(']')] if ']' in host else host.strip('[]')
    if host.count(':') == 1:
        host = host.split(':', 1)[0]
    return host.rstrip('.')


def is_allowed_host(host_header: str) -> bool:
    """Reject DNS-rebinding requests (a public domain pointed at this server).

    Always allowed: IP literals, localhost, single-label LAN names ("nas",
    "diskstation") and private DNS suffixes (.local, .lan, .home.arpa, ...).
    Public hostnames must be listed in NUTIFY_ALLOWED_HOSTS (wildcard
    "*.example.com" supported) or appear in NUTIFY_ALLOWED_ORIGINS /
    SOCKETIO_ALLOWED_ORIGINS. NUTIFY_ALLOWED_HOSTS=* disables the check.
    """
    host = _split_host(host_header)
    if not host:
        return False
    try:
        ipaddress.ip_address(host.split('%', 1)[0])
        return True
    except ValueError:
        pass
    if host == 'localhost' or '.' not in host or host.endswith(_LOCAL_SUFFIXES):
        return True

    configured = [item.strip().lower() for item in _env('NUTIFY_ALLOWED_HOSTS').split(',') if item.strip()]
    if '*' in configured:
        return True
    for env_name in ('NUTIFY_ALLOWED_ORIGINS', 'SOCKETIO_ALLOWED_ORIGINS'):
        for item in _env(env_name).split(','):
            origin_host = _split_host(_host_only(item))
            if origin_host:
                configured.append(origin_host)
    for entry in configured:
        if entry.startswith('*.'):
            if host.endswith(entry[1:]):
                return True
        elif host == _split_host(entry):
            return True
    return False


def register_network_policy(app, logger=None) -> None:
    """Install the policy as the first before_request hook."""
    if app.extensions.get('nutify_network_policy_initialized'):
        return

    def _enforce_network_policy():
        if not is_allowed_host(request.host):
            if logger:
                logger.warning("Blocked request for unexpected Host %r (set NUTIFY_ALLOWED_HOSTS)", request.host)
            return (
                jsonify({
                    'error': 'Unknown host name',
                    'detail': 'Add this host name to NUTIFY_ALLOWED_HOSTS in docker-compose to allow it.',
                }),
                400,
            )

        if is_cross_site_request():
            if logger:
                logger.warning(
                    "Blocked cross-site %s %s (Origin=%s)",
                    request.method,
                    request.path,
                    request.headers.get('Origin') or request.headers.get('Referer'),
                )
            return jsonify({'error': 'Cross-site request blocked'}), 403

        if not auth_enabled():
            networks = _allowed_networks()
            if networks is not None and not _ip_in(client_ip(), networks):
                if logger:
                    logger.warning("Blocked %s: login is disabled and client is outside AUTH_DISABLED_ALLOWED_NETWORKS", client_ip())
                return (
                    jsonify({
                        'error': 'Access denied',
                        'detail': 'Login is disabled on this Nutify server and your address is not on its local network allowlist.',
                    }),
                    403,
                )
        return None

    # Run before every other hook (auth guard, setup redirects, ...).
    app.before_request_funcs.setdefault(None, []).insert(0, _enforce_network_policy)
    app.extensions['nutify_network_policy_initialized'] = True

    if logger:
        if auth_enabled():
            logger.info("🔐 Login is enabled (AUTH_ENABLED=true)")
        else:
            nets = _allowed_networks()
            logger.warning(
                "⚠️ Login is DISABLED (AUTH_ENABLED=false). Access limited to: %s",
                'any address' if nets is None else ', '.join(str(n) for n in nets),
            )
