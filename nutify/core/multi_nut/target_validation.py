"""Validation for Multi-NUT target fields that end up on a command line.

``command_path``, ``ups_name`` and ``host`` are passed straight to
``subprocess.run([command_path, f"{ups_name}@{host}"])`` by the poller and the
"Test connection" endpoint. Before this module the API stored whatever the
browser sent, so a request with ``command_path=/usr/bin/python3`` and an
``ups_name`` beginning with ``-c`` ran arbitrary code on the server. With
``AUTH_ENABLED=false`` that was reachable from any address on the LAN.
"""

from __future__ import annotations

import os
import re
from typing import Optional

# NUT UPS names: letters, digits, dot, dash, underscore. Never a leading '-'
# so the value cannot be read as a command-line option.
_UPS_NAME_RE = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9._-]{0,119}$')
# Host name, IPv4, or IPv6 (optionally bracketed). No leading '-'.
_HOST_RE = re.compile(r'^(?:\[[0-9A-Fa-f:.%A-Za-z0-9]+\]|[A-Za-z0-9_][A-Za-z0-9._:%-]{0,253})$')

ALLOWED_COMMAND_NAMES = frozenset({'upsc'})


def validate_ups_name(value: object) -> str:
    name = str(value or '').strip()
    if not _UPS_NAME_RE.match(name):
        raise ValueError(
            'UPS identifier may only contain letters, digits, ".", "-" and "_" and must not start with "-"'
        )
    return name


def validate_host(value: object) -> str:
    host = str(value or '').strip()
    if not _HOST_RE.match(host):
        raise ValueError('Host must be a host name or IP address')
    return host


def safe_upsc_command(value: Optional[object], default: str) -> str:
    """Return ``value`` only if it is an absolute path to an ``upsc`` binary.

    Anything else (another program, a relative name, a missing file) falls
    back to ``default``, the configured ``UPSC_BIN``.
    """
    raw = str(value or '').strip()
    if not raw or raw == default:
        return default
    if not os.path.isabs(raw):
        return default
    resolved = os.path.realpath(raw)
    # Check the real file, so a symlink called "upsc" to another program fails.
    if os.path.basename(resolved) not in ALLOWED_COMMAND_NAMES:
        return default
    if not (os.path.isfile(resolved) and os.access(resolved, os.X_OK)):
        return default
    return raw
