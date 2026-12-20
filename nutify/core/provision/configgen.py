"""Generate the NUT server files for a provisioned Raspberry Pi.

Pure functions: validated options + generated passwords in, file contents
out. Nothing here touches the network or the filesystem, so the exact output
is unit-tested.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping

from .validation import (
    ProvisionValidationError,
    apc_quirk_enabled,
    validate_description,
    validate_driver,
    validate_hex4,
    validate_listen_address,
    validate_serial,
    validate_ups_name,
)

ADMIN_USER = 'admin'
MONITOR_USER = 'monitor'
RECOVERY_USER = 'nutify'

WATCHDOG_PATH = '/usr/local/bin/nut-watchdog.sh'
CRON_PATH = '/etc/cron.d/nut-watchdog'
UDEV_PATH = '/etc/udev/rules.d/90-nut-ups.rules'

HEADER = '# Managed by Nutify (Settings > Provision NUT Server). Local edits may be overwritten.'


@dataclass(frozen=True)
class GeneratedFile:
    path: str
    content: str
    owner: str = 'root'
    group: str = 'nut'
    mode: str = '640'

    def to_dict(self) -> Dict[str, str]:
        return {
            'path': self.path,
            'content': self.content,
            'owner': self.owner,
            'group': self.group,
            'mode': self.mode,
        }


@dataclass
class Credentials:
    admin_password: str
    monitor_password: str
    recovery_password: str
    admin_user: str = ADMIN_USER
    monitor_user: str = MONITOR_USER
    recovery_user: str = RECOVERY_USER

    def secrets(self) -> List[str]:
        return [self.admin_password, self.monitor_password, self.recovery_password]

    def to_dict(self) -> Dict[str, str]:
        return {
            'admin_username': self.admin_user,
            'admin_password': self.admin_password,
            'monitor_username': self.monitor_user,
            'monitor_password': self.monitor_password,
            'recovery_username': self.recovery_user,
            'recovery_password': self.recovery_password,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> 'Credentials':
        return cls(
            admin_password=str(data['admin_password']),
            monitor_password=str(data['monitor_password']),
            recovery_password=str(data['recovery_password']),
        )


@dataclass
class ConfigBundle:
    files: List[GeneratedFile] = field(default_factory=list)

    def by_path(self) -> Dict[str, GeneratedFile]:
        return {item.path: item for item in self.files}


def _require_alnum(value: str, label: str) -> str:
    if not value or not value.isalnum() or not value.isascii():
        raise ProvisionValidationError(f'{label} must be alphanumeric')
    return value


def build_nut_conf() -> str:
    return '\n'.join([HEADER, 'MODE=netserver', ''])


def build_ups_conf(options: Mapping[str, Any]) -> str:
    name = validate_ups_name(options['ups_name'])
    driver = validate_driver(options.get('driver') or 'usbhid-ups')
    vendorid = validate_hex4(options['vendorid'], 'Vendor ID')
    productid = validate_hex4(options['productid'], 'Product ID')
    description = validate_description(options.get('description', '')) or f'{name} UPS'
    serial = validate_serial(options.get('serial'))
    pollinterval = int(options.get('pollinterval', 5))

    lines = [
        HEADER,
        '# Retry the USB device a few times before giving up (helps after USB resets).',
        'maxretry = 3',
        '',
        f'[{name}]',
        f'    driver = {driver}',
        '    port = auto',
        f'    desc = "{description}"',
        f'    vendorid = {vendorid}',
        f'    productid = {productid}',
    ]
    if serial:
        lines.append(f'    serial = "{serial}"')
    lines.append(f'    pollinterval = {pollinterval}')
    if apc_quirk_enabled({**options, 'vendorid': vendorid}):
        lines += [
            '    # APC firmware raises LB too early/late; use our own thresholds instead.',
            '    ignorelb',
            f'    override.battery.charge.low = {int(options.get("apc_charge_low", 20))}',
            f'    override.battery.runtime.low = {int(options.get("apc_runtime_low", 300))}',
        ]
    lines.append('')
    return '\n'.join(lines)


def build_upsd_conf(options: Mapping[str, Any]) -> str:
    listen = validate_listen_address(options.get('listen_address', '0.0.0.0'))
    port = int(options.get('nut_port', 3493))
    maxage = int(options.get('maxage', 30))
    lines = [HEADER, f'LISTEN {listen} {port}']
    if listen not in {'0.0.0.0', '127.0.0.1', '::'}:
        # Keep localhost reachable for the local upsmon and the watchdog.
        lines.append(f'LISTEN 127.0.0.1 {port}')
    lines += [
        '# Mark data stale only after MAXAGE seconds without a driver update.',
        f'MAXAGE {maxage}',
        '',
    ]
    return '\n'.join(lines)


def build_upsd_users(creds: Credentials) -> str:
    admin = _require_alnum(creds.admin_password, 'Admin password')
    monitor = _require_alnum(creds.monitor_password, 'Monitor password')
    recovery = _require_alnum(creds.recovery_password, 'Recovery password')
    return '\n'.join([
        HEADER,
        '',
        '# Full control; also used by the local upsmon on this Pi.',
        f'[{creds.admin_user}]',
        f'    password = {admin}',
        '    actions = SET',
        '    actions = FSD',
        '    instcmds = ALL',
        '    upsmon primary',
        '',
        '# Read-only monitoring account for Nutify / other upsmon secondaries.',
        f'[{creds.monitor_user}]',
        f'    password = {monitor}',
        '    upsmon secondary',
        '',
        '# Narrow account Nutify uses to reload a stuck driver (stale data recovery).',
        f'[{creds.recovery_user}]',
        f'    password = {recovery}',
        '    instcmds = driver.reload-or-exit',
        '    instcmds = driver.reload',
        '',
    ])


def build_upsmon_conf(options: Mapping[str, Any], creds: Credentials) -> str:
    name = validate_ups_name(options['ups_name'])
    admin = _require_alnum(creds.admin_password, 'Admin password')
    port = int(options.get('nut_port', 3493))
    system = f'{name}@localhost' if port == 3493 else f'{name}@localhost:{port}'
    return '\n'.join([
        HEADER,
        f'MONITOR {system} 1 {creds.admin_user} {admin} primary',
        'MINSUPPLIES 1',
        'SHUTDOWNCMD "/sbin/shutdown -h +0"',
        'POWERDOWNFLAG /etc/killpower',
        'POLLFREQ 5',
        'POLLFREQALERT 5',
        'HOSTSYNC 15',
        'DEADTIME 15',
        'FINALDELAY 5',
        '',
    ])


def build_udev_rule(options: Mapping[str, Any]) -> str:
    vendorid = validate_hex4(options['vendorid'], 'Vendor ID')
    productid = validate_hex4(options['productid'], 'Product ID')
    return '\n'.join([
        HEADER,
        '# Keep the UPS readable by the nut group after USB reconnects.',
        f'SUBSYSTEM=="usb", ATTR{{idVendor}}=="{vendorid}", ATTR{{idProduct}}=="{productid}", MODE="0664", GROUP="nut"',
        '',
    ])


def build_watchdog_script(options: Mapping[str, Any]) -> str:
    name = validate_ups_name(options['ups_name'])
    port = int(options.get('nut_port', 3493))
    system = f'{name}@localhost' if port == 3493 else f'{name}@localhost:{port}'
    return '\n'.join([
        '#!/bin/sh',
        HEADER,
        '# Restart the NUT driver when upsd reports stale data or a lost driver.',
        f"UPS='{name}'",
        f"STATUS=$(upsc '{system}' ups.status 2>&1)",
        'if printf \'%s\' "$STATUS" | grep -qiE \'stale|not connected\'; then',
        '    logger -t nut-watchdog "UPS $UPS reported \'$STATUS\' - restarting nut-driver@$UPS"',
        '    systemctl restart "nut-driver@$UPS" 2>/dev/null || systemctl restart nut-driver.target 2>/dev/null || upsdrvctl start',
        'fi',
        '',
    ])


def build_cron_file() -> str:
    return '\n'.join([
        HEADER,
        'SHELL=/bin/sh',
        'PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin',
        f'* * * * * root {WATCHDOG_PATH} >/dev/null 2>&1',
        '',
    ])


def build_bundle(options: Mapping[str, Any], creds: Credentials) -> ConfigBundle:
    """All files for one provisioned UPS, in install order."""
    files = [
        GeneratedFile('/etc/nut/nut.conf', build_nut_conf()),
        GeneratedFile('/etc/nut/ups.conf', build_ups_conf(options)),
        GeneratedFile('/etc/nut/upsd.conf', build_upsd_conf(options)),
        GeneratedFile('/etc/nut/upsd.users', build_upsd_users(creds)),
        GeneratedFile('/etc/nut/upsmon.conf', build_upsmon_conf(options, creds)),
    ]
    if options.get('install_udev_rule', True):
        files.append(GeneratedFile(UDEV_PATH, build_udev_rule(options), group='root', mode='644'))
    if options.get('install_watchdog', True):
        files.append(GeneratedFile(WATCHDOG_PATH, build_watchdog_script(options), group='root', mode='755'))
        files.append(GeneratedFile(CRON_PATH, build_cron_file(), group='root', mode='644'))
    return ConfigBundle(files)


def masked_bundle(bundle: ConfigBundle, redact) -> List[Dict[str, str]]:
    return [{**item.to_dict(), 'content': redact(item.content)} for item in bundle.files]
