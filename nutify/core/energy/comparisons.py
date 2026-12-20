"""Period comparisons for the Energy page (upstream #183).

Today vs yesterday, this week vs last week, this month vs last month and
this year vs last year, plus the last 12 months and last 30 days, computed
from the hourly Multi-NUT rollups (``ups_monitor_rollups``) of one target.

Costs use the time-of-use schedule (``core.energy.rates``). A period with no
samples reports ``None`` (shown as "no data") instead of 0.

The math is dependency injected (power/energy/cost callables) so it can be
tested against a synthetic SQLite database without the Flask app.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import Column, DateTime, Float, Integer, MetaData, String, Table, select

from .rates import average_price

ROLLUP_TABLE = 'ups_monitor_rollups'
ENERGY_METRICS = ('ups_realpower', 'ups_power', 'ups_load', 'ups_realpower_nominal')

_metadata = MetaData()
rollup_table = Table(
    ROLLUP_TABLE,
    _metadata,
    Column('id', Integer, primary_key=True),
    Column('target_id', Integer, nullable=False),
    Column('granularity', String(10), nullable=False),
    Column('bucket_start_utc', DateTime(timezone=True), nullable=False),
    Column('bucket_end_utc', DateTime(timezone=True), nullable=False),
    Column('sample_count', Integer, nullable=False, default=0),
    *(Column(name, Float, nullable=True) for name in ENERGY_METRICS),
)

PowerFn = Callable[[Dict[str, Any]], float]
EnergyFn = Callable[[float, float], float]
CostFn = Callable[[float, float], float]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def load_hour_rollups(connection, target_id: int, start_utc: datetime, end_utc: datetime) -> List[Dict[str, Any]]:
    """Load hourly rollup rows of a target in [start_utc, end_utc)."""
    stmt = (
        select(rollup_table)
        .where(rollup_table.c.target_id == int(target_id))
        .where(rollup_table.c.granularity == 'hour')
        .where(rollup_table.c.bucket_start_utc >= _as_utc(start_utc))
        .where(rollup_table.c.bucket_start_utc < _as_utc(end_utc))
        .order_by(rollup_table.c.bucket_start_utc.asc())
    )
    rows: List[Dict[str, Any]] = []
    for record in connection.execute(stmt):
        mapping = dict(record._mapping)
        ts = mapping.get('bucket_start_utc')
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts)
        if not isinstance(ts, datetime):
            continue
        payload = {name: mapping.get(name) for name in ENERGY_METRICS}
        payload['_timestamp'] = _as_utc(ts)
        payload['_sample_count'] = int(mapping.get('sample_count') or 0)
        rows.append(payload)
    return rows


def _localize(tz, naive: datetime) -> datetime:
    if hasattr(tz, 'localize'):
        try:
            return tz.localize(naive, is_dst=None)
        except Exception:
            return tz.localize(naive)
    return naive.replace(tzinfo=tz)


def _local_midnight(tz, day: date) -> datetime:
    return _localize(tz, datetime(day.year, day.month, day.day))


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + (day.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def period_windows(now_utc: datetime, tz) -> Dict[str, Dict[str, datetime]]:
    """Return local calendar windows (as aware datetimes) for each comparison."""
    now_local = _as_utc(now_utc).astimezone(tz)
    today = now_local.date()
    starts = {
        'day': (today, today - timedelta(days=1)),
        'week': (today - timedelta(days=today.weekday()), today - timedelta(days=today.weekday() + 7)),
        'month': (today.replace(day=1), _add_months(today.replace(day=1), -1)),
        'year': (date(today.year, 1, 1), date(today.year - 1, 1, 1)),
    }
    windows: Dict[str, Dict[str, datetime]] = {}
    now_aware = _as_utc(now_utc)
    for key, (current_day, previous_day) in starts.items():
        current_start = _local_midnight(tz, current_day)
        previous_start = _local_midnight(tz, previous_day)
        elapsed = now_aware - current_start
        previous_to_date_end = min(previous_start + elapsed, current_start)
        windows[key] = {
            'current_start': current_start,
            'current_end': now_aware,
            'previous_start': previous_start,
            'previous_end': current_start,
            'previous_to_date_end': previous_to_date_end,
        }
    return windows


class _Accumulator:
    __slots__ = ('energy_wh', 'cost', 'samples')

    def __init__(self):
        self.energy_wh = 0.0
        self.cost = 0.0
        self.samples = 0.0

    def as_dict(self, start: datetime, end: datetime) -> Dict[str, Any]:
        has_data = self.samples > 0
        return {
            'start_utc': start.astimezone(timezone.utc).isoformat(),
            'end_utc': end.astimezone(timezone.utc).isoformat(),
            'energy_kwh': round(self.energy_wh / 1000.0, 4) if has_data else None,
            'cost': round(self.cost, 4) if has_data else None,
            'samples': int(round(self.samples)),
        }


def _change_pct(current: Optional[float], previous: Optional[float]) -> Optional[float]:
    if current is None or previous is None or previous <= 0:
        return None
    return round((current - previous) / previous * 100.0, 1)


def _priced_intervals(rows, *, rules, tz, flat_price, power_fn, energy_fn, cost_fn):
    """Yield (start_utc, end_utc, energy_wh, cost, samples) per hourly row."""
    for row in rows:
        ts = row.get('_timestamp')
        samples = max(0, int(row.get('_sample_count') or 0))
        if not isinstance(ts, datetime) or samples <= 0:
            continue
        start = _as_utc(ts)
        duration_h = min(1.0, samples / 60.0)
        end = start + timedelta(hours=duration_h)
        power = max(0.0, float(power_fn(row) or 0.0))
        energy_wh = max(0.0, float(energy_fn(power, duration_h) or 0.0))
        price = average_price(rules, start, end, tz, flat_price)
        cost = max(0.0, float(cost_fn(energy_wh, price) or 0.0))
        yield start, end, energy_wh, cost, samples


def _overlap_fraction(start: datetime, end: datetime, window_start: datetime, window_end: datetime) -> float:
    total = (end - start).total_seconds()
    if total <= 0:
        return 1.0 if window_start <= start < window_end else 0.0
    overlap = (min(end, window_end) - max(start, window_start)).total_seconds()
    return max(0.0, min(1.0, overlap / total))


def compute_comparisons(
    rows: Iterable[Dict[str, Any]],
    *,
    now_utc: datetime,
    tz,
    rules: Sequence[Dict[str, Any]],
    flat_price: float,
    power_fn: PowerFn,
    energy_fn: EnergyFn,
    cost_fn: CostFn,
) -> Dict[str, Any]:
    """Aggregate hourly rows into comparison periods and history buckets."""
    now_aware = _as_utc(now_utc)
    now_local = now_aware.astimezone(tz)
    windows = period_windows(now_aware, tz)

    targets: List[Tuple[Tuple[str, str], datetime, datetime]] = []
    for key, window in windows.items():
        targets.append(((key, 'current'), window['current_start'], window['current_end']))
        targets.append(((key, 'previous'), window['previous_start'], window['previous_end']))
        targets.append(((key, 'previous_to_date'), window['previous_start'], window['previous_to_date_end']))

    month_start = now_local.date().replace(day=1)
    month_keys = [_add_months(month_start, offset) for offset in range(-11, 1)]
    for index, first in enumerate(month_keys):
        end = _local_midnight(tz, month_keys[index + 1]) if index + 1 < len(month_keys) else now_aware
        targets.append((('monthly', first.strftime('%Y-%m')), _local_midnight(tz, first), end))

    day_keys = [now_local.date() - timedelta(days=offset) for offset in range(29, -1, -1)]
    for index, day in enumerate(day_keys):
        end = _local_midnight(tz, day_keys[index + 1]) if index + 1 < len(day_keys) else now_aware
        targets.append((('daily', day.isoformat()), _local_midnight(tz, day), end))

    acc: Dict[Tuple[str, str], _Accumulator] = {key: _Accumulator() for key, _, _ in targets}
    spans = {key: (start, end) for key, start, end in targets}

    for start, end, energy_wh, cost, samples in _priced_intervals(
        rows, rules=rules, tz=tz, flat_price=flat_price,
        power_fn=power_fn, energy_fn=energy_fn, cost_fn=cost_fn,
    ):
        for key, (window_start, window_end) in spans.items():
            if end <= window_start or start >= window_end:
                continue
            fraction = _overlap_fraction(start, end, window_start, window_end)
            if fraction <= 0:
                continue
            bucket = acc[key]
            bucket.energy_wh += energy_wh * fraction
            bucket.cost += cost * fraction
            bucket.samples += samples * fraction

    labels = {
        'day': ('Today', 'Yesterday'),
        'week': ('This week', 'Last week'),
        'month': ('This month', 'Last month'),
        'year': ('This year', 'Last year'),
    }
    periods: Dict[str, Any] = {}
    for key, window in windows.items():
        current = acc[(key, 'current')].as_dict(window['current_start'], window['current_end'])
        previous = acc[(key, 'previous')].as_dict(window['previous_start'], window['previous_end'])
        to_date = acc[(key, 'previous_to_date')].as_dict(window['previous_start'], window['previous_to_date_end'])
        periods[key] = {
            'label': labels[key][0],
            'previous_label': labels[key][1],
            'current': current,
            'previous': previous,
            'previous_to_date': to_date,
            'change_pct': {
                'energy': _change_pct(current['energy_kwh'], to_date['energy_kwh']),
                'cost': _change_pct(current['cost'], to_date['cost']),
            },
        }

    monthly = []
    for first in month_keys:
        key = ('monthly', first.strftime('%Y-%m'))
        entry = acc[key].as_dict(*spans[key])
        entry.update({'key': key[1], 'label': first.strftime('%b %Y')})
        monthly.append(entry)

    daily = []
    for day in day_keys:
        key = ('daily', day.isoformat())
        entry = acc[key].as_dict(*spans[key])
        entry.update({'key': key[1], 'label': day.strftime('%d %b')})
        daily.append(entry)

    return {
        'generated_at': now_aware.isoformat(),
        'timezone': str(getattr(tz, 'zone', None) or getattr(tz, 'key', None) or tz),
        'periods': periods,
        'monthly': monthly,
        'daily': daily,
    }


def comparison_query_start(now_utc: datetime, tz) -> datetime:
    """Earliest instant any comparison bucket needs (Jan 1 of last year, local)."""
    now_local = _as_utc(now_utc).astimezone(tz)
    earliest = min(date(now_local.year - 1, 1, 1), _add_months(now_local.date().replace(day=1), -11))
    return _local_midnight(tz, earliest)
