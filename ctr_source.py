"""Bank source tables (CORE / REFERENCE) -> the CSV input the CTR engine reads.

The column lists below are transcribed from the bank's EDW data-dictionary screenshots and are the single
definition used for the DDL scripts (deploy/ddl/source), the extract and the demo loader.
Lengths and nullability were hard to read in the photos: see docs/SOURCE_TABLES.md (Transcription review).
CORE.TRANSACTIONS is the ETL cash-activity table. Screenshot field ideas are mapped onto original names
(CASH_IN_AMOUNT / CASH_OUT_AMOUNT, EXECUTER_PARTY_KEY, EXECUTION_BRANCH_KEY). Vendor CTR_% work tables
are not recreated.

    python ctr_source.py --extract data/extract            # bank tables -> CSV folder (needs the DB settings)
    python ctr_source.py --load-demo data/ui_multidate     # DEV ONLY: fill the tables from the synthetic CSVs
    python ctr_source.py --load-scale 500000 --business-date 2026-12-30   # DEV ONLY: bulk ETL day

Environment: the normal DB settings (CTR_DB_BACKEND, CTR_DATABASE_URL / CTR_ORACLE_*), plus optional
CTR_SOURCE_CORE_SCHEMA (default CORE) and CTR_SOURCE_REFERENCE_SCHEMA (default REFERENCE).
Demo loads that write CORE need CTR_SOURCE_LOAD_USER / CTR_SOURCE_LOAD_PASSWORD when the app login is read-only.
"""
from __future__ import annotations

import argparse
import csv
import os
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator

from ctr_db import connect, is_oracle  # importing ctr_db also loads --env-file / CTR_ENV_FILE

