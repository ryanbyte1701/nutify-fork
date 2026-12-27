"""Stale-data auto-recovery for Multi-NUT targets (remote NUT servers).

Run with: python -m unittest discover -s tests -v
No NUT daemon, network or application database is required: subprocess is
mocked and storage uses an in-memory SQLite engine.
"""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import importlib
import json
import os
import logging
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

# Import cryptography before sys.modules is patched per test class, so its
# classes keep one identity across classes (patch.dict drops new modules).
import cryptography.fernet  # noqa: F401
import cryptography.hazmat.primitives.hashes  # noqa: F401
import cryptography.hazmat.primitives.kdf.pbkdf2  # noqa: F401
from flask import Flask
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'
SECRET = b'unit-test-secret-key-for-stale-recovery'


def module(name, **attributes):
    result = ModuleType(name)
    result.__path__ = [str(APP_DIR.joinpath(*name.split('.')))]
    result.__dict__.update(attributes)
    return result


def auto_module(name, **attributes):
    """Module whose missing attributes are Mocks (for heavy siblings)."""
    result = module(name, **attributes)
    result.__getattr__ = lambda attr: Mock(name=f'{name}.{attr}')
    return result


ADMIN_ROUTES = set()
AUTH_ROUTES = set()


def _require_admin(fn):
    ADMIN_ROUTES.add(fn.__name__)
    return fn


def _require_auth_json(fn):
    AUTH_ROUTES.add(fn.__name__)
    return fn


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


def completed(cmd, returncode=0, stdout='', stderr=''):
    return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)


INSTCMD_LIST_28 = (
    'Instant commands supported on UPS [GameRoom]:\n\n'
    'beeper.disable - Disable the UPS beeper\n'
    'driver.killpower - Tell the driver daemon to initiate UPS shutdown\n'
    'driver.reload - Reload running driver configuration from the file system\n'
    'driver.reload-or-exit - Reload running driver configuration, or exit if it cannot be applied\n'
    'load.off - Turn off the load immediately\n'
)
INSTCMD_LIST_OLD = (
    'Instant commands supported on UPS [apc]:\n\n'
    'driver.reload - Reload running driver configuration from the file system\n'
    'load.off - Turn off the load immediately\n'
)
INSTCMD_LIST_NONE = 'Instant commands supported on UPS [cp]:\n\nload.off - Turn off the load\n'


class StaleRecoveryTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        logger = logging.getLogger('stale-recovery-tests')
        logger.addHandler(logging.NullHandler())
        logger.propagate = False
        modules = {name: module(name) for name in (
            'core', 'core.db', 'core.db.orm', 'core.multi_nut', 'core.upscmd',
        )}
        modules.update({
            'core.logger': module('core.logger', system_logger=logger, ups_logger=logger, web_logger=logger),
            'core.settings': module('core.settings', UPSCMD_BIN='upscmd', UPSC_BIN='upsc'),
            'core.auth': module('core.auth', require_admin=_require_admin, require_auth_json=_require_auth_json),
            'core.db.ups': module('core.db.ups', db=SimpleNamespace(session=Mock())),
            'core.db.ups.cache': module('core.db.ups.cache', websocket=None),
        })
        for sibling in ('analytics', 'active_target', 'connection', 'polling', 'renamer', 'storage', 'storage_core'):
            modules[f'core.multi_nut.{sibling}'] = auto_module(f'core.multi_nut.{sibling}')
        cls.stack.enter_context(patch.dict(sys.modules, modules))
        cls.sr = importlib.import_module('core.multi_nut.stale_recovery')
        cls.webhook = importlib.import_module('core.db.orm.orm_ups_opt_webhook')
        cls.webhook.SECRET_KEY = SECRET

    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        self.addCleanup(self.engine.dispose)
        patcher = patch.object(self.sr, '_engine', return_value=self.engine)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sr._tables_ready_for = None
        self.sr.invalidate_policy_cache()
        self.sr.clear_command_cache()
        self.target = {'id': 7, 'name': 'Game Room', 'ups_name': 'GameRoom', 'host': 'gr-ups-nut',
                       'port': 3493, 'command_path': None, 'nut_mode': 'netclient'}

    def kinds(self, target_id=7):
        return [row['kind'] for row in reversed(self.sr.list_log(target_id, limit=500))]


