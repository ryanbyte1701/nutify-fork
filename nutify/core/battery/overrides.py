"""User-defined battery information per UPS target (#184).

NUT's ``battery.type``, ``battery.date`` (install/last change) and
``battery.mfr.date`` are often missing or wrong (e.g. a manufacturing date
reset by firmware, #215). Users can store their own values per target; the
Battery page shows them ("set by you") and falls back to the NUT values.
Battery age is computed from the install date (user value first, then NUT's
``battery.date``).

Stored in ``ups_battery_overrides`` (created on demand, keyed by target id,
0 for the single-UPS legacy scope).
"""

from __future__ import annotations

from datetime import date, datetime
import re
import time
from typing import Any, Dict, Optional, Tuple

TABLE = 'ups_battery_overrides'
MAX_TYPE_LENGTH = 64
FIELDS = ('battery_type', 'install_date', 'mfr_date')
# NUT variable feeding each field when the user did not set it.
NUT_FALLBACK = {
    'battery_type': 'battery_type',
    'install_date': 'battery_date',
    'mfr_date': 'battery_mfr_date',
}
_TYPE_RE = re.compile(r"^[\w .,+/()#%-]*$", re.UNICODE)


def target_key_for(target_id) -> int:
    try:
        parsed = int(target_id)
    except (TypeError, ValueError):
        return 0
    return parsed if parsed > 0 else 0


def parse_battery_date(value) -> Optional[date]:
    """Parse the date formats seen in NUT battery variables and user input.

    Accepts YYYY-MM-DD, YYYY/MM/DD, YYYY.MM.DD, MM/DD/YY(YY) (APC firmware),
    DD.MM.YYYY and YYYYMMDD. Returns None for empty or unparseable values
    (including placeholders such as "0000/00/00" or "N/A").
    """
    raw = str(value or '').strip()
    if not raw:
        return None
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d', '%m/%d/%Y', '%m/%d/%y', '%d.%m.%Y', '%Y%m%d'):
        try:
            parsed = datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
        if parsed.year < 1980:
            return None
        return parsed
    return None


def compute_battery_age(start: Optional[date], today: date) -> Optional[Dict[str, Any]]:
    """Whole years and months between ``start`` and ``today`` (None if in the future)."""
    if start is None or start > today:
        return None
    months = (today.year - start.year) * 12 + (today.month - start.month)
    if today.day < start.day:
        months -= 1
    months = max(0, months)
    years, rem_months = divmod(months, 12)
    parts = []
    if years:
        parts.append(f"{years} year{'s' if years != 1 else ''}")
    if rem_months or not years:
        parts.append(f"{rem_months} month{'s' if rem_months != 1 else ''}")
    return {
        'years': years,
        'months': rem_months,
        'total_months': months,
        'text': ' '.join(parts),
        'since': start.isoformat(),
    }


def validate_override_payload(data: Dict[str, Any], today: Optional[date] = None) -> Tuple[Dict[str, Optional[str]], Dict[str, str]]:
    """Return (clean values, errors). Empty strings clear a field (None)."""
    today = today or date.today()
    clean: Dict[str, Optional[str]] = {}
    errors: Dict[str, str] = {}
    payload = data if isinstance(data, dict) else {}

    if 'battery_type' in payload:
        value = str(payload.get('battery_type') or '').strip()
        if len(value) > MAX_TYPE_LENGTH:
            errors['battery_type'] = f"At most {MAX_TYPE_LENGTH} characters"
        elif not _TYPE_RE.match(value):
            errors['battery_type'] = 'Only letters, numbers, spaces and . , + / ( ) # % - are allowed'
        else:
            clean['battery_type'] = value or None

    for field in ('install_date', 'mfr_date'):
        if field not in payload:
            continue
        value = str(payload.get(field) or '').strip()
        if not value:
            clean[field] = None
            continue
        parsed = parse_battery_date(value)
        if parsed is None:
            errors[field] = 'Use the YYYY-MM-DD format'
        elif parsed > today:
            errors[field] = 'Date cannot be in the future'
        else:
            clean[field] = parsed.isoformat()

    if not errors and clean.get('install_date') and clean.get('mfr_date'):
        if clean['mfr_date'] > clean['install_date']:
            errors['mfr_date'] = 'Manufacture date is after the install date'
    return clean, errors


