"""SQLite connection tuning applied to every SQLAlchemy engine.

- WAL lets the web UI read while the poller writes (fewer "database is locked").
- busy_timeout waits for a lock instead of failing at once.
- synchronous=NORMAL is the recommended, crash-safe pairing with WAL.

Set NUTIFY_SQLITE_WAL=false when the instance folder is on a network share
(NFS/SMB), where WAL is not supported.
"""

from __future__ import annotations

import os
import sqlite3

from sqlalchemy import event
from sqlalchemy.engine import Engine

_INSTALLED = False


def _wal_enabled() -> bool:
    return str(os.environ.get('NUTIFY_SQLITE_WAL', 'true')).strip().lower() not in {'0', 'false', 'no', 'off'}


def _on_connect(dbapi_connection, _record) -> None:
    if not isinstance(dbapi_connection, sqlite3.Connection):
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute('PRAGMA busy_timeout=15000')
        if _wal_enabled():
            cursor.execute('PRAGMA journal_mode=WAL')
            cursor.execute('PRAGMA synchronous=NORMAL')
    except sqlite3.Error:
        pass  # read-only or locked database: keep defaults
    finally:
        cursor.close()


def install() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    event.listen(Engine, 'connect', _on_connect)
    _INSTALLED = True
