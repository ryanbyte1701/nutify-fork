"""NUT server provisioning (Settings > Provision NUT Server).

Run with: python -m unittest discover -s tests -v
No network, SSH server, NUT daemon or application database is required:
the SSH layer is replaced by a fake runner and the job table lives in a
temporary SQLite file.
"""

from __future__ import annotations

import base64
import importlib
import os
import re
import shlex
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

from sqlalchemy import create_engine

APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'


def _import_provision():
    """Import core.provision.* without running core/__init__ (app side effects)."""
    if 'core' not in sys.modules:
        stub = ModuleType('core')
        stub.__path__ = [str(APP_DIR / 'core')]
        sys.modules['core'] = stub
    names = ['validation', 'configgen', 'scan', 'sshkeys', 'ssh', 'store', 'flow']
    return {name: importlib.import_module(f'core.provision.{name}') for name in names}


M = _import_provision()
validation = M['validation']
configgen = M['configgen']
scan = M['scan']
sshkeys = M['sshkeys']
ssh = M['ssh']
store_mod = M['store']
flow = M['flow']

APC_PASSWORDS = configgen.Credentials(
    admin_password='AdminPass1234567890abcd',
    monitor_password='MonitorPass123456789xyz',
    recovery_password='RecoveryPass12345678qrs',
)


def apc_options(**overrides):
    base = {
        'ups_name': 'GameRoom',
        'description': 'Game Room APC',
        'driver': 'usbhid-ups',
        'vendorid': '051D',
        'productid': '0002',
    }
    base.update(overrides)
    return validation.validate_options(base)