class PolicyValidationTests(StaleRecoveryTestBase):
    def test_defaults_when_nothing_stored(self):
        policy = self.sr.load_policy(7)
        self.assertFalse(policy.enabled)
        self.assertEqual(policy.stale_after_seconds, 60)
        self.assertEqual(policy.cooldown_seconds, 300)
        self.assertEqual(policy.max_attempts_per_hour, 4)
        self.assertEqual(policy.action, 'reconnect')
        self.assertFalse(policy.stored)

    def test_rejects_invalid_values(self):
        current = self.sr.RecoveryPolicy(target_id=7)
        bad_payloads = [
            {'stale_after_seconds': 5},
            {'stale_after_seconds': 'abc'},
            {'stale_after_seconds': True},
            {'stale_after_seconds': 1.5},
            {'cooldown_seconds': 10},
            {'max_attempts_per_hour': 0},
            {'max_attempts_per_hour': 61},
            {'action': 'reboot'},
            {'enabled': 'yes'},
            {'recovery_username': '-u root'},
            {'recovery_username': 'a b'},
            {'recovery_username': 'nutify'},  # password missing
            {'recovery_username': 'nutify', 'recovery_password': 'x\ny'},
            {'recovery_username': 'nutify', 'recovery_password': 'x' * 129},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.sr.validate_policy_payload(payload, current)
        with self.assertRaises(ValueError):
            self.sr.validate_policy_payload(['not', 'a', 'dict'], current)

    def test_accepts_strings_and_bounds(self):
        values, pwd = self.sr.validate_policy_payload(
            {'enabled': True, 'stale_after_seconds': '15', 'cooldown_seconds': 30, 'max_attempts_per_hour': 60},
            self.sr.RecoveryPolicy(target_id=7),
        )
        self.assertEqual(values['stale_after_seconds'], 15)
        self.assertEqual(values['max_attempts_per_hour'], 60)
        self.assertIsNone(pwd)

    def test_default_action_driver_reload_when_credentials_given(self):
        saved = self.sr.save_policy(7, {'enabled': True, 'recovery_username': 'nutify', 'recovery_password': 's3cret'})
        self.assertEqual(saved.action, 'driver_reload')
        other = self.sr.save_policy(8, {'enabled': True})
        self.assertEqual(other.action, 'reconnect')

    def test_partial_update_keeps_fields_and_password(self):
        self.sr.save_policy(7, {'enabled': True, 'stale_after_seconds': 90, 'action': 'driver_reload',
                                'recovery_username': 'nutify', 'recovery_password': 's3cret'})
        updated = self.sr.save_policy(7, {'cooldown_seconds': 600})
        self.assertTrue(updated.enabled)
        self.assertEqual(updated.stale_after_seconds, 90)
        self.assertEqual(updated.cooldown_seconds, 600)
        self.assertTrue(updated.has_password)
        self.assertEqual(self.sr.load_password(7), 's3cret')

    def test_empty_password_clears_together_with_user(self):
        self.sr.save_policy(7, {'recovery_username': 'nutify', 'recovery_password': 's3cret'})
        with self.assertRaises(ValueError):
            self.sr.save_policy(7, {'recovery_password': ''})  # user would be left without password
        cleared = self.sr.save_policy(7, {'recovery_username': '', 'recovery_password': ''})
        self.assertFalse(cleared.has_password)
        self.assertEqual(cleared.recovery_username, '')
        self.assertEqual(self.sr.load_password(7), '')

    def test_policy_survives_new_engine_connection(self):
        self.sr.save_policy(7, {'enabled': True, 'stale_after_seconds': 120})
        self.sr._tables_ready_for = None  # simulate restart: tables re-ensured, data kept
        self.sr.invalidate_policy_cache()
        self.assertEqual(self.sr.load_policy(7).stale_after_seconds, 120)


class EncryptionTests(StaleRecoveryTestBase):
    def test_password_encrypted_at_rest(self):
        self.sr.save_policy(7, {'recovery_username': 'nutify', 'recovery_password': 'hunter2-very-secret'})
        with self.engine.connect() as conn:
            stored = conn.execute(text(
                'SELECT recovery_password_enc FROM ups_monitor_recovery_policy WHERE target_id = 7'
            )).scalar()
        self.assertTrue(stored)
        self.assertNotIn(b'hunter2', bytes(stored))
        self.assertEqual(self.webhook.get_encryption_key().decrypt(bytes(stored)).decode(), 'hunter2-very-secret')
        self.assertEqual(self.sr.load_password(7), 'hunter2-very-secret')

    def test_public_dict_has_no_password(self):
        policy = self.sr.save_policy(7, {'recovery_username': 'nutify', 'recovery_password': 'hunter2'})
        public = policy.to_public_dict()
        self.assertTrue(public['has_password'])
        self.assertNotIn('hunter2', json.dumps(public))
        self.assertNotIn('recovery_password', public)


class StaleTrackerTests(StaleRecoveryTestBase):
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.spawned = []
        self.recovered_calls = []

        def recover(target, policy, **kwargs):
            self.recovered_calls.append((target['id'], policy.action))
            return self.sr.RecoveryResult(False, policy.action, 'still stale')

        self.tracker = self.sr.StaleTracker(spawn=self.spawned.append, recover=recover, clock=self.clock)
        self.policy = self.sr.RecoveryPolicy(target_id=7, enabled=True, stale_after_seconds=60,
                                             cooldown_seconds=300, max_attempts_per_hour=2,
                                             action='driver_reload', stored=True)

    def poll_stale(self, seconds=5):
        self.clock.advance(seconds)
        return self.tracker.observe(self.target, success=False, error='Error: Data stale (upsc GameRoom@gr-ups-nut)',
                                    policy=self.policy)

    def run_spawned(self):
        while self.spawned:
            self.spawned.pop(0)()

    def test_full_state_machine(self):
        # Below threshold: nothing logged.
        self.assertIsNone(self.poll_stale(0))
        self.assertIsNone(self.poll_stale(30))
        self.assertEqual(self.kinds(), [])

        # Threshold reached: detected + attempt dispatched in background.
        self.assertEqual(self.poll_stale(30), 'recovery_attempt')
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.kinds(), ['stale_detected'])
        # Recovery still "running": no second dispatch.
        self.assertEqual(self.poll_stale(5), 'running')
        self.run_spawned()
        self.assertEqual(self.recovered_calls, [(7, 'driver_reload')])

        # Cooldown: logged once, not on every poll.
        self.assertEqual(self.poll_stale(10), 'skipped_cooldown')
        self.assertEqual(self.poll_stale(10), 'skipped_cooldown')
        self.assertEqual(self.kinds().count('skipped_cooldown'), 1)

        # After cooldown a second attempt is allowed.
        self.assertEqual(self.poll_stale(300), 'recovery_attempt')
        self.run_spawned()

        # Hourly limit (2) reached once the cooldown passes again.
        self.assertEqual(self.poll_stale(301), 'skipped_limit')
        self.assertEqual(self.poll_stale(5), 'skipped_limit')
        self.assertEqual(self.kinds().count('skipped_limit'), 1)

        state = self.tracker.snapshot(7, self.policy)
        self.assertTrue(state['stale'])
        self.assertEqual(state['attempts_last_hour'], 2)
        self.assertIsNotNone(state['next_attempt_allowed_at'])

        # First good poll ends the episode with its duration.
        self.clock.advance(20)
        self.assertEqual(self.tracker.observe(self.target, success=True, policy=self.policy), 'recovered')
        rows = self.sr.list_log(7, limit=1)
        self.assertEqual(rows[0]['kind'], 'recovered')
        self.assertAlmostEqual(rows[0]['duration_seconds'], 5 + 30 + 30 + 5 + 10 + 10 + 300 + 301 + 5 + 20 - 5, delta=0.01)
        self.assertIn('2 recovery attempt', rows[0]['detail'])
        self.assertFalse(self.tracker.snapshot(7)['stale'])

    def test_short_blip_is_not_logged(self):
        self.poll_stale(0)
        self.poll_stale(10)
        self.assertIsNone(self.tracker.observe(self.target, success=True, policy=self.policy))
        self.assertEqual(self.kinds(), [])

    def test_disabled_policy_does_nothing(self):
        self.policy.enabled = False
        for _ in range(30):
            self.assertIsNone(self.poll_stale(10))
        self.assertEqual(self.spawned, [])
        self.assertEqual(self.kinds(), [])

    def test_non_stale_errors_are_ignored(self):
        self.clock.advance(120)
        decision = self.tracker.observe(self.target, success=False,
                                        error='Error: Connection failure: Connection refused', policy=self.policy)
        self.assertIsNone(decision)
        self.assertFalse(self.tracker.snapshot(7)['stale'])

    def test_stale_error_classification(self):
        for message in ('Error: Data stale (upsc x@y)', 'Error: Driver not connected',
                        'driver.state reports stale communication (x)', 'upsc returned stale state on ups.status'):
            self.assertTrue(self.sr.is_stale_error(message), message)
        for message in ('Error: Connection failure: Connection refused', 'ups.status is not ready (WAIT)', None):
            self.assertFalse(self.sr.is_stale_error(message), message)
        noisy = 'Init SSL without certificate database\nError: Data stale (/usr/bin/upsc GameRoom@gr-ups-nut)'
        self.assertTrue(self.sr.is_stale_error(noisy))
        self.assertEqual(self.sr.clean_error(noisy), 'Error: Data stale (/usr/bin/upsc GameRoom@gr-ups-nut)')

    def test_per_target_lock_blocks_manual_while_running(self):
        lock = self.tracker.run_lock(7)
        lock.acquire()
        try:
            result = self.tracker.run_manual(self.target, self.policy)
        finally:
            lock.release()
        self.assertFalse(result.success)
        self.assertIn('already running', result.detail)
        self.assertEqual(self.recovered_calls, [])


