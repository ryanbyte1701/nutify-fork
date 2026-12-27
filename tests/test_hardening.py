"""Hardening checks: NUT passwords stay off the command line, webhook URLs are web URLs.

Run with: python -m unittest discover -s tests -v
"""

import importlib.util
from pathlib import Path
import subprocess
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'


def _load(name, relative):
    spec = importlib.util.spec_from_file_location(name, APP_DIR / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NutClientExecTests(unittest.TestCase):
    def setUp(self):
        self.mod = _load('nut_client_exec_under_test', 'core/nut_client_exec.py')
        self.calls = []

    def runner(self, cmd, **kwargs):
        self.calls.append((list(cmd), kwargs))
        return subprocess.CompletedProcess(cmd, 0, 'Password: OK\n', '')

    def test_password_goes_to_stdin_not_argv(self):
        result = self.mod.run_nut_client('upscmd', ['ups@host', 'beeper.toggle'], 'admin', 's3cr3t!',
                                         runner=self.runner)
        argv, kwargs = self.calls[0]
        self.assertEqual(argv, ['upscmd', '-u', 'admin', 'ups@host', 'beeper.toggle'])
        self.assertNotIn('-p', argv)
        self.assertNotIn('s3cr3t!', ' '.join(argv))
        self.assertEqual(kwargs['input'], 's3cr3t!\n')
        # No controlling terminal, so the client reads the password from stdin.
        self.assertTrue(kwargs['start_new_session'])
        self.assertEqual(result.stdout, 'OK\n')

    def test_no_user_sends_no_credentials(self):
        self.mod.run_nut_client('upscmd', ['-l', 'ups@host'], None, 'ignored', runner=self.runner)
        argv, kwargs = self.calls[0]
        self.assertEqual(argv, ['upscmd', '-l', 'ups@host'])
        self.assertEqual(kwargs['input'], '')

    def test_output_never_contains_password(self):
        def echoing(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, '', 'Password: bad login for pw-123')

        result = self.mod.run_nut_client('upsrw', ['ups'], 'u', 'pw-123', runner=echoing)
        self.assertNotIn('pw-123', result.stderr)
        self.assertNotIn('Password:', result.stderr)


class WebhookUrlTests(unittest.TestCase):
    def setUp(self):
        stubs = {
            'core': ModuleType('core'),
            'core.extranotifs': ModuleType('core.extranotifs'),
            'core.extranotifs.webhook': ModuleType('core.extranotifs.webhook'),
            'core.logger': ModuleType('core.logger'),
            'core.notifications': ModuleType('core.notifications'),
            'core.multi_nut': ModuleType('core.multi_nut'),
            'core.multi_nut.target_scope': ModuleType('core.multi_nut.target_scope'),
        }
        stubs['core.extranotifs.webhook'].get_webhook_model = lambda: None
        stubs['core.logger'].webhook_logger = __import__('logging').getLogger('t')
        stubs['core.notifications'].NOTIFICATION_EVENT_TYPES = []
        stubs['core.notifications'].normalize_event_code = lambda v: v
        stubs['core.notifications'].normalize_render_mode = lambda v: v
        stubs['core.multi_nut.target_scope'].resolve_settings_target_id = lambda v=None: v
        patcher = patch.dict(sys.modules, stubs)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.db = _load('webhook_db_under_test', 'core/extranotifs/webhook/db.py')

    def test_web_urls_accepted(self):
        for url in ('https://discord.com/api/webhooks/1/abc', 'http://10.20.20.235:8123/api/webhook/x'):
            self.assertEqual(self.db.validate_webhook_url(f'  {url} '), url)

    def test_other_schemes_rejected(self):
        for url in ('file:///etc/passwd', 'ftp://host/x', 'gopher://h', 'javascript:alert(1)', 'https://', '', None,
                    '/relative/path'):
            with self.assertRaises(ValueError, msg=url):
                self.db.validate_webhook_url(url)


if __name__ == '__main__':
    unittest.main()