class ConfigGenerationTests(unittest.TestCase):
    def test_apc_ups_conf_has_pollinterval_and_lowbattery_quirk(self):
        text = configgen.build_ups_conf(apc_options())
        lines = text.splitlines()
        self.assertIn('maxretry = 3', lines)
        self.assertIn('[GameRoom]', lines)
        self.assertIn('    driver = usbhid-ups', lines)
        self.assertIn('    port = auto', lines)
        self.assertIn('    desc = "Game Room APC"', lines)
        self.assertIn('    vendorid = 051d', lines)
        self.assertIn('    productid = 0002', lines)
        self.assertIn('    pollinterval = 5', lines)
        self.assertIn('    ignorelb', lines)
        self.assertIn('    override.battery.charge.low = 20', lines)
        self.assertIn('    override.battery.runtime.low = 300', lines)
        self.assertNotIn('serial', text)

    def test_apc_quirk_can_be_turned_off_and_thresholds_changed(self):
        off = configgen.build_ups_conf(apc_options(apc_ignorelb=False))
        self.assertNotIn('ignorelb', off)
        self.assertNotIn('override.battery', off)
        tuned = configgen.build_ups_conf(apc_options(apc_charge_low=35, apc_runtime_low=600, pollinterval=3))
        self.assertIn('    override.battery.charge.low = 35', tuned.splitlines())
        self.assertIn('    override.battery.runtime.low = 600', tuned.splitlines())
        self.assertIn('    pollinterval = 3', tuned.splitlines())

    def test_cyberpower_has_no_apc_quirk_by_default(self):
        options = validation.validate_options({
            'ups_name': 'Office', 'vendorid': '0764', 'productid': '0501', 'driver': 'usbhid-ups',
            'serial': 'CXXKV2001234',
        })
        text = configgen.build_ups_conf(options)
        self.assertIn('    vendorid = 0764', text.splitlines())
        self.assertIn('    productid = 0501', text.splitlines())
        self.assertIn('    serial = "CXXKV2001234"', text.splitlines())
        self.assertIn('    desc = "Office UPS"', text.splitlines())
        self.assertNotIn('ignorelb', text)
        self.assertNotIn('override.battery', text)
        udev = configgen.build_udev_rule(options)
        self.assertIn(
            'SUBSYSTEM=="usb", ATTR{idVendor}=="0764", ATTR{idProduct}=="0501", MODE="0664", GROUP="nut"',
            udev.splitlines(),
        )

    def test_upsd_conf_listen_and_maxage(self):
        lines = configgen.build_upsd_conf(apc_options()).splitlines()
        self.assertIn('LISTEN 0.0.0.0 3493', lines)
        self.assertIn('MAXAGE 30', lines)
        self.assertNotIn('LISTEN 127.0.0.1 3493', lines)
        specific = configgen.build_upsd_conf(apc_options(listen_address='10.20.30.40', maxage=45)).splitlines()
        self.assertIn('LISTEN 10.20.30.40 3493', specific)
        self.assertIn('LISTEN 127.0.0.1 3493', specific)
        self.assertIn('MAXAGE 45', specific)

    def test_nut_conf_users_and_upsmon(self):
        self.assertIn('MODE=netserver', configgen.build_nut_conf().splitlines())
        users = configgen.build_upsd_users(APC_PASSWORDS).splitlines()
        for expected in (
            '[admin]', '    password = AdminPass1234567890abcd', '    actions = SET', '    actions = FSD',
            '    instcmds = ALL', '    upsmon primary',
            '[monitor]', '    password = MonitorPass123456789xyz', '    upsmon secondary',
            '[nutify]', '    password = RecoveryPass12345678qrs',
            '    instcmds = driver.reload-or-exit', '    instcmds = driver.reload',
        ):
            self.assertIn(expected, users)
        upsmon = configgen.build_upsmon_conf(apc_options(), APC_PASSWORDS).splitlines()
        self.assertIn('MONITOR GameRoom@localhost 1 admin AdminPass1234567890abcd primary', upsmon)
        self.assertIn('SHUTDOWNCMD "/sbin/shutdown -h +0"', upsmon)

    def test_apc_udev_watchdog_and_cron(self):
        options = apc_options()
        self.assertIn(
            'SUBSYSTEM=="usb", ATTR{idVendor}=="051d", ATTR{idProduct}=="0002", MODE="0664", GROUP="nut"',
            configgen.build_udev_rule(options).splitlines(),
        )
        script = configgen.build_watchdog_script(options)
        self.assertTrue(script.startswith('#!/bin/sh\n'))
        self.assertIn("UPS='GameRoom'", script)
        self.assertIn("upsc 'GameRoom@localhost' ups.status", script)
        self.assertIn("grep -qiE 'stale|not connected'", script)
        self.assertIn('logger -t nut-watchdog', script)
        self.assertIn('systemctl restart "nut-driver@$UPS"', script)
        cron = configgen.build_cron_file().splitlines()
        self.assertIn('* * * * * root /usr/local/bin/nut-watchdog.sh >/dev/null 2>&1', cron)

    def test_bundle_paths_and_permissions(self):
        files = configgen.build_bundle(apc_options(), APC_PASSWORDS).by_path()
        self.assertEqual(
            sorted(files),
            sorted([
                '/etc/nut/nut.conf', '/etc/nut/ups.conf', '/etc/nut/upsd.conf', '/etc/nut/upsd.users',
                '/etc/nut/upsmon.conf', '/etc/udev/rules.d/90-nut-ups.rules',
                '/usr/local/bin/nut-watchdog.sh', '/etc/cron.d/nut-watchdog',
            ]),
        )
        self.assertEqual((files['/etc/nut/upsd.users'].group, files['/etc/nut/upsd.users'].mode), ('nut', '640'))
        self.assertEqual((files['/usr/local/bin/nut-watchdog.sh'].group, files['/usr/local/bin/nut-watchdog.sh'].mode), ('root', '755'))
        self.assertEqual(files['/etc/cron.d/nut-watchdog'].mode, '644')
        self.assertEqual(files['/etc/udev/rules.d/90-nut-ups.rules'].mode, '644')
        minimal = configgen.build_bundle(apc_options(install_watchdog=False, install_udev_rule=False), APC_PASSWORDS)
        self.assertEqual(len(minimal.files), 5)

    def test_generated_passwords_are_strong_and_alphanumeric(self):
        seen = set()
        for _ in range(50):
            password = validation.generate_password()
            self.assertEqual(len(password), 24)
            self.assertTrue(password.isalnum() and password.isascii())
            seen.add(password)
        self.assertEqual(len(seen), 50)
        with self.assertRaises(validation.ProvisionValidationError):
            configgen.build_upsd_users(configgen.Credentials('bad pass', 'x' * 10, 'y' * 10))


