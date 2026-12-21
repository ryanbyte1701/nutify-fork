"""Per-UPS history for the Overview charts.

GET /api/fleet/history?window=1h|6h|24h|7d returns, for every enabled UPS,
power (W), load (%) and input voltage (V) over a rolling window, in one
request. Points are ``[timestamp_ms, value]`` pairs, downsampled per UPS so a
chart never draws more than about ``MAX_POINTS`` points per line.

Raw readings are used up to 24 hours; the 7 day window reads the hourly
summaries the per-UPS pages already use for long ranges.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from core.logger import system_logger as logger

METRICS = ('ups_realpower', 'ups_load', 'input_voltage')
WINDOWS = {
    '1h': timedelta(hours=1),
    '6h': timedelta(hours=6),
    '24h': timedelta(hours=24),
    '7d': timedelta(days=7),
}
DEFAULT_WINDOW = '6h'
MAX_POINTS = 240
ROLLUP_FROM = timedelta(days=3)


def normalize_window(value: Optional[str]) -> str:
    key = str(value or '').strip().lower()
    return key if key in WINDOWS else DEFAULT_WINDOW


def _num(value) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float('inf') else None


def _series_for_target(target_id: int, start: datetime, end: datetime) -> Dict[str, List[List[float]]]:
    from core.multi_nut.domain_proxy import _downsample_extrema, _load_rollup_rows_for_window, _load_rows_for_window
    from core.multi_nut.storage_snapshots import extract_metric

    rows: List[Dict[str, Any]] = []
    if end - start >= ROLLUP_FROM:
        try:
            rows = _load_rollup_rows_for_window(
                target_id=target_id, start_local=start, end_local=end, granularity='hour', metric_hints=METRICS,
            )
        except Exception as exc:  # rollups are optional; fall back to raw rows
            logger.debug('Fleet history rollups unavailable for target %s: %s', target_id, exc)
            rows = []
    if not rows:
        rows = _load_rows_for_window(target_id, start, end, metric_hints=METRICS)

    series: Dict[str, List[Dict[str, float]]] = {metric: [] for metric in METRICS}
    for row in rows:
        ts_ms = row.get('_timestamp_ms')
        if ts_ms is None:
            continue
        for metric in METRICS:
            value = _num(extract_metric(row, metric))
            if value is not None:
                series[metric].append({'timestamp': ts_ms, 'value': value})

    compact: Dict[str, List[List[float]]] = {}
    for metric, points in series.items():
        points = _downsample_extrema(points, max_points=MAX_POINTS)
        compact[metric] = [[int(point['timestamp']), round(float(point['value']), 2)] for point in points]
    return compact


def build_fleet_history(window: Optional[str] = None) -> Dict[str, Any]:
    from core.multi_nut.storage_core import list_targets

    key = normalize_window(window)
    end = datetime.now(timezone.utc)
    start = end - WINDOWS[key]
    units: List[Dict[str, Any]] = []
    for target in list_targets(include_disabled=False):
        tid = int(target['id'])
        try:
            metrics = _series_for_target(tid, start, end)
        except Exception as exc:
            logger.warning('Fleet history failed for target %s: %s', tid, exc)
            metrics = {metric: [] for metric in METRICS}
        units.append({
            'id': tid,
            'name': target.get('name') or target.get('ups_name') or f'UPS {tid}',
            'metrics': metrics,
        })
    return {
        'window': key,
        'start': int(start.timestamp() * 1000),
        'end': int(end.timestamp() * 1000),
        'units': units,
    }
