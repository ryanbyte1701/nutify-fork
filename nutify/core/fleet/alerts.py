"""Turn one UPS's latest readings into warnings and alarms.

Pure functions (no DB, no Flask) so the rules are easy to test and reuse.
Severity: 'alarm' needs attention now, 'warning' soon, 'info' is notable.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

SEVERITY_ORDER = {'alarm': 0, 'warning': 1, 'info': 2}

# NUT ups.status flags -> (severity, code, message)
STATUS_FLAGS = {
    'OFF': ('alarm', 'output_off', 'UPS output is off'),
    'FSD': ('alarm', 'forced_shutdown', 'Forced shutdown in progress'),
    'LB': ('alarm', 'low_battery', 'Battery low'),
    'OVER': ('alarm', 'overload', 'UPS overloaded'),
    'OB': ('warning', 'on_battery', 'Running on battery'),
    'RB': ('warning', 'replace_battery', 'Battery needs replacement'),
    'BYPASS': ('warning', 'bypass', 'On bypass (load not protected)'),
    'HB': ('warning', 'high_battery', 'Battery voltage high'),
    'DISCHRG': ('info', 'discharging', 'Battery discharging'),
    'CAL': ('info', 'calibrating', 'Runtime calibration running'),
    'TRIM': ('info', 'trim', 'Trimming high input voltage'),
    'BOOST': ('info', 'boost', 'Boosting low input voltage'),
}


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # drop NaN


def readings_from_snapshot(latest: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Flatten a stored snapshot (columns + data_json) into underscore keys."""
    if not latest:
        return {}
    merged: Dict[str, Any] = {}
    raw = latest.get('data_json')
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                merged.update(parsed)
        except ValueError:
            pass
    for key, value in latest.items():
        if key != 'data_json' and value is not None:
            merged.setdefault(key, value)
    return merged


def status_flags(status: Any) -> List[str]:
    return [flag for flag in str(status or '').upper().replace(',', ' ').split() if flag]


def evaluate_alerts(unit: Dict[str, Any], readings: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Alerts for one UPS. ``unit`` carries reachability (offline/stale/age)."""
    alerts: List[Dict[str, Any]] = []

    def add(severity: str, code: str, message: str, detail: str = '') -> None:
        alerts.append({'severity': severity, 'code': code, 'message': message, 'detail': detail})

    if unit.get('offline'):
        add('alarm', 'offline', 'Not reachable', str(unit.get('offline_reason') or ''))
        return alerts
    if unit.get('stale'):
        seconds = unit.get('stale_seconds')
        add('alarm', 'stale', 'Data stale',
            f'No fresh data for {int(seconds)} s' if isinstance(seconds, (int, float)) else 'The NUT server reports stale data')
    elif unit.get('age_seconds') is not None and unit['age_seconds'] > unit.get('max_age_seconds', 300):
        add('warning', 'not_updating', 'Not updating', f'Last reading {int(unit["age_seconds"])} s ago')

    flags = status_flags(readings.get('ups_status') or unit.get('status'))
    for flag in flags:
        if flag in STATUS_FLAGS:
            severity, code, message = STATUS_FLAGS[flag]
            if flag == 'OB' and 'LB' in flags:
                continue  # LB already says it
            add(severity, code, message)

    alarm_text = str(readings.get('ups_alarm') or '').strip()
    if alarm_text and alarm_text.upper() not in {'0', 'NONE', 'NO ALARM', 'OL'}:
        add('alarm', 'ups_alarm', 'UPS alarm', alarm_text[:200])
    elif 'ALARM' in flags:
        add('alarm', 'ups_alarm', 'UPS alarm', 'The UPS reports an alarm (see ups.alarm)')

    charge = _num(readings.get('battery_charge'))
    charge_low = _num(readings.get('battery_charge_low'))
    charge_warning = _num(readings.get('battery_charge_warning'))
    if charge is not None and 'LB' not in flags:
        if charge_low is not None and 0 < charge_low < 100 and charge <= charge_low:
            add('alarm', 'charge_low', 'Battery charge low', f'{charge:.0f}% (low at {charge_low:.0f}%)')
        elif charge_warning is not None and 0 < charge_warning < 100 and charge <= charge_warning:
            add('warning', 'charge_warning', 'Battery charge below warning level', f'{charge:.0f}% (warning at {charge_warning:.0f}%)')

    runtime = _num(readings.get('battery_runtime'))
    runtime_low = _num(readings.get('battery_runtime_low'))
    if runtime is not None and runtime_low is not None and runtime_low > 0 and runtime <= runtime_low and 'LB' not in flags:
        add('alarm', 'runtime_low', 'Runtime low', f'{runtime / 60:.1f} min left')

    load = _num(readings.get('ups_load'))
    if load is not None and 'OVER' not in flags:
        if load >= 95:
            add('alarm', 'load_critical', 'Load critical', f'{load:.0f}%')
        elif load >= 80:
            add('warning', 'load_high', 'Load high', f'{load:.0f}%')

    temperature = _num(readings.get('battery_temperature') or readings.get('ups_temperature'))
    if temperature is not None:
        if temperature >= 50:
            add('alarm', 'temperature', 'Temperature critical', f'{temperature:.0f} °C')
        elif temperature >= 40:
            add('warning', 'temperature', 'Temperature high', f'{temperature:.0f} °C')

    voltage = _num(readings.get('input_voltage'))
    low = _num(readings.get('input_transfer_low'))
    high = _num(readings.get('input_transfer_high'))
    if voltage is not None and voltage > 0 and 'OB' not in flags:
        if low is not None and voltage < low:
            add('warning', 'input_low', 'Input voltage low', f'{voltage:.0f} V (transfer at {low:.0f} V)')
        elif high is not None and voltage > high:
            add('warning', 'input_high', 'Input voltage high', f'{voltage:.0f} V (transfer at {high:.0f} V)')

    test_result = str(readings.get('ups_test_result') or '').lower()
    if test_result and any(word in test_result for word in ('fail', 'error', 'warning')):
        add('warning', 'self_test', 'Self-test problem', str(readings.get('ups_test_result'))[:200])

    alerts.sort(key=lambda item: SEVERITY_ORDER.get(item['severity'], 9))
    return alerts


def unit_state(alerts: List[Dict[str, Any]], unit: Dict[str, Any]) -> str:
    """Overall card state: offline | alarm | warning | ok."""
    if unit.get('offline'):
        return 'offline'
    if any(alert['severity'] == 'alarm' for alert in alerts):
        return 'alarm'
    if any(alert['severity'] == 'warning' for alert in alerts):
        return 'warning'
    return 'ok'


def age_seconds(timestamp: Any, now: Optional[datetime] = None) -> Optional[float]:
    if not timestamp:
        return None
    now = now or datetime.now(timezone.utc)
    try:
        if isinstance(timestamp, datetime):
            moment = timestamp
        else:
            moment = datetime.fromisoformat(str(timestamp).replace('Z', '+00:00'))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)  # stored timestamps are naive UTC
    return max(0.0, (now - moment).total_seconds())
