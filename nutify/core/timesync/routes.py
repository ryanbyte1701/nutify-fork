"""API for NTP clock-drift status and configuration."""

from __future__ import annotations

from flask import jsonify, request

from core.auth import require_admin
from . import check_now, get_status, save_config


def register_timesync_routes(app):
    if 'api_system_time' in app.view_functions:
        return

    @app.route('/api/system/time', methods=['GET'], endpoint='api_system_time')
    def api_system_time():
        """Current host clock and NTP drift status."""
        return jsonify({'success': True, 'data': get_status()})

    @app.route('/api/system/time/check', methods=['POST'], endpoint='api_system_time_check')
    @require_admin
    def api_system_time_check():
        """Query the configured NTP servers now."""
        return jsonify({'success': True, 'data': check_now()})

    @app.route('/api/system/time/ntp', methods=['PUT', 'POST'], endpoint='api_system_time_ntp')
    @require_admin
    def api_system_time_ntp():
        """Update NTP servers, interval or enabled flag (stored in instance/ntp.json)."""
        payload = request.get_json(silent=True) or {}
        try:
            save_config(
                enabled=payload.get('enabled') if isinstance(payload.get('enabled'), bool) else None,
                servers=payload.get('servers'),
                interval_seconds=payload.get('interval_seconds'),
            )
        except ValueError as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400
        return jsonify({'success': True, 'data': check_now()})
