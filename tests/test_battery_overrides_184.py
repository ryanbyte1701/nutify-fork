"""#184: user-defined battery type/dates per target and battery age.

Run with: python -m unittest discover -s tests -v
Uses a temporary SQLite database only.
"""

from datetime import date
import importlib
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'


def module(name, **attributes):
    result = ModuleType(name)
    result.__path__ = [str(APP_DIR.joinpath(*name.split('.')))]
    result.__dict__.update(attributes)
    return result


class BatteryOverrideTests(unittest.TestCase):
    TODAY = date(2026, 12, 19)

    @classmethod
    def setUpClass(cls):
        with patch.dict(sys.modules, {name: module(name) for name in ('core', 'core.battery')}):
            cls.overrides = importlib.import_module('core.battery.overrides')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.engine = create_engine('sqlite:///' + os.path.join(self.tmp.name, 'nutify.db'))
        self.addCleanup(self.engine.dispose)

    def test_date_parsing_formats(self):
        parse = self.overrides.parse_battery_date
        self.assertEqual(parse('2023-04-05'), date(2023, 4, 5))
        self.assertEqual(parse('2023/04/05'), date(2023, 4, 5))
        self.assertEqual(parse('04/05/23'), date(2023, 4, 5))   # APC mm/dd/yy
        self.assertEqual(parse('05.04.2023'), date(2023, 4, 5))
        self.assertIsNone(parse('0000/00/00'))
        self.assertIsNone(parse('N/A'))
        self.assertIsNone(parse(''))
        self.assertIsNone(parse('1970/01/01'))  # firmware reset placeholder

    def test_battery_age(self):
        age = self.overrides.compute_battery_age
        self.assertEqual(age(date(2023, 12, 20), self.TODAY)['text'], '2 years 11 months')
        self.assertEqual(age(date(2023, 12, 19), self.TODAY)['text'], '3 years')
        self.assertEqual(age(date(2026, 12, 1), self.TODAY)['text'], '0 months')
        self.assertEqual(age(date(2025, 11, 19), self.TODAY)['text'], '1 year 1 month')
        self.assertIsNone(age(date(2027, 1, 1), self.TODAY))
        self.assertIsNone(age(None, self.TODAY))

    def test_validation(self):
        clean, errors = self.overrides.validate_override_payload(
            {'battery_type': ' LiFePO4 ', 'install_date': '2024-03-01', 'mfr_date': ''}, today=self.TODAY)
        self.assertEqual(errors, {})
        self.assertEqual(clean, {'battery_type': 'LiFePO4', 'install_date': '2024-03-01', 'mfr_date': None})
        _, errors = self.overrides.validate_override_payload(
            {'install_date': '2030-01-01', 'mfr_date': 'yesterday', 'battery_type': 'x' * 65}, today=self.TODAY)
        self.assertEqual(set(errors), {'install_date', 'mfr_date', 'battery_type'})
        _, errors = self.overrides.validate_override_payload(
            {'battery_type': 'Pb<script>'}, today=self.TODAY)
        self.assertIn('battery_type', errors)
        _, errors = self.overrides.validate_override_payload(
            {'install_date': '2024-01-01', 'mfr_date': '2024-06-01'}, today=self.TODAY)
        self.assertIn('mfr_date', errors)

    def test_resolution_prefers_user_values_and_falls_back_to_nut(self):
        nut = {'battery_type': 'PbAc', 'battery_date': '2019/05/01', 'battery_mfr_date': '2001/01/01'}
        info = self.overrides.resolve_battery_info(nut, {'mfr_date': '2019-03-01'}, self.TODAY)
        fields = info['fields']
        self.assertEqual((fields['battery_type']['value'], fields['battery_type']['source']), ('PbAc', 'nut'))
        self.assertEqual((fields['mfr_date']['value'], fields['mfr_date']['source']), ('2019-03-01', 'user'))
        self.assertEqual(fields['mfr_date']['nut_value'], '2001/01/01')
        self.assertEqual(info['age']['source'], 'nut')
        self.assertEqual(info['age']['years'], 7)

        info = self.overrides.resolve_battery_info(nut, {'install_date': '2025-06-19'}, self.TODAY)
        self.assertEqual((info['age']['text'], info['age']['source']), ('1 year 6 months', 'user'))

        empty = self.overrides.resolve_battery_info({}, {}, self.TODAY)
        self.assertIsNone(empty['age'])
        self.assertIsNone(empty['fields']['battery_type']['value'])

    def test_storage_is_per_target_and_merges(self):
        save, get = self.overrides.save_override, self.overrides.get_override
        save(3, {'battery_type': 'LiFePO4', 'install_date': '2024-01-02'}, engine=self.engine)
        save(4, {'battery_type': 'PbAc'}, engine=self.engine)
        save(3, {'mfr_date': '2023-11-30'}, engine=self.engine)  # partial update keeps other fields
        stored = get(3, engine=self.engine)
        stored.pop('updated_at')
        self.assertEqual(stored, {'battery_type': 'LiFePO4', 'install_date': '2024-01-02', 'mfr_date': '2023-11-30'})
        self.assertEqual(get(4, engine=self.engine)['battery_type'], 'PbAc')
        self.assertEqual(get(None, engine=self.engine), {})
        # Clearing every field deletes the override.
        self.assertEqual(save(3, {'battery_type': None, 'install_date': None, 'mfr_date': None},
                              engine=self.engine), {})
        self.assertEqual(get(3, engine=self.engine), {})


if __name__ == '__main__':
    unittest.main()