# (column, kind, length, not_null)   kind: V=VARCHAR2/VARCHAR, N=NUMBER, D=DATE
SPEC: dict[tuple[str, str], list[tuple[str, str, int, bool]]] = {
    ("CORE", "PARTY"): [
        ("PARTY_KEY", "V", 50, True), ("ADDITIONAL_INFO", "V", 255, False), ("NAICS_CD", "V", 10, False),
        ("OCCUPATION", "V", 150, False), ("PARTY_FIRST_NAME", "V", 150, False), ("PARTY_LAST_NAME", "V", 150, False),
        ("PARTY_MIDDLE_NAME", "V", 150, False), ("PARTY_NAME_SUFFIX", "V", 35, False), ("PRIMARY_PARTY_ID", "V", 50, False),
        ("ID_TYPE", "V", 50, False), ("ROW_UPDATE_DATE", "D", 0, False), ("TIN", "V", 25, False),
        ("IS_INDIVIDUAL", "N", 22, False), ("PRODUCT_TYPE", "V", 50, False), ("BIRTH_INCORP_DATE", "V", 50, False),
        ("PARTY_EMAIL_ADDRESS", "V", 255, False), ("PARTY_GENDER", "V", 10, False),
        ("PARTY_ID_ISSUED_BY_COUNTRY", "V", 50, False), ("PARTY_ID_ISSUED_BY_STATE", "V", 50, False),
        ("ID_TYPE_OTHER_DESC", "V", 255, False), ("TIN_TYPE", "V", 50, False), ("PARTY_PHONE_EXTENSION", "V", 10, False),
        ("PARTY_PHONE_NUMBER", "V", 50, False), ("CUSTOMER_DATA_SOURCE_ID", "V", 50, False),
    ],
    ("CORE", "PARTY_ACCOUNT_RELATIONS"): [
        ("ACCOUNT_KEY", "V", 50, True), ("PARTY_KEY", "V", 50, True), ("RELATION_TYPE_CD", "V", 50, True),
        ("ROW_UPDATE_DATE", "D", 0, False),
    ],
    ("CORE", "PARTY_ADDRESS"): [
        ("PARTY_KEY", "V", 50, True), ("ADDRESS_TYPE_CD", "V", 50, False), ("ADDRESS_LINE_1", "V", 255, False),
        ("ADDRESS_LINE_2", "V", 255, False), ("ADDRESS_LINE_3", "V", 255, False), ("APARTMENT_SUITE_NUM", "V", 50, False),
        ("BUILDING_NUM", "V", 50, False), ("CITY", "V", 150, False), ("COUNTRY_CD", "V", 50, False),
        ("ROW_UPDATE_DATE", "D", 0, False), ("STATE_PROVINCE", "V", 50, False), ("STREET", "V", 255, False),
        ("ZIP_CODE", "V", 50, False),
    ],
    ("CORE", "ACCOUNT"): [
        ("ACCOUNT_KEY", "V", 50, True), ("ACCT_FIRST_NAME", "V", 50, False), ("ACCT_LAST_NAME", "V", 150, False),
        ("ACCT_MIDDLE_NAME", "V", 50, False), ("ACCT_NUM", "V", 50, False), ("PRIMARY_PARTY_KEY", "V", 50, False),
        ("ROW_UPDATE_DATE", "D", 0, False), ("ACCT_CLOSE_DATE", "D", 0, False), ("ACCT_OPEN_DATE", "D", 0, False),
        ("ACCT_ADDITIONAL_INFO", "V", 255, False), ("IS_IOLTA", "N", 22, False), ("IS_PAYROLL_DISBURSEMENT", "N", 22, False),
    ],
    ("CORE", "BRANCH"): [
        ("BRANCH_KEY", "V", 50, True), ("ADDITIONAL_INFO", "V", 255, False), ("APARTMENT_SUITE_NUM", "V", 50, False),
        ("BRANCH_CD", "V", 50, False), ("BRANCH_EIN_SSN", "V", 50, False), ("BRANCH_NAME", "V", 150, False),
        ("BUILDING_NUM", "V", 50, False), ("CITY", "V", 150, False), ("ORGANIZATION_KEY", "V", 50, False),
        ("REGULATOR_CD", "V", 50, False), ("STATE_PROVINCE", "V", 50, False), ("STREET", "V", 255, False),
        ("ZIP_POSTAL_CODE", "V", 50, False), ("BRANCH_ALTERNATE_NAME", "V", 150, False),
        ("TYPE_OF_FINANCIAL_INSTITUTION", "V", 50, False), ("TYPE_OF_FI_OTHER", "V", 150, False),
        ("FI_ID_NUMBER_TYPE", "V", 50, False), ("FI_ID_NUMBER", "V", 50, False), ("IS_MONEY_ROOM", "N", 22, False),
        ("GAMING_FI_TYPE_CD", "V", 50, False), ("GAMING_FI_TYPE_OTHER", "V", 150, False), ("COUNTRY_CD", "V", 50, False),
    ],
    ("REFERENCE", "TRANSACTION_TYPE"): [
        ("TRANS_TYPE_CD", "V", 50, True), ("IS_CTR_REPORTABLE", "N", 22, False), ("IS_MIL_REPORTABLE", "N", 22, False),
        ("TRANS_TYPE_DESC", "V", 255, False),
    ],
    ("REFERENCE", "TRANSACTION_TYPE_MAPPING"): [
        ("TRANS_TYPE_CD", "V", 50, True), ("FLAG_CD", "V", 50, False),
    ],
    ("CORE", "TRANSACTIONS"): [
        ("TRANSACTION_KEY", "V", 50, True), ("ACCOUNT_KEY", "V", 50, False), ("EXECUTER_PARTY_KEY", "V", 50, False),
        ("EXECUTION_BRANCH_KEY", "V", 50, False), ("IS_INGESTED_CTR", "N", 22, False), ("IS_ARMORED_CAR", "N", 22, False),
        ("IS_MAIL_DEPOSIT", "N", 22, False), ("IS_ATM_DEPOSIT", "N", 22, False),
        ("IS_NEGOTIABLE_INSTRUMENT_PURCHASE", "N", 22, False), ("IS_TRANS_TYPE_OTHER", "N", 22, False),
        ("IS_OTHER_NON_TELLER", "N", 22, False), ("INGEST_CTR_KEY", "V", 50, False), ("ROW_UPDATE_DATE", "D", 0, False),
        ("TRANS_TYPE_CD", "V", 50, False), ("OTHER_TRANS_TYPE_DESC", "V", 50, False),
        ("TRANSACTION_DATE_TIME", "D", 0, False), ("MIL_AGG_KEY", "V", 50, False), ("CTR_AGG_KEY", "V", 50, False),
        ("IS_LATE_CORRECTION", "N", 22, False), ("CASH_IN_AMOUNT", "N", 0, False), ("INSTRUMENT_TYPE", "V", 40, False),
        ("CASH_OUT_AMOUNT", "N", 0, False), ("INSTRUMENT_SERIAL_START", "V", 40, False),
        ("INSTRUMENT_AMOUNT", "N", 0, False), ("INSTRUMENT_SERIAL_END", "V", 40, False),
        ("TIN_FOR_DEPOSIT", "V", 25, False), ("MIL_CTR_INDICATION", "V", 4, False), ("IS_BOLD", "N", 22, False),
        ("FOREIGN_CASH_IN", "N", 0, False), ("FOREIGN_CASH_OUT", "N", 0, False),
        ("ACCOUNT_FOR_DEPOSIT", "V", 500, False), ("INGEST_SOURCE_REPORT_TYPE", "V", 50, False),
        ("FOREIGN_COUNTRY_CD", "V", 2, False), ("FOREIGN_COUNTRY_DESC", "V", 150, False),
        ("IS_NIGHT_DEPOSIT", "N", 22, False), ("IS_DELETED", "N", 22, False), ("ACCT_CURRENCY_AMOUNT", "N", 0, False),
        ("IS_SHARED_BRANCHING", "N", 22, False), ("IS_UNMATCHED", "N", 22, False),
    ],
}
PROPOSED: set[tuple[str, str]] = set()
PRIMARY_KEYS = {
    "PARTY": ["PARTY_KEY"], "ACCOUNT": ["ACCOUNT_KEY"], "BRANCH": ["BRANCH_KEY"],
    "PARTY_ACCOUNT_RELATIONS": ["ACCOUNT_KEY", "PARTY_KEY", "RELATION_TYPE_CD"],
    "TRANSACTION_TYPE": ["TRANS_TYPE_CD"], "TRANSACTIONS": ["TRANSACTION_KEY"],
}
SOURCE_BULK_CHUNK = 5000
FETCH_CHUNK = 4000


