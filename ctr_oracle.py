"""Oracle Database 23ai+ ledger backend (alternative to PostgreSQL).

The application's SQL is written once, PostgreSQL-flavoured, with ``?`` placeholders. This module gives the same
``connect(schema)`` / ``CompatConnection`` interface and translates, per statement:

* ``?`` placeholders -> ``:1, :2 ...``
* ``INSERT ... ON CONFLICT (...) DO UPDATE / DO NOTHING`` -> ``MERGE``
* ``... LIMIT n`` -> ``FETCH FIRST n ROWS ONLY``
* ``information_schema`` lookups -> ``user_tables`` / ``user_tab_columns``
* DDL: ``TEXT`` -> ``VARCHAR2`` (``CLOB`` for ``*_json`` and long free text), ``BIGSERIAL`` -> identity
* "schemas" (one per ledger file/test) -> a table-name prefix inside the connecting user's schema; the default
  ``public`` ledger uses unprefixed tables.

Known semantic difference: Oracle stores an empty string as NULL. Text columns are therefore created nullable and
empty strings come back as ``None``; code should treat both as "blank".

Settings (environment only): CTR_ORACLE_DSN (host:port/service), CTR_ORACLE_USER, CTR_ORACLE_PASSWORD.
Oracle connections use python-oracledb **thick** mode and Oracle Instant Client. Set CTR_ORACLE_CLIENT_LIB
to the Instant Client directory.
The user needs CREATE SESSION, CREATE TABLE, CREATE SEQUENCE and a tablespace quota.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Iterable

import oracledb

from ctr_db import DuplicateKey

oracledb.defaults.fetch_lobs = False  # return CLOBs as str

_CLIENT_READY = False

CLOB_COLUMNS = {
    "reason", "error_reason", "details", "detail", "notes", "message", "description", "validation_issues_json",
    "note_text", "body_text", "send_error",
}
_registry_loaded = False
TABLES: set[str] = set()
PRIMARY_KEYS: dict[str, list[str]] = {}


class OracleRow(dict):
    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class _ListCursor:
    def __init__(self, rows: list[dict[str, Any]]):
        self._rows = [OracleRow(r) for r in rows]
        self.rowcount = len(rows)

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows


class CompatCursor:
    def __init__(self, cursor: oracledb.Cursor):
        self._cursor = cursor
        self._names = [d[0].lower() for d in (cursor.description or [])]

    def _wrap(self, row):
        return OracleRow(zip(self._names, row)) if row is not None else None

    def fetchone(self):
        return self._wrap(self._cursor.fetchone())

    def fetchall(self):
        return [self._wrap(r) for r in self._cursor.fetchall()]

    def fetchmany(self, size: int | None = None):
        rows = self._cursor.fetchmany(size) if size is not None else self._cursor.fetchmany()
        return [self._wrap(r) for r in rows]

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount


# --------------------------------------------------------------------------------------------- registry
def _load_registry() -> None:
    global _registry_loaded
    if _registry_loaded:
        return
    from ctr_a2a.state_store import SCHEMA_SQL

    _learn_ddl(SCHEMA_SQL)
    _learn_ddl(_extra_ddl())
    _registry_loaded = True


def _extra_ddl() -> str:
    from ctr_search import ORACLE_INDEX_SQL

    return ORACLE_INDEX_SQL


def _split_statements(script: str) -> list[str]:
    return [s.strip() for s in re.split(r";\s*(?:\n|$)", script) if s.strip()]


def _learn_ddl(script: str) -> None:
    for statement in _split_statements(script):
        match = re.match(r"CREATE TABLE(?: IF NOT EXISTS)?\s+(\w+)\s*\((.*)\)\s*$", statement, re.S | re.I)
        if not match:
            continue
        name, body = match.group(1).lower(), match.group(2)
        TABLES.add(name)
        keys = _key_columns(body)
        if keys["pk"]:
            PRIMARY_KEYS[name] = keys["pk"]


def _split_top_level(body: str) -> list[str]:
    parts, depth, current = [], 0, ""
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current.strip())
    return parts


def _key_columns(body: str) -> dict[str, list[str]]:
    pk: list[str] = []
    keyed: set[str] = set()
    for item in _split_top_level(body):
        upper = item.upper()
        table_pk = re.match(r"(?:CONSTRAINT\s+\w+\s+)?(PRIMARY KEY|UNIQUE)\s*\((.*)\)", item, re.I | re.S)
        if table_pk:
            columns = [c.strip().lower() for c in table_pk.group(2).split(",")]
            keyed.update(columns)
            if table_pk.group(1).upper() == "PRIMARY KEY":
                pk = columns
            continue
        inline = re.match(r"(\w+)\s+\S+.*", item, re.S)
        if inline and ("PRIMARY KEY" in upper or " UNIQUE" in upper) and not re.match(r"(FOREIGN|CONSTRAINT)\b", item, re.I):
            column = inline.group(1).lower()
            keyed.add(column)
            if "PRIMARY KEY" in upper:
                pk = [column]
    return {"pk": pk, "keyed": sorted(keyed)}


# ----------------------------------------------------------------------------------------- translation
def prefix_for(schema: str) -> str:
    return "" if schema == "public" else f"{schema}__"


def _prefix_tables(sql: str, prefix: str) -> str:
    if not prefix or not TABLES:
        return sql
    pattern = re.compile(r"(?<![\w.\"])(" + "|".join(sorted(map(re.escape, TABLES), key=len, reverse=True)) + r")(?![\w])", re.I)
    return pattern.sub(lambda m: prefix + m.group(1).lower(), sql)


def _bind_positional(sql: str) -> str:
    out, count, quote = [], 0, False
    for ch in sql:
        if ch == "'":
            quote = not quote
        if ch == "?" and not quote:
            count += 1
            out.append(f":{count}")
        else:
            out.append(ch)
    return "".join(out)


_UPSERT = re.compile(
    r"INSERT\s+INTO\s+(\w+)\s*\((.*?)\)\s*VALUES\s*\((.*?)\)\s*ON\s+CONFLICT\s*(?:\((.*?)\))?\s*DO\s+(NOTHING|UPDATE\s+SET\s+(.*?))\s*$",
    re.S | re.I,
)


def _upsert_to_merge(sql: str) -> str:
    match = _UPSERT.search(sql)
    if not match:
        return sql
    table, cols_raw, vals_raw, key_raw, action, assignments = match.groups()
    columns = [c.strip().lower() for c in cols_raw.split(",")]
    values = [v.strip() for v in _split_top_level(vals_raw)]
    keys = [k.strip().lower() for k in key_raw.split(",")] if key_raw else list(PRIMARY_KEYS.get(table.lower(), []))
    if not keys:
        raise RuntimeError(f"No conflict key known for {table}")
    source = ", ".join(f"{value} AS s_{col}" for col, value in zip(columns, values))
    on = " AND ".join(f"t.{k} = s.s_{k}" for k in keys)
    insert = f"WHEN NOT MATCHED THEN INSERT ({', '.join(columns)}) VALUES ({', '.join('s.s_' + c for c in columns)})"
    update = ""
    if action.strip().upper() != "NOTHING":
        pairs = []
        for assignment in _split_top_level(assignments):
            left, right = assignment.split("=", 1)
            left = left.strip().lower()
            if left in keys:
                continue  # Oracle cannot update columns used in the ON clause
            right = re.sub(r"excluded\.(\w+)", lambda m: f"s.s_{m.group(1).lower()}", right.strip(), flags=re.I)
            right = re.sub(rf"\b{re.escape(table)}\.(\w+)", r"t.\1", right, flags=re.I)
            pairs.append(f"t.{left} = {right}")
        if pairs:
            update = f"WHEN MATCHED THEN UPDATE SET {', '.join(pairs)} "
    return f"MERGE INTO {table} t USING (SELECT {source} FROM dual) s ON ({on}) {update}{insert}"


def _limit(sql: str) -> str:
    return re.sub(r"\bLIMIT\s+(\d+)\s*$", r"FETCH FIRST \1 ROWS ONLY", sql.rstrip(), flags=re.I)


def _bind_clobs(cursor: Any, params: list[Any]) -> None:
    """Bind strings longer than VARCHAR2 so MERGE/INSERT into CLOB columns succeeds."""
    if not params:
        return
    sizes = [oracledb.DB_TYPE_CLOB if isinstance(value, str) and len(value) > 4000 else None for value in params]
    if any(sizes):
        cursor.setinputsizes(*sizes)


def translate_dml(sql: str, schema: str) -> str:
    _load_registry()
    sql = _upsert_to_merge(sql.strip())
    sql = _limit(sql)
    def _add_column(match: re.Match[str]) -> str:
        table, column = match.group(1), match.group(2)
        sql_type = "CLOB" if column.lower() in CLOB_COLUMNS else "VARCHAR2(4000)"
        return f"ALTER TABLE {table} ADD ({column} {sql_type})"

    sql = re.sub(r"ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)\s+TEXT", _add_column, sql, flags=re.I)
    sql = _prefix_tables(sql, prefix_for(schema))
    return _bind_positional(sql)


def _column_type(name: str, keyed: bool) -> str:
    if name in CLOB_COLUMNS or name.endswith("_json") or name.startswith("payload"):
        return "CLOB"
    return "VARCHAR2(400)" if keyed else "VARCHAR2(4000)"


def translate_ddl(statement: str, schema: str) -> str:
    _load_registry()
    prefix = prefix_for(schema)
    create = re.match(r"(CREATE TABLE(?: IF NOT EXISTS)?)\s+(\w+)\s*\((.*)\)\s*$", statement, re.S | re.I)
    if create:
        head, name, body = create.groups()
        keyed = set(_key_columns(body)["keyed"])
        items = []
        for item in _split_top_level(body):
            col = re.match(r"(\w+)\s+(TEXT|BIGSERIAL|INTEGER)\b(.*)", item, re.S | re.I)
            if not col or re.match(r"(PRIMARY\s+KEY|UNIQUE|FOREIGN\s+KEY|CONSTRAINT)\b", item, re.I):
                items.append(item)
                continue
            cname, ctype, rest = col.group(1), col.group(2).upper(), col.group(3)
            default = re.search(r"\s+DEFAULT\s+('(?:[^']|'')*'|[\w.()+-]+)", rest, re.I)
            if default:  # Oracle wants DEFAULT before NOT NULL / constraints
                rest = rest.replace(default.group(0), "", 1)
                rest = f" DEFAULT {default.group(1)}" + rest
            if ctype == "TEXT":
                rest = re.sub(r"\s+NOT NULL", "", rest, flags=re.I) if "PRIMARY KEY" not in rest.upper() else rest
                items.append(f"{cname} {_column_type(cname.lower(), cname.lower() in keyed)}{rest}")
            elif ctype == "BIGSERIAL":
                items.append(f"{cname} NUMBER GENERATED ALWAYS AS IDENTITY{rest}")
            else:
                items.append(f"{cname} NUMBER(19){rest}" if "GENERATED" not in rest.upper() else f"{cname} NUMBER(19){rest}")
        statement = f"{head} {name} (\n    " + ",\n    ".join(items) + "\n)"
    statement = _prefix_tables(statement, prefix)
    index = re.match(r"CREATE INDEX IF NOT EXISTS\s+(\w+)\s+ON", statement, re.I)
    if index and prefix:
        statement = statement.replace(index.group(1), prefix + index.group(1), 1)
    return statement


# ------------------------------------------------------------------------------------------ connection
class CompatConnection:
    def __init__(self, connection: oracledb.Connection, schema: str):
        self._connection = connection
        self.schema = schema

    def execute(self, sql: str, params: Iterable[Any] | None = None):
        low = sql.lower()
        if "information_schema.tables" in low:
            return self._list_tables()
        if "information_schema.columns" in low:
            return self._list_columns(sql)
        bound = list(params) if params is not None else []
        if bound and "on conflict" in low and any(isinstance(value, str) and len(value) > 4000 for value in bound):
            return self._upsert_large(sql, bound)
        translated = translate_dml(sql, self.schema)
        cursor = self._connection.cursor()
        cursor.arraysize = 4000
        cursor.prefetchrows = 4000
        _bind_clobs(cursor, bound)
        try:
            cursor.execute(translated, bound)
        except oracledb.IntegrityError as error:
            if "ORA-00001" in str(error):
                raise DuplicateKey(str(error)) from error
            raise
        return CompatCursor(cursor)

    def _upsert_large(self, sql: str, params: list[Any]):
        """MERGE FROM dual cannot bind a CLOB over 32K; update or insert the row directly."""
        _load_registry()
        match = _UPSERT.search(sql.strip())
        if not match:
            raise RuntimeError("Large CLOB upsert needs an INSERT ... ON CONFLICT statement")
        table, cols_raw, _vals_raw, key_raw, action, assignments = match.groups()
        columns = [c.strip().lower() for c in cols_raw.split(",")]
        keys = [k.strip().lower() for k in key_raw.split(",")] if key_raw else list(PRIMARY_KEYS.get(table.lower(), []))
        if not keys:
            raise RuntimeError(f"No conflict key known for {table}")
        values = dict(zip(columns, params))
        prefix = prefix_for(self.schema)
        table_name = f"{prefix}{table.lower()}" if prefix else table.lower()
        cursor = self._connection.cursor()
        if action.strip().upper() != "NOTHING":
            set_cols = [column for column in columns if column not in keys]
            set_sql = ", ".join(f"{column}=?" for column in set_cols)
            where_sql = " AND ".join(f"{column}=?" for column in keys)
            update_params = [values[column] for column in set_cols] + [values[column] for column in keys]
            _bind_clobs(cursor, update_params)
            cursor.execute(_bind_positional(f"UPDATE {table_name} SET {set_sql} WHERE {where_sql}"), update_params)
            if cursor.rowcount:
                return CompatCursor(cursor)
        insert_sql = f"INSERT INTO {table_name} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})"
        insert_params = [values[column] for column in columns]
        cursor = self._connection.cursor()
        _bind_clobs(cursor, insert_params)
        cursor.execute(_bind_positional(insert_sql), insert_params)
        return CompatCursor(cursor)

    def executemany(self, sql: str, seq_of_params: Iterable[Iterable[Any]]) -> None:
        rows = [list(params) for params in seq_of_params]
        if not rows:
            return
        translated = translate_dml(sql, self.schema)
        cursor = self._connection.cursor()
        if rows:
            _bind_clobs(cursor, rows[0])
        try:
            cursor.executemany(translated, rows)
        except oracledb.IntegrityError as error:
            if "ORA-00001" in str(error):
                raise DuplicateKey(str(error)) from error
            raise

    def _list_tables(self) -> _ListCursor:
        prefix = prefix_for(self.schema)
        cursor = self._connection.cursor()
        cursor.execute("SELECT LOWER(table_name) FROM all_tables WHERE owner = SYS_CONTEXT('USERENV','CURRENT_SCHEMA')")
        names = [r[0] for r in cursor.fetchall()]
        if prefix:
            names = [n[len(prefix):] for n in names if n.startswith(prefix)]
        else:
            names = [n for n in names if "__" not in n]
        return _ListCursor([{"table_name": n} for n in names])

    def _list_columns(self, sql: str) -> _ListCursor:
        table = re.search(r"table_name\s*=\s*'(\w+)'", sql, re.I).group(1)
        cursor = self._connection.cursor()
        cursor.execute("SELECT LOWER(column_name) FROM all_tab_columns WHERE owner = SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AND table_name = :1", [(prefix_for(self.schema) + table).upper()])
        return _ListCursor([{"column_name": r[0]} for r in cursor.fetchall()])

    def executescript(self, script: str) -> None:
        for statement in _split_statements(script):
            translated = translate_ddl(statement, self.schema)
            cursor = self._connection.cursor()
            try:
                cursor.execute(translated)
            except oracledb.DatabaseError as error:
                # tolerate "already exists" on indexes created by an earlier run
                if "ORA-00955" in str(error) or "ORA-01408" in str(error):
                    continue
                raise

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


def _is_client_dir(folder: Path) -> bool:
    return folder.is_dir()


def _instant_client_dirs(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    found = [root] if "instantclient" in root.name.lower() else []
    found.extend(sorted(root.glob("instantclient*"), reverse=True))
    found.extend(sorted(root.glob("*/instantclient*"), reverse=True))
    return found


def client_lib_dir() -> str | None:
    """Return the Instant Client directory, or None if it cannot be found."""
    explicit = (os.environ.get("CTR_ORACLE_CLIENT_LIB") or "").strip()
    if explicit:
        path = Path(explicit)
        if _is_client_dir(path):
            return str(path)
        raise RuntimeError(
            f"CTR_ORACLE_CLIENT_LIB={explicit!r} is not an Instant Client directory."
        )
    candidates: list[Path] = []
    oracle_home = (os.environ.get("ORACLE_HOME") or "").strip()
    if oracle_home:
        home = Path(oracle_home)
        if _is_client_dir(home):
            candidates.append(home)
        candidates.extend(_instant_client_dirs(home))
    for part in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(part.strip()) if part.strip() else None
        if folder is not None and folder.is_dir() and "instantclient" in folder.name.lower():
            candidates.append(folder)
    roots = [
        Path(r"C:\oracle"),
        Path(r"C:\Oracle"),
        Path.home() / "oracle",
        Path.home() / "AppData" / "Local" / "Oracle",
        Path("/opt/oracle"),
        Path("/usr/lib/oracle"),
    ]
    for root in roots:
        candidates.extend(_instant_client_dirs(root))
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if _is_client_dir(candidate):
            return str(candidate)
    return None


def enable_thick_mode() -> str:
    """Load Oracle Instant Client and switch python-oracledb to thick mode. Safe to call more than once."""
    global _CLIENT_READY
    if _CLIENT_READY and not oracledb.is_thin_mode():
        return client_lib_dir() or ""
    lib_dir = client_lib_dir()
    if not lib_dir:
        raise RuntimeError(
            "Oracle thick mode needs Instant Client. Install the Basic package and set "
            "CTR_ORACLE_CLIENT_LIB to that folder "
            r"(Windows example: C:\Users\<you>\AppData\Local\Oracle\instantclient_23_26)."
        )
    try:
        oracledb.init_oracle_client(lib_dir=lib_dir)
    except oracledb.ProgrammingError as error:
        # Already initialised in this process.
        if "already been initialized" not in str(error).lower() and oracledb.is_thin_mode():
            raise RuntimeError(f"Oracle Instant Client failed to load from {lib_dir}: {error}") from error
    except oracledb.Error as error:
        raise RuntimeError(
            f"Oracle Instant Client failed to load from {lib_dir}. "
            "On Windows install the Visual C++ Redistributable and use a 64-bit Instant Client. "
            f"Detail: {error}"
        ) from error
    if oracledb.is_thin_mode():
        raise RuntimeError(f"Oracle is still in thin mode after loading Instant Client from {lib_dir}.")
    _CLIENT_READY = True
    return lib_dir


def settings() -> dict[str, str]:
    missing = [k for k in ("CTR_ORACLE_DSN", "CTR_ORACLE_USER", "CTR_ORACLE_PASSWORD") if not os.environ.get(k)]
    if missing:
        raise RuntimeError("Oracle backend selected but these are not set: " + ", ".join(missing))
    enable_thick_mode()
    return {"dsn": os.environ["CTR_ORACLE_DSN"], "user": os.environ["CTR_ORACLE_USER"], "password": os.environ["CTR_ORACLE_PASSWORD"]}


def ensure_oracle() -> str:
    cfg = settings()
    with oracledb.connect(**cfg) as connection:
        connection.cursor().execute("SELECT 1 FROM dual")
        mode = "thick" if not oracledb.is_thin_mode() else "thin"
    return f"oracle://{cfg['user']}@{cfg['dsn']} ({mode})"


def connect(schema: str = "public") -> CompatConnection:
    from ctr_db import default_schema

    connection = _pool().acquire()
    owner = default_schema()
    if owner and schema == "public":
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_$#]*", owner):
            raise RuntimeError("CTR_DB_SCHEMA is not a valid Oracle identifier")
        connection.cursor().execute(f"ALTER SESSION SET CURRENT_SCHEMA = {owner}")
    return CompatConnection(connection, schema)


_POOL: oracledb.ConnectionPool | None = None


def _pool() -> oracledb.ConnectionPool:
    """One small pool per process (six agents run as separate processes, so keep it modest)."""
    global _POOL
    if _POOL is None:
        cfg = settings()
        _POOL = oracledb.create_pool(
            user=cfg["user"], password=cfg["password"], dsn=cfg["dsn"],
            min=1, max=int(os.environ.get("CTR_ORACLE_POOL_MAX", "6")), increment=1,
        )
    return _POOL


def drop_scratch_ledgers() -> int:
    """Drop the per-ledger test/benchmark tables (names containing a double underscore). The default ledger is untouched."""
    dropped = 0
    with connect("public") as db:
        names = [r["table_name"] for r in db.execute("SELECT LOWER(table_name) AS table_name FROM user_tables").fetchall()]
        for name in names:
            if "__" in name:
                db._connection.cursor().execute(f'DROP TABLE "{name.upper()}" CASCADE CONSTRAINTS PURGE')
                dropped += 1
    return dropped


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["--drop-scratch-ledgers"]:
        print(f"Dropped {drop_scratch_ledgers()} scratch tables.")
    else:
        print("usage: python ctr_oracle.py --drop-scratch-ledgers")