class ValidationTests(unittest.TestCase):
    def test_rejects_injection_in_ups_name(self):
        for bad in ('GameRoom; rm -rf /', 'Game Room', 'a' * 33, '', '$(reboot)', 'ups\nMODE=standalone', '../x'):
            with self.assertRaises(validation.ProvisionValidationError, msg=bad):
                validation.validate_ups_name(bad)
        self.assertEqual(validation.validate_ups_name('Game_Room-1'), 'Game_Room-1')

    def test_rejects_newlines_and_quotes_in_description(self):
        for bad in ('line1\nline2', 'quote " here', 'back\\slash', 'tab\there', 'x' * 65, '$(id)', '`id`'):
            with self.assertRaises(validation.ProvisionValidationError, msg=bad):
                validation.validate_description(bad)
        self.assertEqual(validation.validate_description('APC Back-UPS Pro (Game Room)'), 'APC Back-UPS Pro (Game Room)')

    def test_rejects_bad_hex_and_unpaired_ids(self):
        for bad in ('51d', '051g', '051d0', '0x05', '05 1d', "051d'"):
            with self.assertRaises(validation.ProvisionValidationError, msg=bad):
                validation.validate_hex4(bad, 'Vendor ID')
        self.assertEqual(validation.validate_hex4('0x051D', 'Vendor ID'), '051d')
        with self.assertRaises(validation.ProvisionValidationError):
            validation.validate_options({'ups_name': 'a', 'vendorid': '051d'})

    def test_rejects_bad_hosts_users_drivers_and_numbers(self):
        for bad in ('-oProxyCommand=x', 'host name', 'a;b', '', 'user@host', 'host:22'):
            with self.assertRaises(validation.ProvisionValidationError, msg=bad):
                validation.validate_host(bad)
        self.assertEqual(validation.validate_host('gr-ups-nut.local'), 'gr-ups-nut.local')
        self.assertEqual(validation.validate_host('10.20.20.50'), '10.20.20.50')
        for bad in ('root;id', 'Ryan', '-x', ''):
            with self.assertRaises(validation.ProvisionValidationError, msg=bad):
                validation.validate_ssh_user(bad)
        with self.assertRaises(validation.ProvisionValidationError):
            validation.validate_driver('dummy-ups; reboot')
        with self.assertRaises(validation.ProvisionValidationError):
            validation.validate_options({'ups_name': 'a', 'pollinterval': '0'})
        with self.assertRaises(validation.ProvisionValidationError):
            validation.validate_options({'ups_name': 'a', 'listen_address': '0.0.0.0 3493\nLISTEN ::'})
        with self.assertRaises(validation.ProvisionValidationError):
            validation.validate_fingerprint('MD5:aa:bb')
        with self.assertRaises(validation.ProvisionValidationError):
            validation.validate_secret_input('pw\nsecond line', 'Sudo password')

    def test_defaults(self):
        options = validation.validate_options({'ups_name': 'GameRoom'})
        self.assertEqual((options['pollinterval'], options['maxage'], options['listen_address'], options['nut_port']),
                         (5, 30, '0.0.0.0', 3493))
        self.assertIsNone(options['apc_ignorelb'])
        self.assertFalse(validation.apc_quirk_enabled({**options, 'vendorid': '0764'}))
        self.assertTrue(validation.apc_quirk_enabled({**options, 'vendorid': '051d'}))


class RedactionTests(unittest.TestCase):
    def test_redactor_masks_every_secret(self):
        redact = validation.Redactor(['SudoPw!42', 'AdminPass1234567890abcd', None, ''])
        line = 'password = AdminPass1234567890abcd and sudo SudoPw!42 again SudoPw!42'
        out = redact(line)
        self.assertNotIn('AdminPass1234567890abcd', out)
        self.assertNotIn('SudoPw!42', out)
        self.assertEqual(out.count(validation.MASK), 3)

    def test_masked_preview_hides_passwords(self):
        bundle = configgen.build_bundle(apc_options(), APC_PASSWORDS)
        masked = configgen.masked_bundle(bundle, validation.Redactor(APC_PASSWORDS.secrets()))
        blob = '\n'.join(item['content'] for item in masked)
        for secret in APC_PASSWORDS.secrets():
            self.assertNotIn(secret, blob)
        self.assertIn('password = ' + validation.MASK, blob)


def _fake_key_b64(seed: bytes) -> str:
    name = b'ssh-ed25519'
    blob = len(name).to_bytes(4, 'big') + name + (32).to_bytes(4, 'big') + seed.ljust(32, b'\0')[:32]
    return base64.b64encode(blob).decode('ascii')


class HostKeyTofuTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = sshkeys.known_hosts_for(self.tmp.name)
        self.key = _fake_key_b64(b'pi-zero-host-key')
        self.other = _fake_key_b64(b'attacker-host-key')
        self.fp = sshkeys.fingerprint_sha256(base64.b64decode(self.key))

    def test_fingerprint_format_matches_openssh(self):
        self.assertRegex(self.fp, r'^SHA256:[A-Za-z0-9+/]{43}$')
        validation.validate_fingerprint(self.fp)

    def test_first_connection_requires_confirmation(self):
        with self.assertRaises(sshkeys.HostKeyConfirmationRequired) as ctx:
            sshkeys.verify_host_key(self.store, 'gr-ups-nut', 22, 'ssh-ed25519', self.key, None)
        self.assertEqual(ctx.exception.fingerprint, self.fp)
        self.assertEqual(self.store.lookup('gr-ups-nut', 22), [])

    def test_wrong_confirmation_is_rejected_and_not_stored(self):
        wrong = sshkeys.fingerprint_sha256(base64.b64decode(self.other))
        with self.assertRaises(sshkeys.HostKeyConfirmationRequired):
            sshkeys.verify_host_key(self.store, 'gr-ups-nut', 22, 'ssh-ed25519', self.key, wrong)
        self.assertEqual(self.store.lookup('gr-ups-nut', 22), [])

    def test_confirmed_then_known_then_mismatch_aborts(self):
        state = sshkeys.verify_host_key(self.store, 'gr-ups-nut', 2222, 'ssh-ed25519', self.key, self.fp)
        self.assertEqual(state, 'trusted')
        content = (Path(self.tmp.name) / 'ssh' / 'known_hosts').read_text()
        self.assertIn(f'[gr-ups-nut]:2222 ssh-ed25519 {self.key}', content)
        reloaded = sshkeys.known_hosts_for(self.tmp.name)
        self.assertEqual(sshkeys.verify_host_key(reloaded, 'gr-ups-nut', 2222, 'ssh-ed25519', self.key, None), 'known')
        other_fp = sshkeys.fingerprint_sha256(base64.b64decode(self.other))
        with self.assertRaises(sshkeys.HostKeyMismatchError) as ctx:
            # Even an explicit confirmation of the new key must not overwrite a trusted one.
            sshkeys.verify_host_key(reloaded, 'gr-ups-nut', 2222, 'ssh-ed25519', self.other, other_fp)
        self.assertIn('MISMATCH', str(ctx.exception))
        info = sshkeys.describe_host_key(reloaded, 'gr-ups-nut', 2222, 'ssh-ed25519', self.other)
        self.assertTrue(info['known'])
        self.assertFalse(info['matches_known'])

    def test_identity_is_created_once_with_private_permissions(self):
        identity = sshkeys.ensure_identity(self.tmp.name, comment='nutify@test')
        path = Path(identity.private_key_path)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertTrue(identity.public_key.startswith('ssh-ed25519 '))
        self.assertTrue(identity.public_key.endswith(' nutify@test'))
        self.assertRegex(identity.fingerprint, r'^SHA256:')
        again = sshkeys.ensure_identity(self.tmp.name)
        self.assertEqual(again.public_key, identity.public_key)
        command = identity.authorized_keys_command()
        self.assertIn(f"echo '{identity.public_key}' >> ~/.ssh/authorized_keys", command)
        self.assertTrue(command.startswith('mkdir -p ~/.ssh'))
        self.assertTrue(command.endswith('chmod 600 ~/.ssh/authorized_keys'))
        try:
            import paramiko
        except ImportError:  # pragma: no cover
            return
        loaded = paramiko.Ed25519Key.from_private_key_file(identity.private_key_path)
        self.assertEqual(loaded.get_base64(), identity.public_key.split()[1])


NUT_SCANNER_TWO = '''\
Scanning USB bus.
[nutdev1]
\tdriver = "usbhid-ups"
\tport = "auto"
\tvendorid = "051D"
\tproductid = "0002"
\tproduct = "Back-UPS XS 1500M FW:947.d10 .D USB FW:d10"
\tserial = "3B2041X12345"
\tvendor = "American Power Conversion"
\tbus = "001"
\tdevice = "002"
\tbusport = "001"
\t###NOTMATCHED-YET###bcdDevice = "0106"
[nutdev2]
\tdriver = "usbhid-ups"
\tport = "auto"
\tvendorid = "0764"
\tproductid = "0501"
\tproduct = "CP1500PFCLCDa"
\tserial = "CXXKV2001234"
\tvendor = "CPS"
\tbus = "001"
'''

LSUSB = '''\
Bus 001 Device 002: ID 051d:0002 American Power Conversion Uninterruptible Power Supply
Bus 001 Device 001: ID 1d6b:0002 Linux Foundation 2.0 root hub
'''


class ScannerParsingTests(unittest.TestCase):
    def test_parses_nut_scanner_sections(self):
        found = scan.parse_nut_scanner(NUT_SCANNER_TWO)
        self.assertEqual(len(found), 2)
        apc, cps = found
        self.assertEqual((apc['vendorid'], apc['productid'], apc['driver'], apc['serial']),
                         ('051d', '0002', 'usbhid-ups', '3B2041X12345'))
        self.assertEqual(apc['vendor'], 'American Power Conversion')
        self.assertTrue(apc['product'].startswith('Back-UPS XS 1500M'))
        self.assertEqual((cps['vendorid'], cps['productid'], cps['serial']), ('0764', '0501', 'CXXKV2001234'))

    def test_ignores_garbage_and_unknown_drivers(self):
        self.assertEqual(scan.parse_nut_scanner(''), [])
        self.assertEqual(scan.parse_nut_scanner('Cannot load USB library\n'), [])
        odd = '[nutdev1]\n\tdriver = "evil; reboot"\n\tvendorid = "051d"\n\tproductid = "0002"\n\tserial = "bad serial!"\n'
        found = scan.parse_nut_scanner(odd)
        self.assertEqual(found[0]['driver'], 'usbhid-ups')
        self.assertEqual(found[0]['serial'], '')

    def test_lsusb_fallback(self):
        found = scan.parse_lsusb(LSUSB)
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]['vendorid'], found[0]['productid'], found[0]['vendor']), ('051d', '0002', 'APC'))


# --------------------------------------------------------------------------
# End-to-end job flow with a fake SSH runner
# --------------------------------------------------------------------------

