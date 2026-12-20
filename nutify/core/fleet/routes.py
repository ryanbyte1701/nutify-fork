"""GET /api/fleet/overview (session auth via the central API guard)."""

from flask import jsonify

from .overview import build_fleet_overview


def register_fleet_routes(app):
    if 'api_fleet_overview' in app.view_functions:
        return

    @app.route('/api/fleet/overview', methods=['GET'], endpoint='api_fleet_overview')
    def api_fleet_overview():
        return jsonify({'success': True, 'data': build_fleet_overview()})
