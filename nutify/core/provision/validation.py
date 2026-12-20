"""Input validation and secret redaction for NUT server provisioning.

Every value that ends up in a remote command or a generated config file goes
through one of these validators first. They are deliberately strict
(allow-lists, not deny-lists): anything outside the expected character set is
rejected rather than escaped, so a config file can never be broken by quoting
and a shell command can never be extended by user input.
"""

from __future__ import annotations

import ipaddress
import re
import secrets
import string
from typing import Any, Dict, Iterable, Mapping, Optional


class ProvisionValidationError(ValueError):
    """Raised when a provisioning input fails validation."""


UPS_NAME_RE = re.compile(r'^[A-Za-z0-9_-]{1,32}$')
# Description goes into ups.conf as desc = "...": no quotes, backslashes,
# control characters or newlines.
DESCRIPTION_RE = re.compile(r'^[A-Za-z0-9 _.,:;()/+@&#-]{0,64}$')
DRIVER_RE = re.compile(r'^[a-z0-9_-]{1,32}$')
HEX4_RE = re.compile(r'^[0-9A-Fa-f]{4}$')
SERIAL_RE = re.compile(r'^[A-Za-z0-9._-]{1,64}$')
SSH_USER_RE = re.compile(r'^[a-z_][a-z0-9_-]{0,31}$')
HOSTNAME_RE = re.compile(
    r'^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$'
)
FINGERPRINT_RE = re.compile(r'^SHA256:[A-Za-z0-9+/]{43}$')

# Drivers that are sensible for a USB-attached UPS on a Pi. Anything else must
# be added here deliberately instead of being typed freely.
ALLOWED_DRIVERS = frozenset({
    'usbhid-ups',
    'blazer_usb',
    'nutdrv_qx',
    'tripplite_usb',
    'bcmxcp_usb',
    'richcomm_usb',
    'riello_usb',
    'nutdrv_atcl_usb',
})

APC_VENDOR_ID = '051d'

PASSWORD_ALPHABET = string.ascii_letters + string.digits
PASSWORD_LENGTH = 24

MASK = '********'


def _text(value: Any) -> str:
    return '' if value is None else str(value)


def validate_ups_name(value: Any) -> str:
    text = _text(value).strip()
    if not UPS_NAME_RE.fullmatch(text):
        raise ProvisionValidationError('UPS name must be 1-32 characters: letters, digits, "_" or "-"')
    return text


def validate_description(value: Any) -> str:
    text = _text(value)
    if any(ch in text for ch in '\r\n\t\x00'):
        raise ProvisionValidationError('Description must be a single line')
    text = text.strip()
    if not DESCRIPTION_RE.fullmatch(text):
        raise ProvisionValidationError(
            'Description may only contain letters, digits, spaces and . , : ; ( ) / + @ & # - _ (max 64)'
        )
    return text


def validate_driver(value: Any) -> str:
    text = _text(value).strip() or 'usbhid-ups'
    if not DRIVER_RE.fullmatch(text) or text not in ALLOWED_DRIVERS:
        raise ProvisionValidationError(
            f'Unsupported driver "{text[:40]}". Allowed: {", ".join(sorted(ALLOWED_DRIVERS))}'
        )
    return text


def validate_hex4(value: Any, label: str) -> str:
    text = _text(value).strip().lower()
    if text.startswith('0x'):
        text = text[2:]
    if not HEX4_RE.fullmatch(text):
        raise ProvisionValidationError(f'{label} must be exactly 4 hex digits (e.g. 051d)')
    return text


def validate_optional_hex4(value: Any, label: str) -> str:
    if value is None or _text(value).strip() == '':
        return ''
    return validate_hex4(value, label)


def validate_serial(value: Any) -> str:
    text = _text(value).strip()
    if not text:
        return ''
    if not SERIAL_RE.fullmatch(text):
        raise ProvisionValidationError('Serial may only contain letters, digits, ".", "_" or "-"')
    return text


def validate_int(value: Any, label: str, default: int, minimum: int, maximum: int) -> int:
    if value is None or (isinstance(value, str) and value.strip() == ''):
        return default
    if isinstance(value, bool):
        raise ProvisionValidationError(f'{label} must be a number')
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ProvisionValidationError(f'{label} must be a whole number') from None
    if number < minimum or number > maximum:
        raise ProvisionValidationError(f'{label} must be between {minimum} and {maximum}')
    return number


def validate_port(value: Any, default: int = 22, label: str = 'Port') -> int:
    return validate_int(value, label, default, 1, 65535)


