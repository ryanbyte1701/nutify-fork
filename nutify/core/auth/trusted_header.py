"""Sign-in from a trusted reverse-proxy header (forward auth / SSO, #212).

For proxies such as Authelia, Authentik, oauth2-proxy or Cloudflare Access
that authenticate users and pass the username in a header.

AUTH_TRUSTED_HEADER            Header carrying the username, e.g. Remote-User.
                               Empty (default) disables the feature.
AUTH_TRUSTED_HEADER_GROUPS     Optional header with comma/space separated
                               groups, e.g. Remote-Groups.
AUTH_TRUSTED_HEADER_ADMIN_GROUP  Group that maps to Nutify administrator.
AUTH_TRUSTED_HEADER_AUTOCREATE true to create unknown users (default false:
                               only existing Nutify accounts can sign in).

The header is only honoured when the TCP peer is in TRUSTED_PROXIES; from
anyone else it is ignored, so a client cannot simply send "Remote-User: admin".
"""

from __future__ import annotations

import os
import re
import secrets

from flask import request

from .network_policy import _ip_in, _parse_networks

_USERNAME_RE = re.compile(r'^[A-Za-z0-9._@+-]{1,100}$')


def _env(name: str) -> str:
    return str(os.getenv(name, '') or '').strip()


def header_auth_configured() -> bool:
    return bool(_env('AUTH_TRUSTED_HEADER'))


def _peer_trusted() -> bool:
    trusted = _parse_networks(_env('TRUSTED_PROXIES'))
    return bool(trusted) and _ip_in(str(request.remote_addr or ''), trusted)


def _groups() -> set:
    name = _env('AUTH_TRUSTED_HEADER_GROUPS')
    if not name:
        return set()
    raw = str(request.headers.get(name) or '')
    return {item.strip().lower() for item in re.split(r'[,\s|]+', raw) if item.strip()}


def resolve_header_username() -> str | None:
    """Username from the trusted header, or None when it must not be used."""
    header = _env('AUTH_TRUSTED_HEADER')
    if not header or not _peer_trusted():
        return None
    username = str(request.headers.get(header) or '').strip()
    if not username or not _USERNAME_RE.match(username):
        return None
    return username


def register_trusted_header_auth(app, logger=None) -> None:
    if app.extensions.get('nutify_trusted_header_initialized'):
        return

    def _sign_in_from_header():
        if not header_auth_configured():
            return None
        from . import LoginAuth, is_auth_disabled, login_authenticated_user
        from flask import session

        if is_auth_disabled() or LoginAuth is None:
            return None
        username = resolve_header_username()
        if not username:
            return None
        if session.get('username') == username and session.get('auth_method') == 'header':
            return None

        try:
            user = LoginAuth.query.filter_by(username=username).first()
            admin_group = _env('AUTH_TRUSTED_HEADER_ADMIN_GROUP').lower()
            wants_admin = bool(admin_group) and admin_group in _groups()
            if user is None:
                if _env('AUTH_TRUSTED_HEADER_AUTOCREATE').lower() not in {'1', 'true', 'yes', 'on'}:
                    if logger:
                        logger.warning("Trusted-header sign-in refused: no Nutify account named %r", username)
                    return None
                role = 'administrator' if wants_admin else 'user'
                user = LoginAuth.create_user(username, secrets.token_urlsafe(32), role=role, is_admin=wants_admin)
                if logger:
                    logger.info("Created %s account %r from trusted header", role, username)
            if not getattr(user, 'is_active', False):
                return None
            login_authenticated_user(user, auth_method='header')
        except Exception as exc:
            if logger:
                logger.warning(f"Trusted-header sign-in failed: {exc}")
        return None

    funcs = app.before_request_funcs.setdefault(None, [])
    # Right after the network policy (index 0), before the API guard.
    funcs.insert(1 if funcs else 0, _sign_in_from_header)
    app.extensions['nutify_trusted_header_initialized'] = True
    if logger and header_auth_configured():
        logger.info(
            "🔐 Trusted-header sign-in enabled via %s (honoured only from TRUSTED_PROXIES)",
            _env('AUTH_TRUSTED_HEADER'),
        )