class DriverReloadTests(StaleRecoveryTestBase):
    def runner_for(self, listing, reload_rc=0, reload_out='OK\n', reload_err=''):
        calls = []
        self.stdin_inputs = []

        def runner(cmd, **kwargs):
            calls.append(list(cmd))
            stdin = kwargs.get('stdin')
            self.stdin_inputs.append(os.read(stdin, 1024).decode() if isinstance(stdin, int) and stdin >= 0 else None)
            self.assertIn('timeout', kwargs)
            if '-l' in cmd:
                return completed(cmd, 0, listing)
            return completed(cmd, reload_rc, reload_out, reload_err)

        return runner, calls

    def test_prefers_reload_or_exit_and_redacts_password(self):
        runner, calls = self.runner_for(INSTCMD_LIST_28)
        with self.assertLogs('stale-recovery-tests', level='INFO') as logs:
            result = self.sr.run_driver_reload(self.target, 'nutify', 'p@ss-word', runner=runner)
        self.assertTrue(result.success, result.detail)
        self.assertEqual(calls[0], ['upscmd', '-l', 'GameRoom@gr-ups-nut'])
        # The password is sent on stdin, never on the command line (ps would show it).
        self.assertEqual(calls[1], ['upscmd', '-u', 'nutify', 'GameRoom@gr-ups-nut', 'driver.reload-or-exit'])
        self.assertEqual(self.stdin_inputs[1], 'p@ss-word\n')
        self.assertNotIn('p@ss-word', ' '.join(calls[1]))
        self.assertEqual(result.command, 'upscmd -u nutify GameRoom@gr-ups-nut driver.reload-or-exit')
        self.assertNotIn('p@ss-word', '\n'.join(logs.output))
        self.assertNotIn('p@ss-word', json.dumps(result.to_dict()))

    def test_falls_back_to_driver_reload_with_port(self):
        self.target['port'] = 3494
        runner, calls = self.runner_for(INSTCMD_LIST_OLD)
        result = self.sr.run_driver_reload(self.target, 'nutify', 'pw', runner=runner)
        self.assertTrue(result.success)
        self.assertEqual(calls[1][-2:], ['GameRoom@gr-ups-nut:3494', 'driver.reload'])

    def test_command_list_is_cached(self):
        runner, calls = self.runner_for(INSTCMD_LIST_28)
        self.sr.run_driver_reload(self.target, 'nutify', 'pw', runner=runner)
        self.sr.run_driver_reload(self.target, 'nutify', 'pw', runner=runner)
        self.assertEqual(sum(1 for call in calls if '-l' in call), 1)

    def test_unsupported_suggests_watchdog(self):
        runner, calls = self.runner_for(INSTCMD_LIST_NONE)
        result = self.sr.run_driver_reload(self.target, 'nutify', 'pw', runner=runner)
        self.assertFalse(result.success)
        self.assertIn('older than 2.8', result.detail)
        self.assertIn('watchdog', result.detail)
        self.assertEqual(len(calls), 1)

    def test_access_denied_hint_and_password_masked(self):
        runner, _calls = self.runner_for(INSTCMD_LIST_28, reload_rc=1, reload_out='',
                                         reload_err='Unexpected response from upsd: ERR ACCESS-DENIED')
        result = self.sr.run_driver_reload(self.target, 'nutify', 'pw-xyz', runner=runner)
        self.assertFalse(result.success)
        self.assertIn('instcmds', result.detail)
        self.assertNotIn('pw-xyz', result.detail)

    def test_no_credentials(self):
        runner, calls = self.runner_for(INSTCMD_LIST_28)
        with patch.object(self.sr, '_fallback_credentials', return_value=(None, None)):
            result = self.sr.run_driver_reload(self.target, '', '', runner=runner)
        self.assertFalse(result.success)
        self.assertIn('upsd.users', result.detail)
        self.assertEqual(len(calls), 1)

    def test_timeout(self):
        def runner(cmd, **kwargs):
            if '-l' in cmd:
                return completed(cmd, 0, INSTCMD_LIST_28)
            raise subprocess.TimeoutExpired(cmd, kwargs['timeout'])

        result = self.sr.run_driver_reload(self.target, 'nutify', 'pw', runner=runner)
        self.assertFalse(result.success)
        self.assertIn('timed out', result.detail)

    def test_execute_recovery_logs_and_verifies(self):
        runner, _calls = self.runner_for(INSTCMD_LIST_28)
        self.sr.save_policy(7, {'enabled': True, 'recovery_username': 'nutify', 'recovery_password': 'pw'})
        policy = self.sr.load_policy(7)
        probes = iter([(False, 'Data stale'), (True, '')])
        result = self.sr.execute_recovery(self.target, policy, probe=lambda _t: next(probes), runner=runner,
                                          sleep=lambda _s: None, manual=True)
        self.assertTrue(result.success, result.detail)
        self.assertIn('fresh data confirmed', result.detail)
        rows = list(reversed(self.sr.list_log(7)))
        self.assertEqual([row['kind'] for row in rows], ['recovery_attempt', 'recovery_succeeded'])
        self.assertEqual(rows[0]['detail'], 'manual')

    def test_execute_reconnect(self):
        policy = self.sr.RecoveryPolicy(target_id=7, enabled=True, action='reconnect')
        result = self.sr.execute_recovery(self.target, policy, probe=lambda _t: (False, 'Error: Data stale'))
        self.assertFalse(result.success)
        self.assertEqual(self.kinds(), ['recovery_attempt', 'recovery_failed'])

    def test_log_is_trimmed_per_target(self):
        with patch.object(self.sr, 'LOG_ROWS_PER_TARGET', 5):
            for index in range(9):
                self.sr.append_log(7, 'stale_detected', None, f'row {index}')
            self.sr.append_log(8, 'stale_detected', None, 'other target')
        rows = self.sr.list_log(7, limit=100)
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0]['detail'], 'row 8')
        self.assertEqual(len(self.sr.list_log(8)), 1)


