"""msmtp must never receive a recipient it could parse as an option.

email_validator accepts addresses like ``--passwordeval=cmd#@example.com``;
without '--' msmtp would treat that as ``--passwordeval`` and run a command.

Run with: python -m unittest discover -s tests -v
"""

import numpy  # noqa: F401  numpy 2 cannot be imported twice in one process; load it before any
import pandas  # noqa: F401  sys.modules patch below can remove and re-import it
from contextlib import ExitStack
import importlib
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'
INJECTION = '--passwordeval=touch${IFS}/tmp/pwned#@example.com'
SMTP_SETTINGS = {
    'smtp_server': 'smtp.example.com', 'smtp_port': 587, 'username': '',
    'password': '', 'from_email': 'ups@example.com', 'from_name': 'UPS',
    'provider': '', 'tls': True, 'tls_starttls': True,
}


class MailRecipientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        # Real modules, removed from sys.modules afterwards for other test files.
        cls.stack.enter_context(patch.dict(sys.modules))
        cls.stack.enter_context(patch.dict(os.environ, SECRET_KEY='test-only-not-for-production'))
        sys.path.insert(0, str(APP_DIR))
        cls.addClassCleanup(sys.path.remove, str(APP_DIR))
        # core.db.ups <-> core.options form an import cycle that only resolves
        # in app-like order; importing the setup routes first mirrors that.
        importlib.import_module('core.nut_config.routes')
        cls.mail = importlib.import_module('core.mail.mail')

    def test_is_safe_mail_recipient(self):
        safe = self.mail.is_safe_mail_recipient
        for address in ('ops@example.com', ' ops@example.com ', 'a.b+tag@sub.example.org'):
            with self.subTest(address=address):
                self.assertTrue(safe(address))
        for address in (INJECTION, '-x@example.com', 'a b@example.com', 'a@exa\tmple.com',
                        'a@example.com\r\nBcc: evil@example.com', 'a\x00@example.com',
                        '', None, 'no-at-sign', 42):
            with self.subTest(address=address):
                self.assertFalse(safe(address))

    def test_email_validator_alone_accepts_the_payload(self):
        # Documents why the extra check is needed.
        from email_validator import validate_email
        validate_email(INJECTION, check_deliverability=False)

    def test_validate_emails_drops_option_like_addresses(self):
        with patch('email_validator.validate_email') as validate:
            validate.side_effect = lambda value, **_: MagicMock(email=value)
            result = self.mail.validate_emails([INJECTION, 'ops@example.com', '-v@example.com'])
        self.assertEqual(result, ['ops@example.com'])

    def run_send(self, recipients):
        process = MagicMock(returncode=0)
        process.communicate.return_value = ('', '')
        with patch.object(self.mail.os.path, 'exists', return_value=True), \
                patch.object(self.mail, 'get_msmtp_config', return_value='account default\n'), \
                patch.object(self.mail, 'build_html_email_message', return_value='Subject: x\n\nbody'), \
                patch.object(self.mail._subprocess_module, 'Popen', return_value=process) as popen:
            result = self.mail.send_email(recipients, 'Subject', '<p>hi</p>', dict(SMTP_SETTINGS))
        return result, popen

    def test_send_email_ends_options_before_recipients(self):
        (ok, _), popen = self.run_send('ops@example.com, noc@example.com')
        self.assertTrue(ok)
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[1], '-C')
        self.assertEqual(cmd[3:], ['--', 'ops@example.com', 'noc@example.com'])

    def test_send_email_rejects_injected_recipient(self):
        for recipients in (INJECTION, ['ops@example.com', INJECTION], 'ops@example.com,-X@e.com'):
            with self.subTest(recipients=recipients):
                (ok, message), popen = self.run_send(recipients)
                self.assertFalse(ok)
                self.assertIn('recipient', message.lower())
                popen.assert_not_called()

    def test_send_email_source_has_no_msmtp_call_without_double_dash(self):
        source = Path(self.mail.__file__).read_text()
        for line in source.splitlines():
            if 'MSMTP_PATH' in line and ('-C' in line):
                with self.subTest(line=line.strip()):
                    self.assertIn("'--'" if "'-C'" in line else '"--"', line)


    def test_report_send_and_schedule_changes_require_admin(self):
        from flask import Flask
        api_report = importlib.import_module('core.report.api_report')
        auth = importlib.import_module('core.auth')
        app = Flask(__name__)
        app.config['SECRET_KEY'] = 'test-only'
        app.register_blueprint(api_report.api_report)
        client = app.test_client()
        calls = (
            ('post', '/api/report/send', {'recipients': ['ops@example.com']}),
            ('post', '/api/report/schedule', {'recipients': ['ops@example.com']}),
            ('delete', '/api/report/schedule/1', {}),
        )
        with patch.object(auth, 'is_auth_disabled', return_value=False), \
                patch.object(auth, 'is_login_configured', return_value=True), \
                patch.object(auth, 'is_authenticated', return_value=True), \
                patch.object(auth, 'is_admin', return_value=False), \
                patch.object(api_report, 'report_manager') as manager:
            for method, url, body in calls:
                with self.subTest(url=url, method=method):
                    response = getattr(client, method)(url, json=body)
                    self.assertEqual(response.status_code, 403)
            manager.assert_not_called()
            self.assertFalse(manager.method_calls)


if __name__ == '__main__':
    unittest.main()
