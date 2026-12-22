"""GET /api/fleet/overview and /api/fleet/history (session auth via the central API guard)."""

from flask import jsonify, request

from .history import build_fleet_history
from .overview import build_fleet_overview


def register_fleet_routes(app):
    if 'api_fleet_overview' in app.view_functions:
        return

    @app.route('/api/fleet/overview', methods=['GET'], endpoint='api_fleet_overview')
    def api_fleet_overview():
        return jsonify({'success': True, 'data': build_fleet_overview()})

    @app.route('/api/fleet/history', methods=['GET'], endpoint='api_fleet_history')
    def api_fleet_history():
        """Power, load and input voltage per UPS over 1h, 6h, 24h or 7d."""
        return jsonify({'success': True, 'data': build_fleet_history(request.args.get('window'))})
