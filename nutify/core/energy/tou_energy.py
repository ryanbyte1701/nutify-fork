"""Time-of-use aware energy cost builders.

These mirror the Multi-NUT builders in ``core.multi_nut.domain_proxy`` (they
reuse its window, rollup and bucketing helpers) but price every interval with
the rate schedule of the target instead of a single flat price. They are only
used when the target has at least one rate rule, so targets without a
schedule keep the exact previous behaviour.

Each interval is priced with the time-weighted average of the schedule over
the interval it represents: raw samples cover at most 20 minutes, rollup
buckets their (sample bounded) duration, so a rate change inside an hour is
split proportionally.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence

import pytz

from core.multi_nut import domain_proxy as dp
from core.multi_nut.analytics import get_powerflow_settings
from core.options.operations_runtime import compute_co2_kg, compute_cost, compute_energy_wh

from .rate_store import get_rate_rules
from .rates import average_price, next_rate_change, resolve_rate


@dataclass
class RateContext:
    target_id: Optional[int]
    tz: Any
    flat_price: float
    currency: str = 'EUR'
    co2_factor: float = 0.4
    rules: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def has_schedule(self) -> bool:
        return bool(self.rules)

    def price_between(self, start: datetime, end: datetime) -> float:
        return average_price(self.rules, start, end, self.tz, self.flat_price)

    def cost(self, energy_wh: float, start: datetime, end: datetime) -> float:
        price = self.price_between(start, end)
        return max(0.0, compute_cost(energy_wh, price, target_id=self.target_id))

    def current_rate(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        now = now or datetime.now(pytz.UTC)
        rate = resolve_rate(self.rules, now, self.tz, self.flat_price)
        change = next_rate_change(self.rules, now, self.tz, self.flat_price)
        rate['until_utc'] = change.isoformat() if change else None
        return rate


def get_rate_context(target_id: Optional[int], fallback_tz) -> RateContext:
    currency, flat_price, co2_factor = get_powerflow_settings(target_id=target_id)
    tz = dp._resolve_target_timezone(target_id, fallback_tz)
    return RateContext(
        target_id=target_id,
        tz=tz,
        flat_price=float(flat_price),
        currency=currency,
        co2_factor=float(co2_factor),
        rules=get_rate_rules(target_id),
    )


def _rollup_interval(row: Dict[str, Any], tz, source_level: str):
    """Return (start_utc, end_utc) covered by a rollup row (bounded by its samples)."""
    timestamp_utc = row.get('_timestamp')
    if not isinstance(timestamp_utc, datetime):
        return None
    local_start = dp._bucket_start_local(timestamp_utc.astimezone(tz), source_level)
    local_end = dp._advance_bucket_local(local_start, source_level)
    start_utc = local_start.astimezone(pytz.UTC)
    duration_hours = (local_end.astimezone(pytz.UTC) - start_utc).total_seconds() / 3600.0
    sample_count = max(0, dp._safe_int(row.get('_sample_count'), 0))
    if sample_count:
        duration_hours = min(duration_hours, sample_count / 60.0)
    if duration_hours <= 0:
        return None
    return local_start, start_utc, duration_hours, local_end.astimezone(pytz.UTC)


def build_energy_payload_tou(ctx: RateContext, tz, period, from_time, to_time, selected_date=None, selected_day=None):
    """TOU variant of ``domain_proxy.build_energy_payload``."""
    target_id = ctx.target_id
    effective_tz = ctx.tz
    nominal_default = dp._default_nominal_power()
    start_local, end_local = dp._normalize_period_window(
        tz=effective_tz, period=period, from_time=from_time, to_time=to_time,
        selected_date=selected_date, selected_day=selected_day,
    )
    normalized_period = str(period or '').strip().lower()
    rollup_granularity = None
    if normalized_period in {'today', 'day'}:
        rollup_granularity = 'minute'
    elif normalized_period == 'range':
        span_days = max(0.0, (end_local - start_local).total_seconds() / 86400.0)
        if span_days >= 3.0:
            rollup_granularity = 'hour'
    rows: List[Dict[str, Any]] = []
    if rollup_granularity:
        rows = dp._load_rollup_rows_for_window(
            target_id=target_id, start_local=start_local, end_local=end_local,
            granularity=rollup_granularity, metric_hints=dp._ENERGY_METRIC_HINTS,
        )
    using_rollups = bool(rows and rollup_granularity)
    if not rows:
        rows = dp._load_rows_for_window(target_id, start_local, end_local, metric_hints=dp._ENERGY_METRIC_HINTS)

    rate_now = ctx.current_rate()
    if not rows:
        payload = dp.build_energy_payload(target_id, tz, period, from_time, to_time, selected_date, selected_day)
        payload['rate'] = rate_now
        return payload

    total_energy_wh = 0.0
    total_cost = 0.0
    loads: List[float] = []
    distribution = {'morning': 0.0, 'afternoon': 0.0, 'evening': 0.0, 'night': 0.0}
    previous_ts = None
    previous_power = None
    for row in rows:
        ts = row['_timestamp']
        power = dp._compute_power_watts(row, nominal_default=nominal_default, target_id=target_id)
        load = dp._safe_float(dp.extract_metric(row, 'ups_load'))
        if load is not None:
            loads.append(load)
        if using_rollups:
            sample_count = max(0, dp._safe_int(row.get('_sample_count'), 0))
            duration_h = min(sample_count / 60.0, 1.0 if rollup_granularity == 'hour' else 1 / 60.0)
            energy_part = compute_energy_wh(power, duration_h, target_id=target_id)
            cost_part = ctx.cost(energy_part, ts, ts + timedelta(hours=duration_h))
            total_energy_wh += energy_part
            total_cost += cost_part
            dp._distribute_cost(ts.astimezone(effective_tz), cost_part, distribution)
        elif previous_ts is not None and previous_power is not None:
            delta_h = (ts - previous_ts).total_seconds() / 3600.0
            if delta_h > 0:
                delta_h = min(delta_h, 1 / 3)
                energy_part = compute_energy_wh(previous_power, delta_h, target_id=target_id)
                cost_part = ctx.cost(energy_part, previous_ts, previous_ts + timedelta(hours=delta_h))
                total_energy_wh += energy_part
                total_cost += cost_part
                dp._distribute_cost(previous_ts.astimezone(effective_tz), cost_part, distribution)
        previous_ts = ts
        previous_power = power

    co2_kg = compute_co2_kg(total_energy_wh, ctx.co2_factor, target_id=target_id)
    avg_load = (sum(loads) / len(loads)) if loads else 0.0
    peak_load = max(loads) if loads else 0.0
    return {
        'totalEnergy': round(total_energy_wh, 2),
        'totalCost': round(total_cost, 4),
        'avgLoad': round(avg_load, 2),
        'co2': round(co2_kg, 4),
        'total_energy': round(total_energy_wh, 2),
        'total_cost': round(total_cost, 4),
        'avg_load': round(avg_load, 2),
        'trends': {'energy': 0.0, 'cost': 0.0, 'load': 0.0, 'co2': 0.0},
        'efficiency': {'peak': round(peak_load, 2), 'average': round(avg_load, 2), 'saved': 0.0},
        'cost_distribution': {key: round(value, 6) for key, value in distribution.items()},
        'currency': ctx.currency,
        'currency_symbol': dp._currency_symbol(ctx.currency),
        'rate': rate_now,
        'time_of_use': True,
    }


def _aggregate_raw(rows, ctx: RateContext, level: str, nominal_default: float):
    cost_map: Dict[datetime, float] = {}
    energy_map: Dict[datetime, float] = {}
    previous_ts = None
    previous_power = None
    for row in rows:
        ts = row['_timestamp']
        power = dp._compute_power_watts(row, nominal_default=nominal_default, target_id=ctx.target_id)
        if previous_ts is not None and previous_power is not None:
            delta_h = (ts - previous_ts).total_seconds() / 3600.0
            if delta_h > 0:
                delta_h = min(delta_h, 1.0 / 3.0)
                energy_wh = compute_energy_wh(previous_power, delta_h, target_id=ctx.target_id)
                cost = ctx.cost(energy_wh, previous_ts, previous_ts + timedelta(hours=delta_h))
                bucket = dp._bucket_start_local(previous_ts.astimezone(ctx.tz), level)
                cost_map[bucket] = cost_map.get(bucket, 0.0) + cost
                energy_map[bucket] = energy_map.get(bucket, 0.0) + energy_wh
        previous_ts = ts
        previous_power = power
    return cost_map, energy_map


def _aggregate_rollups(rows, ctx: RateContext, source_level: str, group_level: str, nominal_default: float):
    cost_map: Dict[datetime, float] = {}
    energy_map: Dict[datetime, float] = {}
    source_level = dp._normalize_energy_level(source_level, fallback='hour')
    group_level = dp._normalize_energy_level(group_level, fallback='hour')
    for row in rows:
        interval = _rollup_interval(row, ctx.tz, source_level)
        if interval is None:
            continue
        local_start, start_utc, duration_hours, _ = interval
        power = dp._compute_power_watts(row, nominal_default=nominal_default, target_id=ctx.target_id)
        energy_wh = compute_energy_wh(power, duration_hours, target_id=ctx.target_id)
        cost = ctx.cost(energy_wh, start_utc, start_utc + timedelta(hours=duration_hours))
        bucket = dp._bucket_start_local(local_start, group_level)
        cost_map[bucket] = cost_map.get(bucket, 0.0) + cost
        energy_map[bucket] = energy_map.get(bucket, 0.0) + energy_wh
    return cost_map, energy_map


def _series(cost_map, energy_map, start_local, end_local, level) -> List[Dict[str, Any]]:
    series = dp._build_energy_bucket_series(
        aggregated_cost=cost_map, start_local=start_local, end_local=end_local, level=level,
    )
    by_ms = {int(bucket.astimezone(pytz.UTC).timestamp() * 1000): value for bucket, value in energy_map.items()}
    for point in series:
        point['energy_wh'] = round(by_ms.get(point['x'], 0.0), 4)
    return series


def _aggregate_window(ctx: RateContext, start_local, end_local, level, *, allow_rollups: bool, metric_hints):
    nominal_default = dp._default_nominal_power()
    source_level = dp._resolve_energy_rollup_source_level(level) if allow_rollups else None
    if source_level == 'day':
        # Day rollups would average one price over 24 h; hourly rows keep TOU exact per hour.
        source_level = 'hour'
    if source_level and level in {'month', 'day', 'hour'}:
        rollup_rows = dp._load_rollup_rows_for_window(
            target_id=ctx.target_id, start_local=start_local, end_local=end_local,
            granularity=source_level, metric_hints=metric_hints,
        )
        if rollup_rows:
            return _aggregate_rollups(rollup_rows, ctx, source_level, level, nominal_default)
    rows = dp._load_rows_for_window(ctx.target_id, start_local, end_local, metric_hints=metric_hints)
    return _aggregate_raw(rows, ctx, level, nominal_default)


def build_energy_cost_series_tou(ctx: RateContext, period, from_time, to_time, selected_date=None, selected_day=None):
    """TOU variant of ``domain_proxy.build_energy_cost_series`` (adds ``energy_wh``)."""
    start_local, end_local = dp._normalize_period_window(
        tz=ctx.tz, period=period, from_time=from_time, to_time=to_time,
        selected_date=selected_date, selected_day=selected_day,
    )
    level = dp._resolve_energy_level(period, start_local, end_local)
    normalized_period = str(period or '').strip().lower()
    allow_rollups = normalized_period in {'range', 'today', 'day'} and level in {'month', 'day', 'hour'}
    cost_map, energy_map = _aggregate_window(
        ctx, start_local, end_local, level, allow_rollups=allow_rollups, metric_hints=dp._ENERGY_METRIC_HINTS,
    )
    return _series(cost_map, energy_map, start_local, end_local, level)


def build_energy_detailed_series_tou(ctx: RateContext, from_iso: str, to_iso: str, detail_type: str):
    """TOU variant of ``domain_proxy.build_energy_detailed_series`` (adds ``energy_wh``)."""
    from_dt = dp._parse_iso_datetime(from_iso, ctx.tz)
    to_dt = dp._parse_iso_datetime(to_iso, ctx.tz)
    if not from_dt or not to_dt or from_dt >= to_dt:
        return []
    level = dp._normalize_energy_level(detail_type, fallback='hour')
    cost_map, energy_map = _aggregate_window(
        ctx, from_dt, to_dt, level, allow_rollups=True,
        metric_hints=('ups_realpower', 'ups_power', 'ups_load', 'ups_realpower_nominal'),
    )
    return _series(cost_map, energy_map, from_dt, to_dt, level)


def rate_rules_summary(rules: Sequence[Dict[str, Any]]) -> int:
    return len(rules or ())
