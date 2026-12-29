"""Run the NUT command-line clients (``upscmd``, ``upsrw``) without leaking passwords.

Passing ``-p PASSWORD`` puts the password in the process table, where any
process that can list processes (another container sharing the PID namespace,
a monitoring agent, ``ps`` on the host) can read it. Instead the client gets
``-u USER`` only and the password reaches it on standard input (an OS pipe): with no
controlling terminal (``start_new_session``) the NUT clients read the
``Password:`` prompt answer from stdin.
"""

from __future__ import annotations

import os
import subprocess
from typing import Callable, List, Optional, Sequence

PROMPT = 'Password:'


def build_client_command(binary: str, arguments: Sequence[str], username: Optional[str]) -> List[str]:
    """Return argv for a NUT client: ``binary [-u USER] arguments...`` (never ``-p``)."""
    cmd = [str(binary)]
    if username:
        cmd.extend(['-u', str(username)])
    cmd.extend(str(part) for part in arguments)
    return cmd


def run_nut_client(
    binary: str,
    arguments: Sequence[str],
    username: Optional[str] = None,
    password: Optional[str] = None,
    timeout: float = 30,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> subprocess.CompletedProcess:
    """Run a NUT client, sending ``password`` on stdin when a user is given.

    The returned stdout/stderr have the ``Password:`` prompt and the password
    itself removed, so they can be logged or shown to the user.
    """
    authenticated = bool(username and password)
    cmd = build_client_command(binary, arguments, username if authenticated else None)
    # The password is written into an OS pipe up front and the child gets its
    # read end as stdin. Using subprocess's ``input=`` instead hangs under
    # eventlet when several requests run clients at once (the client exits but
    # communicate() never returns, and the timeout never fires).
    stdin = subprocess.DEVNULL
    read_fd = None
    if authenticated:
        read_fd, write_fd = os.pipe()
        try:
            os.write(write_fd, f'{password}\n'.encode('utf-8'))  # far below the pipe buffer: never blocks
        finally:
            os.close(write_fd)
        stdin = read_fd
    try:
        # Looked up at call time so tests that patch subprocess.run still apply.
        result = (runner or subprocess.run)(
            cmd,
            stdin=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
            start_new_session=True,
        )
    finally:
        if read_fd is not None:
            os.close(read_fd)
    return subprocess.CompletedProcess(
        args=cmd,
        returncode=result.returncode,
        stdout=clean_output(result.stdout, password),
        stderr=clean_output(result.stderr, password),
    )


def clean_output(text: Optional[str], password: Optional[str] = None) -> str:
    """Drop the password prompt (and the password, should it ever be echoed)."""
    cleaned = str(text or '')
    if cleaned.startswith(PROMPT):
        cleaned = cleaned[len(PROMPT):].lstrip(' ')
    cleaned = cleaned.replace(PROMPT, '')
    if password:
        cleaned = cleaned.replace(str(password), '******')
    return cleaned
