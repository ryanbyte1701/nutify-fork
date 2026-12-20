"""Smoke tests for pinned dependencies that broke on upgrade before.

- Flask >= 3.1.3 made RequestContext.session read-only; Flask-SocketIO < 5.6.1
  assigned to it on every event (AttributeError at runtime).
- Pillow major upgrades removed APIs (textsize, ANTIALIAS); render the real
  notification cards to make sure graphics.py still works.

Run with: python -m unittest discover -s tests -v
"""

from contextlib import ExitStack
import importlib
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from flask import Flask, session


APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'


class SocketIOSessionTests(unittest.TestCase):
    def test_event_handler_can_use_flask_session(self):
        from flask_socketio import SocketIO
        app = Flask(__name__)
        app.config['SECRET_KEY'] = 'test-only'
        socketio = SocketIO(app, async_mode='threading')

        @socketio.on('ping')
        def ping(_data):
            session['count'] = session.get('count', 0) + 1
            return session['count']

        client = socketio.test_client(app)
        self.assertTrue(client.is_connected())
        self.assertEqual(client.emit('ping', {}, callback=True), 1)
        self.assertEqual(client.emit('ping', {}, callback=True), 2)


class NotificationGraphicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.stack.enter_context(patch.dict(sys.modules))
        cls.stack.enter_context(patch.dict(os.environ, SECRET_KEY='test-only-not-for-production'))
        sys.path.insert(0, str(APP_DIR))
        cls.addClassCleanup(sys.path.remove, str(APP_DIR))
        cls.graphics = importlib.import_module('core.notifications.graphics')

    card = {
        'title': 'On battery', 'message': 'UPS switched to battery power ' * 4,
        'severity': 'warning', 'server_name': 'Lab', 'ups_name': 'ups', 'event_type': 'ONBATT',
        'metrics': {'battery_charge': 80, 'load': 30, 'runtime': 1200,
                    'input_voltage': 0, 'output_voltage': 230},
        'timestamp': '2026-12-20 05:00:00', 'target_id': 1,
    }

    def test_render_card_png(self):
        from PIL import Image
        png = self.graphics.render_notification_card_png(dict(self.card))
        image = Image.open(io.BytesIO(png))
        self.assertEqual(image.format, 'PNG')
        self.assertEqual(image.size, (1200, 920))

    def test_render_trend_strip_png(self):
        from PIL import Image
        trends = {'battery_charge': [90, 85, 80, 70, 60], 'load': [20, 30, 25, 40, 35]}
        with patch.object(self.graphics, '_extract_recent_trends', return_value=trends):
            png = self.graphics.render_notification_trend_strip_png(dict(self.card))
        self.assertEqual(Image.open(io.BytesIO(png)).format, 'PNG')


if __name__ == '__main__':
    unittest.main()
