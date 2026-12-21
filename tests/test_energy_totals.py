"""Energy totals, kWh pricing and chart consistency.

The Energy page headline numbers must equal the sum of the cost-trend bars,
prices are per kWh, time-of-use rates apply by local time, and a UPS without a
schedule is priced at its flat rate through the same code path.

Run with: python -m unittest discover -s tests -v
No network access, NUT daemon or application database is required.
"""

from contextlib import ExitStack
from datetime import datetime, timedelta
import importlib
import logging
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

import pytz


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'
PHOENIX = pytz.timezone('America/Phoenix')


def _package(name):
    module = ModuleType(name)
    module.__path__ = [str(APP_DIR.joinpath(*name.split('.')))]
    return module


def _stub(name, **attrs):
    module = ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    return module


def _metric(row, key):
    return row.get(key)


def _realpower(row, target_id=None, nominal_default=0.0):
    value = row.get('ups_realpower')
    if value is not None:
        return max(0.0, float(value))
    return max(0.0, float(row.get('ups_load') or 0) / 100.0 * float(row.get('ups_realpower_nominal') or 0))


def import_modules(stack, flat_price=0.25, rules=None):
    modules = {name: _package(name) for name in ('core', 'core.energy', 'core.multi_nut', 'core.options')}
    modules['core.logger'] = _stub('core.logger', energy_logger=logging.getLogger('t'), system_logger=logging.getLogger('t'))
    modules['core.db.ups'] = _stub('core.db.ups', db=None)
    modules['core.db'] = _package('core.db')
    modules['core.settings'] = _stub('core.settings', get_ups_realpower_nominal=lambda: 0, parse_time_format=lambda v, d=None: d)
    modules['core.options.operations_runtime'] = _stub(
        'core.options.operations_runtime',
        compute_energy_wh=lambda power_w, delta_hours, target_id=None: max(0.0, power_w) * max(0.0, delta_hours),
        compute_cost=lambda energy_wh, price, target_id=None: (energy_wh / 1000.0) * price,
        compute_co2_kg=lambda energy_wh, factor, target_id=None: (energy_wh / 1000.0) * factor,
        compute_realpower_watts=_realpower,
    )
    modules['core.multi_nut.active_target'] = _stub('core.multi_nut.active_target', get_request_or_active_target_id=lambda: None)
    modules['core.multi_nut.analytics'] = _stub(
        'core.multi_nut.analytics', get_powerflow_settings=lambda target_id=None: ('USD', flat_price, 0.4),
    )
    modules['core.multi_nut.storage_core'] = _stub('core.multi_nut.storage_core', models=None)
    modules['core.multi_nut.storage'] = _stub('core.multi_nut.storage', get_target_with_policy=lambda *a, **k: None)
    modules['core.multi_nut.storage_snapshots'] = _stub(
        'core.multi_nut.storage_snapshots',
        extract_metric=_metric,
        get_latest_target_snapshot=lambda *a, **k: None,
        infer_error_status=lambda *a, **k: None,
        load_target_history=lambda *a, **k: [],
        parse_iso_timestamp=lambda value: value,
    )
    modules['core.multi_nut.rollups'] = _stub('core.multi_nut.rollups', load_rollup_history=lambda *a, **k: [])
    modules['core.energy.rate_store'] = _stub('core.energy.rate_store', get_rate_rules=lambda target_id: list(rules or []))
    stack.enter_context(patch.dict(sys.modules, modules))
    dp = importlib.import_module('core.multi_nut.domain_proxy')
    rates = importlib.import_module('core.energy.rates')
    tou = importlib.import_module('core.energy.tou_energy')
    return dp, rates, tou


def minute_rows(start_local, minutes, watts):
    """Minute rollup rows (one raw sample per minute) from a local start time."""
    rows = []
    start_utc = start_local.astimezone(pytz.UTC)
    for index in range(minutes):
        rows.append({
            '_timestamp': start_utc + timedelta(minutes=index),
            '_sample_count': 1,
            'ups_realpower': watts,
            'ups_load': 20.0,
        })
    return rows


