"""Time-of-use and seasonal electricity rates (upstream #202).

Pure helpers with no Flask or database dependency so they can be unit tested
in isolation. A *schedule* is a list of rules::

    {
        "name": "Peak",
        "price_per_kwh": 0.31,
        "days_of_week": [0, 1, 2, 3, 4],   # 0 = Monday ... 6 = Sunday
        "start_time": "17:00",
        "end_time": "21:00",               # may wrap past midnight; "24:00" allowed
        "months": [6, 7, 8],               # optional, empty = every month
        "priority": 10,
    }

Matching happens on the target's LOCAL wall-clock time. A window that wraps
past midnight belongs to the day (and month) on which it starts, so a
Monday 22:00-06:00 rule also covers Tuesday 00:00-06:00. When start equals
end the rule covers the whole day. The highest priority matching rule wins;
ties go to the rule listed first. Without a match the flat price applies.
"""

from __future__ import annotations

import math
import re
from functools import lru_cache
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

MAX_RULES = 24
MAX_NAME_LENGTH = 40
MAX_PRICE = 1_000_000.0
PRICE_DECIMALS = 6
MIN_PRIORITY = -1000
MAX_PRIORITY = 1000

DAY_NAMES = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
ALL_DAYS = tuple(range(7))
_TIME_RE = re.compile(r'^(\d{1,2}):(\d{2})$')


