"""Database backend switch: PostgreSQL (default) or Oracle, chosen per deployment.

    CTR_DB_BACKEND=postgres   (default)   uses ctr_postgres.py, settings: CTR_DATABASE_URL
    CTR_DB_BACKEND=oracle                 uses ctr_oracle.py,   settings: CTR_ORACLE_DSN / _USER / _PASSWORD / _CLIENT_LIB (thick mode)

Application code talks to ``connect(schema)`` and ``CompatConnection`` only, with ``?`` placeholders and the
PostgreSQL-flavoured SQL already in the code base; the Oracle adapter translates that SQL.
"""

from __future__ import annotations

import os

import ctr_env

ctr_env.bootstrap()  # --env-file / CTR_ENV_FILE: load the per-environment settings before anything reads them

import psycopg


class DuplicateKey(Exception):
    """Raised by the Oracle adapter for ORA-00001, the equivalent of PostgreSQL's UniqueViolation."""


UNIQUE_VIOLATIONS = (psycopg.errors.UniqueViolation, DuplicateKey)


def backend() -> str:
    value = os.environ.get("CTR_DB_BACKEND", "postgres").strip().lower()
    if value not in {"postgres", "oracle"}:
        raise RuntimeError(f"CTR_DB_BACKEND must be 'postgres' or 'oracle', not {value!r}")
    return value


def is_oracle() -> bool:
    return backend() == "oracle"


def connect(schema: str = "public"):
    if is_oracle():
        import ctr_oracle

        return ctr_oracle.connect(schema)
    import ctr_postgres

    return ctr_postgres.connect(schema)


_ENSURED: dict[tuple[str, ...], str] = {}


def ensure_database() -> str:
    """Make sure the configured database is reachable; returns a description (never a password)."""
    key = (
        backend(),
        os.environ.get("CTR_DATABASE_URL", ""),
        os.environ.get("CTR_ORACLE_DSN", ""),
        os.environ.get("CTR_ORACLE_USER", ""),
        os.environ.get("CTR_DB_SCHEMA", ""),
    )
    cached = _ENSURED.get(key)
    if cached:
        return cached
    if is_oracle():
        import ctr_oracle

        description = ctr_oracle.ensure_oracle()
    else:
        import ctr_postgres

        description = ctr_postgres.ensure_postgres()
    _ENSURED[key] = description
    return description


def _flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "y"}


def auto_ddl() -> bool:
    """CTR_DB_AUTO_DDL (default true). Set false where a DBA creates the tables from deploy/ddl/ and the app user cannot."""
    return _flag("CTR_DB_AUTO_DDL", "true")


def seed_demo_users() -> bool:
    """CTR_UI_SEED_DEMO_USERS (default true for development). Must be false outside a laptop: the demo passwords are public."""
    return _flag("CTR_UI_SEED_DEMO_USERS", "true")


def default_schema() -> str | None:
    """CTR_DB_SCHEMA: schema (PostgreSQL) or owner schema (Oracle) that holds the ledger tables. None = connecting user's own."""
    value = os.environ.get("CTR_DB_SCHEMA", "").strip()
    return value or None
