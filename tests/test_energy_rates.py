"""Unit tests for time-of-use rates (#202) and energy comparisons (#183).

Run with: python -m unittest discover -s tests -v
No network access, NUT daemon or application database is required.
"""

from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
import importlib
import logging
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytz
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'
UTC = timezone.utc


def _package(name):
    result = ModuleType(name)
    result.__path__ = [str(APP_DIR.joinpath(*name.split('.')))]
    return result


def import_energy_modules(stack):
    """Import core.energy.{rates,comparisons,rate_store} without the package __init__."""
    modules = {name: _package(name) for name in ('core', 'core.energy')}
    modules['core.logger'] = ModuleType('core.logger')
    modules['core.logger'].energy_logger = logging.getLogger('energy-tests')
    stack.enter_context(patch.dict(sys.modules, modules))
    return (
        importlib.import_module('core.energy.rates'),
        importlib.import_module('core.energy.comparisons'),
        importlib.import_module('core.energy.rate_store'),
    )


def rule(name, price, start, end, days=None, months=None, priority=0):
    return {
        'name': name,
        'price_per_kwh': price,
        'days_of_week': list(range(7)) if days is None else days,
        'start_time': start,
        'end_time': end,
        'months': months or [],
        'priority': priority,
    }


class RateMatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.rates, _, _ = import_energy_modules(cls.stack)

    def resolve(self, rules, local_dt, tz):
        aware = tz.localize(local_dt) if hasattr(tz, 'localize') else local_dt.replace(tzinfo=tz)
        return self.rates.resolve_rate(rules, aware, tz, 0.20)

    def test_fallback_to_flat_price_without_match(self):
        tz = ZoneInfo('Europe/Rome')
        rules = self.rates.validate_rate_rules([rule('Peak', 0.4, '17:00', '21:00')])
        rate = self.resolve(rules, datetime(2026, 3, 2, 12, 0), tz)
        self.assertEqual(rate['source'], 'flat')
        self.assertEqual(rate['price_per_kwh'], 0.20)
        self.assertEqual(self.rates.resolve_rate([], datetime(2026, 1, 1, tzinfo=UTC), tz, 0.2)['source'], 'flat')

    def test_end_is_exclusive_start_inclusive(self):
        tz = ZoneInfo('UTC')
        rules = self.rates.validate_rate_rules([rule('Peak', 0.4, '17:00', '21:00')])
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 2, 17, 0), tz)['name'], 'Peak')
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 2, 20, 59), tz)['name'], 'Peak')
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 2, 21, 0), tz)['source'], 'flat')

    def test_overlapping_rules_highest_priority_wins(self):
        tz = ZoneInfo('UTC')
        rules = self.rates.validate_rate_rules([
            rule('Day', 0.30, '07:00', '23:00', priority=0),
            rule('Peak', 0.45, '17:00', '20:00', priority=10),
            rule('Also peak', 0.99, '17:00', '20:00', priority=10),
        ])
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 2, 18, 0), tz)['name'], 'Peak')  # tie: first listed
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 2, 10, 0), tz)['name'], 'Day')
        rules[0]['priority'] = 50
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 2, 18, 0), tz)['name'], 'Day')

    def test_midnight_wrap_belongs_to_start_day(self):
        tz = ZoneInfo('UTC')
        # Friday night only (weekday 4): Fri 22:00 -> Sat 06:00.
        rules = self.rates.validate_rate_rules([rule('Night', 0.1, '22:00', '06:00', days=[4])])
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 6, 23, 0), tz)['name'], 'Night')   # Fri
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 7, 5, 59), tz)['name'], 'Night')   # Sat early
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 7, 6, 0), tz)['source'], 'flat')
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 6, 3, 0), tz)['source'], 'flat')   # Fri early = Thu night
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 7, 23, 0), tz)['source'], 'flat')  # Sat night

    def test_whole_day_and_24h_end(self):
        tz = ZoneInfo('UTC')
        rules = self.rates.validate_rate_rules([
            rule('Weekend', 0.15, '00:00', '00:00', days=[5, 6]),
            rule('Evening', 0.35, '18:00', '24:00', days=[0]),
        ])
        self.assertEqual(rules[1]['end_time'], '24:00')
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 7, 3, 0), tz)['name'], 'Weekend')
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 2, 23, 59), tz)['name'], 'Evening')
        self.assertEqual(self.resolve(rules, datetime(2026, 3, 3, 0, 0), tz)['source'], 'flat')

    def test_seasonal_months(self):
        tz = ZoneInfo('UTC')
        rules = self.rates.validate_rate_rules([
            rule('Summer peak', 0.5, '12:00', '18:00', months=[6, 7, 8], priority=5),
            rule('Winter peak', 0.4, '16:00', '20:00', months=[12, 1, 2], priority=5),
        ])
        self.assertEqual(self.resolve(rules, datetime(2026, 7, 15, 13, 0), tz)['name'], 'Summer peak')
        self.assertEqual(self.resolve(rules, datetime(2026, 1, 15, 13, 0), tz)['source'], 'flat')
        self.assertEqual(self.resolve(rules, datetime(2026, 1, 15, 17, 0), tz)['name'], 'Winter peak')
        # Wrapping window keeps the month of its start day (31 Aug night -> 1 Sep).
        wrap = self.rates.validate_rate_rules([rule('Summer night', 0.1, '23:00', '02:00', months=[8])])
        self.assertEqual(self.resolve(wrap, datetime(2026, 9, 1, 1, 0), tz)['name'], 'Summer night')
        self.assertEqual(self.resolve(wrap, datetime(2026, 9, 1, 23, 30), tz)['source'], 'flat')

    def test_local_time_is_used_and_dst_safe(self):
        rules = self.rates.validate_rate_rules([rule('Peak', 0.4, '17:00', '21:00')])
        for tz in (ZoneInfo('Europe/Rome'), pytz.timezone('Europe/Rome')):
            with self.subTest(tz=type(tz).__name__):
                # Winter: CET = UTC+1, 16:30 UTC = 17:30 local.
                self.assertEqual(self.rates.resolve_rate(rules, datetime(2026, 1, 10, 16, 30, tzinfo=UTC), tz, 0.2)['name'], 'Peak')
                # Summer: CEST = UTC+2, 15:30 UTC = 17:30 local, 16:30 UTC would be wrong in winter offset.
                self.assertEqual(self.rates.resolve_rate(rules, datetime(2026, 7, 10, 15, 30, tzinfo=UTC), tz, 0.2)['name'], 'Peak')
                self.assertEqual(self.rates.resolve_rate(rules, datetime(2026, 7, 10, 19, 30, tzinfo=UTC), tz, 0.2)['source'], 'flat')
                # Naive timestamps are UTC.
                self.assertEqual(self.rates.resolve_rate(rules, datetime(2026, 7, 10, 15, 30), tz, 0.2)['name'], 'Peak')

    def test_average_price_splits_intervals(self):
        tz = ZoneInfo('UTC')
        rules = self.rates.validate_rate_rules([rule('Cheap', 0.10, '07:30', '08:00', priority=1)])
        avg = self.rates.average_price(rules, datetime(2026, 3, 2, 7, 0, tzinfo=UTC), datetime(2026, 3, 2, 8, 0, tzinfo=UTC), tz, 0.30)
        self.assertAlmostEqual(avg, 0.20)
        self.assertEqual(self.rates.average_price([], datetime(2026, 3, 2, tzinfo=UTC), datetime(2026, 3, 3, tzinfo=UTC), tz, 0.3), 0.3)

    def test_average_price_across_dst_days(self):
        tz = ZoneInfo('Europe/Rome')
        rules = self.rates.validate_rate_rules([rule('Night', 0.10, '00:00', '06:00', priority=1)])
        for day, hours in ((date(2026, 3, 29), 23), (date(2026, 10, 25), 25)):
            with self.subTest(day=day):
                start = datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(UTC)
                end = datetime(day.year, day.month, day.day + 1, tzinfo=tz).astimezone(UTC)
                self.assertAlmostEqual((end - start).total_seconds() / 3600, hours)
                segments = list(self.rates.iter_rate_segments(rules, start, end, tz, 0.30))
                night = sum((b - a).total_seconds() for a, b, rate in segments if rate['name'] == 'Night') / 3600
                # 00:00-06:00 local is 5 real hours on spring-forward day and 7 on fall-back day.
                self.assertAlmostEqual(night, 5 if hours == 23 else 7)
                self.assertEqual(segments[0][0], start)
                self.assertEqual(segments[-1][1], end)

    def test_day_timeline_and_next_change(self):
        tz = ZoneInfo('UTC')
        rules = self.rates.validate_rate_rules([rule('Peak', 0.4, '17:00', '21:00')])
        timeline = self.rates.day_timeline(rules, date(2026, 3, 2), tz, 0.2)
        self.assertEqual([seg['name'] for seg in timeline], ['Standard', 'Peak', 'Standard'])
        change = self.rates.next_rate_change(rules, datetime(2026, 3, 2, 12, 0, tzinfo=UTC), tz, 0.2)
        self.assertEqual(change, datetime(2026, 3, 2, 17, 0, tzinfo=UTC))


class RateValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.rates, _, _ = import_energy_modules(cls.stack)

    def assert_invalid(self, payload):
        with self.assertRaises(self.rates.RateValidationError):
            self.rates.validate_rate_rules(payload)

    def test_normalizes_valid_input(self):
        rules = self.rates.validate_rate_rules({'rules': [{
            'name': ' Off-peak ', 'price_per_kwh': '0,123456', 'days_of_week': ['mon', 'Tue', 6, 6],
            'start_time': '7:05', 'end_time': '24:00', 'months': list(range(1, 13)), 'priority': 3.0,
        }]})
        self.assertEqual(rules, [{
            'name': 'Off-peak', 'price_per_kwh': 0.123456, 'days_of_week': [0, 1, 6],
            'start_time': '07:05', 'end_time': '24:00', 'months': [], 'priority': 3,
        }])
        self.assertEqual(self.rates.validate_rate_rules([]), [])

    def test_rejects_bad_prices(self):
        for price in (-0.01, float('nan'), float('inf'), '0.1234567', 'abc', None, True, 2_000_000):
            with self.subTest(price=price):
                self.assert_invalid([rule('X', price, '00:00', '01:00')])

    def test_rejects_bad_times_days_months_priority(self):
        self.assert_invalid([rule('X', 0.1, '24:00', '01:00')])
        self.assert_invalid([rule('X', 0.1, '12:60', '13:00')])
        self.assert_invalid([rule('X', 0.1, '12:00', '25:00')])
        self.assert_invalid([rule('X', 0.1, 'noon', '13:00')])
        self.assert_invalid([rule('X', 0.1, '12:00', '13:00', days=[])])
        self.assert_invalid([rule('X', 0.1, '12:00', '13:00', days=[7])])
        self.assert_invalid([rule('X', 0.1, '12:00', '13:00', months=[0])])
        self.assert_invalid([rule('X', 0.1, '12:00', '13:00', months=[13])])
        self.assert_invalid([rule('X', 0.1, '12:00', '13:00', priority=5000)])
        self.assert_invalid([rule('X', 0.1, '12:00', '13:00', priority='high')])
        self.assert_invalid([rule('X' * 41, 0.1, '12:00', '13:00')])
        self.assert_invalid(['not a rule'])
        self.assert_invalid('nope')

    def test_rejects_too_many_rules(self):
        self.rates.validate_rate_rules([rule(f'R{i}', 0.1, '00:00', '01:00') for i in range(24)])
        self.assert_invalid([rule(f'R{i}', 0.1, '00:00', '01:00') for i in range(25)])


class RateStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.rates, _, cls.store = import_energy_modules(cls.stack)

    def test_round_trip_per_target_scope(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        with Session(engine) as session:
            self.assertEqual(self.store.get_rate_rules(3, session=session), [])
            version = self.store.schedule_version()
            saved = self.store.save_rate_rules(3, [rule('Peak', 0.4, '17:00', '21:00')], session=session)
            self.assertGreater(self.store.schedule_version(), version)
            self.assertEqual(self.store.get_rate_rules(3, session=session), saved)
            self.assertEqual(self.store.get_rate_rules(4, session=session), [])
            self.store.save_rate_rules(3, [], session=session)
            self.assertEqual(self.store.get_rate_rules(3, session=session), [])
            with self.assertRaises(self.rates.RateValidationError):
                self.store.save_rate_rules(3, [rule('Bad', -1, '17:00', '21:00')], session=session)


class ComparisonTests(unittest.TestCase):
    TZ = ZoneInfo('Europe/Rome')
    TARGET = 7

    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.rates, cls.cmp, _ = import_energy_modules(cls.stack)

    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        self.cmp.rollup_table.metadata.create_all(self.engine)

    def add_hours(self, local_start, hours, watts, target=TARGET, samples=60):
        rows = []
        for offset in range(hours):
            start = (local_start.astimezone(UTC) + timedelta(hours=offset))
            rows.append({
                'target_id': target, 'granularity': 'hour', 'bucket_start_utc': start,
                'bucket_end_utc': start + timedelta(hours=1), 'sample_count': samples, 'ups_realpower': watts,
            })
        with self.engine.begin() as conn:
            conn.execute(self.cmp.rollup_table.insert(), rows)

    def compute(self, now_utc, rules=(), flat=0.25):
        with self.engine.connect() as conn:
            rows = self.cmp.load_hour_rollups(
                conn, self.TARGET, self.cmp.comparison_query_start(now_utc, self.TZ), now_utc + timedelta(hours=1),
            )
        return self.cmp.compute_comparisons(
            rows, now_utc=now_utc, tz=self.TZ, rules=list(rules), flat_price=flat,
            power_fn=lambda row: float(row.get('ups_realpower') or 0),
            energy_fn=lambda power, hours: power * hours,
            cost_fn=lambda energy_wh, price: energy_wh / 1000.0 * price,
        )

    def local(self, *args):
        return datetime(*args, tzinfo=self.TZ)

    def test_empty_database_reports_null_not_zero(self):
        result = self.compute(self.local(2026, 12, 19, 12, 0).astimezone(UTC))
        for period in result['periods'].values():
            self.assertIsNone(period['current']['energy_kwh'])
            self.assertIsNone(period['previous']['cost'])
            self.assertIsNone(period['change_pct']['energy'])
        self.assertEqual(len(result['monthly']), 12)
        self.assertEqual(len(result['daily']), 30)
        self.assertTrue(all(entry['energy_kwh'] is None for entry in result['monthly'] + result['daily']))

    def test_day_week_month_year_math(self):
        now = self.local(2026, 12, 19, 12, 0).astimezone(UTC)  # Saturday noon
        self.add_hours(self.local(2026, 12, 19, 0, 0), 12, 100)    # today: 12 h x 100 W = 1.2 kWh
        self.add_hours(self.local(2026, 12, 18, 0, 0), 24, 50)     # yesterday: 24 h x 50 W = 1.2 kWh
        self.add_hours(self.local(2026, 11, 10, 0, 0), 10, 1000)   # last month: 10 kWh
        self.add_hours(self.local(2025, 6, 1, 0, 0), 5, 2000)      # last year: 10 kWh
        self.add_hours(self.local(2026, 12, 19, 0, 0), 3, 9999, target=99)  # other UPS ignored

        result = self.compute(now)
        day = result['periods']['day']
        self.assertAlmostEqual(day['current']['energy_kwh'], 1.2)
        self.assertAlmostEqual(day['current']['cost'], 0.3)
        self.assertAlmostEqual(day['previous']['energy_kwh'], 1.2)
        self.assertAlmostEqual(day['previous_to_date']['energy_kwh'], 0.6)  # yesterday until noon
        self.assertEqual(day['change_pct']['energy'], 100.0)
        self.assertEqual(day['current']['samples'], 12 * 60)

        week = result['periods']['week']  # Monday 14 Dec - now; last week had no data
        self.assertAlmostEqual(week['current']['energy_kwh'], 2.4)
        self.assertIsNone(week['previous']['energy_kwh'])
        self.assertIsNone(week['change_pct']['cost'])

        month = result['periods']['month']
        self.assertAlmostEqual(month['current']['energy_kwh'], 2.4)
        self.assertAlmostEqual(month['previous']['energy_kwh'], 10.0)

        year = result['periods']['year']
        self.assertAlmostEqual(year['current']['energy_kwh'], 12.4)
        self.assertAlmostEqual(year['previous']['energy_kwh'], 10.0)
        self.assertAlmostEqual(year['previous_to_date']['energy_kwh'], 10.0)

        monthly = {entry['key']: entry for entry in result['monthly']}
        self.assertEqual(result['monthly'][0]['key'], '2026-01')
        self.assertEqual(result['monthly'][-1]['key'], '2026-12')
        self.assertAlmostEqual(monthly['2026-11']['energy_kwh'], 10.0)
        self.assertIsNone(monthly['2026-10']['energy_kwh'])

        daily = {entry['key']: entry for entry in result['daily']}
        self.assertEqual(result['daily'][-1]['key'], '2026-12-19')
        self.assertAlmostEqual(daily['2026-12-18']['energy_kwh'], 1.2)
        self.assertIsNone(daily['2026-12-17']['energy_kwh'])

    def test_costs_use_time_of_use_rates(self):
        now = self.local(2026, 12, 20, 10, 0).astimezone(UTC)
        self.add_hours(self.local(2026, 12, 19, 0, 0), 24, 1000)  # 24 kWh yesterday, 1 kWh per hour
        rules = self.rates.validate_rate_rules([rule('Night', 0.10, '00:00', '06:00', priority=1)])
        result = self.compute(now, rules=rules, flat=0.30)
        # 6 h x 0.10 + 18 h x 0.30 = 6.0
        self.assertAlmostEqual(result['periods']['day']['previous']['cost'], 6.0)
        self.assertAlmostEqual(result['periods']['day']['previous']['energy_kwh'], 24.0)
        # Until 10:00 yesterday: 6 h x 0.10 + 4 h x 0.30 = 1.8
        self.assertAlmostEqual(result['periods']['day']['previous_to_date']['cost'], 1.8)
        self.assertIsNone(result['periods']['day']['current']['cost'])

    def test_partial_hour_samples_and_dst_day(self):
        # 25 h local day (fall back) is counted entirely in one daily bucket.
        now = self.local(2026, 10, 26, 12, 0).astimezone(UTC)
        start = self.local(2026, 10, 25, 0, 0)
        self.add_hours(start, 25, 100, samples=30)  # 30 samples -> half an hour each
        result = self.compute(now)
        daily = {entry['key']: entry for entry in result['daily']}
        self.assertAlmostEqual(daily['2026-10-25']['energy_kwh'], 25 * 0.05)
        self.assertIsNone(daily['2026-10-26']['energy_kwh'])


if __name__ == '__main__':
    unittest.main()
