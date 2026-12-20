"""Optional integration test of the provisioning SSH/SFTP layer against a real sshd.

Skipped unless NUTIFY_SSH_IT is set, e.g.::

    NUTIFY_SSH_IT=1 NUTIFY_SSH_IT_HOST=127.0.0.1 NUTIFY_SSH_IT_PORT=2222 \
    NUTIFY_SSH_IT_USER=provtest NUTIFY_SSH_IT_PASSWORD_FILE=/tmp/sshd-it/pw \
    NUTIFY_SSH_IT_ALT_HOSTKEY_CMD='...' python -m unittest tests.test_provision_ssh_integration -v

The user must be a throwaway account whose sudo requires a password (or no
sudo at all). Nothing is installed or written outside the user's home and a
temp directory: the flow is only driven through connect + facts.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import create_engine

from test_provision import flow, ssh, sshkeys, store_mod  # reuse the isolated imports

ENABLED = bool(os.getenv('NUTIFY_SSH_IT'))


@unittest.skipUnless(ENABLED, 'set NUTIFY_SSH_IT=1 to run against a local sshd')
class ParamikoIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.host = os.getenv('NUTIFY_SSH_IT_HOST', '127.0.0.1')
        cls.port = int(os.getenv('NUTIFY_SSH_IT_PORT', '2222'))
        cls.user = os.getenv('NUTIFY_SSH_IT_USER', 'provtest')
        cls.password = Path(os.environ['NUTIFY_SSH_IT_PASSWORD_FILE']).read_text().strip()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.identity = sshkeys.ensure_identity(self.tmp.name, comment='nutify@it')
        self.known = sshkeys.known_hosts_for(self.tmp.name)

    def connect(self, fingerprint, password=None):
        return ssh.ParamikoRunner.connect(
            host=self.host, port=self.port, username=self.user, identity=self.identity,
            known_hosts=self.known, confirmed_fingerprint=fingerprint, password=password, timeout=10,
        )

    def test_tofu_password_bootstrap_key_login_commands_and_sftp(self):
        key = ssh.fetch_host_key(self.host, self.port)
        info = sshkeys.describe_host_key(self.known, self.host, self.port, key['key_type'], key['key_b64'])
        self.assertFalse(info['known'])

        with self.assertRaises(sshkeys.HostKeyConfirmationRequired):
            self.connect(None, self.password)
        with self.assertRaises(ssh.ProvisionSshError):
            # Confirmed host key but the Nutify key is not authorized and no password given.
            self.connect(info['fingerprint'])

        runner = self.connect(info['fingerprint'], self.password)
        try:
            self.assertEqual(runner.connect_info['auth'], 'password')
            self.assertTrue(runner.connect_info['key_installed'])
            lines = []
            result = runner.run('echo one; echo two 1>&2; printf three', on_output=lines.append)
            self.assertEqual(result.exit_code, 0)
            self.assertEqual(sorted(lines), ['one', 'three', 'two'])
            self.assertEqual(runner.run('cat', stdin_data='piped-secret\n').stdout, 'piped-secret\n')
            self.assertEqual(runner.run('exit 3').exit_code, 3)
            with self.assertRaises(ssh.CommandTimeout):
                runner.run('sleep 5', timeout=1)
            tmpdir = runner.run('mktemp -d /tmp/nutify-provision.XXXXXX').stdout.strip()
            self.assertRegex(tmpdir, flow.TMPDIR_RE.pattern)
            runner.write_file(f'{tmpdir}/upsd.users', '[admin]\n    password = x\n', 0o600)
            self.assertEqual(runner.run(f"stat -c %a {tmpdir} {tmpdir}/upsd.users").stdout.split(), ['700', '600'])
            self.assertEqual(runner.run(f'cat {tmpdir}/upsd.users').stdout, '[admin]\n    password = x\n')
            runner.run(f'rm -rf {tmpdir}')
            authorized = runner.run('cat ~/.ssh/authorized_keys').stdout
            self.assertEqual(authorized.count(self.identity.public_key), 1)
            # Installing twice must not duplicate the key.
            runner.install_public_key(self.identity.public_key)
            self.assertEqual(runner.run('cat ~/.ssh/authorized_keys').stdout.count(self.identity.public_key), 1)
        finally:
            runner.close()

        # Second connection: host key known, key auth, no password needed.
        runner = self.connect(None)
        try:
            self.assertEqual(runner.connect_info, {'host_key': 'known', 'auth': 'publickey', 'key_installed': False})
        finally:
            runner.close()

        # Tamper with the trusted key: the connection must be refused.
        line = self.known.path.read_text().split()
        self.known.path.write_text(f'{line[0]} {line[1]} {line[2][:-8]}AAAAAAAA\n')
        tampered = sshkeys.known_hosts_for(self.tmp.name)
        with self.assertRaises(sshkeys.HostKeyMismatchError):
            ssh.ParamikoRunner.connect(
                host=self.host, port=self.port, username=self.user, identity=self.identity,
                known_hosts=tampered, confirmed_fingerprint=info['fingerprint'], timeout=10,
            )

    def test_service_connect_and_facts_over_real_ssh(self):
        key = ssh.fetch_host_key(self.host, self.port)
        fingerprint = sshkeys.fingerprint_sha256(__import__('base64').b64decode(key['key_b64']))
        engine = create_engine(f'sqlite:///{self.tmp.name}/jobs.db')
        self.addCleanup(engine.dispose)

        def factory(*, host, port, username, confirmed_fingerprint, password=None):
            return ssh.ParamikoRunner.connect(
                host=host, port=port, username=username, identity=self.identity,
                known_hosts=sshkeys.known_hosts_for(self.tmp.name),
                confirmed_fingerprint=confirmed_fingerprint, password=password, timeout=10,
            )

        service = flow.ProvisionService(
            store=store_mod.JobStore(engine),
            secret_box=store_mod.SecretBox('integration-secret'),
            runner_factory=factory,
            local_upsc=lambda *a: (False, 'unused'),
            register_target=lambda d: {},
            monitoring_profile=lambda: 'multi',
            spawn=lambda fn, *args: fn(*args),
        )
        view = service.start({
            'host': self.host, 'port': self.port, 'ssh_user': self.user,
            'confirmed_fingerprint': fingerprint, 'ssh_password': self.password,
            'options': {'ups_name': 'GameRoom'},
        })
        steps = {s['id']: s['status'] for s in view['steps']}
        self.assertEqual(steps['connect'], 'done', view['error'])
        self.assertEqual(steps['facts'], 'failed')
        self.assertIn('needs a password for sudo', view['error'])
        self.assertTrue(view['facts']['os'])
        self.assertTrue(view['facts']['arch'])
        self.assertEqual(view['facts']['sudo'], 'password')
        blob = '\n'.join(entry['message'] for entry in view['log'])
        self.assertNotIn(self.password, blob)


if __name__ == '__main__':
    unittest.main()
