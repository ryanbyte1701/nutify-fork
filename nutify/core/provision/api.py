"""Admin-only JSON API for provisioning a Raspberry Pi as a NUT server.

Routes (all under /api/provision):
    GET  /ssh-key                 Nutify's public key + authorized_keys command
    POST /hostkey                 {host, port} -> server host key fingerprint
    POST /jobs                    start a job -> job view
    GET  /jobs                    job history
    GET  /jobs/<id>[?reveal=1]    job status, steps, log, preview, result
    POST /jobs/<id>/continue      {action: select_ups|update_options|apply|cancel}
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.auth import require_admin
from core.logger import system_logger as logger

from .flow import JobStateError
from .service import get_service, instance_path
from .ssh import ProvisionSshError, fetch_host_key
from .sshkeys import describe_host_key, ensure_identity, known_hosts_for
from .validation import ProvisionValidationError, validate_host, validate_port

api_provision = Blueprint('api_provision', __name__, url_prefix='/api/provision')


def _error(message: str, status: int = 400, **extra):
    return jsonify({'success': False, 'error': message, **extra}), status


def _flag(name: str) -> bool:
    return str(request.args.get(name, '')).strip().lower() in {'1', 'true', 'yes'}


@api_provision.route('/ssh-key', methods=['GET'])
@require_admin
def get_ssh_key():
    try:
        identity = ensure_identity(instance_path())
    except Exception as exc:
        logger.error(f'Provision: cannot create SSH identity: {exc}')
        return _error(f'Cannot create the SSH key: {exc}', 500)
    return jsonify({
        'success': True,
        'data': {
            'public_key': identity.public_key,
            'fingerprint': identity.fingerprint,
            'authorized_keys_command': identity.authorized_keys_command(),
        },
    })


@api_provision.route('/hostkey', methods=['POST'])
@require_admin
def post_hostkey():
    payload = request.get_json(silent=True) or {}
    try:
        host = validate_host(payload.get('host'))
        port = validate_port(payload.get('port'), 22, 'SSH port')
        key = fetch_host_key(host, port)
    except ProvisionValidationError as exc:
        return _error(str(exc))
    except ProvisionSshError as exc:
        return _error(str(exc), 502)
    info = describe_host_key(known_hosts_for(instance_path()), host, port, key['key_type'], key['key_b64'])
    if info['known'] and not info['matches_known']:
        return _error(
            f'HOST KEY MISMATCH for {host}:{port}: the server presents {info["fingerprint"]} but Nutify trusted '
            f'{", ".join(info["known_fingerprints"])}. Provisioning is blocked.',
            409,
            data=info,
        )
    return jsonify({'success': True, 'data': info})


@api_provision.route('/jobs', methods=['GET'])
@require_admin
def list_jobs():
    return jsonify({'success': True, 'data': get_service().list_jobs()})


@api_provision.route('/jobs', methods=['POST'])
@require_admin
def start_job():
    payload = request.get_json(silent=True) or {}
    try:
        job = get_service().start(payload)
    except ProvisionValidationError as exc:
        return _error(str(exc))
    except JobStateError as exc:
        return _error(str(exc), exc.status_code)
    logger.info(f'Provision: job {job["id"]} started for {job["ssh_user"]}@{job["host"]}:{job["port"]}')
    return jsonify({'success': True, 'data': job}), 201


@api_provision.route('/jobs/<job_id>', methods=['GET'])
@require_admin
def get_job(job_id: str):
    if not job_id.isalnum() or len(job_id) > 32:
        return _error('Invalid job id', 404)
    try:
        return jsonify({'success': True, 'data': get_service().get(job_id, reveal=_flag('reveal'))})
    except JobStateError as exc:
        return _error(str(exc), exc.status_code)


@api_provision.route('/jobs/<job_id>/continue', methods=['POST'])
@require_admin
def continue_job(job_id: str):
    if not job_id.isalnum() or len(job_id) > 32:
        return _error('Invalid job id', 404)
    payload = request.get_json(silent=True) or {}
    try:
        job = get_service().continue_job(job_id, payload)
    except ProvisionValidationError as exc:
        return _error(str(exc))
    except JobStateError as exc:
        return _error(str(exc), exc.status_code)
    return jsonify({'success': True, 'data': job})


def register_api_routes(app) -> None:
    if api_provision.name not in app.blueprints:
        app.register_blueprint(api_provision)
