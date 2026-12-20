"""Production wiring of the provisioning service (Flask app, DB, SSH, upsc)."""

from __future__ import annotations

import subprocess
import threading
from typing import Any, Dict, Optional, Tuple

from .flow import ProvisionService
from .ssh import ParamikoRunner
from .sshkeys import ensure_identity, known_hosts_for
from .store import JobStore, SecretBox

_service: Optional[ProvisionService] = None
_service_lock = threading.Lock()


def instance_path() -> str:
    from flask import current_app

    path = current_app.config.get('INSTANCE_PATH') or current_app.instance_path
    if not path:
        from core.settings import INSTANCE_PATH

        path = INSTANCE_PATH
    return str(path)


def _local_upsc(ups_name: str, host: str, port: int) -> Tuple[bool, str]:
    from core.settings import UPSC_BIN

    host_part = f'[{host}]' if ':' in host else host
    try:
        completed = subprocess.run(
            [UPSC_BIN, f'{ups_name}@{host_part}:{int(port)}', 'ups.status'],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    output = (completed.stdout or completed.stderr or '').strip()
    ok = completed.returncode == 0 and bool(completed.stdout.strip()) and 'error' not in output.lower()
    return ok, output


def _register_target(details: Dict[str, Any]) -> Dict[str, Any]:
    from core.db.ups import db
    from core.multi_nut.storage_core import create_target

    try:
        return create_target(dict(details))
    except Exception:
        db.session.rollback()
        raise


def _configure_recovery(target_id: int, username: str, password: str) -> None:
    from core.multi_nut.stale_recovery import save_policy

    save_policy(target_id, {
        'enabled': True,
        'action': 'driver_reload',
        'stale_after_seconds': 60,
        'recovery_username': username,
        'recovery_password': password,
    })


def _monitoring_profile() -> str:
    from core.multi_nut.storage_core import get_monitoring_profile

    return get_monitoring_profile()


def _make_spawn(app):
    def spawn(func, *args):
        def run():
            with app.app_context():
                func(*args)

        try:
            from core.socket import socketio

            if getattr(socketio, 'server', None) is not None:
                socketio.start_background_task(run)
                return
        except Exception:
            pass
        threading.Thread(target=run, name='nutify-provision', daemon=True).start()

    return spawn


def get_service() -> ProvisionService:
    """Lazily build the singleton (must be called inside an app context)."""
    global _service
    if _service is not None:
        return _service
    with _service_lock:
        if _service is not None:
            return _service
        from flask import current_app

        from core.db.ups import db

        app = current_app._get_current_object()
        inst = instance_path()

        def runner_factory(*, host, port, username, confirmed_fingerprint, password=None):
            return ParamikoRunner.connect(
                host=host,
                port=port,
                username=username,
                identity=ensure_identity(inst),
                known_hosts=known_hosts_for(inst),
                confirmed_fingerprint=confirmed_fingerprint,
                password=password,
            )

        _service = ProvisionService(
            store=JobStore(db.engine),
            secret_box=SecretBox(app.config.get('SECRET_KEY') or ''),
            runner_factory=runner_factory,
            local_upsc=_local_upsc,
            register_target=_register_target,
            monitoring_profile=_monitoring_profile,
            spawn=_make_spawn(app),
            configure_recovery=_configure_recovery,
        )
        return _service
