"""Parse `nut-scanner -U -q` and `lsusb` output into UPS candidates."""

from __future__ import annotations

import re
from typing import Dict, List

from .validation import ALLOWED_DRIVERS, DESCRIPTION_RE, HEX4_RE, SERIAL_RE

_SECTION_RE = re.compile(r'^\s*\[([^\]]+)\]\s*$')
_KV_RE = re.compile(r'^\s*(?:###NOTMATCHED-YET###)?([A-Za-z0-9_.]+)\s*=\s*"?(.*?)"?\s*$')
_LSUSB_RE = re.compile(r'ID\s+([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\s*(.*)$')

# USB vendor IDs of common UPS makers -> default driver.
KNOWN_UPS_VENDORS = {
    '051d': ('APC', 'usbhid-ups'),
    '0764': ('CyberPower', 'usbhid-ups'),
    '0463': ('Eaton/MGE', 'usbhid-ups'),
    '09ae': ('Tripp Lite', 'usbhid-ups'),
    '050d': ('Belkin', 'usbhid-ups'),
    '06da': ('Phoenixtec/Liebert', 'usbhid-ups'),
    '0665': ('Cypress-based (various)', 'blazer_usb'),
}


def _safe_text(value: str, limit: int = 64) -> str:
    """Product/vendor strings are only shown to the user, but keep them tidy."""
    cleaned = ''.join(ch for ch in value if DESCRIPTION_RE.fullmatch(ch))
    return cleaned.strip()[:limit]


def parse_nut_scanner(output: str) -> List[Dict[str, str]]:
    """Return one dict per detected device with normalised fields.

    Sample input (NUT 2.8)::

        [nutdev1]
                driver = "usbhid-ups"
                port = "auto"
                vendorid = "051D"
                productid = "0002"
                product = "Back-UPS XS 1500M FW:947.d10 .D USB FW:d10"
                serial = "3B2041X12345"
                vendor = "American Power Conversion"
                bus = "001"
    """
    devices: List[Dict[str, str]] = []
    current: Dict[str, str] | None = None
    for line in (output or '').splitlines():
        section = _SECTION_RE.match(line)
        if section:
            current = {'section': section.group(1).strip()}
            devices.append(current)
            continue
        if current is None:
            continue
        kv = _KV_RE.match(line)
        if kv:
            current[kv.group(1).strip().lower()] = kv.group(2).strip()

    candidates: List[Dict[str, str]] = []
    for raw in devices:
        vendorid = raw.get('vendorid', '').lower().removeprefix('0x')
        productid = raw.get('productid', '').lower().removeprefix('0x')
        if not (HEX4_RE.fullmatch(vendorid) and HEX4_RE.fullmatch(productid)):
            continue
        driver = raw.get('driver', '')
        serial = raw.get('serial', '')
        candidates.append({
            'driver': driver if driver in ALLOWED_DRIVERS else 'usbhid-ups',
            'vendorid': vendorid,
            'productid': productid,
            'serial': serial if SERIAL_RE.fullmatch(serial or '') else '',
            'product': _safe_text(raw.get('product', '')),
            'vendor': _safe_text(raw.get('vendor', '')),
            'bus': _safe_text(raw.get('bus', ''), 8),
            'source': 'nut-scanner',
        })
    return candidates


def parse_lsusb(output: str) -> List[Dict[str, str]]:
    """Fallback detection: known UPS vendors from `lsusb`."""
    candidates: List[Dict[str, str]] = []
    for line in (output or '').splitlines():
        match = _LSUSB_RE.search(line)
        if not match:
            continue
        vendorid, productid = match.group(1).lower(), match.group(2).lower()
        known = KNOWN_UPS_VENDORS.get(vendorid)
        if not known:
            continue
        candidates.append({
            'driver': known[1],
            'vendorid': vendorid,
            'productid': productid,
            'serial': '',
            'product': _safe_text(match.group(3)),
            'vendor': known[0],
            'bus': '',
            'source': 'lsusb',
        })
    return candidates


def usb_summary(output: str) -> List[str]:
    return [line.strip()[:120] for line in (output or '').splitlines() if line.strip()][:32]
