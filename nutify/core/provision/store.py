"""Persistence for provisioning jobs (``ups_provision_jobs``) and secret sealing.

The table lives in the main Nutify SQLite database but is managed here with
its own SQLAlchemy ``MetaData`` so the provisioning feature stays self
contained (created on first use with ``checkfirst``).

Generated NUT passwords are stored only inside ``secrets_enc``: a Fernet
token whose key is derived from the app ``SECRET_KEY`` with a dedicated
domain-separation context (the same HMAC-SHA256 derivation scheme Nutify
uses for its OIDC client secret). SSH and sudo passwords are never stored.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any, Dict, List, Optional

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import Column, Integer, MetaData, String, Table, Text, select

_ENCRYPTION_CONTEXT = b'nutify:provision-jobs:secrets:v1'

metadata = MetaData()

provision_jobs = Table(
    'ups_provision_jobs',
    metadata,
    Column('id', String(32), primary_key=True),
    Column('created_at', String(40), nullable=False),
    Column('updated_at', String(40), nullable=False),
    Column('host', String(255), nullable=False),
    Column('port', Integer, nullable=False, default=22),
    Column('ssh_user', String(64), nullable=False),
    Column('status', String(24), nullable=False),
    Column('waiting_for', String(32), nullable=True),
    Column('current_step', String(32), nullable=True),
    Column('steps_json', Text, nullable=False, default='[]'),
    Column('log_json', Text, nullable=False, default='[]'),
    Column('options_json', Text, nullable=False, default='{}'),
    Column('facts_json', Text, nullable=False, default='{}'),
    Column('candidates_json', Text, nullable=False, default='[]'),
    Column('result_json', Text, nullable=False, default='{}'),
    Column('error', Text, nullable=True),
    Column('secrets_enc', Text, nullable=True),
)

_JSON_COLUMNS = {
    'steps_json': 'steps',
    'log_json': 'log',
    'options_json': 'options',
    'facts_json': 'facts',
    'candidates_json': 'candidates',
    'result_json': 'result',
}


class SecretBox:
    """Fernet sealing of a JSON dict with a key derived from SECRET_KEY."""

    def __init__(self, secret_key: str | bytes):
        if not secret_key:
            raise RuntimeError('SECRET_KEY is required to store provisioning secrets')
        raw = secret_key if isinstance(secret_key, bytes) else str(secret_key).encode('utf-8')
        derived = hmac.new(raw, _ENCRYPTION_CONTEXT, hashlib.sha256).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(derived))

    def seal(self, data: Dict[str, Any]) -> str:
        return self._fernet.encrypt(json.dumps(data, sort_keys=True).encode('utf-8')).decode('ascii')

    def open(self, token: Optional[str]) -> Dict[str, Any]:
        if not token:
            return {}
        try:
            return json.loads(self._fernet.decrypt(token.encode('ascii')).decode('utf-8'))
        except (InvalidToken, ValueError):
            return {}


class JobStore:
    """Tiny repository over the ups_provision_jobs table."""

    def __init__(self, engine):
        self.engine = engine
        metadata.create_all(engine, tables=[provision_jobs], checkfirst=True)

    def save(self, record: Dict[str, Any]) -> None:
        row = {}
        for column in provision_jobs.columns:
            name = column.name
            if name in _JSON_COLUMNS:
                row[name] = json.dumps(record.get(_JSON_COLUMNS[name]), default=str)
            elif name in record:
                row[name] = record[name]
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(provision_jobs.c.id).where(provision_jobs.c.id == row['id'])
            ).first()
            if exists:
                conn.execute(provision_jobs.update().where(provision_jobs.c.id == row['id']).values(**row))
            else:
                conn.execute(provision_jobs.insert().values(**row))

    @staticmethod
    def _decode(row) -> Dict[str, Any]:
        data = dict(row._mapping)
        for column, key in _JSON_COLUMNS.items():
            try:
                data[key] = json.loads(data.pop(column) or 'null')
            except ValueError:
                data[key] = None
        return data

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as conn:
            row = conn.execute(select(provision_jobs).where(provision_jobs.c.id == job_id)).first()
        return self._decode(row) if row else None

    def list(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(provision_jobs).order_by(provision_jobs.c.created_at.desc()).limit(int(limit))
            ).fetchall()
        return [self._decode(row) for row in rows]