def _column_sql(kind_name: str, name: str, kind: str, length: int, not_null: bool, oracle: bool) -> str:
    if kind == "V":
        sql_type = f"VARCHAR2({length})" if oracle else f"VARCHAR({length})"
    elif kind == "D":
        sql_type = "DATE"
    elif length == 0:
        sql_type = "NUMBER(18,2)" if oracle else "NUMERIC(18,2)"
    else:
        sql_type = "NUMBER" if oracle else "NUMERIC"
    return f"    {name} {sql_type}{' NOT NULL' if not_null else ''}"


def ddl(oracle: bool, core: str = "CORE", reference: str = "REFERENCE") -> dict[str, str]:
    """Return {filename: sql}: one file for schema creation (DBA) and one for the tables."""
    out: list[str] = []
    for (schema, table), columns in SPEC.items():
        owner = core if schema == "CORE" else reference
        lines = [_column_sql(table, *c, oracle) for c in columns]
        if table in PRIMARY_KEYS:
            lines.append(f"    PRIMARY KEY ({', '.join(PRIMARY_KEYS[table])})")
        note = "-- PROPOSAL: not in the bank screenshots. Replace with the real transaction table.\n" if (schema, table) in PROPOSED else ""
        out.append(f"{note}CREATE TABLE IF NOT EXISTS {owner}.{table} (\n" + ",\n".join(lines) + "\n);")
    out.append(
        f"CREATE INDEX IF NOT EXISTS {core}.TRANSACTIONS_TXN_DT_IX ON {core}.TRANSACTIONS (TRANSACTION_DATE_TIME);"
    )
    created = [f"{core if schema == 'CORE' else reference}.{table}" for schema, table in SPEC]
    header = "-- GENERATED by deploy/generate_ddl.py from ctr_source.py. Do not edit by hand.\n"
    header += "-- Column lengths/nullability: see docs/SOURCE_TABLES.md (Transcription review). Re-runnable: CREATE TABLE IF NOT EXISTS.\n"
    header += "-- Creates these source tables:\n"
    header += "".join(f"--   {name}\n" for name in created)
    header += "\n"
    return {"10_source_tables.sql": header + "\n\n".join(out) + "\n"}


# ----------------------------------------------------------------------------------------------- helpers
def _schemas() -> tuple[str, str]:
    return (os.environ.get("CTR_SOURCE_CORE_SCHEMA", "CORE"), os.environ.get("CTR_SOURCE_REFERENCE_SCHEMA", "REFERENCE"))


def _owner(table_key: tuple[str, str]) -> str:
    core, ref = _schemas()
    return f"{core if table_key[0] == 'CORE' else ref}.{table_key[1]}"


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()[:10]
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    return str(value).strip()


