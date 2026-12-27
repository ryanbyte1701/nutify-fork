"""Browser push notifications (#213): encryption, VAPID header, allowed push services.

Run with: python -m unittest discover -s tests -v
"""

import base64
import importlib.util
import json
import logging
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

APP_DIR = Path(__file__).resolve().parents[1] / 'nutify'


def _load(name, relative):
    spec = importlib.util.spec_from_file_location(name, APP_DIR / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


crypto = _load('webpush_crypto_under_test', 'core/extranotifs/webpush/crypto.py')

# RFC 8291 Appendix A.
RFC_PLAINTEXT = b'When I grow up, I want to be a watermelon'
RFC_UA_PUBLIC = 'BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4'
RFC_UA_PRIVATE = 'q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94'
RFC_AS_PRIVATE = 'yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw'
RFC_AUTH = 'BTBZMqHH6r4Tts7J_aSIgg'
RFC_SALT = 'DGv6ra1nlYgDCS1FRnbzlw'
RFC_BODY = ('DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wE'
            'qKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN')


def _browser_decrypt(body: bytes, ua_private: str, auth: str) -> bytes:
    """What the receiving browser does (RFC 8291 section 3/4)."""
    salt, sender_public = body[:16], body[21:21 + body[20]]
    ciphertext = body[21 + body[20]:]
    private = ec.derive_private_key(int.from_bytes(crypto.b64decode(ua_private), 'big'), ec.SECP256R1())
    ua_public = crypto._public_bytes(private)
    shared = private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender_public))
    hkdf = lambda secret, s, info, n: HKDF(algorithm=hashes.SHA256(), length=n, salt=s, info=info).derive(secret)  # noqa: E731
    ikm = hkdf(shared, crypto.b64decode(auth), b'WebPush: info\x00' + ua_public + sender_public, 32)
    key = hkdf(ikm, salt, b'Content-Encoding: aes128gcm\x00', 16)
    nonce = hkdf(ikm, salt, b'Content-Encoding: nonce\x00', 12)
    return AESGCM(key).decrypt(nonce, ciphertext, None).rstrip(b'\x00')[:-1]


class CryptoTests(unittest.TestCase):
    def test_rfc8291_example(self):
        body = crypto.encrypt_payload(RFC_PLAINTEXT, RFC_UA_PUBLIC, RFC_AUTH,
                                      sender_private_key=RFC_AS_PRIVATE, salt=crypto.b64decode(RFC_SALT))
        self.assertEqual(crypto.b64encode(body), RFC_BODY)

    def test_random_message_decrypts_in_browser(self):
        message = json.dumps({'title': 'Game Room: UPS ON BATTERY', 'body': 'Battery 97%'}).encode()
        body = crypto.encrypt_payload(message, RFC_UA_PUBLIC, RFC_AUTH)
        self.assertEqual(_browser_decrypt(body, RFC_UA_PRIVATE, RFC_AUTH), message)
        self.assertNotIn(b'ON BATTERY', body)

    def test_vapid_header_is_a_valid_es256_jwt(self):
        key = crypto.generate_private_key()
        header = crypto.authorization_header(key, 'https://fcm.googleapis.com', 'https://example.com')
        token, public = header[len('vapid t='):].split(', k=')
        self.assertEqual(public, crypto.public_key_for(key))
        signing_input, signature = token.rsplit('.', 1)
        claims = json.loads(crypto.b64decode(signing_input.split('.')[1]))
        self.assertEqual(claims['aud'], 'https://fcm.googleapis.com')
        raw = crypto.b64decode(signature)
        der = utils.encode_dss_signature(int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big'))
        verifier = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), crypto.b64decode(public))
        verifier.verify(der, signing_input.encode(), ec.ECDSA(hashes.SHA256()))  # raises if invalid