class FakeRunner:
    """Scripted stand-in for ParamikoRunner."""

    def __init__(self, world: 'FakeWorld'):
        self.world = world
        self.connect_info = {'host_key': 'trusted', 'auth': 'publickey', 'key_installed': False}
        self.closed = False

    def run(self, command, *, timeout=60.0, stdin_data=None, on_output=None):
        self.world.commands.append((command, stdin_data, timeout))
        result = self.world.respond(command, stdin_data)
        if on_output:
            for line in result.output.splitlines():
                on_output(line)
        return result

    def write_file(self, remote_path, content, mode=0o600):
        self.world.files[remote_path] = (content, mode)

    def close(self):
        self.closed = True


class FakeWorld:
    def __init__(self, *, nut_installed=False, scanner=NUT_SCANNER_TWO, sudo='nopasswd', upsc_fail_times=1,
                 sudo_password='SudoPw!42'):
        self.nut_installed = nut_installed
        self.scanner = scanner
        self.sudo = sudo
        self.sudo_password = sudo_password
        self.upsc_fail_times = upsc_fail_times
        self.commands = []
        self.files = {}
        self.connects = []

    def respond(self, command, stdin_data):
        R = ssh.CommandResult
        if command.startswith('sudo -S'):
            if stdin_data != self.sudo_password + '\n':
                return R(1, '', 'sudo: incorrect password')
            command = 'sudo -n ' + command.split(' -- ', 1)[1] if ' -- ' in command else command
            command = command.replace('sudo -n ', 'sudo -n -- ', 1)
        if command == 'cat /etc/os-release':
            return R(0, 'PRETTY_NAME="Raspbian GNU/Linux 12 (bookworm)"\nID=raspbian\nVERSION_CODENAME=bookworm\n', '')
        if command == 'uname -m':
            return R(0, 'armv6l\n', '')
        if command == 'hostname':
            return R(0, 'gr-ups-nut\n', '')
        if command == 'command -v apt-get':
            return R(0, '/usr/bin/apt-get\n', '')
        if command == 'id -u':
            return R(0, '1000\n', '')
        if command == 'sudo -n true':
            return R(0 if self.sudo == 'nopasswd' else 1, '', '' if self.sudo == 'nopasswd' else 'sudo: a password is required')
        if command.startswith('dpkg-query') and 'Package' in command:
            if self.nut_installed:
                return R(0, 'nut-server install ok installed\nnut-client install ok installed\n', '')
            return R(1, '', '')
        if command.startswith('dpkg-query'):
            return R(0 if self.nut_installed else 1, '2.8.0-7' if self.nut_installed else '', '')
        if command == 'lsusb':
            return R(0, LSUSB, '')
        if command.startswith('sudo -n -- apt-get update'):
            return R(0, 'Hit:1 http://raspbian.raspberrypi.com/raspbian bookworm InRelease\nReading package lists...\n', '')
        if command.startswith('sudo -n -- env DEBIAN_FRONTEND=noninteractive apt-get install'):
            self.nut_installed = True
            return R(0, 'Setting up nut-server (2.8.0-7) ...\n', '')
        if command.startswith('sudo -n -- nut-scanner'):
            return R(0, self.scanner, '')
        if command.startswith('mktemp -d'):
            return R(0, '/tmp/nutify-provision.AbC123\n', '')
        if command.startswith('upsc '):
            if self.upsc_fail_times > 0:
                self.upsc_fail_times -= 1
                return R(1, '', 'Error: Driver not connected')
            return R(0, 'OL\n', '')
        if command.startswith('systemctl cat'):
            return R(0, '', '')
        if command.startswith('sudo -n -- ') or command.startswith('rm -rf'):
            return R(0, '', '')
        return R(127, '', f'unexpected command: {command}')


class JobFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.engine = create_engine(f'sqlite:///{self.tmp.name}/jobs.db')
        self.addCleanup(self.engine.dispose)
        self.store = store_mod.JobStore(self.engine)
        self.box = store_mod.SecretBox('unit-test-secret-key-0123456789')
        self.registered = []
        self.profile = 'multi'
        self.local_ok = (True, 'OL')
        self.world = FakeWorld()

    def make_service(self, **kwargs):
        def runner_factory(**params):
            self.world.connects.append(params)
            return FakeRunner(self.world)

        def register(details):
            self.registered.append(details)
            return {'target': {'id': 7, **details}}

        return flow.ProvisionService(
            store=self.store,
            secret_box=self.box,
            runner_factory=runner_factory,
            local_upsc=lambda ups, host, port: self.local_ok,
            register_target=register,
            monitoring_profile=lambda: self.profile,
            spawn=lambda fn, *args: fn(*args),  # synchronous for tests
            sleep=lambda _seconds: None,
            verify_attempts=4,
            verify_interval=0.01,
            **kwargs,
        )

    def start_payload(self, **overrides):
        payload = {
            'host': 'gr-ups-nut',
            'port': 22,
            'ssh_user': 'ryan',
            'confirmed_fingerprint': 'SHA256:' + 'A' * 43,
            'options': {'ups_name': 'GameRoom'},
        }
        payload.update(overrides)
        return payload

    def steps(self, view):
        return {step['id']: step['status'] for step in view['steps']}

    def test_successful_job_enables_stale_recovery_with_nutify_account(self):
        calls = []
        service = self.make_service(configure_recovery=lambda tid, user, pw: calls.append((tid, user, pw)))
        view = service.start(self.start_payload())
        view = service.continue_job(view['id'], {'action': 'select_ups', 'index': 0})
        view = service.continue_job(view['id'], {'action': 'apply'})
        self.assertEqual(view['status'], 'succeeded', view['error'])
        self.assertEqual(len(calls), 1)
        target_id, user, password = calls[0]
        self.assertEqual(target_id, 7)
        self.assertEqual(user, 'nutify')
        self.assertEqual(len(password), 24)
        internal = service.internal_result(view['id'])
        self.assertEqual(internal['recovery_password'], password)
        # The password must not leak into the job log.
        self.assertNotIn(password, repr(service.get(view['id'])))

    def test_full_flow_with_ups_pick_preview_and_apply(self):
        service = self.make_service()
        view = service.start(self.start_payload())
        self.assertEqual(view['status'], 'waiting', view['error'])
        self.assertEqual(view['waiting_for'], 'ups_pick')
        self.assertEqual(len(view['candidates']), 2)
        self.assertEqual(self.steps(view)['install'], 'done')
        commands = [c for c, _, _ in self.world.commands]
        self.assertIn('sudo -n -- apt-get update', commands)
        install = [c for c in commands if 'apt-get install' in c][0]
        self.assertTrue(install.endswith('nut nut-client nut-server'))
        self.assertEqual([t for c, _, t in self.world.commands if 'apt-get install' in c], [flow.INSTALL_TIMEOUT])
        self.assertEqual(self.world.connects[0]['confirmed_fingerprint'], 'SHA256:' + 'A' * 43)

        with self.assertRaises(flow.JobStateError):
            service.continue_job(view['id'], {'action': 'apply'})
        with self.assertRaises(validation.ProvisionValidationError):
            service.continue_job(view['id'], {'action': 'select_ups', 'index': 5})

        view = service.continue_job(view['id'], {'action': 'select_ups', 'index': 0})
        self.assertEqual(view['waiting_for'], 'apply_confirm')
        self.assertEqual(view['options']['vendorid'], '051d')
        self.assertTrue(view['apc_quirk_default'])
        preview = {f['path']: f['content'] for f in view['preview']['files']}
        self.assertIn('    ignorelb', preview['/etc/nut/ups.conf'].splitlines())
        self.assertIn('password = ' + validation.MASK, preview['/etc/nut/upsd.users'])
        revealed = service.get(view['id'], reveal=True)
        users = [f for f in revealed['preview']['files'] if f['path'] == '/etc/nut/upsd.users'][0]['content']
        admin_pw = re.search(r'\[admin\]\n    password = (\w+)', users).group(1)
        self.assertEqual(len(admin_pw), 24)

        with self.assertRaises(validation.ProvisionValidationError):
            service.continue_job(view['id'], {'action': 'update_options', 'options': {'ups_name': 'bad; name'}})
        view = service.continue_job(view['id'], {'action': 'update_options', 'options': {'pollinterval': 3}})
        self.assertEqual(view['options']['pollinterval'], 3)
        self.assertEqual(view['waiting_for'], 'apply_confirm')

        view = service.continue_job(view['id'], {'action': 'apply'})
        self.assertEqual(view['status'], 'succeeded', view['error'])
        steps = self.steps(view)
        for step in ('connect', 'facts', 'install', 'detect', 'preview', 'apply', 'restart',
                     'verify_remote', 'verify_local', 'register'):
            self.assertEqual(steps[step], 'done', step)

        # Files went through the 0700 temp dir and were installed with the right owner/mode.
        self.assertIn('/tmp/nutify-provision.AbC123/upsd.users', self.world.files)
        self.assertEqual(self.world.files['/tmp/nutify-provision.AbC123/upsd.users'][1], 0o600)
        self.assertIn('    pollinterval = 3', self.world.files['/tmp/nutify-provision.AbC123/ups.conf'][0].splitlines())
        commands = [c for c, _, _ in self.world.commands]
        self.assertIn('sudo -n -- install -D -o root -g nut -m 640 /tmp/nutify-provision.AbC123/upsd.users /etc/nut/upsd.users', commands)
        self.assertIn('sudo -n -- install -D -o root -g root -m 755 /tmp/nutify-provision.AbC123/nut-watchdog.sh /usr/local/bin/nut-watchdog.sh', commands)
        self.assertIn('sudo -n -- install -D -o root -g root -m 644 /tmp/nutify-provision.AbC123/nut-watchdog /etc/cron.d/nut-watchdog', commands)
        self.assertIn('sudo -n -- udevadm trigger --subsystem-match=usb --action=add', commands)
        self.assertIn('sudo -n -- systemctl restart nut-driver@GameRoom', commands)
        self.assertIn('sudo -n -- systemctl restart nut-server', commands)
        self.assertIn('rm -rf /tmp/nutify-provision.AbC123', commands)
        backup = [c for c in commands if 'backup-' in c][0]
        self.assertIn('/etc/udev/rules.d/90-nut-ups.rules', backup)
        self.assertIn('/etc/cron.d/nut-watchdog', backup)
        self.assertTrue(view['result']['backup_dir'].startswith('/etc/nut/backup-'))
        self.assertEqual(view['result']['remote_status'], 'OL')

        # Registration as a Multi-NUT target.
        self.assertEqual(self.registered, [{'name': 'GameRoom@gr-ups-nut', 'ups_name': 'GameRoom',
                                            'host': 'gr-ups-nut', 'port': 3493, 'nut_mode': 'netclient'}])
        self.assertEqual(view['result']['target']['id'], 7)

        # Credentials masked in the view, available unmasked on reveal and internally.
        self.assertEqual(view['result']['credentials']['admin_password'], validation.MASK)
        self.assertEqual(service.get(view['id'], reveal=True)['result']['credentials']['admin_password'], admin_pw)
        internal = service.internal_result(view['id'])
        self.assertEqual(internal['recovery_username'], 'nutify')
        self.assertEqual(len(internal['recovery_password']), 24)

        # No password ever reached a log line or a command line.
        log_blob = '\n'.join(entry['message'] for entry in view['log'])
        command_blob = '\n'.join(commands)
        for secret in (admin_pw, internal['recovery_password'], internal['monitor_password']):
            self.assertNotIn(secret, log_blob)
            self.assertNotIn(secret, command_blob)

        # Persisted: secrets only in the encrypted column, history survives a "restart".
        record = self.store.get(view['id'])
        self.assertEqual(record['status'], 'succeeded')
        self.assertNotIn(admin_pw, str({k: v for k, v in record.items() if k != 'secrets_enc'}))
        self.assertNotIn(admin_pw, record['secrets_enc'])
        restarted = self.make_service()
        self.assertEqual(restarted.list_jobs()[0]['id'], view['id'])
        self.assertEqual(restarted.internal_result(view['id'])['recovery_password'], internal['recovery_password'])

    def test_every_remote_command_quotes_values(self):
        service = self.make_service()
        view = service.start(self.start_payload(options={'ups_name': 'GameRoom', 'vendorid': '051d', 'productid': '0002'}))
        self.assertEqual(view['waiting_for'], 'apply_confirm')
        service.continue_job(view['id'], {'action': 'apply'})
        for command, _, _ in self.world.commands:
            # Everything must round-trip through shlex: no stray metacharacters.
            shlex.split(command)
            self.assertNotIn('\n', command)

    def test_already_installed_skips_install_and_single_ups_autoselects(self):
        self.world = FakeWorld(nut_installed=True, scanner=NUT_SCANNER_TWO.split('[nutdev2]')[0])
        service = self.make_service()
        view = service.start(self.start_payload())
        self.assertEqual(self.steps(view)['install'], 'skipped')
        self.assertEqual(view['waiting_for'], 'apply_confirm')
        self.assertFalse(any(c.startswith('sudo -n -- ') and 'apt-get' in c for c, _, _ in self.world.commands))

    def test_sudo_password_goes_to_stdin_only_and_is_redacted(self):
        self.world = FakeWorld(sudo='password')
        service = self.make_service()
        view = service.start(self.start_payload())
        self.assertEqual(view['status'], 'failed')
        self.assertIn('needs a password for sudo', view['error'])

        view = service.start(self.start_payload(sudo_password='SudoPw!42'))
        self.assertEqual(view['status'], 'waiting', view['error'])
        sudo_calls = [(c, s) for c, s, _ in self.world.commands if c.startswith('sudo -S')]
        self.assertTrue(sudo_calls)
        for command, stdin_data in sudo_calls:
            self.assertTrue(command.startswith("sudo -S -k -p '' -- "))
            self.assertNotIn('SudoPw!42', command)
            self.assertEqual(stdin_data, 'SudoPw!42\n')
        service._log(service._load(view['id']), 'echo SudoPw!42')
        log_blob = '\n'.join(e['message'] for e in service.get(view['id'])['log'])
        self.assertNotIn('SudoPw!42', log_blob)
        record = self.store.get(view['id'])
        self.assertNotIn('SudoPw!42', str(record))

    def test_wrong_sudo_password_fails(self):
        self.world = FakeWorld(sudo='password')
        service = self.make_service()
        view = service.start(self.start_payload(sudo_password='nope'))
        self.assertEqual(view['status'], 'failed')
        self.assertIn('rejected', view['error'])

    def test_host_key_mismatch_aborts_the_job(self):
        def boom(**_params):
            raise sshkeys.HostKeyMismatchError('gr-ups-nut', ['ssh-ed25519 SHA256:old'], 'ssh-ed25519 SHA256:new')

        service = self.make_service()
        service.runner_factory = boom
        view = service.start(self.start_payload())
        self.assertEqual(view['status'], 'failed')
        self.assertIn('HOST KEY MISMATCH', view['error'])
        self.assertEqual(self.steps(view)['connect'], 'failed')

    def test_no_ups_found_fails_with_hint(self):
        self.world = FakeWorld(nut_installed=True, scanner='')
        service = self.make_service()
        original = self.world.respond
        self.world.respond = lambda c, s: ssh.CommandResult(0, '', '') if c == 'lsusb' else original(c, s)
        view = service.start(self.start_payload())
        self.assertEqual(view['status'], 'failed')
        self.assertIn('No UPS found', view['error'])

    def test_local_verification_failure_is_a_firewall_warning(self):
        self.local_ok = (False, 'Error: Connection failure: Connection refused')
        service = self.make_service()
        view = service.start(self.start_payload(options={'ups_name': 'GameRoom', 'vendorid': '0764', 'productid': '0501'}))
        self.assertFalse(view['apc_quirk_default'])
        view = service.continue_job(view['id'], {'action': 'apply'})
        self.assertEqual(view['status'], 'succeeded')
        verify = [s for s in view['steps'] if s['id'] == 'verify_local'][0]
        self.assertEqual(verify['status'], 'warning')
        self.assertIn('firewall', verify['message'])
        self.assertFalse(view['result']['local_ok'])

    def test_single_profile_skips_registration_with_hint(self):
        self.profile = 'single'
        service = self.make_service()
        view = service.start(self.start_payload(options={'ups_name': 'GameRoom', 'vendorid': '051d', 'productid': '0002'}))
        view = service.continue_job(view['id'], {'action': 'apply'})
        self.assertEqual(view['status'], 'succeeded')
        self.assertEqual(self.registered, [])
        self.assertEqual(self.steps(view)['register'], 'skipped')
        self.assertIn('target manager', view['result']['register_hint'])

    def test_remote_verification_timeout_fails(self):
        self.world = FakeWorld(upsc_fail_times=99)
        service = self.make_service()
        view = service.start(self.start_payload(options={'ups_name': 'GameRoom', 'vendorid': '051d', 'productid': '0002'}))
        view = service.continue_job(view['id'], {'action': 'apply'})
        self.assertEqual(view['status'], 'failed')
        self.assertEqual(self.steps(view)['verify_remote'], 'failed')
        self.assertIn('nut-driver@GameRoom', view['error'])

    def test_cancel_and_interrupted_jobs(self):
        service = self.make_service()
        view = service.start(self.start_payload())
        view = service.continue_job(view['id'], {'action': 'cancel'})
        self.assertEqual(view['status'], 'cancelled')
        with self.assertRaises(flow.JobStateError):
            service.continue_job(view['id'], {'action': 'apply'})

        # A job persisted as running by a process that died is reported as interrupted.
        record = self.store.get(view['id'])
        record['id'] = 'f' * 32
        record['status'] = 'running'
        self.store.save(record)
        fresh = self.make_service()
        self.assertEqual(fresh.get('f' * 32)['status'], 'failed')
        self.assertIn('Interrupted', fresh.get('f' * 32)['error'])
        with self.assertRaises(flow.JobStateError) as ctx:
            fresh.get('0' * 32)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_start_validates_inputs(self):
        service = self.make_service()
        for payload in (
            self.start_payload(host='gr-ups-nut; reboot'),
            self.start_payload(ssh_user='root;id'),
            self.start_payload(confirmed_fingerprint=''),
            self.start_payload(options={'ups_name': 'GameRoom; rm -rf /'}),
            self.start_payload(options={'ups_name': 'x', 'description': 'a\nMODE=standalone'}),
        ):
            with self.assertRaises(validation.ProvisionValidationError):
                service.start(payload)
        self.assertEqual(self.world.connects, [])

    def test_install_prefix_redirects_destinations(self):
        service = self.make_service(install_prefix='/tmp/fakeroot')
        view = service.start(self.start_payload(options={'ups_name': 'GameRoom', 'vendorid': '051d', 'productid': '0002'}))
        service.continue_job(view['id'], {'action': 'apply'})
        installs = [c for c, _, _ in self.world.commands if ' install -D ' in c]
        self.assertTrue(installs)
        self.assertTrue(all(c.split()[-1].startswith('/tmp/fakeroot/') for c in installs))


class SecretBoxTests(unittest.TestCase):
    def test_roundtrip_and_wrong_key(self):
        box = store_mod.SecretBox('k1-0123456789abcdef')
        token = box.seal({'a': 'secret'})
        self.assertNotIn('secret', token)
        self.assertEqual(box.open(token), {'a': 'secret'})
        self.assertEqual(store_mod.SecretBox('other-key-xyz').open(token), {})
        with self.assertRaises(RuntimeError):
            store_mod.SecretBox('')


if __name__ == '__main__':
    unittest.main()
