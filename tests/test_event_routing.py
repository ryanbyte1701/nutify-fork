"""Event routing regressions: duplicate deliveries, NOTIFYCMD refresh,
Multi-NUT target resolution and low-battery inference (#222, #192, #198).

Run with: python -m unittest discover -s tests -v
No NUT daemon, UPS or application database is required.
"""

from contextlib import ExitStack
import importlib
import logging
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'


def module(name, **attributes):
    result = ModuleType(name)
    result.__path__ = [str(APP_DIR.joinpath(*name.split('.')))]
    result.__dict__.update(attributes)
    return result


def target(target_id, ups_name, host, port=3493, name=None):
    return SimpleNamespace(id=target_id, ups_name=ups_name, host=host, port=port,
                           name=name or f'target-{target_id}')


class EventRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        logger = logging.getLogger('event-routing-tests')
        modules = {name: module(name) for name in (
            'core', 'core.db', 'core.events', 'core.multi_nut', 'core.upsmon',
        )}
        modules.update({
            'core.db.ups': module('core.db.ups', db=SimpleNamespace()),
            'core.db.ups.models': module(
                'core.db.ups.models',
                STATIC_FIELDS=['battery.charge.low', 'battery.charge.warning', 'battery.runtime.low'],
                DYNAMIC_FIELDS=['battery.charge', 'battery.runtime', 'ups.status', 'ups.load'],
            ),
            'core.logger': module('core.logger', system_logger=logger),
        })
        cls.stack.enter_context(patch.dict(sys.modules, modules))
        cls.dedupe = importlib.import_module('core.upsmon.event_dedupe')
        cls.payload = importlib.import_module('core.upsmon.event_payload')
        cls.notifier_path = importlib.import_module('core.events.notifier_path')
        cls.power = importlib.import_module('core.multi_nut.power_events')
        cls.sanity = importlib.import_module('core.events.event_sanity')
        cls.renamer = importlib.import_module('core.multi_nut.renamer')

    # -- #222 duplicate deliveries -------------------------------------------------

    def test_event_record_lock_serializes_holders(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'events.lock')
            with self.dedupe.event_record_lock(path=path) as first:
                self.assertTrue(first)
                # A second holder (another process: separate open file) must wait.
                with self.dedupe.event_record_lock(timeout_seconds=0.1, path=path) as second:
                    self.assertFalse(second)
            with self.dedupe.event_record_lock(timeout_seconds=0.1, path=path) as again:
                self.assertTrue(again)

    def test_event_record_lock_unusable_path_does_not_block(self):
        with self.dedupe.event_record_lock(path='/nonexistent-dir/x/events.lock') as held:
            self.assertFalse(held)

    # -- #222 NOTIFYCMD refresh ----------------------------------------------------

    def test_stale_notifycmd_is_replaced(self):
        content = 'MONITOR ups@localhost 1 mon pass master\nNOTIFYCMD /old/notifier.sh\nPOLLFREQ 5\n'
        result = self.notifier_path.apply_notifycmd_line(content, '/app/new_notifier.py')
        self.assertEqual(
            result,
            'MONITOR ups@localhost 1 mon pass master\nNOTIFYCMD /app/new_notifier.py\nPOLLFREQ 5\n',
        )

    def test_duplicate_notifycmd_lines_collapse_to_one(self):
        content = 'NOTIFYCMD /old/a\n  notifycmd "/old/b"\n# NOTIFYCMD /commented\nNOTIFYCMD /old/c\n'
        result = self.notifier_path.apply_notifycmd_line(content, '/app/n.py')
        self.assertEqual(result, 'NOTIFYCMD /app/n.py\n# NOTIFYCMD /commented\n')

    def test_notifycmd_inserted_after_shutdowncmd_or_appended(self):
        result = self.notifier_path.apply_notifycmd_line('SHUTDOWNCMD "/sbin/halt"\nPOLLFREQ 5', '/n')
        self.assertEqual(result, 'SHUTDOWNCMD "/sbin/halt"\nNOTIFYCMD /n\nPOLLFREQ 5')
        self.assertEqual(self.notifier_path.apply_notifycmd_line('POLLFREQ 5', '/n'),
                         'POLLFREQ 5\nNOTIFYCMD /n\n')
        self.assertEqual(self.notifier_path.apply_notifycmd_line('', '/n'), 'NOTIFYCMD /n\n')

    def test_notifycmd_path_is_inserted_literally(self):
        # re.sub() would have treated "\1" or "\g" in the path as escapes.
        result = self.notifier_path.apply_notifycmd_line('NOTIFYCMD /old\n', r'/opt/a\1b\gc')
        self.assertEqual(result, 'NOTIFYCMD /opt/a\\1b\\gc\n')

    def test_notifycmd_follows_env_override(self):
        with patch.dict(os.environ, NUTIFY_NOTIFYCMD='/custom/hook'):
            result = self.notifier_path.apply_notifycmd_line('NOTIFYCMD /app/old.py\n')
        self.assertEqual(result, 'NOTIFYCMD /custom/hook\n')

    # -- #192 Multi Monitor target resolution --------------------------------------

    def test_upsmon_localhost_matches_target_stored_as_loopback_ip(self):
        targets = [target(1, 'ups', '10.0.0.5'), target(2, 'ups', '127.0.0.1')]
        # Before: host compare failed, fell back to UPS name "ups" -> ambiguous/primary.
        self.assertEqual(self.payload.match_target_id(targets, {'ups': 'ups@localhost'}), 2)
        self.assertEqual(self.payload.match_target_id(targets, {'ups': 'ups@10.0.0.5'}), 1)

    def test_port_suffix_selects_target(self):
        targets = [target(1, 'ups', 'nas.lan', 3493), target(2, 'ups', 'nas.lan', 3494)]
        self.assertEqual(self.payload.match_target_id(targets, {'ups': 'ups@nas.lan:3494'}), 2)
        self.assertEqual(self.payload.match_target_id(targets, {'ups': 'ups@nas.lan:3493'}), 1)
        # No port in the upsmon identifier means the default NUT port.
        self.assertEqual(self.payload.match_target_id(targets, {'ups': 'ups@nas.lan'}), 1)

    def test_host_match_is_case_insensitive_and_bracket_tolerant(self):
        targets = [target(1, 'ups', 'NAS.LAN'), target(2, 'ups', '::1')]
        self.assertEqual(self.payload.match_target_id(targets, {'ups': 'UPS@nas.lan'}), 1)
        self.assertEqual(self.payload.match_target_id(targets, {'ups': 'ups@[::1]'}), 2)

    def test_ambiguous_name_only_is_strict_unless_prefer_first(self):
        targets = [target(1, 'ups', '10.0.0.5'), target(2, 'ups', '10.0.0.6')]
        self.assertIsNone(self.payload.match_target_id(targets, {'ups': 'ups'}))
        self.assertEqual(self.payload.match_target_id(targets, {'ups': 'ups'}, prefer_first=True), 1)

    def test_target_name_and_bridge_payload_fields(self):
        targets = [target(1, 'ups', '10.0.0.5', name='Rack'), target(2, 'ups2', '10.0.0.6')]
        self.assertEqual(self.payload.match_target_id(targets, {'target_name': 'rack'}), 1)
        self.assertEqual(self.payload.match_target_id(
            targets, {'ups': 'whatever', 'ups_name': 'ups2', 'host': '10.0.0.6'}), 2)
        self.assertEqual(self.payload.match_target_id(
            targets, {'ups': 'ups2', 'source_ip': '10.0.0.6'}), 2)

    # -- #198 false LOWBATT on on-battery transitions ------------------------------

    def transitions(self, target_id, *samples):
        events = []
        for sample in samples:
            events.append(self.power.collect_power_transition_events(target_id, sample))
        return events

    def test_ob_without_threshold_is_not_low_battery(self):
        for index, low in enumerate((None, 0, 0.0, '', 'n/a', 100, 150)):
            with self.subTest(battery_charge_low=low):
                target_id = 9000 + index
                events = self.transitions(
                    target_id,
                    {'ups_status': 'OL', 'battery_charge': 100.0, 'battery_charge_low': low},
                    {'ups_status': 'OB DISCHRG', 'battery_charge': 99.0, 'battery_charge_low': low},
                )
                self.assertEqual(events[-1], ['ONBATT'])

    def test_ob_below_real_threshold_and_lb_flag_still_low_battery(self):
        events = self.transitions(
            101,
            {'ups_status': 'OL', 'battery_charge': 100.0, 'battery_charge_low': 20.0},
            {'ups_status': 'OB', 'battery_charge': 60.0, 'battery_charge_low': 20.0},
            {'ups_status': 'OB', 'battery_charge': 19.0, 'battery_charge_low': 20.0},
        )
        self.assertEqual(events[1:], [['ONBATT'], ['LOWBATT']])
        events = self.transitions(
            102,
            {'ups_status': 'OL', 'battery_charge': 100.0},
            {'ups_status': 'OB LB', 'battery_charge': 90.0},
        )
        self.assertEqual(events[-1], ['ONBATT', 'LOWBATT'])

    def test_event_sanity_battery_low(self):
        battery_low = self.sanity._battery_low
        self.assertFalse(battery_low({'battery_charge': 99, 'battery_charge_low': 0}, set()))
        self.assertFalse(battery_low({'battery_charge': 99}, set()))
        # A real 0 % charge used to be skipped by `or` and read as missing.
        self.assertTrue(battery_low({'battery_charge': 0, 'battery_charge_low': 10}, set()))
        self.assertTrue(battery_low({'battery.charge': '8', 'battery.charge.low': '10'}, set()))
        self.assertTrue(battery_low({}, {'LB'}))

    def test_auto_suggestion_does_not_borrow_standard_variables(self):
        suggest = self.renamer.suggest_source_for_canonical
        available = ['ups.status', 'input.voltage', 'ups.realpower', 'ups.load']
        self.assertIsNone(suggest('ups_beeper_status', available))
        self.assertIsNone(suggest('ups_watchdog_status', available))
        self.assertEqual(suggest('ups_status', available), 'ups.status')

    def test_stale_renamer_mapping_cannot_fill_threshold_with_live_charge(self):
        self.assertTrue(self.renamer.is_live_reading_for_threshold('battery_charge_low', 'battery.charge'))
        self.assertFalse(self.renamer.is_live_reading_for_threshold('battery_charge_low', 'battery.charge.low'))
        # Vendor-specific sources stay allowed for manual mappings.
        self.assertFalse(self.renamer.is_live_reading_for_threshold('battery_charge_low', 'ups.battery.lowlevel'))
        self.assertFalse(self.renamer.is_live_reading_for_threshold('battery_charge', 'battery.charge'))

        stale_rows = {'battery_charge_low': 'battery.charge', 'ups_load': 'vendor.load.pct'}
        raw = {'battery.charge': '97', 'ups.status': 'OB', 'vendor.load.pct': '41'}
        with patch.object(self.renamer, 'target_mapping_sources', return_value=stale_rows):
            payload = self.renamer.canonicalize_payload(raw, target_id=5)
        self.assertNotIn('battery_charge_low', payload)
        self.assertEqual(payload['battery_charge'], 97.0)
        self.assertEqual(payload['ups_load'], 41.0)


if __name__ == '__main__':
    unittest.main()