class AllowedPushServiceTests(unittest.TestCase):
    """The server posts to the address the browser gives, so it must be a known push service."""

    def setUp(self):
        stubs = {name: ModuleType(name) for name in ('core', 'core.logger', 'core.extranotifs',
                                                     'core.extranotifs.webpush')}
        stubs['core.logger'].system_logger = logging.getLogger('t')
        stubs['core.extranotifs.webpush'].__path__ = [str(APP_DIR / 'core/extranotifs/webpush')]
        stubs['core.extranotifs.webpush.crypto'] = crypto
        patcher = patch.dict(sys.modules, stubs)
        patcher.start()
        self.addCleanup(patcher.stop)
        spec = importlib.util.spec_from_file_location('core.extranotifs.webpush.store',
                                                      APP_DIR / 'core/extranotifs/webpush/store.py')
        self.store = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.store)

    def test_known_services_accepted(self):
        for url in ('https://fcm.googleapis.com/fcm/send/abc', 'https://updates.push.services.mozilla.com/wpush/v2/x',
                    'https://web.push.apple.com/QH', 'https://wns2-par02p.notify.windows.com/w/?token=1'):
            self.assertEqual(self.store.validated_endpoint(url), url)

    def test_anything_else_rejected(self):
        for url in ('http://fcm.googleapis.com/x', 'https://10.20.20.235/x', 'https://evil.example/fcm.googleapis.com',
                    'https://fcm.googleapis.com.evil.example/x', 'https://user@fcm.googleapis.com/x',
                    'https://fcm.googleapis.com:8443/x', 'file:///etc/passwd', ''):
            with self.assertRaises(ValueError, msg=url):
                self.store.validated_endpoint(url)

    def test_extra_hosts_from_environment(self):
        with patch.dict('os.environ', {'NUTIFY_WEBPUSH_HOSTS': 'push.example.org'}):
            self.assertTrue(self.store.validated_endpoint('https://push.example.org/x'))


class SenderTests(unittest.TestCase):
    def setUp(self):
        stubs = {name: ModuleType(name) for name in ('core', 'core.logger', 'core.extranotifs')}
        stubs['core.logger'].system_logger = logging.getLogger('t')
        package = ModuleType('core.extranotifs.webpush')
        package.__path__ = [str(APP_DIR / 'core/extranotifs/webpush')]
        store = ModuleType('core.extranotifs.webpush.store')
        self.recorded = []
        store.record_delivery = lambda device_id, error=None, expired=False: self.recorded.append((device_id, error, expired))
        store.server_private_key = lambda: RFC_AS_PRIVATE
        package.store = store
        stubs.update({'core.extranotifs.webpush': package, 'core.extranotifs.webpush.store': store,
                      'core.extranotifs.webpush.crypto': crypto})
        patcher = patch.dict(sys.modules, stubs)
        patcher.start()
        self.addCleanup(patcher.stop)
        spec = importlib.util.spec_from_file_location('core.extranotifs.webpush.sender',
                                                      APP_DIR / 'core/extranotifs/webpush/sender.py')
        self.sender = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.sender)

    def test_event_message_is_encrypted_for_the_device(self):
        posted = []

        class Response:
            status_code = 201
            headers = {}

        def fake_post(url, data=None, headers=None, **kwargs):
            posted.append((url, data, headers, kwargs))
            return Response()

        recipient = {'id': 7, 'endpoint': 'https://fcm.googleapis.com/fcm/send/x', 'p256dh': RFC_UA_PUBLIC,
                     'auth': RFC_AUTH}
        card = {'title': 'UPS ON BATTERY', 'message': 'Running on battery backup.',
                'metrics': {'batteryPercent': 96.6, 'runtimeSeconds': 1800},
                'context': {'targetName': 'Game Room', 'targetId': 1}}
        with patch.object(self.sender.requests, 'post', side_effect=fake_post):
            result = self.sender._deliver([recipient], self.sender._event_message(card), urgent=True, ttl=300)
        self.assertTrue(result['success'], result)
        url, body, headers, kwargs = posted[0]
        self.assertEqual(headers['Urgency'], 'high')
        self.assertEqual(headers['Content-Encoding'], 'aes128gcm')
        self.assertFalse(kwargs['allow_redirects'])
        message = json.loads(_browser_decrypt(body, RFC_UA_PRIVATE, RFC_AUTH))
        self.assertEqual(message['title'], 'Game Room: UPS ON BATTERY')
        self.assertEqual(message['body'], 'Running on battery backup. · Battery 97% · 30 min left')
        self.assertEqual(self.recorded, [(7, None, False)])

    def test_gone_device_is_removed(self):
        class Gone:
            status_code = 410
            headers = {}

        recipient = {'id': 3, 'endpoint': 'https://fcm.googleapis.com/x', 'p256dh': RFC_UA_PUBLIC, 'auth': RFC_AUTH}
        with patch.object(self.sender.requests, 'post', return_value=Gone()):
            result = self.sender._deliver([recipient], {'title': 't', 'body': 'b'}, urgent=False, ttl=60)
        self.assertFalse(result['success'])
        self.assertEqual(self.recorded, [(3, 'The device is no longer registered', True)])


if __name__ == '__main__':
    unittest.main()
