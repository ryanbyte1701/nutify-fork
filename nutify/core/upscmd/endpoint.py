"""Resolve which UPS (and which credentials) a command or variable write targets.

Before this helper, upscmd/upsrw always used the primary UPS from
``ups_config`` even when another UPS was selected in multi-UPS mode, and they
logged the NUT admin password in clear text.
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from core.logger import ups_logger as logger

_LOCAL_HOSTS = {'127.0.0.1', 'localhost', '::1', ''}
_COMMAND_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')
_VALUE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:+-]{0,63}$')


def is_valid_command_name(command: object) -> bool:
    """NUT instant command names: letters, digits, dots, dashes, underscores.

    The leading character must not be '-' so a value can never be parsed as a
    command-line option of upscmd.
    """
    return bool(_COMMAND_RE.match(str(command or '')))


def is_valid_command_value(value: object) -> bool:
    return bool(_VALUE_RE.match(str(value or '')))


def redact_command(cmd: List[str]) -> str:
    """Render argv for logs with the -p password masked."""
    rendered = []
    hide_next = False
    for part in cmd:
        if hide_next:
            rendered.append('******')
            hide_next = False
            continue
        rendered.append(part)
        if part == '-p':
            hide_next = True
    return ' '.join(rendered)


def _target_row(target_id: Optional[int]):
    if target_id is None:
        return None
    try:
        from core.multi_nut.storage_core import models

        target_model, _, _ = models()
        return target_model.query.filter_by(id=int(target_id)).first()
    except Exception as exc:
        logger.debug(f"Could not load UPS target {target_id}: {exc}")
        return None


def _monitor_credentials(ups_name: str, host: str, port: int) -> Tuple[Optional[str], Optional[str]]:
    """Find credentials for ups@host[:port] in upsmon.conf MONITOR lines."""
    try:
        from core.settings import NUT_CONF_DIR, UPSMON_CONF_FILE
        import os

        path = os.path.join(NUT_CONF_DIR, UPSMON_CONF_FILE)
        with open(path, 'r', encoding='utf-8', errors='ignore') as handle:
            lines = handle.read().splitlines()
    except Exception:
        return None, None

    wanted = {f'{ups_name}@{host}:{port}'.lower()}
    if port == 3493:
        wanted.add(f'{ups_name}@{host}'.lower())
    for raw in lines:
        line = raw.split('#', 1)[0].strip()
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == 'MONITOR' and parts[1].lower() in wanted:
            return parts[3], parts[4]
    return None, None


def resolve_endpoint(target_id: Optional[int] = None) -> Tuple[str, Optional[str], Optional[str]]:
    """Return (``ups@host[:port]``, user, password) for the selected UPS."""
    admin_user = admin_password = None
    try:
        from core.db.nut_parser import get_nut_configuration

        config = get_nut_configuration() or {}
        admin_user = config.get('admin_user')
        admin_password = config.get('admin_password')
    except Exception as exc:
        logger.warning(f"Could not load UPS authentication from configuration files: {exc}")

    row = _target_row(target_id)
    if row is not None:
        ups_name = str(row.ups_name or '').strip()
        host = str(row.host or '').strip()
        try:
            port = int(row.port or 3493)
        except (TypeError, ValueError):
            port = 3493
        if ups_name and host:
            target = f'{ups_name}@{host}' if port == 3493 else f'{ups_name}@{host}:{port}'
            # A login saved for this target in the NUT Manager always wins.
            try:
                from core.multi_nut.target_credentials import load_login

                saved_user, saved_password = load_login(row.id)
            except Exception:
                saved_user = saved_password = None
            if saved_user and saved_password:
                return target, saved_user, saved_password
            is_local = host.lower() in _LOCAL_HOSTS and str(getattr(row, 'nut_mode', '') or '') != 'netclient'
            if is_local and admin_user and admin_password:
                return target, admin_user, admin_password
            # Remote NUT server: the credentials Nutify already uses for it.
            user, password = _monitor_credentials(ups_name, host, port)
            if user and password:
                return target, user, password
            return target, admin_user, admin_password

    from ..db.ups.utils import ups_config

    if not ups_config.is_initialized():
        raise RuntimeError('UPS configuration not initialized')
    return f'{ups_config.name}@{ups_config.host}', admin_user, admin_password
