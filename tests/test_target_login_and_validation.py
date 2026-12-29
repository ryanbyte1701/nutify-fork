"""Multi-NUT target hardening and the optional per-target NUT login.

* command_path / ups_name / host can no longer turn the upsc call into
  arbitrary program execution (POST /api/multi-nut/targets/test ran
  ``/usr/bin/python3 -c ...`` before this fix).
* The per-target login validates input, keeps the password write-only and
  checks a login without changing anything on the NUT server.

Run with: python -m unittest discover -s tests -v
"""

import numpy  # noqa: F401  numpy 2 cannot be imported twice in one process; load it before any
import pandas  # noqa: F401  sys.modules patch below can remove and re-import it
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import importlib

ROOT = Path(__file__).resolve().parents[1] / 'nutify'


def _load(name):
    """Import a real module without leaving it (or core.*) in sys.modules,
    so other test files can still install their stubs."""
    with mock.patch.dict(sys.modules), mock.patch.object(sys, 'path', [str(ROOT), *sys.path]), \
            mock.patch.dict(os.environ, SECRET_KEY='test-only-not-for-production'):
        return importlib.import_module(name)


tv = _load('core.multi_nut.target_validation')
tc = _load('core.multi_nut.target_credentials')


class UpscCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.default = '/usr/bin/upsc'

    def _exe(self, name):
        path = os.path.join(self.tmp.name, name)
        with open(path, 'w') as handle:
            handle.write('#!/bin/sh\n')
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    def test_other_programs_fall_back_to_default(self):
        for value in ('/usr/bin/python3', '/bin/sh', 'python3', 'upsc', '', None, '../upsc', self._exe('id')):
            self.assertEqual(tv.safe_upsc_command(value, self.default), self.default, value)

    def test_symlink_named_upsc_to_another_program_is_refused(self):
        target = self._exe('evil')
        link = os.path.join(self.tmp.name, 'upsc')
        os.symlink(target, link)
        self.assertEqual(tv.safe_upsc_command(link, self.default), self.default)

    def test_real_upsc_elsewhere_is_kept(self):
        path = self._exe('upsc')
        self.assertEqual(tv.safe_upsc_command(path, self.default), path)


class NameHostTests(unittest.TestCase):
    def test_ups_names(self):
        for good in ('GameRoom', 'ups', 'apc_1', 'rack-2.a'):
            self.assertEqual(tv.validate_ups_name(good), good)
        for bad in ('-cimport os', '-l', 'a b', 'ups;rm', '', 'x' * 200, 'a@b'):
            with self.assertRaises(ValueError, msg=bad):
                tv.validate_ups_name(bad)

    def test_hosts(self):
        for good in ('10.20.10.254', 'localhost', 'nas.lan', 'fe80::1', '[fe80::1]', 'gr-ups-nut'):
            self.assertEqual(tv.validate_host(good), good)
        for bad in ('-oProxyCommand', 'a b', 'host;id', '', '$(id)'):
            with self.assertRaises(ValueError, msg=bad):
                tv.validate_host(bad)


class RunUpscCommandTests(unittest.TestCase):
    def test_runner_never_executes_a_supplied_program(self):
        connection = _load('core.multi_nut.connection')

        calls = []

        def fake_run(argv, **kwargs):
            calls.append(argv)
            raise FileNotFoundError('not installed in tests')

        with mock.patch.object(connection.subprocess, 'run', fake_run):
            ok, _payload, error = connection.run_upsc_command(
                '-cimport os;os.system("id")#', 'localhost', command_path='/usr/bin/python3'
            )
            self.assertFalse(ok)
            self.assertIn('UPS identifier', error)
            self.assertEqual(calls, [])

            connection.run_upsc_command('GameRoom', '127.0.0.1', 3494, command_path='/usr/bin/python3')
            self.assertTrue(calls)
            self.assertNotIn('python', calls[0][0])
            self.assertEqual(calls[0][1], 'GameRoom@127.0.0.1:3494')


