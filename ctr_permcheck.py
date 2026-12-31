"""Check what the application's database login can and cannot do, and print the exact requests for the DBA.

    python ctr_permcheck.py --env-file config/env/prod.env

Run it as the same login the application uses. It only reads the catalogue and runs SELECT ... WHERE 1=0 probes: it creates,
changes and deletes nothing. Exit code 0 = every required right is there; 1 = something is missing (the output lists the
GRANT statements to send to the DBA). No passwords or values are printed.

Required (runtime): use the ledger schema; SELECT/INSERT/UPDATE/DELETE on the ledger tables (and use of their sequences on PostgreSQL).
Optional: SELECT on the bank source tables (CORE.* / REFERENCE.*) when they are read directly.
Reported as "more than needed": CREATE rights or superuser, which are only needed for the one-off setup (DDL scripts 01/02).
"""
from __future__ import annotations

import argparse
import re
import sys

import ctr_source
from ctr_a2a.state_store import SCHEMA_SQL
from ctr_db import connect, default_schema, is_oracle
from ctr_search import INDEX_SQL, ORACLE_INDEX_SQL

DML = ("SELECT", "INSERT", "UPDATE", "DELETE")


def ledger_tables() -> list[str]:
    names = re.findall(r"CREATE TABLE IF NOT EXISTS\s+(\w+)", SCHEMA_SQL)
    names += re.findall(r"CREATE TABLE IF NOT EXISTS\s+(\w+)", ORACLE_INDEX_SQL if is_oracle() else INDEX_SQL)
    return sorted(set(names))


def _first(row) -> object:
    if row is None:
        return None
    return next(iter(row.values())) if hasattr(row, "values") else row[0]


def check_postgres(db, schema: str, tables: list[str]) -> tuple[list[str], list[str], list[str]]:
    missing: list[str] = []
    extra: list[str] = []
    notes: list[str] = []
    if not _first(db.execute("SELECT has_schema_privilege(current_user, ?, 'USAGE')", (schema,)).fetchone()):
        return [f"GRANT USAGE ON SCHEMA {schema} TO <app login>;"], extra, notes
    for table in tables:
        qualified = f'"{schema}"."{table}"'
        if _first(db.execute("SELECT to_regclass(?)", (qualified,)).fetchone()) is None:
            missing.append(f"-- table {schema}.{table} does not exist: run deploy/ddl/postgres/01_ledger.sql and 02_search_index.sql as the schema owner")
            continue
        lacking = [p for p in DML if not _first(db.execute("SELECT has_table_privilege(current_user, ?, ?)", (qualified, p)).fetchone())]
        if lacking:
            missing.append(f"GRANT {', '.join(lacking)} ON {schema}.{table} TO <app login>;")
    sequences = db.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind = 'S' AND n.nspname = ?", (schema,)
    ).fetchall()
    for row in sequences:
        name = _first(row)
        if not _first(db.execute("SELECT has_sequence_privilege(current_user, ?, 'USAGE')", (f'"{schema}"."{name}"',)).fetchone()):
            missing.append(f"GRANT USAGE, SELECT ON SEQUENCE {schema}.{name} TO <app login>;  -- or: GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {schema} TO <app login>;")
    if _first(db.execute("SELECT has_schema_privilege(current_user, ?, 'CREATE')", (schema,)).fetchone()):
        extra.append(f"can CREATE objects in schema {schema} (needed only for setup; REVOKE CREATE ON SCHEMA {schema} FROM <app login> afterwards if the DBA ran 01/02 for you)")
    if _first(db.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()):
        extra.append("login is a superuser: far more than the application needs")
    if _first(db.execute("SELECT has_database_privilege(current_user, current_database(), 'CREATE')").fetchone()):
        notes.append("login can create schemas in this database (not needed)")
    return missing, extra, notes


def check_oracle(db, owner: str, tables: list[str]) -> tuple[list[str], list[str], list[str]]:
    missing: list[str] = []
    extra: list[str] = []
    notes: list[str] = []
    user = str(_first(db.execute("SELECT USER FROM dual").fetchone())).upper()
    owner = owner.upper()
    privileges = {str(_first(r)) for r in db.execute("SELECT privilege FROM session_privs").fetchall()}
    for table in tables:
        try:
            db.execute(f"SELECT 1 FROM {owner}.{table.upper()} WHERE 1 = 0").fetchall()
        except Exception:  # ORA-00942: missing table or no SELECT
            missing.append(f"-- {owner}.{table.upper()} is missing or not readable: run deploy/ddl/oracle/01_ledger.sql and 02_search_index.sql as {owner}, then 03_grants.sql")
            continue
        if owner == user:
            continue
        granted = {
            str(_first(r))
            for r in db.execute(
                "SELECT privilege FROM all_tab_privs WHERE table_schema = ? AND table_name = ? AND grantee IN (USER, 'PUBLIC')",
                (owner, table.upper()),
            ).fetchall()
        }
        lacking = [p for p in DML if p not in granted]
        if lacking:
            missing.append(f"GRANT {', '.join(lacking)} ON {owner}.{table.upper()} TO {user};")
    for privilege in ("CREATE TABLE", "CREATE ANY TABLE", "DBA", "CREATE USER"):
        if privilege in privileges:
            extra.append(f"has the {privilege} privilege (needed only for setup; revoke it after the DBA scripts are run if you do not want the application to hold it)")
    return missing, extra, notes


def check_source(db, tables: list[tuple[str, str]]) -> list[str]:
    missing = []
    for schema, table in tables:
        name = f"{schema}.{table}" if is_oracle() else f"{schema.lower()}.{table.lower()}"
        try:
            db.execute(f"SELECT 1 FROM {name} WHERE 1 = 0").fetchall()
        except Exception:
            missing.append(f"GRANT SELECT ON {name} TO <app login>;  -- ask the owner of the source table")
            if not is_oracle():
                db.rollback()
    return missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", help="per-environment settings file (same as for the other commands)")
    parser.add_argument("--source", action="store_true", help="also check SELECT on the bank source tables (CORE/REFERENCE)")
    parser.parse_args(argv)
    db = connect()
    try:
        if is_oracle():
            owner = default_schema() or str(_first(db.execute("SELECT USER FROM dual").fetchone()))
            missing, extra, notes = check_oracle(db, owner, ledger_tables())
        else:
            owner = default_schema() or str(_first(db.execute("SELECT current_schema()").fetchone()))
            missing, extra, notes = check_postgres(db, owner, ledger_tables())
        source_missing = check_source(db, list(ctr_source.SPEC)) if "--source" in (argv if argv is not None else sys.argv) else []
    finally:
        db.rollback()
        db.close()
    print(f"Ledger schema checked: {owner} ({len(ledger_tables())} tables)")
    if missing:
        print("\nMISSING - ask the DBA (or the schema owner) for:")
        print(*(f"  {line}" for line in missing), sep="\n")
    else:
        print("OK: the login has every right the application needs at run time.")
    if source_missing:
        print("\nSOURCE TABLES - ask the owner of the bank tables for:")
        print(*(f"  {line}" for line in source_missing), sep="\n")
    if extra:
        print("\nMORE THAN NEEDED AT RUN TIME (review with the DBA):")
        print(*(f"  - {line}" for line in extra), sep="\n")
    for note in notes:
        print(f"note: {note}")
    return 1 if (missing or source_missing) else 0


if __name__ == "__main__":
    raise SystemExit(main())
