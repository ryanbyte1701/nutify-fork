"""Hardening checks: NUT passwords stay off the command line, webhook URLs are web URLs.

Run with: python -m unittest discover -s tests -v
"""

import importlib.util
import os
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
        stdin = kwargs.get('stdin')
        # What the client would read: the pipe's contents, or nothing.
        kwargs['stdin_data'] = os.read(stdin, 1024).decode() if isinstance(stdin, int) and stdin >= 0 else ''
        self.calls.append((list(cmd), kwargs))
        return subprocess.CompletedProcess(cmd, 0, 'Password: OK\n', '')

    def test_password_goes_to_stdin_not_argv(self):
        result = self.mod.run_nut_client('upscmd', ['ups@host', 'beeper.toggle'], 'admin', 's3cr3t!',
                                         runner=self.runner)
        argv, kwargs = self.calls[0]
        self.assertEqual(argv, ['upscmd', '-u', 'admin', 'ups@host', 'beeper.toggle'])
        self.assertNotIn('-p', argv)
        self.assertNotIn('s3cr3t!', ' '.join(argv))
        self.assertEqual(kwargs['stdin_data'], 's3cr3t!\n')
        self.assertNotIn('input', kwargs)  # input= hangs under eventlet
        # No controlling terminal, so the client reads the password from stdin.
        self.assertTrue(kwargs['start_new_session'])
        self.assertEqual(result.stdout, 'OK\n')

    def test_no_user_sends_no_credentials(self):
        self.mod.run_nut_client('upscmd', ['-l', 'ups@host'], None, 'ignored', runner=self.runner)
        argv, kwargs = self.calls[0]
        self.assertEqual(argv, ['upscmd', '-l', 'ups@host'])
        self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)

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


class UpsdPasswordTests(unittest.TestCase):
    """upsd.users passwords may be quoted or bare (upstream 0.4.0 fix)."""

    def setUp(self):
        import re
        from typing import Optional

        src = (APP_DIR / 'core/db/nut_parser.py').read_text()
        start, end = src.index('_UPSD_PASSWORD_RE ='), src.index('def get_upsd_users')
        self.ns = {'re': re, 'Optional': Optional}
        exec(src[start:end], self.ns)

    def test_forms(self):
        parse = self.ns['parse_upsd_password']
        cases = {
            '  password = "se cret"\n': 'se cret',
            '  password = secret   # comment\n': 'secret',
            "  password = 'abc'\n": 'abc',
            '  password=pw\n': 'pw',
            '  password = "a\\"b"\n': 'a"b',
            '  # password = old\n  password = new\n': 'new',
            '  upsmon primary\n': None,
        }
        for block, expected in cases.items():
            self.assertEqual(parse(block), expected, block)


class TargetPurgeTests(unittest.TestCase):
    def setUp(self):
        from sqlalchemy import create_engine, text
        from sqlalchemy.orm import Session

        self.text = text
        self.engine = create_engine('sqlite://')
        with self.engine.begin() as conn:
            conn.execute(text('CREATE TABLE ups_monitor_targets (id INTEGER PRIMARY KEY, name TEXT)'))
            conn.execute(text('CREATE TABLE ups_opt_energy_rates (id INTEGER PRIMARY KEY, target_id INTEGER, v TEXT)'))
            conn.execute(text('CREATE TABLE ups_events (id INTEGER PRIMARY KEY, target_id INTEGER, ups_name TEXT)'))
            conn.execute(text('CREATE TABLE ups_unrelated (id INTEGER PRIMARY KEY, v TEXT)'))
            conn.execute(text("INSERT INTO ups_monitor_targets VALUES (1,'a'),(2,'b')"))
            conn.execute(text("INSERT INTO ups_opt_energy_rates (target_id, v) VALUES (2,'x'),(1,'y'),(NULL,'global')"))
            conn.execute(text("INSERT INTO ups_events (target_id, ups_name) VALUES (2,'b'),(2,'b'),(1,'a')"))
            conn.execute(text("INSERT INTO ups_unrelated (v) VALUES ('keep')"))
        self.session = Session(self.engine)
        self.mod = _load('target_purge_under_test', 'core/multi_nut/target_purge.py')

    def tearDown(self):
        self.session.close()

    def count(self, sql):
        return self.session.execute(self.text(sql)).scalar()

    def test_rows_of_deleted_target_removed_and_others_kept(self):
        touched = self.mod.purge_target_rows(self.session, 2)
        self.session.commit()
        self.assertEqual(sorted(touched), ['ups_events', 'ups_opt_energy_rates'])
        self.assertEqual(self.count('SELECT COUNT(*) FROM ups_opt_energy_rates WHERE target_id = 2'), 0)
        self.assertEqual(self.count('SELECT COUNT(*) FROM ups_opt_energy_rates'), 2)  # target 1 + global
        self.assertEqual(self.count('SELECT COUNT(*) FROM ups_events'), 1)
        self.assertEqual(self.count('SELECT COUNT(*) FROM ups_monitor_targets'), 2)  # caller deletes the target
        self.assertEqual(self.count('SELECT COUNT(*) FROM ups_unrelated'), 1)

    def test_in_memory_state_forgotten(self):
        power = ModuleType('core.multi_nut.power_events')
        power._target_states = {2: 'OB', 1: 'OL'}
        power._communication_states = {2: 'lost'}
        notes = ModuleType('core.multi_nut.notifications')
        notes._recent_event_dispatches = {(2, 'ONBATT'): 1.0, (1, 'ONBATT'): 2.0}
        rates = ModuleType('core.energy.rate_store')
        rates._cache = {'rules:2': 1, 'rules:1': 2}
        with patch.dict(sys.modules, {
            'core.multi_nut.power_events': power,
            'core.multi_nut.notifications': notes,
            'core.energy.rate_store': rates,
        }):
            with patch('importlib.import_module', side_effect=ImportError):
                self.mod.forget_target_state(2)
        self.assertEqual(power._target_states, {1: 'OL'})
        self.assertEqual(power._communication_states, {})
        self.assertEqual(notes._recent_event_dispatches, {(1, 'ONBATT'): 2.0})
        self.assertEqual(rates._cache, {})  # TTL cache: emptied, refills on next read