def _date_part(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()[:10]
    text = str(value).strip()
    return text[:10] if text else ""


def _time_part(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime("%H:%M:%S")
    text = str(value or "").strip()
    if "T" in text:
        return text.split("T", 1)[1][:8]
    if " " in text and len(text) >= 19:
        return text[11:19]
    return ""


def _money(value: Any) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    return Decimal(str(value))


def _channel(row: dict[str, Any]) -> str:
    if _flag(row.get("is_atm_deposit")):
        return "ATM"
    if _flag(row.get("is_night_deposit")):
        return "Night Deposit"
    if _flag(row.get("is_mail_deposit")):
        return "Mail"
    if _flag(row.get("is_armored_car")):
        return "Armored Car"
    if _flag(row.get("is_other_non_teller")):
        return "Other"
    return "Teller"


def map_transactions(
    rows: list[dict[str, Any]],
    business_date: str | None = None,
    account_owners: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Turn CORE.TRANSACTIONS rows into the engine cash-activity CSV shape.

    Deleted and unmatched rows are skipped. A row with both cash-in and cash-out becomes two engine
    rows so the two sides stay un-netted. Conductor is EXECUTER_PARTY_KEY; branch is EXECUTION_BRANCH_KEY.
    When the conductor is not the account owner, the owner is the on-behalf-of party.
    """
    mapped: list[dict[str, str]] = []
    for row in rows:
        if _flag(row.get("is_deleted")) or _flag(row.get("is_unmatched")):
            continue
        day = _date_part(row.get("transaction_date_time"))
        if business_date and day != business_date:
            continue
        cash_in = _money(row.get("cash_in_amount"))
        cash_out = _money(row.get("cash_out_amount"))
        sides: list[tuple[str, Decimal, Decimal, str, str]] = []
        if cash_in > 0:
            sides.append(("cash-in", cash_in, cash_in, "true", "-IN" if cash_out > 0 else ""))
        if cash_out > 0:
            sides.append(("cash-out", cash_out, cash_out, "true", "-OUT" if cash_in > 0 else ""))
        if not sides:
            amount = _money(row.get("acct_currency_amount") or row.get("instrument_amount"))
            trans_type = (_text(row.get("trans_type_cd")) or "").lower()
            direction = "cash-out" if "withdraw" in trans_type else "cash-in"
            sides.append((direction, amount, Decimal("0"), "false", ""))
        key = _text(row.get("transaction_key"))
        account_id = _text(row.get("account_key"))
        conductor = _text(row.get("executer_party_key"))
        owner = (account_owners or {}).get(account_id, "")
        on_behalf = owner if conductor and owner and conductor != owner else ""
        for direction, amount, currency_amount, involved, suffix in sides:
            mapped.append({
                "transaction_id": f"{key}{suffix}",
                "scenario_id": "",
                "transaction_date": day,
                "business_date": day,
                "transaction_time": _time_part(row.get("transaction_date_time")),
                "account_id": account_id,
                "branch_id": _text(row.get("execution_branch_key")),
                "channel": _channel(row),
                "transaction_type": _text(row.get("trans_type_cd")) or _text(row.get("other_trans_type_desc")),
                "direction": direction,
                "transaction_amount": f"{amount:.2f}",
                "currency_amount": f"{currency_amount:.2f}",
                "currency": "USD",
                "currency_involved": involved,
                "conductor_party_id": conductor,
                "on_behalf_of_party_id": on_behalf,
                "transaction_status": "Posted",
                "exemption_status": "None",
            })
    return mapped


def _flag(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "1.0", "1.00", "y", "yes", "true"}


def business_day_window(business_date: str) -> tuple[datetime, datetime]:
    start = datetime.fromisoformat(business_date[:10])
    return start, start + timedelta(days=1)


def _as_dicts(rows: list[Any]) -> list[dict[str, Any]]:
    return [{k.lower(): v for k, v in dict(row).items()} for row in rows]


def _iter_rows(
    db: Any,
    key: tuple[str, str],
    order: str = "",
    where: str = "",
    params: list[Any] | None = None,
) -> Iterator[list[dict[str, Any]]]:
    sql = f"SELECT * FROM {_owner(key)}"
    if where:
        sql += f" WHERE {where}"
    if order:
        sql += f" ORDER BY {order}"
    cursor = db.execute(sql, params or [])
    fetchmany = getattr(cursor, "fetchmany", None)
    if fetchmany is None:
        batch = _as_dicts(cursor.fetchall())
        if batch:
            yield batch
        return
    while True:
        batch = _as_dicts(fetchmany(FETCH_CHUNK))
        if not batch:
            break
        yield batch


def _rows(db: Any, key: tuple[str, str], order: str = "") -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for batch in _iter_rows(db, key, order=order):
        rows.extend(batch)
    return rows


def _iter_transactions(db: Any, business_date: str | None) -> Iterator[list[dict[str, Any]]]:
    if not business_date:
        yield from _iter_rows(db, ("CORE", "TRANSACTIONS"))
        return
    start, end = business_day_window(business_date)
    yield from _iter_rows(
        db,
        ("CORE", "TRANSACTIONS"),
        where="transaction_date_time >= ? AND transaction_date_time < ?",
        params=[start, end],
    )


# -------------------------------------------------------------------------------------------- extraction
def extract(db: Any, out_dir: Path, business_date: str | None = None) -> dict[str, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    addresses: dict[str, dict[str, Any]] = {}
    for row in _rows(db, ("CORE", "PARTY_ADDRESS"), "party_key, address_type_cd"):
        addresses.setdefault(row["party_key"], row)

    parties = []
    for p in _rows(db, ("CORE", "PARTY"), "party_key"):
        a = addresses.get(p["party_key"], {})
        individual = _flag(p.get("is_individual"))
        first, last = _text(p.get("party_first_name")), _text(p.get("party_last_name"))
        street = _text(a.get("address_line_1")) or " ".join(x for x in (_text(a.get("building_num")), _text(a.get("street"))) if x)
        parties.append({
            "party_id": p["party_key"], "party_type": "Individual" if individual else "Entity",
            "legal_name": f"{first} {last}".strip() if individual else (last or first),
            "first_name": first, "last_name": last, "tin_type": _text(p.get("tin_type")), "tin": _text(p.get("tin")),
            "date_of_birth": _text(p.get("birth_incorp_date")), "address": street, "city": _text(a.get("city")),
            "state": _text(a.get("state_province")), "zip": _text(a.get("zip_code")), "country": _text(a.get("country_cd")),
            "occupation": _text(p.get("occupation")), "identification_type": _text(p.get("id_type")),
            "identification_number": _text(p.get("primary_party_id")),
            "identification_issuing_state": _text(p.get("party_id_issued_by_state")),
            "middle_name": _text(p.get("party_middle_name")), "name_suffix": _text(p.get("party_name_suffix")),
            "phone_number": _text(p.get("party_phone_number")), "email_address": _text(p.get("party_email_address")),
        })
    accounts = [{
        "account_id": r["account_key"], "account_type": "", "primary_owner_party_id": _text(r.get("primary_party_key")),
        "account_number": _text(r.get("acct_num")), "currency": "USD",
        "status": "Closed" if r.get("acct_close_date") else "Open", "opened_on": _text(r.get("acct_open_date")),
    } for r in _rows(db, ("CORE", "ACCOUNT"), "account_key")]
    branches = [{
        "branch_id": r["branch_key"], "institution_id": _text(r.get("organization_key")), "name": _text(r.get("branch_name")),
        "address": " ".join(x for x in (_text(r.get("building_num")), _text(r.get("street"))) if x),
        "city": _text(r.get("city")), "state": _text(r.get("state_province")), "zip": _text(r.get("zip_postal_code")),
        "country": _text(r.get("country_cd")), "branch_tax_id": _text(r.get("branch_ein_ssn")),
        "institution_identifier": _text(r.get("fi_id_number")), "regulator_code": _text(r.get("regulator_cd")),
    } for r in _rows(db, ("CORE", "BRANCH"), "branch_key")]
    relationships = [{
        "account_id": r["account_key"], "party_id": r["party_key"], "relationship_type": _text(r["relation_type_cd"]),
    } for r in _rows(db, ("CORE", "PARTY_ACCOUNT_RELATIONS"), "account_key, party_key")]

    types = {r["trans_type_cd"]: r for r in _rows(db, ("REFERENCE", "TRANSACTION_TYPE"))}
    owners = {row["account_id"]: row["primary_owner_party_id"] for row in accounts}
    files = {"parties": parties, "accounts": accounts, "branches": branches, "relationships": relationships}
    for name, rows in files.items():
        if not rows:
            raise RuntimeError(f"{name}: the source table returned no rows; check the schema names and grants")
        fields = list(rows[0])
        with (out_dir / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    tx_count = 0
    with (out_dir / "transactions.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=_HEADERS["transactions"])
        writer.writeheader()
        for batch in _iter_transactions(db, business_date):
            mapped = map_transactions(batch, business_date, owners)
            if mapped:
                writer.writerows(mapped)
                tx_count += len(mapped)
    exemptions = out_dir / "exemptions.csv"
    if not exemptions.exists():  # no exemption table in the bank screenshots: keep the file, empty
        exemptions.write_text("designation_id,party_id,exemption_type,effective_date,expiry_date,status,exempt_person_name,tin,tin_type,address,city,state,zip,country\n")
    return {name: len(rows) for name, rows in files.items()} | {
        "transactions": tx_count, "transaction_types_on_file": len(types),
    }


_HEADERS = {"transactions": ["transaction_id", "scenario_id", "transaction_date", "business_date", "transaction_time", "account_id",
                              "branch_id", "channel", "transaction_type", "direction", "transaction_amount", "currency_amount",
                              "currency", "currency_involved", "conductor_party_id", "on_behalf_of_party_id",
                              "transaction_status", "exemption_status"]}


# ------------------------------------------------------------------------------------------- demo loader
def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def _d(value: str) -> date | None:
    return date.fromisoformat(value[:10]) if value else None


def _dt(day: str, clock: str = "") -> datetime | None:
    if not day:
        return None
    stamp = f"{day[:10]} {(clock or '00:00:00')[:8]}"
    return datetime.fromisoformat(stamp)


def _insert(db: Any, key: tuple[str, str], rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    columns = [c[0] for c in SPEC[key]]
    sql = f"INSERT INTO {_owner(key)} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})"
    for start in range(0, len(rows), SOURCE_BULK_CHUNK):
        chunk = rows[start:start + SOURCE_BULK_CHUNK]
        db.executemany(sql, [[row.get(c) for c in columns] for row in chunk])


def ensure_transaction_date_index(db: Any) -> None:
    core, _ref = _schemas()
    db.execute(
        f"CREATE INDEX IF NOT EXISTS {core}.TRANSACTIONS_TXN_DT_IX ON {core}.TRANSACTIONS (TRANSACTION_DATE_TIME)"
    )


def _clear_source(db: Any) -> None:
    for key in reversed(list(SPEC)):
        db.execute(f"DELETE FROM {_owner(key)}")


def _channel_flags(channel: str) -> dict[str, int]:
    text = (channel or "").strip().lower()
    flags = {
        "IS_ATM_DEPOSIT": 1 if "atm" in text else 0,
        "IS_NIGHT_DEPOSIT": 1 if "night" in text else 0,
        "IS_MAIL_DEPOSIT": 1 if "mail" in text else 0,
        "IS_ARMORED_CAR": 1 if "armor" in text else 0,
        "IS_OTHER_NON_TELLER": 0,
    }
    if text and text != "teller" and not any(flags[name] for name in ("IS_ATM_DEPOSIT", "IS_NIGHT_DEPOSIT", "IS_MAIL_DEPOSIT", "IS_ARMORED_CAR")):
        flags["IS_OTHER_NON_TELLER"] = 1
    return flags


def connect_writer():
    """Open a login that may write CORE/REFERENCE. Falls back to the application login."""
    user = os.environ.get("CTR_SOURCE_LOAD_USER", "").strip()
    password = os.environ.get("CTR_SOURCE_LOAD_PASSWORD", "")
    if not user:
        return connect()
    if is_oracle():
        import oracledb
        from ctr_oracle import CompatConnection, enable_thick_mode

        enable_thick_mode()
        connection = oracledb.connect(user=user, password=password, dsn=os.environ["CTR_ORACLE_DSN"])
        return CompatConnection(connection, "public")
    return connect()


def load_demo(db: Any, data_dir: Path) -> dict[str, int]:
    """DEV ONLY: copy a synthetic CSV folder into the source tables so the extract can be tried end to end."""
    _clear_source(db)
    parties = _read(data_dir / "parties.csv")
    _insert(db, ("CORE", "PARTY"), [{
        "PARTY_KEY": p["party_id"], "OCCUPATION": p.get("occupation"), "PARTY_FIRST_NAME": p.get("first_name"),
        "PARTY_LAST_NAME": p.get("last_name") or p.get("legal_name"), "PARTY_MIDDLE_NAME": p.get("middle_name"),
        "PARTY_NAME_SUFFIX": p.get("name_suffix"), "PRIMARY_PARTY_ID": p.get("identification_number"),
        "ID_TYPE": p.get("identification_type"), "TIN": p.get("tin"), "TIN_TYPE": p.get("tin_type"),
        "IS_INDIVIDUAL": 1 if p.get("party_type") == "Individual" else 0, "BIRTH_INCORP_DATE": p.get("date_of_birth"),
        "PARTY_EMAIL_ADDRESS": p.get("email_address"), "PARTY_PHONE_NUMBER": p.get("phone_number"),
        "PARTY_ID_ISSUED_BY_STATE": p.get("identification_issuing_state"),
    } for p in parties])
    _insert(db, ("CORE", "PARTY_ADDRESS"), [{
        "PARTY_KEY": p["party_id"], "ADDRESS_TYPE_CD": "PRIMARY", "ADDRESS_LINE_1": p.get("address"), "CITY": p.get("city"),
        "STATE_PROVINCE": p.get("state"), "ZIP_CODE": p.get("zip"), "COUNTRY_CD": p.get("country"),
    } for p in parties])
    accounts = _read(data_dir / "accounts.csv")
    _insert(db, ("CORE", "ACCOUNT"), [{
        "ACCOUNT_KEY": a["account_id"], "ACCT_NUM": a.get("account_number"), "PRIMARY_PARTY_KEY": a.get("primary_owner_party_id"),
        "ACCT_OPEN_DATE": _d(a.get("opened_on", "")),
    } for a in accounts])
    branches = _read(data_dir / "branches.csv")
    _insert(db, ("CORE", "BRANCH"), [{
        "BRANCH_KEY": b["branch_id"], "ORGANIZATION_KEY": b.get("institution_id"), "BRANCH_NAME": b.get("name"),
        "STREET": b.get("address"), "CITY": b.get("city"), "STATE_PROVINCE": b.get("state"), "ZIP_POSTAL_CODE": b.get("zip"),
        "COUNTRY_CD": b.get("country"), "BRANCH_EIN_SSN": b.get("branch_tax_id"), "FI_ID_NUMBER": b.get("institution_identifier"),
        "REGULATOR_CD": b.get("regulator_code"),
    } for b in branches])
    rels = _read(data_dir / "relationships.csv")
    _insert(db, ("CORE", "PARTY_ACCOUNT_RELATIONS"), [{
        "ACCOUNT_KEY": r["account_id"], "PARTY_KEY": r["party_id"], "RELATION_TYPE_CD": r["relationship_type"],
    } for r in rels])
    txs = _read(data_dir / "transactions.csv")
    _insert(db, ("REFERENCE", "TRANSACTION_TYPE"), [
        {"TRANS_TYPE_CD": t, "IS_CTR_REPORTABLE": 1, "IS_MIL_REPORTABLE": 0, "TRANS_TYPE_DESC": t}
        for t in sorted({t["transaction_type"] for t in txs})])
    tx_rows = []
    for t in txs:
        involved = (t.get("currency_involved") or "").lower() == "true"
        cash_amount = Decimal(t["currency_amount"] or "0") if involved else Decimal("0")
        cash_in = cash_amount if t["direction"] == "cash-in" else Decimal("0")
        cash_out = cash_amount if t["direction"] == "cash-out" else Decimal("0")
        tx_rows.append({
            "TRANSACTION_KEY": t["transaction_id"], "ACCOUNT_KEY": t["account_id"],
            "EXECUTER_PARTY_KEY": t.get("conductor_party_id"), "EXECUTION_BRANCH_KEY": t["branch_id"],
            "TRANS_TYPE_CD": t["transaction_type"],
            "TRANSACTION_DATE_TIME": _dt(t.get("business_date") or t.get("transaction_date") or "", t.get("transaction_time") or ""),
            "CASH_IN_AMOUNT": cash_in, "CASH_OUT_AMOUNT": cash_out,
            "ACCT_CURRENCY_AMOUNT": Decimal(t["transaction_amount"] or t["currency_amount"] or "0"),
            "IS_DELETED": 0, "IS_UNMATCHED": 0,
            **_channel_flags(t.get("channel") or ""),
        })
        if len(tx_rows) >= SOURCE_BULK_CHUNK:
            _insert(db, ("CORE", "TRANSACTIONS"), tx_rows)
            tx_rows = []
    _insert(db, ("CORE", "TRANSACTIONS"), tx_rows)
    ensure_transaction_date_index(db)
    db.commit()
    return {"parties": len(parties), "accounts": len(accounts), "branches": len(branches), "relationships": len(rels),
            "transactions": len(txs)}


def load_scale(
    db: Any,
    n_tx: int,
    business_date: str,
    n_party: int = 20000,
    n_account: int = 20000,
    n_branch: int = 50,
    append: bool = False,
) -> dict[str, Any]:
    """DEV ONLY: write one synthetic ETL day into CORE/REFERENCE in bulk chunks."""
    if n_tx < 1 or n_party < 1 or n_account < 1 or n_branch < 1:
        raise ValueError("scale load needs positive party, account, branch and transaction counts")
    day = business_date[:10]
    if not append:
        _clear_source(db)
        _insert(db, ("CORE", "PARTY"), [{
            "PARTY_KEY": f"P{i:07d}", "PARTY_FIRST_NAME": "Pat", "PARTY_LAST_NAME": f"Scale{i:07d}",
            "TIN": f"{100000000 + i:09d}", "TIN_TYPE": "SSN", "IS_INDIVIDUAL": 1,
            "BIRTH_INCORP_DATE": "1980-01-15", "ID_TYPE": "DL", "PRIMARY_PARTY_ID": f"D{i:07d}",
            "PARTY_ID_ISSUED_BY_STATE": "NY", "OCCUPATION": "Clerk",
        } for i in range(1, n_party + 1)])
        _insert(db, ("CORE", "PARTY_ADDRESS"), [{
            "PARTY_KEY": f"P{i:07d}", "ADDRESS_TYPE_CD": "PRIMARY", "ADDRESS_LINE_1": "1 Main St",
            "CITY": "Albany", "STATE_PROVINCE": "NY", "ZIP_CODE": "12207", "COUNTRY_CD": "US",
        } for i in range(1, n_party + 1)])
        _insert(db, ("CORE", "ACCOUNT"), [{
            "ACCOUNT_KEY": f"A{i:07d}", "ACCT_NUM": f"{i:010d}", "PRIMARY_PARTY_KEY": f"P{((i - 1) % n_party) + 1:07d}",
            "ACCT_OPEN_DATE": date(2020, 1, 1),
        } for i in range(1, n_account + 1)])
        _insert(db, ("CORE", "BRANCH"), [{
            "BRANCH_KEY": f"B{i:04d}", "ORGANIZATION_KEY": "BANK1", "BRANCH_NAME": f"Branch {i:04d}",
            "STREET": "1 Bank St", "CITY": "Albany", "STATE_PROVINCE": "NY", "ZIP_POSTAL_CODE": "12207",
            "COUNTRY_CD": "US", "BRANCH_EIN_SSN": "123456789", "FI_ID_NUMBER": "123456789", "REGULATOR_CD": "FDIC",
        } for i in range(1, n_branch + 1)])
        _insert(db, ("CORE", "PARTY_ACCOUNT_RELATIONS"), [{
            "ACCOUNT_KEY": f"A{i:07d}", "PARTY_KEY": f"P{((i - 1) % n_party) + 1:07d}", "RELATION_TYPE_CD": "OWNER",
        } for i in range(1, n_account + 1)])
        _insert(db, ("REFERENCE", "TRANSACTION_TYPE"), [
            {"TRANS_TYPE_CD": "Deposit", "IS_CTR_REPORTABLE": 1, "IS_MIL_REPORTABLE": 0, "TRANS_TYPE_DESC": "Deposit"},
            {"TRANS_TYPE_CD": "Withdrawal", "IS_CTR_REPORTABLE": 1, "IS_MIL_REPORTABLE": 0, "TRANS_TYPE_DESC": "Withdrawal"},
        ])
    stamp = datetime.fromisoformat(f"{day} 09:00:00")
    inserted = 0
    chunk: list[dict[str, Any]] = []
    for i in range(1, n_tx + 1):
        party_n = ((i - 1) % n_party) + 1
        cash_out = i % 2 == 0
        # Keep most cash under the CTR threshold; every 200th party-day is pushed over $10,000.
        amount = Decimal("12000.00") if party_n % 200 == 0 and i <= n_party * 2 else Decimal(f"{(i % 80) * 100 + 100:.2f}")
        chunk.append({
            "TRANSACTION_KEY": f"TX-{day}-{i:07d}",
            "ACCOUNT_KEY": f"A{((i - 1) % n_account) + 1:07d}",
            "EXECUTER_PARTY_KEY": f"P{party_n:07d}",
            "EXECUTION_BRANCH_KEY": f"B{((i - 1) % n_branch) + 1:04d}",
            "TRANS_TYPE_CD": "Withdrawal" if cash_out else "Deposit",
            "TRANSACTION_DATE_TIME": stamp,
            "CASH_IN_AMOUNT": Decimal("0") if cash_out else amount,
            "CASH_OUT_AMOUNT": amount if cash_out else Decimal("0"),
            "ACCT_CURRENCY_AMOUNT": amount,
            "IS_DELETED": 0, "IS_UNMATCHED": 0, "IS_ATM_DEPOSIT": 0, "IS_NIGHT_DEPOSIT": 0,
            "IS_MAIL_DEPOSIT": 0, "IS_ARMORED_CAR": 0, "IS_OTHER_NON_TELLER": 0,
        })
        if len(chunk) >= SOURCE_BULK_CHUNK:
            _insert(db, ("CORE", "TRANSACTIONS"), chunk)
            inserted += len(chunk)
            chunk = []
    _insert(db, ("CORE", "TRANSACTIONS"), chunk)
    inserted += len(chunk)
    ensure_transaction_date_index(db)
    db.commit()
    counts = {
        "transactions": inserted,
        "business_date": day,
        "append": int(append),
    }
    if not append:
        counts.update({"parties": n_party, "accounts": n_account, "branches": n_branch, "relationships": n_account})
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--extract", metavar="OUT_DIR")
    parser.add_argument("--business-date", help="only transactions of this day (YYYY-MM-DD)")
    parser.add_argument("--load-demo", metavar="CSV_DIR", help="DEV ONLY")
    parser.add_argument("--load-scale", type=int, metavar="N_TX", help="DEV ONLY: write N synthetic CORE transactions")
    parser.add_argument("--append", action="store_true", help="with --load-scale, keep existing CORE rows")
    args = parser.parse_args()
    writing = bool(args.load_demo or args.load_scale)
    db = connect_writer() if writing else connect()
    try:
        if args.load_demo:
            print(load_demo(db, Path(args.load_demo)))
        if args.load_scale:
            if not args.business_date:
                raise SystemExit("--load-scale needs --business-date YYYY-MM-DD")
            print(load_scale(db, args.load_scale, args.business_date, append=args.append))
        if args.extract:
            print(extract(db, Path(args.extract), args.business_date))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
