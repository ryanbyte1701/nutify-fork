"""SSH transport for provisioning (paramiko) behind a small runner interface.

The provisioning flow only talks to a ``Runner``: ``run()`` a command and
``write_file()`` through SFTP. Tests inject a fake runner; production uses
``ParamikoRunner``, which verifies the host key with Nutify's TOFU store
before authenticating (never AutoAddPolicy).
"""

from __future__ import annotations

import codecs
import shlex
import socket
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Protocol

from .sshkeys import KnownHosts, SshIdentity, verify_host_key


class ProvisionSshError(Exception):
    """Connection/authentication/command transport failure."""


class CommandTimeout(ProvisionSshError):
    pass


@dataclass
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    @property
    def output(self) -> str:
        return (self.stdout + ('\n' if self.stdout and self.stderr else '') + self.stderr).strip()


OutputCallback = Callable[[str], None]


class Runner(Protocol):
    connect_info: Dict[str, object]

    def run(
        self,
        command: str,
        *,
        timeout: float = 60.0,
        stdin_data: Optional[str] = None,
        on_output: Optional[OutputCallback] = None,
    ) -> CommandResult: ...

    def write_file(self, remote_path: str, content: str, mode: int = 0o600) -> None: ...

    def close(self) -> None: ...


class _LineSplitter:
    def __init__(self, callback: Optional[OutputCallback]):
        self.callback = callback
        self.buffer = ''
        self.decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')

    def feed(self, data: bytes) -> str:
        text = self.decoder.decode(data)
        if self.callback:
            self.buffer += text.replace('\r\n', '\n').replace('\r', '\n')
            *lines, self.buffer = self.buffer.split('\n')
            for line in lines:
                if line.strip():
                    self.callback(line)
        return text

    def flush(self) -> str:
        text = self.decoder.decode(b'', final=True)
        if self.callback:
            rest = (self.buffer + text).strip()
            if rest:
                self.callback(rest)
            self.buffer = ''
        return text


