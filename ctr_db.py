"""Database backend switch: PostgreSQL (default) or Oracle, chosen per deployment.

    CTR_DB_BACKEND=postgres   (default)   uses ctr_postgres.py, settings: CTR_DATABASE_URL
    CTR_DB_BACKEND=oracle                 uses ctr_oracle.py,   settings: CTR_ORACLE_DSN / _USER / _PASSWORD

Application code talks to ``connect(schema)`` and ``CompatConnection`` only, with ``?`` placeholders and the
PostgreSQL-flavoured SQL already in the code base; the Oracle adapter translates that SQL.
"""

from __future__ import annotations

import os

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


def ensure_database() -> str:
    """Make sure the configured database is reachable; returns a description (never a password)."""
    if is_oracle():
        import ctr_oracle

        return ctr_oracle.ensure_oracle()
    import ctr_postgres

    return ctr_postgres.ensure_postgres()
