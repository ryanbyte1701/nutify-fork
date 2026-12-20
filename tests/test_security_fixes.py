"""Tests for security-review fixes (F1 setup lock, F7 admin writes, F9 redirect, F6 sessions)."""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1] / 'nutify'
sys.path.insert(0, str(ROOT))


class AdminWriteRuleTests(unittest.TestCase):
    def test_writes_need_admin(self):
        from core.auth.api_guard import _is_admin_only_path as admin_only

        self.assertTrue(admin_only('/api/settings/nutify', {'POST'}))
        self.assertTrue(admin_only('/api/events/delete/all', {'DELETE'}))
        self.assertTrue(admin_only('/api/settings/report/schedules', {'POST'}))
        self.assertTrue(admin_only('/api/multi-nut/targets', {'POST'}))
        self.assertFalse(admin_only('/api/settings/nutify', {'GET'}))
        self.assertFalse(admin_only('/api/multi-nut/active-target', {'POST'}))
        self.assertFalse(admin_only('/api/events/acknowledge/4', {'POST'}))
        self.assertFalse(admin_only('/api/multi-nut/targets/2/poll-now', {'POST'}))


class SafeNextTests(unittest.TestCase):
    def test_only_relative_paths(self):
        from core.auth.routes import _safe_next

        self.assertEqual(_safe_next('/battery'), '/battery')
        for bad in ('https://evil.example/', '//evil.example', '/\\evil.example', 'javascript:alert(1)', ''):
            self.assertIsNone(_safe_next(bad), bad)


class LoginAccountsExistTests(unittest.TestCase):
    def _run(self, db_path):
        import core.auth as auth

        with mock.patch('core.settings.DB_URI', f'sqlite:///{db_path}'):
            return auth.login_accounts_exist()

    def test_missing_db_and_table_are_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(self._run(os.path.join(tmp, 'none.sqlite')))
            path = os.path.join(tmp, 'db.sqlite')
            sqlite3.connect(path).close()
            self.assertFalse(self._run(path))

    def test_active_account_locks_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'db.sqlite')
            with sqlite3.connect(path) as conn:
                conn.execute('CREATE TABLE orm_login (id INTEGER PRIMARY KEY, is_active BOOLEAN)')
                conn.execute('INSERT INTO orm_login (is_active) VALUES (0)')
            self.assertFalse(self._run(path))
            with sqlite3.connect(path) as conn:
                conn.execute('INSERT INTO orm_login (is_active) VALUES (1)')
            self.assertTrue(self._run(path))

    def test_corrupt_db_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'db.sqlite')
            Path(path).write_bytes(b'not a database' * 100)
            self.assertTrue(self._run(path))


class AccountSignatureTests(unittest.TestCase):
    def test_changes_on_password_role_or_status(self):
        from types import SimpleNamespace
        from core.auth import account_signature

        user = SimpleNamespace(id=2, password_hash='h1', role='user', is_admin=False, is_active=True)
        base = account_signature(user)
        for field, value in (('password_hash', 'h2'), ('role', 'administrator'), ('is_admin', True), ('is_active', False)):
            changed = SimpleNamespace(**{**user.__dict__, field: value})
            self.assertNotEqual(base, account_signature(changed), field)


class TrustedHeaderTests(unittest.TestCase):
    def setUp(self):
        from flask import Flask
        import core.auth.network_policy as np

        self.app = Flask(__name__)
        np._parse_networks.cache_clear()
        self.env = mock.patch.dict(os.environ, {'AUTH_TRUSTED_HEADER': 'Remote-User', 'TRUSTED_PROXIES': '10.0.0.2/32'})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        import core.auth.network_policy as np

        np._parse_networks.cache_clear()

    def username(self, remote, value):
        from core.auth.trusted_header import resolve_header_username

        with self.app.test_request_context('/', headers={'Remote-User': value}, environ_base={'REMOTE_ADDR': remote}):
            return resolve_header_username()

    def test_only_from_trusted_proxy(self):
        self.assertEqual(self.username('10.0.0.2', 'alice'), 'alice')
        self.assertIsNone(self.username('10.0.0.3', 'alice'))

    def test_rejects_odd_usernames(self):
        for bad in ("admin' or 1=1", 'a b', '', 'x' * 101):
            self.assertIsNone(self.username('10.0.0.2', bad), bad)


if __name__ == '__main__':
    unittest.main()
