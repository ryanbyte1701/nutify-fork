"""Build the fleet overview payload (all UPSes, totals, alerts, recent events)."""

from __future__ import annotations

import ast
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core.logger import web_logger as logger

from . import live as fleet_live
from .alerts import SEVERITY_ORDER, _num, age_seconds, evaluate_alerts, readings_from_snapshot, unit_state

MAX_AGE_SECONDS = 300


def _stale_info(target_id: int) -> Dict[str, Any]:
    try:
        from core.multi_nut.stale_recovery import cached_policy, tracker

        policy = cached_policy(target_id)
        snap = tracker.snapshot(target_id, policy)
        return {
            'stale': bool(snap.get('stale')),
            'stale_seconds': snap.get('stale_seconds'),
            'recovery_enabled': bool(getattr(policy, 'enabled', False)),
            'recovery_running': bool(snap.get('running')),
        }
    except Exception:
        return {'stale': False, 'stale_seconds': None, 'recovery_enabled': False, 'recovery_running': False}


EVENT_LABELS = {
    'ONBATT': 'Switched to battery', 'ONLINE': 'Back on utility power', 'LOWBATT': 'Battery low',
    'FSD': 'Forced shutdown', 'COMMBAD': 'Lost communication', 'COMMOK': 'Communication restored',
    'NOCOMM': 'No communication', 'SHUTDOWN': 'Shutting down', 'REPLBATT': 'Battery needs replacement',
    'NOPARENT': 'Monitor process died', 'CAL': 'Calibration', 'OVER': 'Overloaded', 'BYPASS': 'On bypass',
}


def summarize_event_message(event_type: Any, message: Any) -> str:
    """Readable one-liner; some sources store the whole reading dict as the message."""
    text = str(message or '').strip()
    label = EVENT_LABELS.get(str(event_type or '').upper(), '')
    if not text.startswith('{'):
        return text or label
    parsed: Any = None
    try:
        parsed = json.loads(text)
    except ValueError:
        try:
            parsed = ast.literal_eval(text)
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            parsed = None
    if not isinstance(parsed, dict):
        return label or text[:160]
    parts = []
    status = parsed.get('ups_status')
    if status:
        parts.append(f"status {status}")
    charge = _num(parsed.get('battery_charge'))
    if charge is not None:
        parts.append(f"battery {charge:.0f}%")
    runtime = _num(parsed.get('battery_runtime'))
    if runtime is not None:
        parts.append(f"runtime {runtime / 60:.0f} min")
    load = _num(parsed.get('ups_load'))
    if load is not None:
        parts.append(f"load {load:.0f}%")
    detail = ', '.join(parts)
    if label and detail:
        return f"{label} ({detail})"
    return label or detail or 'Event'


def _recent_events(limit: int = 20) -> List[Dict[str, Any]]:
    try:
        from core.db.ups import db
        from sqlalchemy import text

        with db.engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT id, timestamp_utc, ups_name, event_type, event_message, acknowledged, target_id "
                "FROM ups_events ORDER BY timestamp_utc DESC, id DESC LIMIT :limit"
            ), {'limit': int(limit)}).mappings().all()
    except Exception as exc:
        logger.debug(f"Fleet overview: events unavailable: {exc}")
        return []
    events = []
    for row in rows:
        stamp = row['timestamp_utc']
        if isinstance(stamp, datetime):
            stamp = (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).isoformat()
        elif stamp and 'T' not in str(stamp):
            stamp = str(stamp).replace(' ', 'T')
        events.append({
            'id': row['id'],
            'timestamp_utc': stamp,
            'ups_name': row['ups_name'],
            'event_type': row['event_type'],
            'event_message': summarize_event_message(row['event_type'], row['event_message']),
            'acknowledged': bool(row['acknowledged']),
            'target_id': row['target_id'],
        })
    return events


