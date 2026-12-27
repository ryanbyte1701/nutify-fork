"""Generated NUT configs must never ship default/guessable upsd credentials.

Covers the setup wizard preview endpoint and the template manager: blank or
well-known default passwords ('monpass', 'adminpass', 'secret' for admin) are
replaced with random ones, and upsd.users / upsmon.conf stay consistent.

Run with: python -m unittest discover -s tests -v
"""

import numpy  # noqa: F401  numpy 2 cannot be imported twice in one process; load it before any
import pandas  # noqa: F401  sys.modules patch below can remove and re-import it
from contextlib import ExitStack
import importlib
import os
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

from flask import Flask


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'


def upsd_passwords(upsd_users):
    """Map [user] -> password from upsd.users content."""
    result = {}
    current = None
    for line in upsd_users.splitlines():
        header = re.match(r'^\s*\[([^\]]+)\]\s*$', line)
        if header:
            current = header.group(1)
            continue
        password = re.match(r'^\s*password\s*=\s*"([^"]*)"', line)
        if password and current:
            result[current] = password.group(1)
    return result


def monitor_lines(upsmon_conf):
    return [line.split() for line in upsmon_conf.splitlines() if line.startswith('MONITOR ')]


class NutCredentialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        # Import the real modules, but drop them from sys.modules afterwards so
        # other test files can import their own stubbed variants.
        cls.stack.enter_context(patch.dict(sys.modules))
        cls.stack.enter_context(patch.dict(os.environ, SECRET_KEY='test-only-not-for-production'))
        sys.path.insert(0, str(APP_DIR))
        cls.addClassCleanup(sys.path.remove, str(APP_DIR))
        cls.routes = importlib.import_module('core.nut_config.routes')
        cls.conf_manager = importlib.import_module('core.nut_config.conf_manager')
        app = Flask(__name__)
        app.config['SECRET_KEY'] = 'test-only'
        app.register_blueprint(cls.routes.nut_config_bp)
        cls.client = app.test_client()
        cls.app = app

    def preview(self, **payload):
        response = self.client.post('/nut_config/api/setup/generate-preview', json=payload)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        body = response.get_json()
        self.assertEqual(body['status'], 'success', body)
        return body['config_files']

    def assert_secure_and_consistent(self, files, admin_user='admin', monitor_user='monuser'):
        users = upsd_passwords(files['upsd.users'])
        self.assertIn(admin_user, users)
        self.assertIn(monitor_user, users)
        for password in users.values():
            self.assertNotIn(password, {'', 'monpass', 'adminpass'})
            self.assertGreaterEqual(len(password), 16)
        self.assertNotEqual(users[admin_user], users[monitor_user])
        lines = monitor_lines(files['upsmon.conf'])
        self.assertTrue(lines, files['upsmon.conf'])
        for parts in lines:
            # MONITOR ups@host 1 user password role
            self.assertEqual(parts[3], monitor_user, parts)
            self.assertEqual(parts[4], users[monitor_user], parts)
        return users

    def test_netserver_defaults_generate_random_passwords(self):
        files = self.preview(mode='netserver', ups_name='ups', ups_driver='usbhid-ups',
                             ups_port='auto', admin_password='adminpass',
                             monitor_password='monpass')
        self.assertIn('LISTEN 0.0.0.0', files['upsd.conf'])
        self.assert_secure_and_consistent(files)

    def test_netserver_blank_and_secret_admin_password_replaced(self):
        for admin_password in ('', 'secret', '  ', None):
            with self.subTest(admin_password=admin_password):
                files = self.preview(mode='netserver', ups_name='ups', admin_password=admin_password)
                self.assert_secure_and_consistent(files)

    def test_each_generation_gets_new_passwords(self):
        first = upsd_passwords(self.preview(mode='netserver', ups_name='ups')['upsd.users'])
        second = upsd_passwords(self.preview(mode='netserver', ups_name='ups')['upsd.users'])
        self.assertNotEqual(first['admin'], second['admin'])
        self.assertNotEqual(first['monuser'], second['monuser'])

    def test_user_chosen_passwords_are_kept(self):
        files = self.preview(mode='netserver', ups_name='ups', admin_user='boss',
                             admin_password='Correct-Horse-Battery-1',
                             monitor_password='Staple-Monitor-2')
        users = upsd_passwords(files['upsd.users'])
        self.assertEqual(users['boss'], 'Correct-Horse-Battery-1')
        self.assertEqual(users['monuser'], 'Staple-Monitor-2')
        self.assertIn('monuser Staple-Monitor-2 master', files['upsmon.conf'])

    def test_synology_monitor_secret_is_allowed(self):
        files = self.preview(mode='netserver', ups_name='ups', monitor_password='secret',
                             admin_password='secret')
        users = upsd_passwords(files['upsd.users'])
        self.assertEqual(users['monuser'], 'secret')
        self.assertNotEqual(users['admin'], 'secret')

    def test_standalone_defaults_generate_random_passwords(self):
        files = self.preview(mode='standalone', ups_name='ups', monitor_password='monpass',
                             admin_password='adminpass')
        self.assert_secure_and_consistent(files)

    def test_multi_target_local_monitor_lines_match_upsd_users(self):
        files = self.preview(
            mode='netserver', ups_name='ups1', monitoring_profile='multi',
            multi_topology='mixed',
            multi_targets=[
                {'ups_name': 'ups1', 'connection_type': 'local_usb_serial', 'is_primary': True},
                {'ups_name': 'ups2', 'connection_type': 'local_usb_serial',
                 'local_driver': 'usbhid-ups', 'local_port': 'auto'},
            ],
        )
        users = self.assert_secure_and_consistent(files)
        self.assertIn('upsmon ups2 = master', files['upsd.users'])
        names = {parts[1] for parts in monitor_lines(files['upsmon.conf'])}
        self.assertIn('ups2@localhost', names)
        self.assertNotIn('monpass', files['upsmon.conf'])
        self.assertEqual(len(users), 2)

    def test_netclient_keeps_remote_credentials(self):
        files = self.preview(mode='netclient', remote_ups_name='ups', remote_host='nas.lan',
                             remote_user='monuser', remote_password='secret')
        self.assertIn('monuser secret slave', files['upsmon.conf'])

    def test_conf_manager_fills_missing_passwords_consistently(self):
        manager = self.conf_manager.NUTConfManager(
            str(APP_DIR / 'core' / 'nut_config' / 'conf_templates'))
        with self.app.app_context():
            files = manager.get_conf_files('netserver', {
                'UPS_NAME': 'ups', 'ADMIN_USERNAME': 'admin', 'MONITOR_USERNAME': 'monuser',
                'UPS_HOST': 'localhost', 'LISTEN_ADDRESS': '0.0.0.0', 'LISTEN_PORT': '3493',
                'ADMIN_PASSWORD': 'adminpass', 'ADDITIONAL_USERS': '',
            })
        self.assertNotIn('{{', files['upsd.users'] + files['upsmon.conf'])
        self.assert_secure_and_consistent(files)

    def test_extend_upsd_users_never_defaults_to_monpass(self):
        content = self.routes.extend_upsd_users_monitor_permissions('', 'ups', [])
        self.assertNotIn('monpass', content)
        self.assertGreaterEqual(len(upsd_passwords(content)['monuser']), 16)

    def test_extract_upsd_user_password(self):
        content = '[admin]\n    password = "a1"\n[monuser]\n    password = "m2"\n    upsmon ups = master\n'
        self.assertEqual(self.routes.extract_upsd_user_password(content, 'monuser'), 'm2')
        self.assertEqual(self.routes.extract_upsd_user_password(content, 'admin'), 'a1')
        self.assertIsNone(self.routes.extract_upsd_user_password(content, 'nobody'))


if __name__ == '__main__':
    unittest.main()
