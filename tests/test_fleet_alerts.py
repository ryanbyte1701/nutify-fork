"""Fleet overview alert rules (core/fleet/alerts.py) and event summaries."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'nutify'))

from core.fleet.alerts import age_seconds, evaluate_alerts, readings_from_snapshot, unit_state  # noqa: E402


def codes(alerts):
    return [a['code'] for a in alerts]


class FleetAlertTests(unittest.TestCase):
    def test_healthy(self):
        unit = {'age_seconds': 5}
        readings = {'ups_status': 'OL CHRG', 'battery_charge': 100, 'ups_load': 30, 'battery_charge_warning': 50}
        alerts = evaluate_alerts(unit, readings)
        self.assertEqual(alerts, [])
        self.assertEqual(unit_state(alerts, unit), 'ok')

    def test_offline_short_circuits(self):
        unit = {'offline': True, 'offline_reason': 'Connection refused'}
        alerts = evaluate_alerts(unit, {'ups_status': 'OL'})
        self.assertEqual(codes(alerts), ['offline'])
        self.assertEqual(unit_state(alerts, unit), 'offline')

    def test_on_battery_low_battery(self):
        readings = {'ups_status': 'OB LB', 'battery_charge': 8, 'battery_charge_low': 10, 'ups_load': 86}
        alerts = evaluate_alerts({}, readings)
        self.assertIn('low_battery', codes(alerts))
        self.assertNotIn('on_battery', codes(alerts))  # LB already covers it
        self.assertNotIn('charge_low', codes(alerts))
        self.assertIn('load_high', codes(alerts))
        self.assertEqual(alerts[0]['severity'], 'alarm')
        self.assertEqual(unit_state(alerts, {}), 'alarm')

    def test_thresholds(self):
        readings = {'ups_status': 'OB DISCHRG', 'battery_charge': 38, 'battery_charge_warning': 50,
                    'battery_runtime': 100, 'battery_runtime_low': 120, 'battery_temperature': 45}
        got = codes(evaluate_alerts({}, readings))
        for code in ('on_battery', 'charge_warning', 'runtime_low', 'temperature', 'discharging'):
            self.assertIn(code, got)

    def test_stale_and_not_updating(self):
        self.assertEqual(codes(evaluate_alerts({'stale': True, 'stale_seconds': 90}, {'ups_status': 'OL'})), ['stale'])
        self.assertEqual(codes(evaluate_alerts({'age_seconds': 900, 'max_age_seconds': 300}, {'ups_status': 'OL'})), ['not_updating'])

    def test_ups_alarm_and_flags(self):
        got = codes(evaluate_alerts({}, {'ups_status': 'OL RB OVER ALARM', 'ups_alarm': 'Fan failure'}))
        self.assertIn('replace_battery', got)
        self.assertIn('overload', got)
        self.assertIn('ups_alarm', got)

    def test_input_voltage_outside_transfer(self):
        got = codes(evaluate_alerts({}, {'ups_status': 'OL', 'input_voltage': 80, 'input_transfer_low': 88}))
        self.assertEqual(got, ['input_low'])

    def test_bad_values_ignored(self):
        self.assertEqual(evaluate_alerts({}, {'ups_status': 'OL', 'battery_charge': 'n/a', 'ups_load': ''}), [])

    def test_readings_from_snapshot(self):
        merged = readings_from_snapshot({'ups_status': 'OL', 'data_json': '{"battery_charge_warning": 50}'})
        self.assertEqual(merged['battery_charge_warning'], 50)
        self.assertEqual(merged['ups_status'], 'OL')
        self.assertEqual(readings_from_snapshot(None), {})

    def test_age_seconds_naive_is_utc(self):
        from datetime import datetime, timedelta, timezone
        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        self.assertAlmostEqual(age_seconds('2026-12-20T11:59:00', now), 60)
        self.assertIsNone(age_seconds('garbage', now))
        self.assertAlmostEqual(age_seconds(now - timedelta(seconds=5), now), 5)


class EventSummaryTests(unittest.TestCase):
    def test_summaries(self):
        from core.fleet.overview import summarize_event_message as summarize
        text = summarize('LOWBATT', "{'battery_charge': 8.0, 'ups_status': 'OB LB', 'ups_load': 86.0}")
        self.assertEqual(text, 'Battery low (status OB LB, battery 8%, load 86%)')
        self.assertEqual(summarize('ONLINE', 'UPS is back online'), 'UPS is back online')
        self.assertEqual(summarize('ONBATT', ''), 'Switched to battery')
        self.assertEqual(summarize('X', '{not valid'), '{not valid')


class RenamerSuggestionTests(unittest.TestCase):
    def test_standard_variable_not_borrowed(self):
        from core.multi_nut.renamer import suggest_source_for_canonical as suggest
        available = ['ups.status', 'input.voltage', 'ups.realpower', 'ups.load']
        self.assertIsNone(suggest('ups_beeper_status', available))
        self.assertIsNone(suggest('ups_watchdog_status', available))
        self.assertIsNone(suggest('input_voltage_status', available))
        self.assertEqual(suggest('ups_status', available), 'ups.status')


if __name__ == '__main__':
    unittest.main()