class RateValidationError(ValueError):
    """Raised when a submitted rate schedule is invalid."""

    def __init__(self, errors: List[str]):
        super().__init__('; '.join(errors))
        self.errors = list(errors)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _parse_price(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = value.strip().replace(',', '.')
        if not value:
            return None
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(price) or price < 0 or price > MAX_PRICE:
        return None
    scaled = price * (10 ** PRICE_DECIMALS)
    if abs(scaled - round(scaled)) > 1e-6 * max(1.0, abs(scaled)):
        return None
    return round(price, PRICE_DECIMALS)


def parse_hhmm(value: Any, *, allow_24: bool = False) -> Optional[int]:
    """Return minutes since midnight for an ``HH:MM`` string, or None."""
    if not isinstance(value, str):
        return None
    match = _TIME_RE.match(value.strip())
    if not match:
        return None
    hours, minutes = int(match.group(1)), int(match.group(2))
    if minutes > 59:
        return None
    if hours == 24 and minutes == 0 and allow_24:
        return 1440
    if hours > 23:
        return None
    return hours * 60 + minutes


def format_hhmm(minutes: int) -> str:
    minutes = int(minutes)
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def _parse_days(value: Any) -> Optional[List[int]]:
    if value is None:
        return list(ALL_DAYS)
    if not isinstance(value, (list, tuple)):
        return None
    days = set()
    for item in value:
        if isinstance(item, bool):
            return None
        if isinstance(item, int) and 0 <= item <= 6:
            days.add(item)
        elif isinstance(item, str) and item.strip().lower()[:3] in DAY_NAMES:
            days.add(DAY_NAMES.index(item.strip().lower()[:3]))
        else:
            return None
    return sorted(days)


def _parse_months(value: Any) -> Optional[List[int]]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        return None
    months = set()
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or not 1 <= item <= 12:
            return None
        months.add(item)
    if len(months) == 12:
        return []  # every month, store canonical empty list
    return sorted(months)


def validate_rate_rules(payload: Any) -> List[Dict[str, Any]]:
    """Validate and normalize a rate schedule. Raises RateValidationError."""
    if isinstance(payload, dict):
        payload = payload.get('rules')
    if payload is None:
        payload = []
    if not isinstance(payload, list):
        raise RateValidationError(['rules must be a list'])
    if len(payload) > MAX_RULES:
        raise RateValidationError([f'at most {MAX_RULES} rules are allowed'])

    errors: List[str] = []
    normalized: List[Dict[str, Any]] = []
    for index, raw in enumerate(payload):
        label = f'rule {index + 1}'
        if not isinstance(raw, dict):
            errors.append(f'{label}: must be an object')
            continue

        name = raw.get('name')
        name = str(name).strip() if name is not None else ''
        if not name:
            name = f'Rate {index + 1}'
        if len(name) > MAX_NAME_LENGTH or any(ord(ch) < 32 for ch in name):
            errors.append(f'{label}: name must be at most {MAX_NAME_LENGTH} printable characters')

        price = _parse_price(raw.get('price_per_kwh'))
        if price is None:
            errors.append(
                f'{label}: price_per_kwh must be a finite number >= 0 with at most {PRICE_DECIMALS} decimals'
            )

        start = parse_hhmm(raw.get('start_time'))
        end = parse_hhmm(raw.get('end_time'), allow_24=True)
        if start is None:
            errors.append(f'{label}: start_time must be HH:MM (00:00-23:59)')
        if end is None:
            errors.append(f'{label}: end_time must be HH:MM (00:00-24:00)')

        days = _parse_days(raw.get('days_of_week'))
        if days is None:
            errors.append(f'{label}: days_of_week must be a list of 0-6 (Mon-Sun)')
        elif not days:
            errors.append(f'{label}: select at least one day')

        months = _parse_months(raw.get('months'))
        if months is None:
            errors.append(f'{label}: months must be a list of 1-12')

        priority = raw.get('priority', 0)
        if priority in (None, ''):
            priority = 0
        if isinstance(priority, bool) or not isinstance(priority, int):
            if isinstance(priority, float) and priority.is_integer():
                priority = int(priority)
            else:
                errors.append(f'{label}: priority must be an integer')
                priority = 0
        if not MIN_PRIORITY <= priority <= MAX_PRIORITY:
            errors.append(f'{label}: priority must be between {MIN_PRIORITY} and {MAX_PRIORITY}')

        if errors and errors[-1].startswith(label):
            continue
        normalized.append({
            'name': name,
            'price_per_kwh': price,
            'days_of_week': days,
            'start_time': format_hhmm(start),
            'end_time': '24:00' if end == 1440 else format_hhmm(end),
            'months': months,
            'priority': int(priority),
        })

    if errors:
        raise RateValidationError(errors)
    return normalized


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

@lru_cache(maxsize=256)
def _bounds_cached(start_text: Any, end_text: Any) -> Tuple[int, int]:
    start = parse_hhmm(start_text) or 0
    end = parse_hhmm(end_text, allow_24=True)
    if end is None:
        end = start
    return start, end


def _rule_bounds(rule: Dict[str, Any]) -> Tuple[int, int]:
    start_text, end_text = rule.get('start_time'), rule.get('end_time')
    if not isinstance(start_text, str) or not isinstance(end_text, str):
        return _bounds_cached(None, None)
    return _bounds_cached(start_text, end_text)


def _day_allowed(rule: Dict[str, Any], weekday: int, month: int) -> bool:
    days = rule.get('days_of_week')
    if days is not None and weekday not in days:
        return False
    months = rule.get('months') or []
    return not months or month in months


def rule_matches(rule: Dict[str, Any], local_dt: datetime) -> bool:
    """Return True if the rule applies at the given local wall-clock time."""
    start, end = _rule_bounds(rule)
    minute = local_dt.hour * 60 + local_dt.minute
    weekday, month = local_dt.weekday(), local_dt.month
    if start == end or (start == 0 and end == 1440):
        return _day_allowed(rule, weekday, month)
    if start < end:
        return start <= minute < end and _day_allowed(rule, weekday, month)
    # Wraps past midnight: evening part belongs to today, morning part to yesterday.
    if minute >= start:
        return _day_allowed(rule, weekday, month)
    if minute < end:
        yesterday = local_dt.date() - timedelta(days=1)
        return _day_allowed(rule, yesterday.weekday(), yesterday.month)
    return False


def match_rule(rules: Sequence[Dict[str, Any]], local_dt: datetime) -> Optional[Tuple[int, Dict[str, Any]]]:
    """Return (index, rule) of the winning rule at local_dt or None."""
    best: Optional[Tuple[int, Dict[str, Any]]] = None
    for index, rule in enumerate(rules or ()):
        if not rule_matches(rule, local_dt):
            continue
        if best is None or int(rule.get('priority', 0)) > int(best[1].get('priority', 0)):
            best = (index, rule)
    return best


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def resolve_rate(
    rules: Sequence[Dict[str, Any]],
    when: datetime,
    tz,
    flat_price: float,
) -> Dict[str, Any]:
    """Resolve the active rate at an instant (naive datetimes are UTC)."""
    local_dt = _to_utc(when).astimezone(tz)
    found = match_rule(rules, local_dt)
    if found is None:
        return {
            'name': 'Standard',
            'price_per_kwh': float(flat_price),
            'source': 'flat',
            'rule_index': None,
        }
    index, rule = found
    return {
        'name': rule.get('name') or f'Rate {index + 1}',
        'price_per_kwh': float(rule.get('price_per_kwh') or 0.0),
        'source': 'rule',
        'rule_index': index,
    }


def price_at(rules: Sequence[Dict[str, Any]], when: datetime, tz, flat_price: float) -> float:
    return resolve_rate(rules, when, tz, flat_price)['price_per_kwh']


def _boundary_minutes(rules: Iterable[Dict[str, Any]]) -> List[int]:
    marks = {0}
    for rule in rules:
        start, end = _rule_bounds(rule)
        marks.add(start % 1440)
        marks.add(end % 1440)
    return sorted(marks)


def _utc_offset(instant: datetime, tz) -> Optional[timedelta]:
    return instant.astimezone(tz).utcoffset()


def _find_offset_change(lo: datetime, hi: datetime, tz) -> datetime:
    """Return the first instant in (lo, hi] whose UTC offset differs from lo's (1 s precision)."""
    base = _utc_offset(lo, tz)
    lo_s, hi_s = 0, int(math.ceil((hi - lo).total_seconds()))
    while hi_s - lo_s > 1:
        mid = (lo_s + hi_s) // 2
        if _utc_offset(lo + timedelta(seconds=mid), tz) == base:
            lo_s = mid
        else:
            hi_s = mid
    return lo + timedelta(seconds=hi_s)


def iter_rate_segments(
    rules: Sequence[Dict[str, Any]],
    start: datetime,
    end: datetime,
    tz,
    flat_price: float,
):
    """Yield (segment_start_utc, segment_end_utc, rate dict) covering [start, end).

    Segments break on every rule boundary, local midnight and UTC offset
    change, so the price is constant inside each one (DST safe).
    """
    cursor = _to_utc(start)
    end_utc = _to_utc(end)
    if not rules:
        if end_utc > cursor:
            yield cursor, end_utc, resolve_rate((), cursor, tz, flat_price)
        return
    marks = _boundary_minutes(rules)
    guard = 0
    while cursor < end_utc and guard < 100_000:
        guard += 1
        local = cursor.astimezone(tz)
        second_of_day = local.hour * 3600 + local.minute * 60 + local.second + local.microsecond / 1e6
        next_mark = next((m for m in marks if m * 60 > second_of_day), 1440)
        candidate = cursor + timedelta(seconds=next_mark * 60 - second_of_day)
        if candidate <= cursor:
            candidate = cursor + timedelta(minutes=1)
        if _utc_offset(candidate, tz) != _utc_offset(cursor, tz):
            candidate = _find_offset_change(cursor, candidate, tz)
        segment_end = min(candidate, end_utc)
        yield cursor, segment_end, resolve_rate(rules, cursor, tz, flat_price)
        cursor = segment_end


def average_price(
    rules: Sequence[Dict[str, Any]],
    start: datetime,
    end: datetime,
    tz,
    flat_price: float,
) -> float:
    """Time-weighted average price over [start, end) (price at start if empty)."""
    if not rules:
        return float(flat_price)
    start_utc, end_utc = _to_utc(start), _to_utc(end)
    total = (end_utc - start_utc).total_seconds()
    if total <= 0:
        return price_at(rules, start_utc, tz, flat_price)
    weighted = 0.0
    for seg_start, seg_end, rate in iter_rate_segments(rules, start_utc, end_utc, tz, flat_price):
        weighted += rate['price_per_kwh'] * (seg_end - seg_start).total_seconds()
    return weighted / total


def day_timeline(rules: Sequence[Dict[str, Any]], day, tz, flat_price: float) -> List[Dict[str, Any]]:
    """Return merged rate segments for one local calendar day (for previews)."""
    naive_start = datetime(day.year, day.month, day.day)
    naive_end = naive_start + timedelta(days=1)
    if hasattr(tz, 'localize'):
        start_local, end_local = tz.localize(naive_start), tz.localize(naive_end)
    else:
        start_local, end_local = naive_start.replace(tzinfo=tz), naive_end.replace(tzinfo=tz)
    segments: List[Dict[str, Any]] = []
    for seg_start, seg_end, rate in iter_rate_segments(rules, start_local, end_local, tz, flat_price):
        if segments and segments[-1]['name'] == rate['name'] and segments[-1]['price_per_kwh'] == rate['price_per_kwh']:
            segments[-1]['end_utc'] = seg_end.isoformat()
            continue
        segments.append({
            'name': rate['name'],
            'price_per_kwh': rate['price_per_kwh'],
            'source': rate['source'],
            'start_utc': seg_start.isoformat(),
            'end_utc': seg_end.isoformat(),
        })
    return segments


def next_rate_change(
    rules: Sequence[Dict[str, Any]],
    when: datetime,
    tz,
    flat_price: float,
    horizon: timedelta = timedelta(days=8),
) -> Optional[datetime]:
    """Return the next instant the effective rate changes, within horizon."""
    if not rules:
        return None
    current = resolve_rate(rules, when, tz, flat_price)
    for _, seg_end, _ in iter_rate_segments(rules, when, _to_utc(when) + horizon, tz, flat_price):
        nxt = resolve_rate(rules, seg_end, tz, flat_price)
        if nxt['name'] != current['name'] or nxt['price_per_kwh'] != current['price_per_kwh']:
            return seg_end
    return None
