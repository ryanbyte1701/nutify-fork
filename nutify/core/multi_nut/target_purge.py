"""Remove everything Nutify keeps for a deleted UPS target.

``ups_monitor_targets.id`` has no AUTOINCREMENT, so SQLite hands the id of a
deleted target to the next one created when the deleted target had the highest
id. Rows and in-memory state left behind under that id then belonged to the
new UPS: its settings, rate schedule, notification channels, events, readings,
last power/communication state (so a new UPS could start "on battery" and send
a false "power restored"), and so on.
"""

from __future__ import annotations

import logging
from typing import Iterable, List

from sqlalchemy import inspect, text

logger = logging.getLogger('nutify.multi_nut.target_purge')

# The target table itself is deleted by storage_core.delete_target.
_SKIP_TABLES = {'ups_monitor_targets'}


def _scoped_tables(engine) -> List[str]:
    inspector = inspect(engine)
    tables = []
    for name in inspector.get_table_names():
        if name in _SKIP_TABLES:
            continue
        try:
            columns = {column['name'] for column in inspector.get_columns(name)}
        except Exception:
            continue
        if 'target_id' in columns:
            tables.append(name)
    return sorted(tables)


def purge_target_rows(session, target_id: int) -> List[str]:
    """Delete rows with ``target_id`` in every table that has that column.

    Global rows (``target_id IS NULL``) are left alone. Returns the tables touched.
    Runs in the caller's session; the caller commits.
    """
    tid = int(target_id)
    engine = session.get_bind()
    touched = []
    for table in _scoped_tables(engine):
        result = session.execute(text(f'DELETE FROM "{table}" WHERE target_id = :tid'), {'tid': tid})
        if result.rowcount:
            touched.append(table)
    return touched


def _pop_keys(mapping, target_id: int) -> None:
    for key in list(mapping.keys()):
        first = key[0] if isinstance(key, tuple) and key else key
        try:
            if int(first) == target_id:
                mapping.pop(key, None)
        except (TypeError, ValueError):
            continue


def _modules_with_state() -> Iterable[tuple]:
    """(module path, attribute, mode): 'pop' removes this target, 'clear' empties a TTL cache."""
    return (
        ('core.multi_nut.power_events', '_target_states', 'pop'),
        ('core.multi_nut.power_events', '_communication_states', 'pop'),
        ('core.multi_nut.notifications', '_recent_event_dispatches', 'pop'),
        ('core.fleet.live', '_LIVE', 'pop'),
        ('core.multi_nut.storage_snapshots', '_PROFILE_CACHE', 'pop'),
        ('core.multi_nut.domain_proxy', '_TARGET_TIMEZONE_CACHE', 'pop'),
        ('core.multi_nut.rollups', '_TZ_CACHE', 'pop'),
        ('core.options.operations_runtime', '_SETTINGS_CACHE', 'pop'),
        ('core.energy.rate_store', '_cache', 'clear'),
        ('core.energy.api_energy', '_COMPARISON_CACHE', 'clear'),
    )


def forget_target_state(target_id: int) -> None:
    """Drop in-memory state and caches held for ``target_id``."""
    import importlib
    import sys

    tid = int(target_id)
    for module_name, attribute, mode in _modules_with_state():
        module = sys.modules.get(module_name)
        if module is None:
            try:
                module = importlib.import_module(module_name)
            except Exception:
                continue
        mapping = getattr(module, attribute, None)
        if not isinstance(mapping, dict):
            continue
        try:
            if mode == 'clear':
                mapping.clear()
            else:
                _pop_keys(mapping, tid)
        except Exception as exc:  # never block a delete on cache cleanup
            logger.debug('Could not clear %s.%s for target %s: %s', module_name, attribute, tid, exc)
    try:
        from core.multi_nut.target_scope import invalidate_profile_cache

        invalidate_profile_cache()
    except Exception:
        pass