def build_fleet_overview() -> Dict[str, Any]:
    from core.multi_nut.analytics import _target_runtime_status
    from core.multi_nut.storage_core import get_monitoring_profile, list_targets
    from core.multi_nut.storage_snapshots import get_latest_target_snapshot

    now = datetime.now(timezone.utc)
    units: List[Dict[str, Any]] = []
    alerts: List[Dict[str, Any]] = []

    for target in list_targets(include_disabled=False):
        tid = int(target['id'])
        try:
            latest = get_latest_target_snapshot(tid)
        except Exception:
            latest = None
        readings = readings_from_snapshot(latest)
        stamp = (latest or {}).get('timestamp_utc') or (latest or {}).get('created_at')
        live = fleet_live.latest(tid)
        if live:
            stamp = live[0]
            readings.update({k: v for k, v in live[1].items() if v is not None})
            if latest is None:
                latest = {'ups_status': readings.get('ups_status')}
        status = _target_runtime_status(target=target, latest=latest, fallback='UNKNOWN')
        if live and target.get('last_test_status') is not False and readings.get('ups_status'):
            status = str(readings['ups_status']).strip()
        offline = target.get('last_test_status') is False or not latest
        unit = {
            'id': tid,
            'name': target.get('name'),
            'ups_name': target.get('ups_name'),
            'host': target.get('host'),
            'port': target.get('port'),
            'is_primary': bool(target.get('is_primary')),
            'location': target.get('location') or target.get('location_city'),
            'status': status,
            'offline': offline,
            'offline_reason': target.get('last_test_error') if offline else None,
            'last_update': stamp,
            'age_seconds': age_seconds(stamp, now),
            'max_age_seconds': MAX_AGE_SECONDS,
            'model': readings.get('ups_model') or readings.get('device_model'),
            'manufacturer': readings.get('ups_mfr') or readings.get('device_mfr'),
            'battery_charge': _num(readings.get('battery_charge')),
            'battery_runtime': _num(readings.get('battery_runtime')),
            'ups_load': _num(readings.get('ups_load')),
            'ups_realpower': _num(readings.get('ups_realpower')),
            'realpower_nominal': _num(readings.get('ups_realpower_nominal')),
            'input_voltage': _num(readings.get('input_voltage')),
            'output_voltage': _num(readings.get('output_voltage')),
            'battery_temperature': _num(readings.get('battery_temperature')),
        }
        unit.update(_stale_info(tid))
        if offline:
            for key in ('battery_charge', 'battery_runtime', 'ups_load', 'ups_realpower', 'input_voltage', 'output_voltage'):
                unit[key] = None
        unit_alerts = evaluate_alerts(unit, readings)
        unit['state'] = unit_state(unit_alerts, unit)
        unit['alerts'] = unit_alerts
        units.append(unit)
        for alert in unit_alerts:
            alerts.append({**alert, 'target_id': tid, 'target_name': unit['name']})

    alerts.sort(key=lambda item: (SEVERITY_ORDER.get(item['severity'], 9), str(item.get('target_name') or '')))
    reporting = [u for u in units if not u['offline']]
    runtimes = [u['battery_runtime'] for u in reporting if u['battery_runtime'] is not None]
    power = [u['ups_realpower'] for u in reporting if u['ups_realpower'] is not None]
    capacity = [u['realpower_nominal'] for u in reporting if u['realpower_nominal']]
    totals = {
        'units': len(units),
        'ok': sum(1 for u in units if u['state'] == 'ok'),
        'warning': sum(1 for u in units if u['state'] == 'warning'),
        'alarm': sum(1 for u in units if u['state'] == 'alarm'),
        'offline': sum(1 for u in units if u['state'] == 'offline'),
        'on_battery': sum(1 for u in reporting if 'OB' in str(u['status'] or '').upper().split()),
        'alarms': sum(1 for a in alerts if a['severity'] == 'alarm'),
        'warnings': sum(1 for a in alerts if a['severity'] == 'warning'),
        'total_power_w': round(sum(power), 1) if power else None,
        'total_capacity_w': round(sum(capacity), 1) if capacity else None,
        'lowest_runtime_s': min(runtimes) if runtimes else None,
    }
    try:
        profile = get_monitoring_profile()
    except Exception:
        profile = 'single'
    return {
        'generated_at': now.isoformat(),
        'monitoring_profile': profile,
        'totals': totals,
        'alerts': alerts,
        'units': units,
        'events': _recent_events(),
    }