class CredentialPayloadTests(unittest.TestCase):
    def empty(self, **kw):
        return tc.TargetCredentials(target_id=1, **kw)

    def test_new_login_needs_both_parts(self):
        self.assertEqual(tc.validate_payload({'username': 'monuser', 'password': 'secret'}, self.empty()),
                         ('monuser', 'secret'))
        with self.assertRaises(ValueError):
            tc.validate_payload({'username': 'monuser'}, self.empty())
        with self.assertRaises(ValueError):
            tc.validate_payload({'password': 'secret'}, self.empty())

    def test_keep_and_clear(self):
        stored = self.empty(username='monuser', has_password=True)
        self.assertEqual(tc.validate_payload({'username': 'other'}, stored), ('other', None))
        self.assertEqual(tc.validate_payload({'clear': True}, stored), ('', ''))

    def test_rejects_spaces_and_control_characters(self):
        for payload in ({'username': 'mon user', 'password': 'x'},
                        {'username': 'monuser', 'password': 'two words'},
                        {'username': 'mon\nuser', 'password': 'x'},
                        {'username': 'monuser', 'password': 'a' * 200},
                        {'username': 5, 'password': 'x'}):
            with self.assertRaises(ValueError, msg=payload):
                tc.validate_payload(payload, self.empty())

    def test_api_dict_never_has_password(self):
        data = self.empty(username='monuser', has_password=True).to_dict()
        self.assertNotIn('password', data)
        self.assertTrue(data['configured'])


class FakeSocket:
    """Replies like upsd: a script of responses per command prefix."""

    def __init__(self, replies):
        self.replies = replies
        self.sent = []

    def settimeout(self, _):
        pass

    def makefile(self, _mode):
        return self

    def write(self, data):
        self.sent.append(data.decode().strip())

    def flush(self):
        pass

    def readline(self):
        command = self.sent[-1]
        for prefix, reply in self.replies:
            if command.startswith(prefix):
                return (reply + '\n').encode()
        return b'OK\n'

    def close(self):
        pass


def connector(replies, made):
    def connect(_addr, _timeout):
        sock = FakeSocket(replies)
        made.append(sock)
        return sock
    return connect


class ProbeLoginTests(unittest.TestCase):
    def probe(self, replies):
        made = []
        result = tc.probe_login('10.0.0.5', 3493, 'ups', 'monuser', 'secret', connect=connector(replies, made))
        return result, made

    def test_settings_account(self):
        result, made = self.probe([('SET VAR', 'ERR VAR-NOT-SUPPORTED')])
        self.assertTrue(result['success'])
        self.assertEqual(result['level'], 'settings')
        self.assertEqual(len(made), 1)
        # Only a probe on a variable that does not exist; never INSTCMD.
        self.assertFalse(any(line.startswith('INSTCMD') for line in made[0].sent))

    def test_monitor_account(self):
        result, _ = self.probe([('SET VAR', 'ERR ACCESS-DENIED'), ('LOGIN', 'OK')])
        self.assertTrue(result['success'])
        self.assertEqual(result['level'], 'monitor')

    def test_wrong_password(self):
        result, _ = self.probe([('SET VAR', 'ERR ACCESS-DENIED'), ('LOGIN', 'ERR ACCESS-DENIED')])
        self.assertFalse(result['success'])
        self.assertEqual(result['level'], 'denied')

    def test_unknown_ups(self):
        result, _ = self.probe([('SET VAR', 'ERR UNKNOWN-UPS')])
        self.assertFalse(result['success'])
        self.assertIn('does not know', result['message'])

    def test_unreachable(self):
        def refuse(_addr, _timeout):
            raise ConnectionRefusedError('refused')
        result = tc.probe_login('10.0.0.5', 3493, 'ups', 'u', 'p', connect=refuse)
        self.assertEqual(result['level'], 'unreachable')


class WebhookDefaultTests(unittest.TestCase):
    def test_new_webhooks_verify_tls_by_default(self):
        source = (ROOT / 'core/extranotifs/webhook/db.py').read_text()
        self.assertIn("verify_ssl=bool(config_data.get('verify_ssl', True))", source)


if __name__ == '__main__':
    unittest.main()


class TodayWindowTests(unittest.TestCase):
    """Today's From/To times from the period menu narrow the query window."""

    def test_today_uses_chosen_times(self):
        import pytz
        from datetime import datetime as dt

        proxy = _load('core.multi_nut.domain_proxy')
        tz = pytz.timezone('America/Phoenix')
        fixed_now = tz.localize(dt(2026, 12, 21, 10, 30))

        class FakeDatetime(dt):
            @classmethod
            def now(cls, tz=None):
                return fixed_now

        with mock.patch.object(proxy, 'datetime', FakeDatetime):
            start, end = proxy._normalize_period_window(tz, 'today', '08:00', '09:00')
            self.assertEqual((start.hour, start.minute, end.hour, end.minute), (8, 0, 9, 0))
            # A To time later than now is capped at now.
            _start, end = proxy._normalize_period_window(tz, 'today', '08:00', '23:00')
            self.assertEqual((end.hour, end.minute), (10, 30))
            # Without times it is still midnight to now.
            start, end = proxy._normalize_period_window(tz, 'today')
            self.assertEqual((start.hour, end.hour, end.minute), (0, 10, 30))