def validate_host(value: Any) -> str:
    """Hostname or IP address (no user@, no port, no whitespace)."""
    text = _text(value).strip()
    if text.startswith('[') and text.endswith(']'):
        text = text[1:-1]
    if not text:
        raise ProvisionValidationError('Host is required')
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        pass
    if text.startswith('-') or not HOSTNAME_RE.fullmatch(text):
        raise ProvisionValidationError('Host must be a hostname or IP address')
    return text.lower()


def validate_listen_address(value: Any) -> str:
    text = _text(value).strip() or '0.0.0.0'
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        raise ProvisionValidationError('Listen address must be an IP address (e.g. 0.0.0.0)') from None


def validate_ssh_user(value: Any) -> str:
    text = _text(value).strip()
    if not SSH_USER_RE.fullmatch(text):
        raise ProvisionValidationError('SSH user must be a valid Linux user name (e.g. pi, ryan)')
    return text


def validate_fingerprint(value: Any) -> str:
    text = _text(value).strip()
    if not FINGERPRINT_RE.fullmatch(text):
        raise ProvisionValidationError('Host key fingerprint must look like SHA256:<43 base64 characters>')
    return text


def validate_secret_input(value: Any, label: str) -> Optional[str]:
    """One-time secrets (sudo / SSH password): kept in memory only."""
    if value is None:
        return None
    text = str(value)
    if text == '':
        return None
    if len(text) > 256 or '\n' in text or '\r' in text or '\x00' in text:
        raise ProvisionValidationError(f'{label} is not acceptable')
    return text


def _bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {'1', 'true', 'yes', 'on'}


def validate_options(raw: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Validate the provisioning options (UPS + NUT tuning).

    vendorid/productid/driver/serial may be empty here: they are filled in
    from the nut-scanner detection step if the user does not force them.
    """
    data = dict(raw or {})
    vendorid = validate_optional_hex4(data.get('vendorid'), 'Vendor ID')
    productid = validate_optional_hex4(data.get('productid'), 'Product ID')
    if bool(vendorid) != bool(productid):
        raise ProvisionValidationError('Vendor ID and Product ID must be given together')
    driver_raw = data.get('driver')
    options: Dict[str, Any] = {
        'ups_name': validate_ups_name(data.get('ups_name', 'ups')),
        'description': validate_description(data.get('description', '')),
        'driver': validate_driver(driver_raw) if _text(driver_raw).strip() else '',
        'vendorid': vendorid,
        'productid': productid,
        'serial': validate_serial(data.get('serial')),
        'pollinterval': validate_int(data.get('pollinterval'), 'Poll interval', 5, 1, 60),
        'maxage': validate_int(data.get('maxage'), 'MAXAGE', 30, 5, 600),
        'listen_address': validate_listen_address(data.get('listen_address')),
        'nut_port': validate_port(data.get('nut_port'), 3493, 'NUT port'),
        'install_watchdog': _bool(data.get('install_watchdog'), True),
        'install_udev_rule': _bool(data.get('install_udev_rule'), True),
        'register_target': _bool(data.get('register_target'), True),
        'target_name': '',
        # APC low-battery quirk. None = "use the default for the vendor".
        'apc_ignorelb': None if data.get('apc_ignorelb') is None else _bool(data.get('apc_ignorelb'), True),
        'apc_charge_low': validate_int(data.get('apc_charge_low'), 'Low battery charge', 20, 5, 95),
        'apc_runtime_low': validate_int(data.get('apc_runtime_low'), 'Low battery runtime', 300, 30, 3600),
    }
    target_name = _text(data.get('target_name')).strip()
    if target_name:
        if len(target_name) > 120 or any(ord(ch) < 32 for ch in target_name):
            raise ProvisionValidationError('Target name must be a single line of at most 120 characters')
        options['target_name'] = target_name
    return options


def apc_quirk_enabled(options: Mapping[str, Any]) -> bool:
    flag = options.get('apc_ignorelb')
    if flag is None:
        return options.get('vendorid') == APC_VENDOR_ID
    return bool(flag)


def generate_password(length: int = PASSWORD_LENGTH) -> str:
    """Strong random password using letters and digits only.

    Alphanumeric-only avoids any quoting problems in upsd.users/upsmon.conf.
    """
    return ''.join(secrets.choice(PASSWORD_ALPHABET) for _ in range(length))


class Redactor:
    """Replace known secrets in text before it is logged or returned."""

    def __init__(self, secrets_: Iterable[Optional[str]] = ()):
        self._secrets: set[str] = set()
        self.add(*secrets_)

    def add(self, *values: Optional[str]) -> None:
        for value in values:
            if value and len(value) >= 3:
                self._secrets.add(value)

    def __call__(self, text: Any) -> str:
        result = _text(text)
        # Longest first so a secret that contains another is fully masked.
        for secret in sorted(self._secrets, key=len, reverse=True):
            if secret in result:
                result = result.replace(secret, MASK)
        return result
