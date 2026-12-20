"""Provision a Raspberry Pi (or any Debian host) as a NUT server over SSH.

Kept import-light: the Flask routes are imported only when registered, so
the pure modules (validation, configgen, scan, sshkeys, flow) can be used
and tested without the application.
"""


def register_provision_routes(app) -> None:
    from .api import register_api_routes

    register_api_routes(app)
