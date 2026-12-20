"""Provisioning job state machine.

A job walks through these steps::

    connect -> facts -> install -> detect -> [wait: ups_pick] -> preview
            -> [wait: apply_confirm] -> apply -> restart -> verify_remote
            -> verify_local -> register

The discover half (connect..preview) and the apply half run as background
tasks; between them the job waits for the user (pick a UPS, review the
generated files). Every collaborator is injected (SSH runner factory, local
``upsc`` check, target registration, spawn), so the whole flow is unit
tested with a fake runner.

Security notes:
* Remote commands are assembled from validated values with ``shlex.quote``.
  Passwords never appear in a command line: the sudo password goes to
  ``sudo -S`` on stdin, NUT passwords travel inside files over SFTP.
* Every log line passes through a per-job ``Redactor``.
* SSH/sudo passwords live only in process memory for at most an hour.
"""

from __future__ import annotations

import re
import shlex
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from .configgen import CRON_PATH, UDEV_PATH, Credentials, build_bundle, masked_bundle
from .scan import parse_lsusb, parse_nut_scanner, usb_summary
from .ssh import CommandResult, ProvisionSshError, Runner
from .sshkeys import HostKeyError
from .store import JobStore, SecretBox
from .validation import (
    MASK,
    ProvisionValidationError,
    Redactor,
    apc_quirk_enabled,
    generate_password,
    validate_fingerprint,
    validate_host,
    validate_int,
    validate_options,
    validate_port,
    validate_secret_input,
    validate_ssh_user,
)

STEPS: List[Tuple[str, str]] = [
    ('connect', 'Connect over SSH'),
    ('facts', 'Gather system facts'),
    ('install', 'Install NUT packages'),
    ('detect', 'Detect the UPS'),
    ('preview', 'Review configuration'),
    ('apply', 'Back up and write files'),
    ('restart', 'Reload udev and restart NUT'),
    ('verify_remote', 'Verify on the Pi'),
    ('verify_local', 'Verify from Nutify'),
    ('register', 'Add to Nutify'),
]

STATUS_RUNNING = 'running'
STATUS_WAITING = 'waiting'
STATUS_SUCCEEDED = 'succeeded'
STATUS_FAILED = 'failed'
STATUS_CANCELLED = 'cancelled'
ACTIVE_STATUSES = {STATUS_RUNNING, STATUS_WAITING}

WAIT_UPS_PICK = 'ups_pick'
WAIT_APPLY = 'apply_confirm'

NUT_FILES = (
    '/etc/nut/nut.conf',
    '/etc/nut/ups.conf',
    '/etc/nut/upsd.conf',
    '/etc/nut/upsd.users',
    '/etc/nut/upsmon.conf',
)
WATCHDOG_FILE = '/usr/local/bin/nut-watchdog.sh'

TMPDIR_RE = re.compile(r'^/tmp/nutify-provision\.[A-Za-z0-9]{6,}$')
INSTALL_TIMEOUT = 900.0
EPHEMERAL_TTL = 3600.0
MAX_LOG_LINES = 3000

# Options a user may change while reviewing the preview.
EDITABLE_OPTION_KEYS = {
    'ups_name', 'description', 'driver', 'vendorid', 'productid', 'serial', 'pollinterval',
    'maxage', 'listen_address', 'nut_port', 'install_watchdog', 'install_udev_rule',
    'register_target', 'target_name', 'apc_ignorelb', 'apc_charge_low', 'apc_runtime_low',
}


class ProvisionError(Exception):
    """A step failed with a user-facing message."""


class JobStateError(Exception):
    """A request does not fit the job's current state."""

    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _q(argv: List[str]) -> str:
    return ' '.join(shlex.quote(str(part)) for part in argv)