class RecoveryApiTests(StaleRecoveryTestBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.api = importlib.import_module('core.multi_nut.api_multi_nut')

    def setUp(self):
        super().setUp()
        target = SimpleNamespace(id=7, name='Game Room', ups_name='GameRoom', host='gr-ups-nut', port=3493,
                                 command_path=None, nut_mode='netclient')
        lookup = patch.object(self.api, 'get_target_with_policy',
                              side_effect=lambda tid: (target, object()) if tid == 7 else (None, None))
        lookup.start()
        self.addCleanup(lookup.stop)
        app = Flask(__name__)
        app.config['SECRET_KEY'] = SECRET.decode()
        app.register_blueprint(self.api.api_multi_nut)
        self.client = app.test_client()

    def test_write_endpoints_are_admin_only(self):
        self.assertIn('update_target_recovery_route', ADMIN_ROUTES)
        self.assertIn('test_target_recovery_route', ADMIN_ROUTES)
        self.assertIn('get_target_recovery_route', AUTH_ROUTES)

    def test_put_and_get_never_return_password(self):
        response = self.client.put('/api/multi-nut/targets/7/recovery', json={
            'enabled': True, 'stale_after_seconds': 45, 'recovery_username': 'nutify',
            'recovery_password': 'TopSecret!42',
        })
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertNotIn('TopSecret', response.get_data(as_text=True))
        self.assertEqual(response.get_json()['data']['policy']['action'], 'driver_reload')

        response = self.client.get('/api/multi-nut/targets/7/recovery')
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('TopSecret', body)
        data = response.get_json()['data']
        self.assertTrue(data['policy']['has_password'])
        self.assertEqual(data['policy']['stale_after_seconds'], 45)
        self.assertIn('state', data)
        self.assertIsInstance(data['log'], list)

    def test_put_validation_error(self):
        response = self.client.put('/api/multi-nut/targets/7/recovery', json={'stale_after_seconds': 3})
        self.assertEqual(response.status_code, 400)
        self.assertIn('stale_after_seconds', response.get_json()['error'])
        response = self.client.put('/api/multi-nut/targets/7/recovery', data='nope', content_type='text/plain')
        self.assertEqual(response.status_code, 400)

    def test_unknown_target(self):
        self.assertEqual(self.client.get('/api/multi-nut/targets/99/recovery').status_code, 404)
        self.assertEqual(self.client.post('/api/multi-nut/targets/99/recovery/test').status_code, 404)

    def test_manual_test_runs_action(self):
        self.client.put('/api/multi-nut/targets/7/recovery', json={'enabled': True, 'action': 'reconnect'})
        with patch.object(self.sr, 'default_probe', return_value=(True, '')):
            response = self.client.post('/api/multi-nut/targets/7/recovery/test')
        self.assertEqual(response.status_code, 200)
        result = response.get_json()['data']['result']
        self.assertTrue(result['success'])
        self.assertEqual(result['action'], 'reconnect')
        self.assertEqual(self.kinds(), ['recovery_attempt', 'recovery_succeeded'])


if __name__ == '__main__':
    unittest.main()
