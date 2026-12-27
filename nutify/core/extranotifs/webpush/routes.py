"""API used by browsers to register themselves for notifications (#213)."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.auth import get_current_user, is_admin, require_admin
from core.logger import system_logger as logger

from . import store
from .sender import send_test_notification


api_webpush = Blueprint('api_webpush', __name__, url_prefix='/api/webpush')


def _user_id():
    user = get_current_user() or {}
    return user.get('id')


def _device_scope():
    """Administrators manage every device, other users only their own."""
    return None if is_admin() else _user_id()


def _target_id():
    from core.multi_nut.target_scope import resolve_settings_target_id

    raw = request.args.get('target_id')
    if raw is None and request.is_json:
        raw = (request.get_json(silent=True) or {}).get('target_id')
    try:
        resolved = resolve_settings_target_id(int(raw) if raw not in (None, '') else None)
    except (TypeError, ValueError):
        resolved = resolve_settings_target_id(None)
    return int(resolved) if resolved else 1


@api_webpush.route('/status', methods=['GET'])
def webpush_status():
    try:
        target_id = _target_id()
        return jsonify({
            'success': True,
            'data': {
                'public_key': store.server_public_key(),
                'devices': store.list_devices(_device_scope()),
                'target_id': target_id,
                'event_types': store.event_types(),
                'enabled_events': store.get_enabled_events(target_id),
                'can_edit_events': bool(is_admin()),
            },
        })
    except Exception as exc:
        logger.error("Could not read Web Push status: %s", exc, exc_info=True)
        return jsonify({'success': False, 'message': 'Browser notifications are not available'}), 500


@api_webpush.route('/events', methods=['PUT'])
@require_admin
def webpush_events():
    payload = request.get_json(silent=True) or {}
    try:
        selected = store.set_enabled_events(_target_id(), payload.get('events'))
        return jsonify({'success': True, 'data': {'enabled_events': selected}})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400


@api_webpush.route('/subscriptions', methods=['POST'])
def subscribe():
    user_id = _user_id()
    payload = request.get_json(silent=True)
    if user_id is None or not isinstance(payload, dict):
        return jsonify({'success': False, 'message': 'A JSON object is required'}), 400
    try:
        device_id = store.save_subscription(user_id, payload.get('subscription'), payload.get('label'))
        return jsonify({'success': True, 'data': {'id': device_id}})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400
    except Exception as exc:
        logger.error("Could not save Web Push device: %s", exc, exc_info=True)
        return jsonify({'success': False, 'message': 'Could not register this device'}), 500


@api_webpush.route('/subscriptions/<int:device_id>', methods=['DELETE'])
def unsubscribe(device_id):
    if not store.delete_device(device_id, _device_scope()):
        return jsonify({'success': False, 'message': 'Device not found'}), 404
    return jsonify({'success': True})


@api_webpush.route('/subscriptions/<int:device_id>/test', methods=['POST'])
def test_device(device_id):
    if device_id not in {device['id'] for device in store.list_devices(_device_scope())}:
        return jsonify({'success': False, 'message': 'Device not found'}), 404
    result = send_test_notification(device_id)
    return jsonify(result), 200 if result['success'] else 502
