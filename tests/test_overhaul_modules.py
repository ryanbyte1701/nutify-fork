"""Unit tests for overhaul modules: network policy, NTP drift checks,
upscmd input validation and netclient MONITOR line rendering.

Run with: python -m unittest discover -s tests -v
No network access, NUT daemon or application database is required.
"""

from contextlib import ExitStack
import importlib
import ipaddress
import logging
import os
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import time
from types import ModuleType
import unittest
from unittest.mock import patch

from flask import Flask


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'
NTP_EPOCH_OFFSET = 2208988800

_ENV_KEYS = (
    'AUTH_ENABLED', 'DISABLE_AUTH', 'AUTH_DISABLED_ALLOWED_NETWORKS', 'TRUSTED_PROXIES',
    'NUTIFY_ALLOWED_ORIGINS', 'SOCKETIO_ALLOWED_ORIGINS',
    'NTP_ENABLED', 'NTP_SERVERS', 'NTP_CHECK_INTERVAL', 'NTP_MAX_DRIFT_MS',
)


def module(name, **attributes):
    result = ModuleType(name)
    result.__path__ = [str(APP_DIR.joinpath(*name.split('.')))]
    result.__dict__.update(attributes)
    return result


def import_isolated(stack, name):
    """Import one nutify module with its package __init__ files stubbed out."""
    modules = {pkg: module(pkg) for pkg in (
        'core', 'core.auth', 'core.timesync', 'core.upscmd', 'core.nut_config',
    ) if not name == pkg}
    modules['core.logger'] = module('core.logger', ups_logger=logging.getLogger('overhaul-tests'))
    stack.enter_context(patch.dict(sys.modules, modules))
    return importlib.import_module(name)


class CleanEnvMixin:
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, {})
        env.start()
        self.addCleanup(env.stop)
        for key in _ENV_KEYS:
            os.environ.pop(key, None)


# ---------------------------------------------------------------------------
# core/auth/network_policy.py
# ---------------------------------------------------------------------------