class ProvisionService:
    def __init__(
        self,
        *,
        store: JobStore,
        secret_box: SecretBox,
        runner_factory: Callable[..., Runner],
        local_upsc: Callable[[str, str, int], Tuple[bool, str]],
        register_target: Callable[[Dict[str, Any]], Dict[str, Any]],
        monitoring_profile: Callable[[], str],
        spawn: Callable[..., Any],
        sleep: Callable[[float], None] = time.sleep,
        verify_attempts: int = 12,
        verify_interval: float = 5.0,
        install_prefix: str = '',
        configure_recovery: Optional[Callable[[int, str, str], None]] = None,
    ):
        self.configure_recovery = configure_recovery
        self.store = store
        self.box = secret_box
        self.runner_factory = runner_factory
        self.local_upsc = local_upsc
        self.register_target = register_target
        self.monitoring_profile = monitoring_profile
        self.spawn = spawn
        self.sleep = sleep
        self.verify_attempts = verify_attempts
        self.verify_interval = verify_interval
        # Test-only: prefix for every remote destination path (never set by the API).
        self.install_prefix = install_prefix.rstrip('/')
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._ephemeral: Dict[str, Dict[str, Any]] = {}
        self._redactors: Dict[str, Redactor] = {}
        self._last_save: Dict[str, float] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ state
    def _new_job(self, host: str, port: int, ssh_user: str, options: Dict[str, Any]) -> Dict[str, Any]:
        now = _now()
        return {
            'id': uuid.uuid4().hex,
            'created_at': now,
            'updated_at': now,
            'host': host,
            'port': port,
            'ssh_user': ssh_user,
            'status': STATUS_RUNNING,
            'waiting_for': None,
            'current_step': 'connect',
            'steps': [{'id': sid, 'label': label, 'status': 'pending', 'message': ''} for sid, label in STEPS],
            'log': [],
            'options': options,
            'facts': {},
            'candidates': [],
            'result': {},
            'error': None,
            'secrets_enc': None,
        }

    def _redactor(self, job_id: str) -> Redactor:
        with self._lock:
            redactor = self._redactors.get(job_id)
            if redactor is None:
                redactor = Redactor()
                self._redactors[job_id] = redactor
            return redactor

    def _save(self, job: Dict[str, Any], force: bool = True) -> None:
        now = time.monotonic()
        if not force and now - self._last_save.get(job['id'], 0.0) < 1.5:
            return
        job['updated_at'] = _now()
        self._last_save[job['id']] = now
        self.store.save(job)

    def _log(self, job: Dict[str, Any], message: str, level: str = 'info', step: Optional[str] = None) -> None:
        text = self._redactor(job['id'])(message)
        with self._lock:
            job['log'].append({'ts': _now(), 'level': level, 'step': step or job.get('current_step'), 'message': text[:2000]})
            if len(job['log']) > MAX_LOG_LINES:
                del job['log'][: len(job['log']) - MAX_LOG_LINES]
        self._save(job, force=False)

    def _step(self, job: Dict[str, Any], step_id: str, status: str, message: str = '') -> None:
        with self._lock:
            for step in job['steps']:
                if step['id'] == step_id:
                    step['status'] = status
                    if message or status in {'running', 'done'}:
                        step['message'] = self._redactor(job['id'])(message)
            if status in {'running', 'waiting'}:
                job['current_step'] = step_id
        if message:
            self._log(job, message, level='error' if status == 'failed' else 'info', step=step_id)
        self._save(job)

    def _secrets(self, job: Dict[str, Any]) -> Dict[str, Any]:
        return self.box.open(job.get('secrets_enc'))

    def _credentials(self, job: Dict[str, Any]) -> Optional[Credentials]:
        data = self._secrets(job)
        try:
            return Credentials.from_dict(data) if data else None
        except KeyError:
            return None

    def _ephemeral_for(self, job_id: str) -> Dict[str, Any]:
        with self._lock:
            entry = self._ephemeral.get(job_id)
            if entry and entry['expires'] < time.monotonic():
                self._ephemeral.pop(job_id, None)
                entry = None
            return entry or {}

    def _set_ephemeral(self, job_id: str, sudo_password: Optional[str], ssh_password: Optional[str]) -> None:
        with self._lock:
            entry = self._ephemeral.get(job_id) or {}
            if sudo_password:
                entry['sudo_password'] = sudo_password
            if ssh_password:
                entry['ssh_password'] = ssh_password
            entry['expires'] = time.monotonic() + EPHEMERAL_TTL
            self._ephemeral[job_id] = entry
        self._redactor(job_id).add(sudo_password, ssh_password)

    def _forget_ephemeral(self, job_id: str) -> None:
        with self._lock:
            self._ephemeral.pop(job_id, None)

    def _load(self, job_id: str) -> Dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                return job
            record = self.store.get(job_id)
            if record is None:
                raise JobStateError('Provisioning job not found', 404)
            if record['status'] == STATUS_RUNNING:
                # The process that ran it is gone (restart): it cannot resume.
                record['status'] = STATUS_FAILED
                record['error'] = 'Interrupted: Nutify restarted while this job was running. Start a new job.'
                self.store.save(record)
            self._jobs[job_id] = record
            creds = self._credentials(record)
            if creds:
                self._redactor(job_id).add(*creds.secrets())
            return record

    # ------------------------------------------------------------- public API
    def start(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        host = validate_host(payload.get('host'))
        port = validate_port(payload.get('port'), 22, 'SSH port')
        ssh_user = validate_ssh_user(payload.get('ssh_user'))
        fingerprint = validate_fingerprint(payload.get('confirmed_fingerprint'))
        sudo_password = validate_secret_input(payload.get('sudo_password'), 'Sudo password')
        ssh_password = validate_secret_input(payload.get('ssh_password'), 'SSH password')
        options = validate_options(payload.get('options') or {})
        with self._lock:
            for job in self._jobs.values():
                if job['host'] == host and job['status'] == STATUS_RUNNING:
                    raise JobStateError(f'A provisioning job for {host} is already running')
        job = self._new_job(host, port, ssh_user, options)
        job['facts'] = {'confirmed_fingerprint': fingerprint}
        with self._lock:
            self._jobs[job['id']] = job
        self._set_ephemeral(job['id'], sudo_password, ssh_password)
        self._save(job)
        self.spawn(self._run_discover, job['id'])
        return self.public_view(job['id'])

    def get(self, job_id: str, reveal: bool = False) -> Dict[str, Any]:
        return self.public_view(job_id, reveal=reveal)

    def list_jobs(self, limit: int = 30) -> List[Dict[str, Any]]:
        records = self.store.list(limit)
        out = []
        for record in records:
            with self._lock:
                live = self._jobs.get(record['id'])
            source = live or record
            out.append({
                'id': source['id'],
                'created_at': source['created_at'],
                'updated_at': source['updated_at'],
                'host': source['host'],
                'port': source['port'],
                'ssh_user': source['ssh_user'],
                'status': source['status'] if live or source['status'] != STATUS_RUNNING else STATUS_FAILED,
                'waiting_for': source.get('waiting_for'),
                'ups_name': (source.get('options') or {}).get('ups_name'),
                'error': source.get('error'),
            })
        return out

    def continue_job(self, job_id: str, payload: Mapping[str, Any]) -> Dict[str, Any]:
        job = self._load(job_id)
        action = str(payload.get('action') or '').strip()
        sudo_password = validate_secret_input(payload.get('sudo_password'), 'Sudo password')
        ssh_password = validate_secret_input(payload.get('ssh_password'), 'SSH password')
        with self._lock:
            if action == 'cancel':
                if job['status'] not in ACTIVE_STATUSES:
                    raise JobStateError('Job is not active')
                job['status'] = STATUS_CANCELLED
                job['waiting_for'] = None
                job['error'] = 'Cancelled by user'
                self._forget_ephemeral(job_id)
                self._log(job, 'Job cancelled by user', level='warning')
                self._save(job)
                return self.public_view(job_id)
            if job['status'] != STATUS_WAITING:
                raise JobStateError(f'Job is {job["status"]}, not waiting for input')
            if sudo_password or ssh_password:
                self._set_ephemeral(job_id, sudo_password, ssh_password)

            if action == 'select_ups':
                if job['waiting_for'] != WAIT_UPS_PICK:
                    raise JobStateError('Job is not waiting for a UPS choice')
                index = validate_int(payload.get('index'), 'UPS index', -1, 0, max(len(job['candidates']) - 1, 0))
                if index < 0 or index >= len(job['candidates']):
                    raise ProvisionValidationError('Pick one of the detected UPS devices')
                self._apply_candidate(job, job['candidates'][index], prefer_serial=True)
                self._step(job, 'detect', 'done', f'Selected {self._candidate_label(job["candidates"][index])}')
                self._prepare_preview(job)
                return self.public_view(job_id)

            if action == 'update_options':
                if job['waiting_for'] != WAIT_APPLY:
                    raise JobStateError('Options can only be changed while reviewing the preview')
                updates = {k: v for k, v in dict(payload.get('options') or {}).items() if k in EDITABLE_OPTION_KEYS}
                merged = validate_options({**job['options'], **updates})
                if not merged['vendorid']:
                    raise ProvisionValidationError('Vendor ID and Product ID are required')
                job['options'] = merged
                self._log(job, 'Configuration options updated; preview regenerated')
                self._prepare_preview(job)
                return self.public_view(job_id)

            if action == 'apply':
                if job['waiting_for'] != WAIT_APPLY:
                    raise JobStateError('Job is not waiting for the apply confirmation')
                if job['facts'].get('sudo') == 'password' and not self._ephemeral_for(job_id).get('sudo_password'):
                    raise JobStateError('The sudo password is needed again (it is only kept in memory)', 400)
                job['status'] = STATUS_RUNNING
                job['waiting_for'] = None
                self._save(job)
                self.spawn(self._run_apply, job_id)
                return self.public_view(job_id)

        raise ProvisionValidationError('Unknown action (expected select_ups, update_options, apply or cancel)')

    def public_view(self, job_id: str, reveal: bool = False) -> Dict[str, Any]:
        job = self._load(job_id)
        redact = self._redactor(job_id)
        with self._lock:
            view = {
                key: job.get(key)
                for key in (
                    'id', 'created_at', 'updated_at', 'host', 'port', 'ssh_user', 'status',
                    'waiting_for', 'current_step', 'error',
                )
            }
            view['steps'] = [dict(step) for step in job['steps']]
            view['log'] = list(job['log'])
            view['options'] = dict(job['options'])
            view['facts'] = {k: v for k, v in (job.get('facts') or {}).items() if k != 'confirmed_fingerprint'}
            view['candidates'] = list(job.get('candidates') or [])
            result = dict(job.get('result') or {})
        view['needs_sudo_password'] = bool(
            view['facts'].get('sudo') == 'password' and not self._ephemeral_for(job_id).get('sudo_password')
        )
        view['apc_quirk_default'] = apc_quirk_enabled(view['options']) if view['options'].get('vendorid') else False
        creds = self._credentials(job)
        view['preview'] = None
        if creds and job['options'].get('vendorid'):
            bundle = build_bundle(job['options'], creds)
            files = [item.to_dict() for item in bundle.files] if reveal else masked_bundle(bundle, redact)
            view['preview'] = {'files': files, 'revealed': bool(reveal)}
        result.pop('credentials', None)
        if creds and job['status'] == STATUS_SUCCEEDED:
            values = creds.to_dict()
            if not reveal:
                values = {k: (MASK if k.endswith('_password') else v) for k, v in values.items()}
            result['credentials'] = values
        view['result'] = result
        return view

    def internal_result(self, job_id: str) -> Dict[str, Any]:
        """Unmasked result for server-side integrations (e.g. stale recovery policy)."""
        job = self._load(job_id)
        creds = self._credentials(job)
        out = dict(job.get('result') or {})
        if creds:
            out.update({
                'recovery_username': creds.recovery_user,
                'recovery_password': creds.recovery_password,
                'monitor_username': creds.monitor_user,
                'monitor_password': creds.monitor_password,
            })
        return out

    # --------------------------------------------------------------- helpers
    def _connect(self, job: Dict[str, Any]) -> Runner:
        eph = self._ephemeral_for(job['id'])
        return self.runner_factory(
            host=job['host'],
            port=job['port'],
            username=job['ssh_user'],
            confirmed_fingerprint=job['facts'].get('confirmed_fingerprint'),
            password=eph.get('ssh_password'),
        )

    def _sudo(self, job: Dict[str, Any], argv: List[str]) -> Tuple[str, Optional[str]]:
        mode = job['facts'].get('sudo')
        if mode == 'root':
            return _q(argv), None
        if mode == 'password':
            password = self._ephemeral_for(job['id']).get('sudo_password')
            if not password:
                raise ProvisionError('sudo needs a password; enter it and try again')
            # -k: always prompt, so the password on stdin is consumed by sudo
            # itself and never reaches the command.
            return 'sudo -S -k -p \'\' -- ' + _q(argv), password + '\n'
        return 'sudo -n -- ' + _q(argv), None

    def _exec(
        self,
        job: Dict[str, Any],
        runner: Runner,
        command: str,
        *,
        stdin_data: Optional[str] = None,
        timeout: float = 60.0,
        stream: bool = False,
        quiet: bool = False,
    ) -> CommandResult:
        if not quiet:
            self._log(job, f'$ {command}', level='command')
        on_output = (lambda line: self._log(job, line, level='output')) if stream else None
        result = runner.run(command, timeout=timeout, stdin_data=stdin_data, on_output=on_output)
        if not stream and not quiet and result.output:
            for line in result.output.splitlines()[-40:]:
                self._log(job, line, level='output')
        return result

    def _run_sudo(self, job, runner, argv, *, timeout=60.0, stream=False, check=True, quiet=False) -> CommandResult:
        command, stdin_data = self._sudo(job, argv)
        result = self._exec(job, runner, command, stdin_data=stdin_data, timeout=timeout, stream=stream, quiet=quiet)
        if check and not result.ok:
            tail = self._redactor(job['id'])(result.output.splitlines()[-1] if result.output else '')
            raise ProvisionError(f'Command failed ({result.exit_code}): {_q(argv)} {tail}'.strip())
        return result

    def _dest(self, path: str) -> str:
        return f'{self.install_prefix}{path}' if self.install_prefix else path

    @staticmethod
    def _candidate_label(candidate: Mapping[str, Any]) -> str:
        name = ' '.join(part for part in (candidate.get('vendor'), candidate.get('product')) if part) or 'UPS'
        return f'{name} ({candidate.get("vendorid")}:{candidate.get("productid")}, {candidate.get("driver")})'

    def _apply_candidate(self, job: Dict[str, Any], candidate: Mapping[str, Any], prefer_serial: bool) -> None:
        options = dict(job['options'])
        options['vendorid'] = candidate['vendorid']
        options['productid'] = candidate['productid']
        if not options.get('driver'):
            options['driver'] = candidate.get('driver') or 'usbhid-ups'
        same_model = [
            c for c in job.get('candidates') or []
            if c['vendorid'] == candidate['vendorid'] and c['productid'] == candidate['productid']
        ]
        if prefer_serial and len(same_model) > 1 and candidate.get('serial'):
            options['serial'] = candidate['serial']
        if not options.get('description') and candidate.get('product'):
            options['description'] = candidate['product'][:64]
        job['options'] = validate_options(options)

    def _prepare_preview(self, job: Dict[str, Any]) -> None:
        creds = self._credentials(job)
        if creds is None:
            creds = Credentials(
                admin_password=generate_password(),
                monitor_password=generate_password(),
                recovery_password=generate_password(),
            )
            job['secrets_enc'] = self.box.seal(creds.to_dict())
        self._redactor(job['id']).add(*creds.secrets())
        build_bundle(job['options'], creds)  # validates every value once more
        if self._cancelled(job):
            return
        job['status'] = STATUS_WAITING
        job['waiting_for'] = WAIT_APPLY
        self._step(job, 'preview', 'waiting', 'Review the generated files, then apply')

    def _fail(self, job: Dict[str, Any], message: str) -> None:
        message = self._redactor(job['id'])(message)
        if self._cancelled(job):
            self._log(job, f'(after cancel) {message}', level='warning')
            return
        with self._lock:
            step = job.get('current_step')
            for item in job['steps']:
                if item['id'] == step and item['status'] in {'running', 'waiting', 'pending'}:
                    item['status'] = 'failed'
                    item['message'] = message
            job['status'] = STATUS_FAILED
            job['waiting_for'] = None
            job['error'] = message
        self._log(job, message, level='error')
        self._forget_ephemeral(job['id'])
        self._save(job)

    def _cancelled(self, job: Dict[str, Any]) -> bool:
        return job['status'] == STATUS_CANCELLED

    # ------------------------------------------------------------ discover
    def _run_discover(self, job_id: str) -> None:
        job = self._load(job_id)
        runner = None
        try:
            self._step(job, 'connect', 'running', f'Connecting to {job["ssh_user"]}@{job["host"]}:{job["port"]}')
            runner = self._connect(job)
            info = getattr(runner, 'connect_info', {}) or {}
            detail = 'host key ' + ('trusted (first use, confirmed)' if info.get('host_key') == 'trusted' else 'verified')
            if info.get('key_installed'):
                detail += "; logged in with the one-time password and installed Nutify's SSH key"
            self._step(job, 'connect', 'done', f'Connected ({detail})')
            if self._cancelled(job):
                return

            self._step(job, 'facts', 'running', 'Gathering system facts')
            self._gather_facts(job, runner)
            facts = job['facts']
            self._step(job, 'facts', 'done', f'{facts.get("os", "Linux")} on {facts.get("arch", "?")}, sudo: {facts.get("sudo")}')
            if self._cancelled(job):
                return

            if facts.get('nut_installed'):
                self._step(job, 'install', 'skipped', 'NUT is already installed')
            else:
                self._step(job, 'install', 'running', 'Installing nut, nut-client and nut-server (this can take 10+ minutes on a Pi Zero)')
                self._run_sudo(job, runner, ['apt-get', 'update'], timeout=INSTALL_TIMEOUT, stream=True)
                self._run_sudo(job, runner, [
                    'env', 'DEBIAN_FRONTEND=noninteractive', 'apt-get', 'install', '-y',
                    '-o', 'Dpkg::Options::=--force-confdef', '-o', 'Dpkg::Options::=--force-confold',
                    'nut', 'nut-client', 'nut-server',
                ], timeout=INSTALL_TIMEOUT, stream=True)
                facts['nut_installed'] = True
                self._step(job, 'install', 'done', 'NUT packages installed')
            if self._cancelled(job):
                return

            self._step(job, 'detect', 'running', 'Scanning USB for UPS devices (nut-scanner -U)')
            self._detect(job, runner)
        except (ProvisionError, ProvisionSshError, HostKeyError, ProvisionValidationError) as exc:
            self._fail(job, str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            self._fail(job, f'Unexpected error: {exc}')
        finally:
            if runner is not None:
                try:
                    runner.close()
                except Exception:
                    pass

    def _gather_facts(self, job: Dict[str, Any], runner: Runner) -> None:
        facts = job['facts']
        os_release = self._exec(job, runner, 'cat /etc/os-release', quiet=True).stdout
        values = {}
        for line in os_release.splitlines():
            if '=' in line:
                key, _, value = line.partition('=')
                values[key.strip()] = value.strip().strip('"')
        facts['os'] = values.get('PRETTY_NAME', 'Unknown Linux')[:80]
        facts['os_id'] = values.get('ID', '')[:32]
        facts['os_codename'] = values.get('VERSION_CODENAME', '')[:32]
        facts['arch'] = self._exec(job, runner, 'uname -m', quiet=True).stdout.strip()[:32]
        facts['hostname'] = self._exec(job, runner, 'hostname', quiet=True).stdout.strip()[:64]
        self._log(job, f'OS: {facts["os"]} ({facts["arch"]}), hostname {facts["hostname"]}')

        if not self._exec(job, runner, 'command -v apt-get', quiet=True).ok:
            raise ProvisionError('apt-get not found: only Debian / Raspberry Pi OS hosts are supported')

        uid = self._exec(job, runner, 'id -u', quiet=True).stdout.strip()
        if uid == '0':
            facts['sudo'] = 'root'
        elif self._exec(job, runner, 'sudo -n true', quiet=True).ok:
            facts['sudo'] = 'nopasswd'
        else:
            password = self._ephemeral_for(job['id']).get('sudo_password')
            if not password:
                facts['sudo'] = 'password'
                raise ProvisionError(
                    f'{job["ssh_user"]} needs a password for sudo. Enter the sudo password '
                    '(used for this run only, never stored) and start again.'
                )
            check = self._exec(job, runner, "sudo -S -k -p '' -- true", stdin_data=password + '\n', quiet=True)
            if not check.ok:
                facts['sudo'] = 'password'
                raise ProvisionError('The sudo password was rejected')
            facts['sudo'] = 'password'
        self._log(job, f'sudo: {facts["sudo"]}')

        pkgs = self._exec(
            job, runner, "dpkg-query -W -f='${Package} ${Status}\\n' nut-server nut-client 2>/dev/null", quiet=True
        ).stdout
        installed = {line.split()[0] for line in pkgs.splitlines() if line.strip().endswith('install ok installed')}
        facts['nut_installed'] = {'nut-server', 'nut-client'} <= installed
        version = self._exec(job, runner, "dpkg-query -W -f='${Version}' nut-server 2>/dev/null", quiet=True)
        facts['nut_version'] = version.stdout.strip()[:40] if version.ok else ''
        self._log(job, 'NUT installed: ' + (f'yes ({facts["nut_version"]})' if facts['nut_installed'] else 'no'))

        lsusb = self._exec(job, runner, 'lsusb', quiet=True)
        facts['lsusb'] = usb_summary(lsusb.stdout) if lsusb.ok else []
        facts['lsusb_ups'] = parse_lsusb(lsusb.stdout) if lsusb.ok else []
        for line in facts['lsusb']:
            self._log(job, f'usb: {line}', level='output')

    def _detect(self, job: Dict[str, Any], runner: Runner) -> None:
        options = job['options']
        scan = self._run_sudo(job, runner, ['nut-scanner', '-U', '-q'], timeout=120, check=False)
        candidates = parse_nut_scanner(scan.stdout)
        if not candidates:
            candidates = list(job['facts'].get('lsusb_ups') or [])
            if candidates:
                self._log(job, 'nut-scanner found nothing; using a known UPS vendor from lsusb', level='warning')
        job['candidates'] = candidates

        if options.get('vendorid'):
            forced = {
                'driver': options.get('driver') or 'usbhid-ups',
                'vendorid': options['vendorid'],
                'productid': options['productid'],
                'serial': options.get('serial', ''),
                'product': '', 'vendor': '', 'bus': '', 'source': 'manual',
            }
            self._apply_candidate(job, forced, prefer_serial=False)
            self._step(job, 'detect', 'done', f'Using manually entered device {options["vendorid"]}:{options["productid"]}')
            self._prepare_preview(job)
            return
        if not candidates:
            raise ProvisionError(
                'No UPS found on USB. Check the cable (use a data cable, not a charge-only one), '
                'or enter the vendor/product ID manually.'
            )
        if len(candidates) == 1:
            self._apply_candidate(job, candidates[0], prefer_serial=False)
            self._step(job, 'detect', 'done', f'Found {self._candidate_label(candidates[0])}')
            self._prepare_preview(job)
            return
        if self._cancelled(job):
            return
        job['status'] = STATUS_WAITING
        job['waiting_for'] = WAIT_UPS_PICK
        self._step(job, 'detect', 'waiting', f'{len(candidates)} UPS devices found: pick one')

    # --------------------------------------------------------------- apply
    def _run_apply(self, job_id: str) -> None:
        job = self._load(job_id)
        runner = None
        tmpdir = None
        try:
            creds = self._credentials(job)
            if creds is None:
                raise ProvisionError('Generated credentials are missing; start a new job')
            options = job['options']
            bundle = build_bundle(options, creds)
            self._step(job, 'preview', 'done', 'Configuration approved')

            self._step(job, 'apply', 'running', 'Connecting and backing up existing files')
            runner = self._connect(job)
            made = self._exec(job, runner, 'mktemp -d /tmp/nutify-provision.XXXXXX')
            tmpdir = made.stdout.strip()
            if not made.ok or not TMPDIR_RE.fullmatch(tmpdir):
                tmpdir = None
                raise ProvisionError('Could not create a temporary directory on the Pi')

            stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
            backup_dir = self._dest(f'/etc/nut/backup-{stamp}')
            targets = [self._dest(p) for p in NUT_FILES + (UDEV_PATH, WATCHDOG_FILE, CRON_PATH)]
            script = (
                f'mkdir -p {shlex.quote(backup_dir)} && chmod 700 {shlex.quote(backup_dir)} && '
                f'for f in {" ".join(shlex.quote(t) for t in targets)}; do '
                f'if [ -e "$f" ]; then cp -a "$f" {shlex.quote(backup_dir)}/; fi; done'
            )
            self._run_sudo(job, runner, ['sh', '-c', script])
            self._log(job, f'Existing files backed up to {backup_dir}')

            for item in bundle.files:
                staged = f'{tmpdir}/{item.path.rsplit("/", 1)[-1]}'
                runner.write_file(staged, item.content, 0o600)
                self._log(job, f'Uploaded {item.path} ({len(item.content)} bytes)')
                self._run_sudo(job, runner, [
                    'install', '-D', '-o', item.owner, '-g', item.group, '-m', item.mode, staged, self._dest(item.path),
                ])
            self._exec(job, runner, _q(['rm', '-rf', tmpdir]))
            tmpdir = None
            self._step(job, 'apply', 'done', f'{len(bundle.files)} files installed (backup: {backup_dir})')
            job['result']['backup_dir'] = backup_dir
            if self._cancelled(job):
                return

            self._step(job, 'restart', 'running', 'Reloading udev rules and restarting NUT services')
            if options.get('install_udev_rule', True):
                self._run_sudo(job, runner, ['udevadm', 'control', '--reload-rules'], check=False)
                self._run_sudo(job, runner, ['udevadm', 'trigger', '--subsystem-match=usb', '--action=add'], check=False)
            self._restart_nut(job, runner)
            self._step(job, 'restart', 'done', 'NUT services restarted')

            self._step(job, 'verify_remote', 'running', 'Waiting for upsd to report the UPS status on the Pi')
            remote_status = self._verify_remote(job, runner)
            job['result']['remote_status'] = remote_status
            self._step(job, 'verify_remote', 'done', f'ups.status = {remote_status}')

            self._step(job, 'verify_local', 'running', f'Running upsc {options["ups_name"]}@{job["host"]}:{options["nut_port"]} from Nutify')
            ok, output = self.local_upsc(options['ups_name'], job['host'], int(options['nut_port']))
            job['result']['local_ok'] = bool(ok)
            job['result']['local_output'] = self._redactor(job_id)(output)[:500]
            if ok:
                self._step(job, 'verify_local', 'done', f'Nutify can read the UPS: ups.status = {output.strip()[:60]}')
            else:
                self._step(
                    job, 'verify_local', 'warning',
                    f'Nutify could not reach upsd at {job["host"]}:{options["nut_port"]} ({output.strip()[:200]}). '
                    'The Pi works locally, so this is most likely a firewall / VLAN rule: allow TCP '
                    f'{options["nut_port"]} from the Nutify host to the Pi (e.g. a UniFi LAN-in rule between VLANs).',
                )

            if self._cancelled(job):
                return
            self._register(job)
            job['status'] = STATUS_SUCCEEDED
            job['current_step'] = None
            self._log(job, 'Provisioning finished')
            self._forget_ephemeral(job_id)
            self._save(job)
        except (ProvisionError, ProvisionSshError, HostKeyError, ProvisionValidationError) as exc:
            self._fail(job, str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            self._fail(job, f'Unexpected error: {exc}')
        finally:
            if runner is not None:
                if tmpdir:
                    try:
                        runner.run(_q(['rm', '-rf', tmpdir]), timeout=20)
                    except Exception:
                        pass
                try:
                    runner.close()
                except Exception:
                    pass

    def _restart_nut(self, job: Dict[str, Any], runner: Runner) -> None:
        name = job['options']['ups_name']
        self._run_sudo(job, runner, ['systemctl', 'restart', 'nut-driver-enumerator.service'], check=False)
        has_template = self._exec(job, runner, 'systemctl cat nut-driver@.service >/dev/null 2>&1', quiet=True).ok
        restarted = False
        if has_template:
            restarted = self._run_sudo(job, runner, ['systemctl', 'restart', f'nut-driver@{name}'], check=False).ok
        if not restarted:
            restarted = self._run_sudo(job, runner, ['systemctl', 'restart', 'nut-driver.target'], check=False).ok
        if not restarted:
            restarted = self._run_sudo(job, runner, ['upsdrvctl', 'start'], check=False).ok
        if not restarted:
            self._log(job, 'Driver restart reported an error; checking whether upsd still sees the UPS', level='warning')
        self._run_sudo(job, runner, ['systemctl', 'enable', 'nut-server', 'nut-monitor'], check=False)
        self._run_sudo(job, runner, ['systemctl', 'restart', 'nut-server'])
        self._run_sudo(job, runner, ['systemctl', 'restart', 'nut-monitor'], check=False)

    def _verify_remote(self, job: Dict[str, Any], runner: Runner) -> str:
        options = job['options']
        system = f'{options["ups_name"]}@localhost'
        if int(options['nut_port']) != 3493:
            system += f':{int(options["nut_port"])}'
        last = ''
        for attempt in range(self.verify_attempts):
            result = self._exec(job, runner, _q(['upsc', system, 'ups.status']), quiet=attempt > 0)
            status = result.stdout.strip()
            if result.ok and status and 'error' not in status.lower():
                return status[:60]
            last = result.output.strip()[:200]
            if attempt == 0 or attempt % 3 == 2:
                self._log(job, f'Not ready yet ({last or "no output"}); retrying', level='warning')
            self.sleep(self.verify_interval)
        raise ProvisionError(
            f'upsc {system} did not return a status after {int(self.verify_attempts * self.verify_interval)}s '
            f'(last: {last}). Check the USB cable and `journalctl -u nut-driver@{options["ups_name"]}` on the Pi.'
        )

    def _register(self, job: Dict[str, Any]) -> None:
        options = job['options']
        details = {
            'name': options.get('target_name') or f'{options["ups_name"]}@{job["host"]}',
            'ups_name': options['ups_name'],
            'host': job['host'],
            'port': int(options['nut_port']),
            'nut_mode': 'netclient',
        }
        job['result']['target_details'] = details
        if not options.get('register_target', True):
            self._step(job, 'register', 'skipped', 'Registration in Nutify was turned off for this job')
            return
        self._step(job, 'register', 'running', 'Adding the UPS to Nutify')
        profile = self.monitoring_profile()
        if profile != 'multi':
            job['result']['register_hint'] = (
                'This workspace uses the single-UPS profile. Add the UPS in Settings > Advanced (target '
                f'manager) with host {details["host"]}, port {details["port"]} and UPS name {details["ups_name"]}.'
            )
            self._step(job, 'register', 'skipped', job['result']['register_hint'])
            return
        try:
            created = self.register_target(details)
        except ValueError as exc:
            job['result']['register_hint'] = f'Could not add the target automatically: {exc}'
            self._step(job, 'register', 'warning', job['result']['register_hint'])
            return
        target = (created or {}).get('target') or {}
        job['result']['target'] = {k: target.get(k) for k in ('id', 'name', 'ups_name', 'host', 'port')}
        self._step(job, 'register', 'done', f'Added Multi-NUT target "{target.get("name", details["name"])}"')
        # Turn on stale-data recovery with the restricted 'nutify' account that
        # was just created on the Pi (driver.reload-or-exit / driver.reload only).
        creds = self._credentials(job)
        if self.configure_recovery and creds and target.get('id'):
            try:
                self.configure_recovery(int(target['id']), creds.recovery_user, creds.recovery_password)
                job['result']['recovery_enabled'] = True
                self._log(job, 'Stale-data recovery enabled for the new UPS (driver reload via the nutify account)')
            except Exception as exc:  # never fail the job for this
                job['result']['recovery_enabled'] = False
                self._log(job, f'Could not enable stale-data recovery automatically: {exc}')
