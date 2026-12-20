"""#217: extra upsmon notification types and NOTIFYFLAG insertion.

Run with: python -m unittest discover -s tests -v
No NUT daemon, UPS or application database is required.
"""

import importlib
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'
TEMPLATES = APP_DIR / 'core' / 'nut_config' / 'conf_templates'


def module(name, **attributes):
    result = ModuleType(name)
    result.__path__ = [str(APP_DIR.joinpath(*name.split('.')))]
    result.__dict__.update(attributes)
    return result


class NotifyFlagTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        modules = {name: module(name) for name in ('core', 'core.events', 'core.notifications')}
        with patch.dict(sys.modules, modules):
            cls.path = importlib.import_module('core.events.notifier_path')
            cls.cards = importlib.import_module('core.notifications.cards')
            cls.catalog = importlib.import_module('core.notifications.event_types')

    def flags(self, content):
        return [line.split()[1] for line in content.splitlines()
                if line.strip().upper().startswith('NOTIFYFLAG')]

    def test_missing_flags_are_inserted_after_last_flag(self):
        content = ('NOTIFYCMD /n\nNOTIFYFLAG ONLINE SYSLOG+WALL+EXEC\n'
                   'NOTIFYFLAG ONBATT SYSLOG+WALL+EXEC\nDEBUG_MIN 2\n')
        result = self.path.apply_notifyflag_lines(content, ['ONLINE', 'ONBATT', 'OFF', 'NOTOFF'])
        lines = result.splitlines()
        self.assertEqual(lines[3], 'NOTIFYFLAG OFF SYSLOG+WALL+EXEC')
        self.assertEqual(lines[4], 'NOTIFYFLAG NOTOFF SYSLOG+WALL+EXEC')
        self.assertEqual(lines[-1], 'DEBUG_MIN 2')

    def test_insertion_is_idempotent_and_keeps_custom_flags(self):
        content = 'NOTIFYFLAG off IGNORE\n# NOTIFYFLAG CAL SYSLOG\n'
        once = self.path.apply_notifyflag_lines(content, ['OFF', 'CAL'])
        twice = self.path.apply_notifyflag_lines(once, ['OFF', 'CAL'])
        self.assertEqual(once, twice)
        self.assertIn('NOTIFYFLAG off IGNORE', once)       # user choice untouched
        self.assertEqual(self.flags(once).count('CAL'), 1)  # comment did not count
        self.assertEqual([f.upper() for f in self.flags(once)].count('OFF'), 1)

    def test_no_existing_flags_appends_at_end(self):
        result = self.path.apply_notifyflag_lines('POLLFREQ 5', ['ALARM'])
        self.assertEqual(result, 'POLLFREQ 5\nNOTIFYFLAG ALARM SYSLOG+WALL+EXEC\n')
        self.assertEqual(self.path.apply_notifyflag_lines('', ['ALARM']),
                         'NOTIFYFLAG ALARM SYSLOG+WALL+EXEC\n')

    def test_supported_types_depend_on_nut_version(self):
        unknown = self.path.supported_notifyflag_types(None)
        old = self.path.supported_notifyflag_types((2, 8, 1))
        new = self.path.supported_notifyflag_types((2, 8, 5))
        for types in (unknown, old, new):
            self.assertIn('OFF', types)
            self.assertIn('NOTBYPASS', types)
        self.assertNotIn('ALARM', old)
        self.assertNotIn('OVER', unknown)
        self.assertIn('ALARM', new)
        self.assertIn('NOTOVER', new)
        self.assertNotIn('ECO', new)  # not routed by Nutify

    def test_parse_nut_version(self):
        self.assertEqual(self.path.parse_nut_version('Network UPS Tools upsmon 2.8.1'), (2, 8, 1))
        self.assertEqual(self.path.parse_nut_version('Network UPS Tools upsmon 2.8.5.1-dirty'), (2, 8, 5))
        self.assertIsNone(self.path.parse_nut_version('upsmon disabled'))

    def test_templates_carry_flags_and_offduration_note(self):
        for name in ('upsmon.conf.standalone', 'upsmon.conf.netclient', 'upsmon.conf.netserver'):
            with self.subTest(template=name):
                content = (TEMPLATES / name).read_text()
                flags = self.flags(content)
                for event in ('OFF', 'NOTOFF', 'CAL', 'NOTCAL', 'BYPASS', 'NOTBYPASS',
                              'OVER', 'NOTOVER', 'ALARM', 'NOTALARM', 'FSD'):
                    self.assertEqual(flags.count(event), 1, event)
                self.assertIn('# OFFDURATION 30', content)
                # Nothing left to add for a 2.8.5 upsmon.
                full = self.path.supported_notifyflag_types((2, 8, 5))
                self.assertEqual(self.path.apply_notifyflag_lines(content, full), content)

    def test_event_mapping(self):
        normalize = self.cards.normalize_event_code
        self.assertEqual(normalize('fsd'), 'SHUTDOWN')
        self.assertEqual(normalize('OVERLOAD'), 'OVER')
        self.assertEqual(normalize('notoff'), 'NOTOFF')
        self.assertEqual(normalize(''), 'UNKNOWN')
        for event in self.catalog.NOTIFICATION_EVENT_TYPES:
            self.assertIn(event, self.cards.EVENT_CATALOG, event)
        self.assertEqual(len(set(self.catalog.NOTIFICATION_EVENT_TYPES)),
                         len(self.catalog.NOTIFICATION_EVENT_TYPES))

    def test_off_card_says_output_is_off(self):
        card = self.cards.build_notification_card('OFF', server_name='lab')
        self.assertEqual(card['type'], 'OFF')
        self.assertEqual(card['message'], 'UPS output is off.')
        self.assertEqual(card['severity'], 'critical')
        self.assertTrue(any('OFFDURATION' in line for line in card['details']))
        over = self.cards.build_notification_card('OVERLOAD')
        self.assertEqual(over['type'], 'OVER')


if __name__ == '__main__':
    unittest.main()