class NetworkPolicyTests(CleanEnvMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.np = import_isolated(cls.stack, 'core.auth.network_policy')

    def setUp(self):
        super().setUp()
        self.np._parse_networks.cache_clear()
        self.addCleanup(self.np._parse_networks.cache_clear)
        self.app = Flask(__name__)

    def set_env(self, **values):
        os.environ.update(values)
        self.np._parse_networks.cache_clear()

    # auth_enabled ---------------------------------------------------------

    def test_auth_enabled_defaults_to_true(self):
        self.assertTrue(self.np.auth_enabled())
        self.set_env(AUTH_ENABLED='garbage')
        self.assertTrue(self.np.auth_enabled())

    def test_auth_enabled_false_values(self):
        for value in ('false', 'FALSE', '0', 'no', 'off', ' off '):
            with self.subTest(value=value):
                self.set_env(AUTH_ENABLED=value)
                self.assertFalse(self.np.auth_enabled())

    def test_legacy_disable_auth(self):
        self.set_env(DISABLE_AUTH='true')
        self.assertFalse(self.np.auth_enabled())
        # Legacy flag wins even if AUTH_ENABLED says true.
        self.set_env(AUTH_ENABLED='true')
        self.assertFalse(self.np.auth_enabled())
        self.set_env(DISABLE_AUTH='false', AUTH_ENABLED='true')
        self.assertTrue(self.np.auth_enabled())

    # _ip_in -----------------------------------------------------------------

    def test_ip_in(self):
        nets = [ipaddress.ip_network('192.168.0.0/16'), ipaddress.ip_network('fc00::/7')]
        self.assertTrue(self.np._ip_in('192.168.1.20', nets))
        self.assertFalse(self.np._ip_in('8.8.8.8', nets))
        self.assertTrue(self.np._ip_in('fd00::1', nets))
        self.assertTrue(self.np._ip_in('[fd00::1]', nets))
        self.assertFalse(self.np._ip_in('2001:db8::1', nets))
        self.assertFalse(self.np._ip_in('not-an-ip', nets))
        self.assertFalse(self.np._ip_in('', nets))

    def test_ip_in_ipv4_mapped_ipv6(self):
        nets = [ipaddress.ip_network('10.0.0.0/8')]
        self.assertTrue(self.np._ip_in('::ffff:10.1.2.3', nets))
        self.assertFalse(self.np._ip_in('::ffff:8.8.8.8', nets))

    def test_parse_networks_skips_invalid_entries(self):
        nets = self.np._parse_networks('10.0.0.0/8, bogus, ,192.168.1.5/24')
        self.assertEqual([str(n) for n in nets], ['10.0.0.0/8', '192.168.1.0/24'])

    # client_ip --------------------------------------------------------------

    def client_ip_for(self, remote, forwarded=None):
        headers = {'X-Forwarded-For': forwarded} if forwarded else {}
        with self.app.test_request_context('/', headers=headers,
                                           environ_base={'REMOTE_ADDR': remote}):
            return self.np.client_ip()

    def test_client_ip_ignores_forwarded_without_trusted_proxies(self):
        self.assertEqual(self.client_ip_for('192.168.1.9', '203.0.113.7'), '192.168.1.9')

    def test_client_ip_uses_forwarded_from_trusted_proxy(self):
        self.set_env(TRUSTED_PROXIES='172.18.0.0/16')
        self.assertEqual(self.client_ip_for('172.18.0.2', '203.0.113.7'), '203.0.113.7')
        # Skip trusted hops, walking back from the nearest one.
        self.assertEqual(self.client_ip_for('172.18.0.2', '198.51.100.1, 203.0.113.7, 172.18.0.3'),
                         '203.0.113.7')
        # All hops trusted -> left-most; no header -> peer.
        self.assertEqual(self.client_ip_for('172.18.0.2', '172.18.0.5'), '172.18.0.5')
        self.assertEqual(self.client_ip_for('172.18.0.2'), '172.18.0.2')

    def test_client_ip_untrusted_peer_cannot_spoof(self):
        self.set_env(TRUSTED_PROXIES='172.18.0.0/16')
        self.assertEqual(self.client_ip_for('203.0.113.50', '192.168.1.1'), '203.0.113.50')

    # is_cross_site_request -------------------------------------------------

    def cross_site(self, method='POST', path='/api/settings', host='nutify.lan:5050', headers=None, remote='127.0.0.1'):
        with self.app.test_request_context(path, method=method, base_url=f'http://{host}',
                                           headers=headers or {}, environ_base={'REMOTE_ADDR': remote}):
            return self.np.is_cross_site_request()

    def test_same_origin_allowed(self):
        self.assertFalse(self.cross_site(headers={'Origin': 'http://nutify.lan:5050'}))
        self.assertFalse(self.cross_site(headers={'Referer': 'http://nutify.lan:5050/settings'}))

    def test_cross_origin_blocked(self):
        self.assertTrue(self.cross_site(headers={'Origin': 'http://evil.example'}))
        self.assertTrue(self.cross_site(headers={'Origin': 'http://nutify.lan:6060'}))
        self.assertTrue(self.cross_site(headers={'Referer': 'https://evil.example/x'}))

    def test_null_origin_blocked(self):
        self.assertTrue(self.cross_site(headers={'Origin': 'null'}))
        self.assertTrue(self.cross_site(headers={'Origin': ' NULL '}))

    def test_missing_origin_allowed_for_non_browser_clients(self):
        self.assertFalse(self.cross_site())

    def test_default_port_stripping(self):
        self.assertFalse(self.cross_site(host='nutify.lan', headers={'Origin': 'http://nutify.lan:80'}))
        self.assertFalse(self.cross_site(host='nutify.lan:443', headers={'Origin': 'https://nutify.lan'}))
        self.assertFalse(self.cross_site(host='nutify.lan', headers={'Origin': 'https://nutify.lan:443'}))

    def test_x_forwarded_host_ignored_from_untrusted_peer(self):
        headers = {'Origin': 'https://ups.example.com', 'X-Forwarded-Host': 'ups.example.com'}
        self.assertTrue(self.cross_site(host='nutify:5050', headers=headers))

    def test_x_forwarded_host_allowed(self):
        # test_request_context uses REMOTE_ADDR 127.0.0.1
        self.set_env(TRUSTED_PROXIES='127.0.0.1/32')
        self.np._parse_networks.cache_clear()
        headers = {'Origin': 'https://ups.example.com', 'X-Forwarded-Host': 'ups.example.com'}
        self.assertFalse(self.cross_site(host='nutify:5050', headers=headers))
        headers = {'Origin': 'https://other.example.com', 'X-Forwarded-Host': 'ups.example.com'}
        self.assertTrue(self.cross_site(host='nutify:5050', headers=headers))

    def test_host_allowlist(self):
        allowed = self.np.is_allowed_host
        for host in ('192.168.1.5:5050', '[fe80::1]:5050', 'localhost', 'nas:5050', 'diskstation.local', 'ups.home.arpa'):
            self.assertTrue(allowed(host), host)
        for host in ('evil.com:5050', 'nutify.example.com', ''):
            self.assertFalse(allowed(host), host)
        self.set_env(NUTIFY_ALLOWED_HOSTS='*.example.com')
        self.assertTrue(allowed('nutify.example.com'))
        self.assertFalse(allowed('example.org'))
        self.set_env(NUTIFY_ALLOWED_HOSTS='', NUTIFY_ALLOWED_ORIGINS='https://ups.example.net')
        self.assertTrue(allowed('ups.example.net:443'))

    def test_allowed_origins_env(self):
        headers = {'Origin': 'https://nutify.example.com'}
        self.assertTrue(self.cross_site(headers=headers))
        self.set_env(NUTIFY_ALLOWED_ORIGINS='https://a.example, https://nutify.example.com')
        self.assertFalse(self.cross_site(headers=headers))
        os.environ.pop('NUTIFY_ALLOWED_ORIGINS')
        self.set_env(SOCKETIO_ALLOWED_ORIGINS='https://nutify.example.com')
        self.assertFalse(self.cross_site(headers=headers))

    def test_exempt_paths(self):
        for path in ('/api/nut_event', '/internal/ws_event'):
            with self.subTest(path=path):
                self.assertFalse(self.cross_site(path=path, headers={'Origin': 'http://evil.example'}))

    def test_safe_methods_always_allowed(self):
        for method in ('GET', 'HEAD', 'OPTIONS'):
            with self.subTest(method=method):
                self.assertFalse(self.cross_site(method=method, headers={'Origin': 'http://evil.example'}))
        for method in ('PUT', 'PATCH', 'DELETE'):
            with self.subTest(method=method):
                self.assertTrue(self.cross_site(method=method, headers={'Origin': 'http://evil.example'}))

    # register_network_policy ----------------------------------------------

    def policy_app(self):
        app = Flask(__name__)

        @app.route('/ping', methods=['GET', 'POST'])
        def ping():
            return 'pong'

        self.np.register_network_policy(app)
        return app.test_client()

    def test_login_disabled_blocks_non_lan_clients(self):
        self.set_env(AUTH_ENABLED='false')
        client = self.policy_app()
        response = client.get('/ping', environ_base={'REMOTE_ADDR': '203.0.113.9'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['error'], 'Access denied')
        for lan in ('192.168.1.10', '10.2.3.4', '127.0.0.1', '::1', '::ffff:192.168.1.10', '100.64.1.1'):
            with self.subTest(client=lan):
                response = client.get('/ping', environ_base={'REMOTE_ADDR': lan})
                self.assertEqual(response.status_code, 200)

    def test_login_disabled_custom_networks_and_any(self):
        self.set_env(AUTH_ENABLED='false', AUTH_DISABLED_ALLOWED_NETWORKS='10.9.0.0/16')
        client = self.policy_app()
        self.assertEqual(client.get('/ping', environ_base={'REMOTE_ADDR': '192.168.1.10'}).status_code, 403)
        self.assertEqual(client.get('/ping', environ_base={'REMOTE_ADDR': '10.9.1.1'}).status_code, 200)
        self.set_env(AUTH_DISABLED_ALLOWED_NETWORKS='any')
        self.assertEqual(client.get('/ping', environ_base={'REMOTE_ADDR': '203.0.113.9'}).status_code, 200)

    def test_login_disabled_honours_trusted_proxy(self):
        self.set_env(AUTH_ENABLED='false', TRUSTED_PROXIES='192.168.50.2/32')
        client = self.policy_app()
        response = client.get('/ping', headers={'X-Forwarded-For': '203.0.113.9'},
                              environ_base={'REMOTE_ADDR': '192.168.50.2'})
        self.assertEqual(response.status_code, 403)

    def test_login_enabled_does_not_restrict_addresses(self):
        client = self.policy_app()
        self.assertEqual(client.get('/ping', environ_base={'REMOTE_ADDR': '203.0.113.9'}).status_code, 200)

    def test_cross_site_post_blocked_by_hook(self):
        client = self.policy_app()
        response = client.post('/ping', headers={'Origin': 'http://evil.example'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()['error'], 'Cross-site request blocked')
        self.assertEqual(client.post('/ping', headers={'Origin': 'http://localhost'}).status_code, 200)

    def test_register_is_idempotent_and_first(self):
        app = Flask(__name__)
        app.before_request(lambda: None)
        self.np.register_network_policy(app)
        self.np.register_network_policy(app)
        hooks = app.before_request_funcs[None]
        self.assertEqual(len(hooks), 2)
        self.assertEqual(hooks[0].__name__, '_enforce_network_policy')


# ---------------------------------------------------------------------------
# core/timesync/__init__.py
# ---------------------------------------------------------------------------

class FakeNtpServer:
    """Minimal SNTP server on 127.0.0.1 whose clock runs offset seconds ahead."""

    def __init__(self, offset_seconds, mode=4, stratum=2):
        self.offset = offset_seconds
        self.mode = mode
        self.stratum = stratum
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)

    @staticmethod
    def _pack(timestamp):
        ntp = timestamp + NTP_EPOCH_OFFSET
        return int(ntp), int((ntp % 1) * 2**32)

    def _serve(self):
        while not self._stop.is_set():
            try:
                data, address = self.sock.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:
                return
            receive = time.time() + self.offset
            reply = bytearray(48)
            reply[0] = (4 << 3) | self.mode
            reply[1] = self.stratum
            reply[24:32] = data[40:48]  # originate = client's transmit
            struct.pack_into('!II', reply, 32, *self._pack(receive))
            struct.pack_into('!II', reply, 40, *self._pack(time.time() + self.offset))
            self.sock.sendto(bytes(reply), address)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self.thread.join(1)
        self.sock.close()


class TimesyncTests(CleanEnvMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.ts = import_isolated(cls.stack, 'core.timesync')

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.overrides = os.path.join(tmp.name, 'ntp.json')
        patcher = patch.object(self.ts, '_overrides_path', return_value=self.overrides)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sanitize_servers(self):
        self.assertEqual(self.ts.sanitize_servers(' pool.ntp.org, 10.0.0.1 ,,pool.ntp.org'),
                         ['pool.ntp.org', '10.0.0.1'])
        self.assertEqual(self.ts.sanitize_servers(['[::1]:123', 'ntp.lan:1123']), ['[::1]:123', 'ntp.lan:1123'])
        self.assertEqual(self.ts.sanitize_servers(['bad host', 'x;rm -rf', 'ok.example', '', None]),
                         ['ok.example'])
        self.assertEqual(self.ts.sanitize_servers([f's{i}.example' for i in range(8)]),
                         [f's{i}.example' for i in range(5)])
        self.assertEqual(self.ts.sanitize_servers(None), [])
        self.assertEqual(self.ts.sanitize_servers('a' * 254), [])

    def test_query_ntp_measures_offset(self):
        with FakeNtpServer(2.5) as server:
            result = self.ts.query_ntp(f'127.0.0.1:{server.port}', timeout=2)
        self.assertAlmostEqual(result['offset_ms'], 2500, delta=150)
        self.assertGreaterEqual(result['delay_ms'], 0)
        self.assertEqual(result['stratum'], 2.0)

    def test_query_ntp_rejects_kiss_of_death(self):
        with FakeNtpServer(0, stratum=0) as server:
            with self.assertRaises(ValueError):
                self.ts.query_ntp(f'127.0.0.1:{server.port}', timeout=2)

    def test_check_now_reports_drift_with_default_threshold(self):
        with FakeNtpServer(2.5) as server:
            os.environ['NTP_SERVERS'] = f'127.0.0.1:{server.port}'
            status = self.ts.check_now()
        self.assertEqual(status['status'], 'drift')
        self.assertEqual(status['config']['max_drift_ms'], 2000)
        self.assertAlmostEqual(status['offset_ms'], 2500, delta=150)
        self.assertEqual(status['server'], f'127.0.0.1:{server.port}')
        self.assertIsNone(status['error'])

    def test_check_now_ok_with_large_threshold(self):
        with FakeNtpServer(2.5) as server:
            os.environ.update(NTP_SERVERS=f'127.0.0.1:{server.port}', NTP_MAX_DRIFT_MS='10000')
            status = self.ts.check_now()
        self.assertEqual(status['status'], 'ok')

    def test_check_now_error_and_disabled(self):
        os.environ['NTP_SERVERS'] = 'ntp-a.invalid,ntp-b.invalid'
        with patch.object(self.ts, 'query_ntp', side_effect=socket.timeout('timed out')):
            status = self.ts.check_now()
        self.assertEqual(status['status'], 'error')
        self.assertIn('ntp-a.invalid: timed out', status['error'])
        self.assertIn('ntp-b.invalid: timed out', status['error'])
        os.environ['NTP_ENABLED'] = 'false'
        self.assertEqual(self.ts.check_now()['status'], 'disabled')

    def test_get_config_defaults_from_environment(self):
        config = self.ts.get_config()
        self.assertEqual(config['servers'], ['pool.ntp.org', 'time.cloudflare.com'])
        self.assertTrue(config['enabled'])
        self.assertEqual(config['interval_seconds'], 3600)
        self.assertEqual(config['source'], 'environment')
        os.environ.update(NTP_CHECK_INTERVAL='5', NTP_SERVERS='ntp.lan')
        config = self.ts.get_config()
        self.assertEqual(config['interval_seconds'], 60)
        self.assertEqual(config['servers'], ['ntp.lan'])

    def test_save_config_round_trip(self):
        config = self.ts.save_config(enabled=False, servers='a.example, b.example', interval_seconds=30)
        self.assertEqual(config['servers'], ['a.example', 'b.example'])
        self.assertFalse(config['enabled'])
        self.assertEqual(config['interval_seconds'], 60)
        self.assertEqual(config['source'], 'ui')
        self.assertTrue(os.path.exists(self.overrides))
        self.assertFalse(os.path.exists(self.overrides + '.tmp'))
        # Partial update keeps the other stored values.
        config = self.ts.save_config(interval_seconds=7200)
        self.assertEqual(config['servers'], ['a.example', 'b.example'])
        self.assertFalse(config['enabled'])
        self.assertEqual(self.ts.get_config()['interval_seconds'], 7200)

    def test_save_config_validation(self):
        with self.assertRaises(ValueError):
            self.ts.save_config(servers='bad host;')
        with self.assertRaises(ValueError):
            self.ts.save_config(interval_seconds='soon')
        with patch.object(self.ts, '_overrides_path', return_value=None):
            with self.assertRaises(RuntimeError):
                self.ts.save_config(enabled=True)


# ---------------------------------------------------------------------------
# core/upscmd/endpoint.py
# ---------------------------------------------------------------------------

class UpscmdEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.ep = import_isolated(cls.stack, 'core.upscmd.endpoint')

    def test_valid_command_names(self):
        for name in ('beeper.toggle', 'test.battery.start.quick', 'load.off.delay', 'shutdown_return', 'x'):
            with self.subTest(name=name):
                self.assertTrue(self.ep.is_valid_command_name(name))

    def test_invalid_command_names(self):
        for name in ('-l', '--help', '-u', 'beeper toggle', 'a;reboot', 'a|b', 'a$(id)',
                     '', None, ' ', 'a\nb', 'x' * 129, '.hidden'):
            with self.subTest(name=name):
                self.assertFalse(self.ep.is_valid_command_name(name))

    def test_command_values(self):
        for value in ('10', '1.5', 'on', 'value_2', '12:30', '5+', 'a-b'):
            with self.subTest(value=value):
                self.assertTrue(self.ep.is_valid_command_value(value))
        for value in ('', None, '-p', '-1', '+5', 'a b', 'a;b', 'x' * 65, '$(id)', 'a/b'):
            with self.subTest(value=value):
                self.assertFalse(self.ep.is_valid_command_value(value))

    def test_redact_command_masks_password(self):
        cmd = ['upscmd', '-u', 'admin', '-p', 's3cr3t', 'ups@localhost', 'beeper.toggle']
        rendered = self.ep.redact_command(cmd)
        self.assertEqual(rendered, 'upscmd -u admin -p ****** ups@localhost beeper.toggle')
        self.assertNotIn('s3cr3t', rendered)
        self.assertEqual(self.ep.redact_command(['upscmd', '-l', 'ups']), 'upscmd -l ups')
        self.assertEqual(self.ep.redact_command(['upsrw', '-p']), 'upsrw -p')


# ---------------------------------------------------------------------------
# core/nut_config/conf_manager.py
# ---------------------------------------------------------------------------

class ConfManagerNetclientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        conf_manager = import_isolated(cls.stack, 'core.nut_config.conf_manager')
        cls.manager = conf_manager.NUTConfManager(str(APP_DIR / 'core' / 'nut_config' / 'conf_templates'))
        app = Flask(__name__)
        cls.stack.enter_context(app.app_context())

    def monitor_line(self, **overrides):
        variables = {
            'UPS_NAME': 'ups', 'UPS_HOST': 'nas.lan',
            'REMOTE_USERNAME': 'monuser', 'REMOTE_PASSWORD': 'secret',
        }
        variables.update(overrides)
        files = self.manager.get_conf_files('netclient', variables)
        lines = [line for line in files['upsmon.conf'].splitlines() if line.startswith('MONITOR ')]
        self.assertEqual(len(lines), 1, files['upsmon.conf'])
        return files, lines[0]

    def test_non_default_port_kept_in_monitor_line(self):
        _, line = self.monitor_line(REMOTE_PORT=3494)
        self.assertTrue(line.startswith('MONITOR ups@nas.lan:3494 1 monuser secret'), line)
        _, line = self.monitor_line(REMOTE_PORT='3494')
        self.assertIn('ups@nas.lan:3494 ', line)

    def test_default_port_has_no_suffix(self):
        for port in (3493, '3493', None, '', 'not-a-port'):
            with self.subTest(port=port):
                _, line = self.monitor_line(REMOTE_PORT=port)
                self.assertTrue(line.startswith('MONITOR ups@nas.lan 1 '), line)

    def test_host_with_explicit_port_not_doubled(self):
        _, line = self.monitor_line(UPS_HOST='nas.lan:4000', REMOTE_PORT=3494)
        self.assertIn('ups@nas.lan:4000 ', line)

    def test_netclient_files(self):
        files, _ = self.monitor_line(REMOTE_PORT=3494)
        self.assertIn('MODE=netclient', files['nut.conf'])
        self.assertIn('NOTIFYCMD ', files['upsmon.conf'])
        self.assertNotIn('{{', files['upsmon.conf'])

    def test_variables_not_mutated(self):
        variables = {'UPS_NAME': 'ups', 'UPS_HOST': 'nas.lan', 'REMOTE_PORT': 3494}
        self.manager.get_conf_files('netclient', variables)
        self.assertEqual(variables['UPS_HOST'], 'nas.lan')


if __name__ == '__main__':
    unittest.main()