class ParamikoRunner:
    """Runner backed by a paramiko Transport."""

    def __init__(self, transport, connect_info: Dict[str, object]):
        self._transport = transport
        self._sftp = None
        self.connect_info = connect_info

    @classmethod
    def connect(
        cls,
        *,
        host: str,
        port: int,
        username: str,
        identity: SshIdentity,
        known_hosts: KnownHosts,
        confirmed_fingerprint: Optional[str],
        password: Optional[str] = None,
        timeout: float = 15.0,
    ) -> 'ParamikoRunner':
        import paramiko

        try:
            sock = socket.create_connection((host, int(port)), timeout=timeout)
        except OSError as exc:
            raise ProvisionSshError(f'Cannot reach {host}:{port} over SSH: {exc}') from None

        transport = paramiko.Transport(sock)
        transport.banner_timeout = timeout
        transport.auth_timeout = timeout
        transport.handshake_timeout = timeout
        try:
            try:
                transport.start_client(timeout=timeout)
            except (paramiko.SSHException, EOFError, OSError) as exc:
                raise ProvisionSshError(f'SSH handshake with {host}:{port} failed: {exc}') from None

            server_key = transport.get_remote_server_key()
            host_key_state = verify_host_key(
                known_hosts, host, int(port), server_key.get_name(), server_key.get_base64(), confirmed_fingerprint
            )

            pkey = paramiko.Ed25519Key.from_private_key_file(identity.private_key_path)
            auth_method = 'publickey'
            key_installed = False
            try:
                transport.auth_publickey(username, pkey)
            except paramiko.AuthenticationException:
                if not password:
                    raise ProvisionSshError(
                        f"The Pi refused Nutify's SSH key for user {username}. Add the public key to "
                        '~/.ssh/authorized_keys on the Pi (step 1), or enter the SSH password once so '
                        'Nutify can install it.'
                    ) from None
                try:
                    transport.auth_password(username, password)
                except paramiko.AuthenticationException:
                    raise ProvisionSshError(f'SSH login as {username} failed: wrong password or password logins disabled') from None
                auth_method = 'password'

            if not transport.is_authenticated():
                raise ProvisionSshError('SSH authentication did not complete')

            runner = cls(transport, {
                'host_key': host_key_state,
                'auth': auth_method,
                'key_installed': key_installed,
            })
            if auth_method == 'password':
                runner.install_public_key(identity.public_key)
                runner.connect_info['key_installed'] = True
            return runner
        except BaseException:
            transport.close()
            raise

    def install_public_key(self, public_key: str) -> None:
        quoted = shlex.quote(public_key)
        command = (
            'umask 077; mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && '
            f'(grep -qxF {quoted} ~/.ssh/authorized_keys || echo {quoted} >> ~/.ssh/authorized_keys) && '
            'chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys'
        )
        result = self.run(command, timeout=20)
        if not result.ok:
            raise ProvisionSshError(f'Could not install the SSH key: {result.output[:300]}')

    def run(
        self,
        command: str,
        *,
        timeout: float = 60.0,
        stdin_data: Optional[str] = None,
        on_output: Optional[OutputCallback] = None,
    ) -> CommandResult:
        try:
            channel = self._transport.open_session(timeout=15)
        except Exception as exc:  # paramiko.SSHException / EOFError
            raise ProvisionSshError(f'Cannot open SSH channel: {exc}') from None
        stdout_parts, stderr_parts = [], []
        out_split, err_split = _LineSplitter(on_output), _LineSplitter(on_output)
        deadline = time.monotonic() + timeout
        try:
            channel.settimeout(timeout)
            channel.exec_command(command)
            if stdin_data is not None:
                channel.sendall(stdin_data.encode('utf-8'))
            channel.shutdown_write()
            while True:
                progressed = False
                if channel.recv_ready():
                    stdout_parts.append(out_split.feed(channel.recv(65536)))
                    progressed = True
                if channel.recv_stderr_ready():
                    stderr_parts.append(err_split.feed(channel.recv_stderr(65536)))
                    progressed = True
                if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                    break
                if time.monotonic() > deadline:
                    raise CommandTimeout(f'Command timed out after {int(timeout)}s')
                if not progressed:
                    time.sleep(0.1)
            exit_code = channel.recv_exit_status()
        finally:
            channel.close()
        stdout_parts.append(out_split.flush())
        stderr_parts.append(err_split.flush())
        return CommandResult(exit_code, ''.join(stdout_parts), ''.join(stderr_parts))

    def _sftp_client(self):
        if self._sftp is None:
            import paramiko

            self._sftp = paramiko.SFTPClient.from_transport(self._transport)
        return self._sftp

    def write_file(self, remote_path: str, content: str, mode: int = 0o600) -> None:
        sftp = self._sftp_client()
        with sftp.open(remote_path, 'w') as handle:
            handle.chmod(mode)
            handle.write(content.encode('utf-8'))

    def close(self) -> None:
        try:
            if self._sftp is not None:
                self._sftp.close()
        finally:
            self._transport.close()


def fetch_host_key(host: str, port: int, timeout: float = 10.0) -> Dict[str, str]:
    """Handshake only (no auth) and return the server host key."""
    import paramiko

    try:
        sock = socket.create_connection((host, int(port)), timeout=timeout)
    except OSError as exc:
        raise ProvisionSshError(f'Cannot reach {host}:{port} over SSH: {exc}') from None
    transport = paramiko.Transport(sock)
    transport.banner_timeout = timeout
    transport.handshake_timeout = timeout
    try:
        transport.start_client(timeout=timeout)
        key = transport.get_remote_server_key()
        return {'key_type': key.get_name(), 'key_b64': key.get_base64()}
    except (paramiko.SSHException, EOFError, OSError) as exc:
        raise ProvisionSshError(f'SSH handshake with {host}:{port} failed: {exc}') from None
    finally:
        transport.close()