class EnergyTotalsTests(unittest.TestCase):
    DAY = datetime(2026, 12, 21)  # a Monday

    def build(self, rows, rules=None, flat_price=0.25):
        stack = ExitStack()
        self.addCleanup(stack.close)
        dp, rates, tou = import_modules(stack, flat_price=flat_price, rules=rules)
        validated = rates.validate_rate_rules(rules or [])

        def rollups(target_id, start_local, end_local, granularity, metric_hints=None):
            if granularity != 'minute':
                return []
            start, end = start_local.astimezone(pytz.UTC), end_local.astimezone(pytz.UTC)
            return [row for row in rows if start <= row['_timestamp'] < end]

        stack.enter_context(patch.object(dp, '_load_rollup_rows_for_window', side_effect=rollups))
        stack.enter_context(patch.object(dp, '_load_rows_for_window', return_value=[]))
        stack.enter_context(patch.object(dp, '_resolve_target_timezone', return_value=PHOENIX))
        stack.enter_context(patch.object(tou, 'get_rate_rules', return_value=validated))
        ctx = tou.get_rate_context(1, PHOENIX)
        return tou, ctx

    def day_window(self):
        return 'day', None, None, self.DAY.strftime('%Y-%m-%d'), None

    def test_flat_price_is_per_kwh(self):
        # 2 hours at 600 W = 1.2 kWh, at 0.25 per kWh = 0.30
        rows = minute_rows(PHOENIX.localize(self.DAY.replace(hour=9)), 120, 600.0)
        tou, ctx = self.build(rows, flat_price=0.25)
        payload = tou.build_energy_payload_tou(ctx, PHOENIX, *self.day_window())
        self.assertAlmostEqual(payload['totalEnergy'], 1200.0, places=2)
        self.assertAlmostEqual(payload['totalCost'], 0.30, places=4)
        self.assertAlmostEqual(payload['co2'], 1.2 * 0.4, places=4)
        self.assertFalse(payload['time_of_use'])
        self.assertEqual(payload['currency'], 'USD')

    def test_time_of_use_prices_each_hour_by_local_time(self):
        rules = [{
            'name': 'Peak', 'price_per_kwh': 0.31, 'days_of_week': [0, 1, 2, 3, 4],  # Mon-Fri
            'start_time': '15:00', 'end_time': '20:00', 'months': [], 'priority': 1,
        }]
        # 14:00–16:00 local at 1000 W: 1 kWh at 0.25 then 1 kWh at peak 0.31
        rows = minute_rows(PHOENIX.localize(self.DAY.replace(hour=14)), 120, 1000.0)
        tou, ctx = self.build(rows, rules=rules, flat_price=0.25)
        payload = tou.build_energy_payload_tou(ctx, PHOENIX, *self.day_window())
        self.assertAlmostEqual(payload['totalEnergy'], 2000.0, places=2)
        self.assertAlmostEqual(payload['totalCost'], 0.25 + 0.31, places=4)
        self.assertTrue(payload['time_of_use'])
        series = tou.build_energy_cost_series_tou(ctx, *self.day_window())
        by_hour = {
            datetime.fromtimestamp(point['x'] / 1000, PHOENIX).hour: point for point in series if point['y']
        }
        self.assertAlmostEqual(by_hour[14]['y'], 0.25, places=4)
        self.assertAlmostEqual(by_hour[15]['y'], 0.31, places=4)
        self.assertAlmostEqual(by_hour[15]['energy_wh'], 1000.0, places=2)

    def test_totals_equal_sum_of_chart_bars(self):
        rows = minute_rows(PHOENIX.localize(self.DAY.replace(hour=0)), 60, 150.0)
        rows += minute_rows(PHOENIX.localize(self.DAY.replace(hour=6, minute=30)), 200, 175.0)
        rows += minute_rows(PHOENIX.localize(self.DAY.replace(hour=21)), 45, 210.0)
        rules = [{
            'name': 'Off-peak', 'price_per_kwh': 0.09, 'days_of_week': list(range(7)),
            'start_time': '22:00', 'end_time': '06:00', 'months': [], 'priority': 0,
        }]
        for schedule in (rules, None):
            tou, ctx = self.build(rows, rules=schedule)
            payload = tou.build_energy_payload_tou(ctx, PHOENIX, *self.day_window())
            series = tou.build_energy_cost_series_tou(ctx, *self.day_window())
            self.assertAlmostEqual(payload['totalEnergy'], round(sum(p['energy_wh'] for p in series), 2), places=2)
            self.assertAlmostEqual(payload['totalCost'], round(sum(p['y'] for p in series), 4), places=4)
            self.assertAlmostEqual(sum(payload['cost_distribution'].values()), payload['totalCost'], places=4)

    def test_minutes_without_samples_add_no_energy(self):
        rows = minute_rows(PHOENIX.localize(self.DAY.replace(hour=10)), 30, 300.0)
        for row in rows[10:20]:
            row['_sample_count'] = 0
        tou, ctx = self.build(rows)
        payload = tou.build_energy_payload_tou(ctx, PHOENIX, *self.day_window())
        self.assertAlmostEqual(payload['totalEnergy'], 300.0 * 20 / 60, places=2)


if __name__ == '__main__':
    unittest.main()
