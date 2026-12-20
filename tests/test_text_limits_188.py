"""#188: longer, config-safe target names and UPS descriptions.

Run with: python -m unittest discover -s tests -v
"""

import importlib.util
from pathlib import Path
import unittest


PATH = Path(__file__).resolve().parents[1] / 'nutify' / 'core' / 'nut_config' / 'text_limits.py'


def load():
    spec = importlib.util.spec_from_file_location('nutify_text_limits', PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TextLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.limits = load()

    def test_long_description_up_to_255_is_kept(self):
        text = 'Rack A / APC Smart-UPS 3000 with NMC (' + 'x' * 200 + ')'
        self.assertEqual(self.limits.sanitize_conf_description(text), text[:255])
        self.assertEqual(len(self.limits.sanitize_conf_description('y' * 400)), 255)

    def test_description_cannot_break_out_of_config_value(self):
        hostile = 'UPS"\n    driver = "dummy-ups\\'
        cleaned = self.limits.sanitize_conf_description(hostile)
        self.assertNotIn('\n', cleaned)
        self.assertNotIn('"', cleaned)
        self.assertNotIn('\\', cleaned)
        self.assertEqual(cleaned, "UPS' driver = 'dummy-ups/")

    def test_fallback_when_empty(self):
        self.assertEqual(self.limits.sanitize_conf_description('  \n ', fallback='Local UPS'), 'Local UPS')
        self.assertEqual(self.limits.sanitize_conf_description(None, fallback='ups'), 'ups')

    def test_validation(self):
        validate = self.limits.validate_display_text
        self.assertIsNone(validate('Server room — UPS 1 "main"', 'Name'))
        self.assertIsNone(validate('n' * 255, 'Name'))
        self.assertIn('at most 255', validate('n' * 256, 'Name'))
        self.assertIn('line breaks', validate('a\nb', 'Name'))
        self.assertIn('double quotes', validate('a"b', 'Desc', forbid_quotes=True))


if __name__ == '__main__':
    unittest.main()
