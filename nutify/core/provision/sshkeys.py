"""Nutify's SSH identity and trust-on-first-use host key store.

* One ed25519 keypair per Nutify instance, created on demand in
  ``<instance>/ssh/nutify_ed25519`` (0600) with the public half next to it.
* ``<instance>/ssh/known_hosts`` in OpenSSH format. A host is only added
  after the user explicitly confirmed its SHA256 fingerprint; a later key
  change aborts the connection.
"""

from __future__ import annotations

import base64
import hashlib
import os
import socket
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

KEY_FILENAME = 'nutify_ed25519'
KNOWN_HOSTS_FILENAME = 'known_hosts'

_lock = threading.Lock()


class HostKeyError(Exception):
    """Base class for host key verification failures."""


class HostKeyConfirmationRequired(HostKeyError):
    def __init__(self, fingerprint: str, key_type: str, message: str = ''):
        self.fingerprint = fingerprint
        self.key_type = key_type
        super().__init__(message or f'Host key {key_type} {fingerprint} has not been confirmed yet')


class HostKeyMismatchError(HostKeyError):
    def __init__(self, host_label: str, expected: List[str], actual: str):
        self.host_label = host_label
        self.expected = expected
        self.actual = actual
        super().__init__(
            f'HOST KEY MISMATCH for {host_label}: the server now presents {actual} but Nutify trusted '
            f'{", ".join(expected)}. This can mean the Pi was re-imaged, or that someone is intercepting '
            'the connection. Remove the old entry from known hosts only if you are sure the change is expected.'
        )


def fingerprint_sha256(key_blob: bytes) -> str:
    """OpenSSH-style fingerprint: SHA256:<unpadded base64 of sha256(blob)>."""
    digest = hashlib.sha256(key_blob).digest()
    return 'SHA256:' + base64.b64encode(digest).decode('ascii').rstrip('=')


def host_label(host: str, port: int) -> str:
    """known_hosts host pattern (OpenSSH uses [host]:port for non-22 ports)."""
    return host if int(port) == 22 else f'[{host}]:{int(port)}'


def ssh_dir(instance_path: str) -> Path:
    path = Path(instance_path) / 'ssh'
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


@dataclass
class SshIdentity:
    private_key_path: str
    public_key: str  # "ssh-ed25519 AAAA... comment"

    @property
    def fingerprint(self) -> str:
        parts = self.public_key.split()
        return fingerprint_sha256(base64.b64decode(parts[1]))

    def authorized_keys_command(self) -> str:
        return (
            "mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo '"
            + self.public_key
            + "' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
        )