def resolve_battery_info(nut_values: Optional[Dict[str, Any]], override: Optional[Dict[str, Any]],
                         today: date) -> Dict[str, Any]:
    """Merge user overrides with NUT values; each field reports its source."""
    nut = nut_values or {}
    user = override or {}
    fields: Dict[str, Dict[str, Any]] = {}
    for field in FIELDS:
        user_value = str(user.get(field) or '').strip()
        nut_value = str(nut.get(NUT_FALLBACK[field]) or '').strip()
        if user_value:
            fields[field] = {'value': user_value, 'source': 'user', 'nut_value': nut_value or None}
        elif nut_value:
            fields[field] = {'value': nut_value, 'source': 'nut', 'nut_value': nut_value}
        else:
            fields[field] = {'value': None, 'source': None, 'nut_value': None}

    install = fields['install_date']
    age = compute_battery_age(parse_battery_date(install['value']), today) if install['value'] else None
    if age is not None:
        age['source'] = install['source']
    return {'fields': fields, 'age': age}


# -- Storage -------------------------------------------------------------------

def _engine():
    from core.db.ups import db

    return db.engine


def ensure_table(engine=None) -> None:
    from sqlalchemy import text

    engine = engine or _engine()
    with engine.begin() as conn:
        conn.execute(text(
            f"CREATE TABLE IF NOT EXISTS {TABLE} ("
            "target_key INTEGER PRIMARY KEY, "
            "battery_type VARCHAR(64), "
            "install_date VARCHAR(10), "
            "mfr_date VARCHAR(10), "
            "updated_at REAL)"
        ))


def get_override(target_id, engine=None) -> Dict[str, Any]:
    from sqlalchemy import text

    engine = engine or _engine()
    ensure_table(engine)
    with engine.connect() as conn:
        row = conn.execute(text(
            f"SELECT battery_type, install_date, mfr_date, updated_at FROM {TABLE} WHERE target_key = :key"
        ), {'key': target_key_for(target_id)}).fetchone()
    if row is None:
        return {}
    result = {field: row[index] for index, field in enumerate(FIELDS) if row[index]}
    if result and row[3]:
        result['updated_at'] = float(row[3])
    return result


def save_override(target_id, values: Dict[str, Optional[str]], engine=None) -> Dict[str, Any]:
    """Merge validated values into the stored override (None clears a field)."""
    from sqlalchemy import text

    engine = engine or _engine()
    current = {field: value for field, value in get_override(target_id, engine).items() if field in FIELDS}
    for field in FIELDS:
        if field in values:
            current[field] = values[field]
    key = target_key_for(target_id)
    with engine.begin() as conn:
        if not any(current.get(field) for field in FIELDS):
            conn.execute(text(f"DELETE FROM {TABLE} WHERE target_key = :key"), {'key': key})
            return {}
        conn.execute(text(
            f"INSERT INTO {TABLE} (target_key, battery_type, install_date, mfr_date, updated_at) "
            "VALUES (:key, :battery_type, :install_date, :mfr_date, :updated_at) "
            "ON CONFLICT(target_key) DO UPDATE SET battery_type = excluded.battery_type, "
            "install_date = excluded.install_date, mfr_date = excluded.mfr_date, "
            "updated_at = excluded.updated_at"
        ), {
            'key': key,
            'battery_type': current.get('battery_type'),
            'install_date': current.get('install_date'),
            'mfr_date': current.get('mfr_date'),
            'updated_at': time.time(),
        })
    return get_override(target_id, engine)
