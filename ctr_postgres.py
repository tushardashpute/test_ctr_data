"""Local PostgreSQL connection helpers for the CTR POC."""

from __future__ import annotations

import os
from typing import Any, Iterable

import psycopg
from psycopg.rows import dict_row


DEFAULT_DSN = "postgresql://postgres:postgres@127.0.0.1:5434/ctr_poc"
ADMIN_DSN = "postgresql://postgres:postgres@127.0.0.1:5434/postgres"


class CompatRow(dict):
    """Dict row that also supports SQLite-style positional access."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class CompatCursor:
    def __init__(self, cursor: psycopg.Cursor):
        self._cursor = cursor

    def fetchone(self) -> CompatRow | None:
        row = self._cursor.fetchone()
        return CompatRow(row) if row is not None else None

    def fetchall(self) -> list[CompatRow]:
        return [CompatRow(row) for row in self._cursor.fetchall()]

    def fetchmany(self, size: int | None = None) -> list[CompatRow]:
        rows = self._cursor.fetchmany(size) if size is not None else self._cursor.fetchmany()
        return [CompatRow(row) for row in rows]

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount


class CompatConnection:
    def __init__(self, connection: psycopg.Connection, schema: str):
        self._connection = connection
        self.schema = schema

    def execute(self, sql: str, params: Iterable[Any] | None = None) -> CompatCursor:
        converted = sql.replace("?", "%s")
        if params is not None:
            converted = converted.replace("%", "%%").replace("%%s", "%s")
        cursor = self._connection.cursor()
        cursor.execute(converted, tuple(params) if params is not None else None)
        return CompatCursor(cursor)

    def executemany(self, sql: str, seq_of_params: Iterable[Iterable[Any]]) -> None:
        rows = [tuple(params) for params in seq_of_params]
        if not rows:
            return
        converted = sql.replace("?", "%s")
        cursor = self._connection.cursor()
        cursor.executemany(converted, rows)

    def executescript(self, script: str) -> None:
        with self._connection.cursor() as cursor:
            cursor.execute(script)

    def commit(self) -> None:
        self._connection.commit()

    def rollback(self) -> None:
        self._connection.rollback()

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "CompatConnection":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            self._connection.commit()
        else:
            self._connection.rollback()
        self._connection.close()


def database_url() -> str:
    explicit = os.environ.get("CTR_DATABASE_URL")
    if not explicit and os.environ.get("CTR_DB_REQUIRE_ENV", "").strip().lower() in {"1", "true", "yes"}:
        raise RuntimeError("CTR_DATABASE_URL must be set (CTR_DB_REQUIRE_ENV is on); the built-in local default is not used")
    return explicit or DEFAULT_DSN


def ensure_postgres() -> str:
    dsn = database_url()
    try:
        with psycopg.connect(dsn, connect_timeout=3) as connection:
            connection.execute("SELECT 1")
        return dsn
    except psycopg.Error:
        if os.environ.get("CTR_DATABASE_URL"):
            raise
        _ensure_local_database()
        with psycopg.connect(dsn, connect_timeout=5) as connection:
            connection.execute("SELECT 1")
        return dsn


def connect(schema: str = "public") -> CompatConnection:
    from ctr_db import default_schema

    dsn = database_url()
    try:
        connection = psycopg.connect(dsn, row_factory=dict_row)  # no separate probe connection on the normal path
    except psycopg.OperationalError:
        dsn = ensure_postgres()  # may create the local development database
        connection = psycopg.connect(dsn, row_factory=dict_row)
    configured = default_schema()
    if schema == "public" and configured:
        # The bank's existing schema: used as is, never created or altered by the app.
        wrapped = CompatConnection(connection, configured)
        wrapped.execute(f'SET search_path TO "{configured}"')
        wrapped.commit()
        return wrapped
    wrapped = CompatConnection(connection, schema)
    if schema != "public":
        wrapped.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    wrapped.execute(f'SET search_path TO "{schema}", public')
    wrapped.commit()
    return wrapped


def _ensure_local_database() -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=5) as connection:
        exists = connection.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s",
            ("ctr_poc",),
        ).fetchone()
        if not exists:
            connection.execute("CREATE DATABASE ctr_poc")