def ensure_identity(instance_path: str, comment: Optional[str] = None) -> SshIdentity:
    """Load Nutify's ed25519 keypair, creating it on first use."""
    directory = ssh_dir(instance_path)
    private_path = directory / KEY_FILENAME
    public_path = directory / f'{KEY_FILENAME}.pub'

    with _lock:
        if not private_path.exists():
            key = Ed25519PrivateKey.generate()
            private_bytes = key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.OpenSSH,
                serialization.NoEncryption(),
            )
            fd = os.open(str(private_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as handle:
                handle.write(private_bytes)
            public = key.public_key().public_bytes(
                serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
            ).decode('ascii')
            label = comment or f'nutify@{socket.gethostname()}'
            label = ''.join(ch for ch in label if ch.isalnum() or ch in '@._-')[:64] or 'nutify'
            public_path.write_text(f'{public} {label}\n', encoding='ascii')
            os.chmod(public_path, 0o644)
        os.chmod(private_path, 0o600)

        if not public_path.exists():
            # Recreate the .pub from the private key if it was deleted.
            key = serialization.load_ssh_private_key(private_path.read_bytes(), password=None)
            public = key.public_key().public_bytes(
                serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
            ).decode('ascii')
            public_path.write_text(f'{public} nutify\n', encoding='ascii')

    public_key = public_path.read_text(encoding='ascii').strip().splitlines()[0]
    return SshIdentity(private_key_path=str(private_path), public_key=public_key)


class KnownHosts:
    """Minimal OpenSSH known_hosts reader/writer (plain host patterns only)."""

    def __init__(self, path: str):
        self.path = Path(path)
        self._entries: Dict[str, List[Tuple[str, str]]] = {}
        self.load()

    def load(self) -> None:
        self._entries = {}
        if not self.path.exists():
            return
        for line in self.path.read_text(encoding='utf-8', errors='replace').splitlines():
            line = line.strip()
            if not line or line.startswith('#') or line.startswith('|'):
                continue
            parts = line.split()
            if len(parts) < 3:
                continue
            for pattern in parts[0].split(','):
                self._entries.setdefault(pattern, []).append((parts[1], parts[2]))

    def lookup(self, host: str, port: int) -> List[Tuple[str, str]]:
        return list(self._entries.get(host_label(host, port), []))

    def add(self, host: str, port: int, key_type: str, key_b64: str) -> None:
        label = host_label(host, port)
        with _lock:
            self._entries.setdefault(label, [])
            if (key_type, key_b64) not in self._entries[label]:
                self._entries[label].append((key_type, key_b64))
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            existing = self.path.read_text(encoding='utf-8') if self.path.exists() else ''
            if existing and not existing.endswith('\n'):
                existing += '\n'
            tmp = self.path.with_suffix('.tmp')
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                handle.write(existing + f'{label} {key_type} {key_b64}\n')
            os.replace(tmp, self.path)

    def remove(self, host: str, port: int) -> int:
        label = host_label(host, port)
        removed = len(self._entries.pop(label, []))
        if removed and self.path.exists():
            with _lock:
                lines = [
                    line for line in self.path.read_text(encoding='utf-8').splitlines()
                    if not (line.split() and label in line.split()[0].split(','))
                ]
                self.path.write_text('\n'.join(lines) + ('\n' if lines else ''), encoding='utf-8')
        return removed


def known_hosts_for(instance_path: str) -> KnownHosts:
    return KnownHosts(str(ssh_dir(instance_path) / KNOWN_HOSTS_FILENAME))


def describe_host_key(store: KnownHosts, host: str, port: int, key_type: str, key_b64: str) -> Dict[str, object]:
    """Fingerprint + whether it is already trusted (for the confirm step)."""
    fingerprint = fingerprint_sha256(base64.b64decode(key_b64))
    known = store.lookup(host, port)
    matches = None
    if known:
        matches = (key_type, key_b64) in known
    return {
        'host': host,
        'port': int(port),
        'key_type': key_type,
        'fingerprint': fingerprint,
        'known': bool(known),
        'matches_known': matches,
        'known_fingerprints': [fingerprint_sha256(base64.b64decode(b64)) for _, b64 in known],
    }


def verify_host_key(
    store: KnownHosts,
    host: str,
    port: int,
    key_type: str,
    key_b64: str,
    confirmed_fingerprint: Optional[str],
) -> str:
    """TOFU decision. Returns 'known' or 'trusted'; raises HostKeyError.

    * Host already in known_hosts with this exact key -> 'known'.
    * Host in known_hosts with a different key -> HostKeyMismatchError
      (never overwritten automatically, whatever the client confirmed).
    * Unknown host: the client must have confirmed exactly this fingerprint,
      otherwise HostKeyConfirmationRequired. On success the key is stored.
    """
    fingerprint = fingerprint_sha256(base64.b64decode(key_b64))
    known = store.lookup(host, port)
    if known:
        if (key_type, key_b64) in known:
            return 'known'
        raise HostKeyMismatchError(
            host_label(host, port),
            [f'{kt} {fingerprint_sha256(base64.b64decode(b64))}' for kt, b64 in known],
            f'{key_type} {fingerprint}',
        )
    if not confirmed_fingerprint:
        raise HostKeyConfirmationRequired(fingerprint, key_type)
    if confirmed_fingerprint.strip() != fingerprint:
        raise HostKeyConfirmationRequired(
            fingerprint,
            key_type,
            f'The server presented {fingerprint}, which is not the fingerprint you confirmed '
            f'({confirmed_fingerprint.strip()}). Fetch and confirm the fingerprint again.',
        )
    store.add(host, port, key_type, key_b64)
    return 'trusted'
