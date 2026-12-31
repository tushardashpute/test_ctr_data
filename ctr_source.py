"""Bank source tables (CORE / REFERENCE) -> the CSV input the CTR engine reads.

The column lists below are transcribed from the bank's EDW data-dictionary screenshots and are the single
definition used for the DDL scripts (deploy/ddl/source), the extract and the demo loader.
Lengths and nullability were hard to read in the photos: see docs/SOURCE_TABLES.md (Transcription review).
CORE.CASH_TRANSACTION is NOT in the photos; it is a PROPOSAL until the bank confirms the real transaction table.

    python ctr_source.py --extract data/extract            # bank tables -> CSV folder (needs the DB settings)
    python ctr_source.py --load-demo data/ui_multidate     # DEV ONLY: fill the tables from the synthetic CSVs

Environment: the normal DB settings (CTR_DB_BACKEND, CTR_DATABASE_URL / CTR_ORACLE_*), plus optional
CTR_SOURCE_CORE_SCHEMA (default CORE) and CTR_SOURCE_REFERENCE_SCHEMA (default REFERENCE).
"""
from __future__ import annotations

import argparse
import csv
import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from ctr_db import connect  # importing ctr_db also loads --env-file / CTR_ENV_FILE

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
    # PROPOSAL, not in the bank screenshots
    ("CORE", "CASH_TRANSACTION"): [
        ("TRANSACTION_KEY", "V", 50, True), ("TRANSACTION_DATE", "D", 0, False), ("BUSINESS_DATE", "D", 0, True),
        ("TRANSACTION_TIME", "V", 8, False), ("ACCOUNT_KEY", "V", 50, False), ("BRANCH_KEY", "V", 50, False),
        ("CHANNEL_CD", "V", 50, False), ("TRANS_TYPE_CD", "V", 50, False), ("DIRECTION_CD", "V", 20, False),
        ("TRANSACTION_AMOUNT", "N", 0, False), ("CURRENCY_AMOUNT", "N", 0, False), ("CURRENCY_CD", "V", 3, False),
        ("IS_CURRENCY_INVOLVED", "N", 1, False), ("CONDUCTOR_PARTY_KEY", "V", 50, False),
        ("ON_BEHALF_OF_PARTY_KEY", "V", 50, False), ("TRANSACTION_STATUS", "V", 50, False),
        ("EXEMPTION_STATUS", "V", 50, False), ("ROW_UPDATE_DATE", "D", 0, False),
    ],
}
PROPOSED = {("CORE", "CASH_TRANSACTION")}
PRIMARY_KEYS = {
    "PARTY": ["PARTY_KEY"], "ACCOUNT": ["ACCOUNT_KEY"], "BRANCH": ["BRANCH_KEY"],
    "PARTY_ACCOUNT_RELATIONS": ["ACCOUNT_KEY", "PARTY_KEY", "RELATION_TYPE_CD"],
    "TRANSACTION_TYPE": ["TRANS_TYPE_CD"], "CASH_TRANSACTION": ["TRANSACTION_KEY"],
}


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
        out.append(f"{note}CREATE TABLE {owner}.{table} (\n" + ",\n".join(lines) + "\n);")
    created = [f"{core if schema == 'CORE' else reference}.{table}" for schema, table in SPEC]
    header = "-- GENERATED by deploy/generate_ddl.py from ctr_source.py. Do not edit by hand.\n"
    header += "-- Column lengths/nullability: see docs/SOURCE_TABLES.md (Transcription review). Skip this file if the bank already has these tables.\n"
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
    if isinstance(value, date):
        return value.isoformat()[:10]
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    return str(value).strip()


def _flag(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "1.0", "1.00", "y", "yes", "true"}


def _rows(db: Any, key: tuple[str, str], order: str = "") -> list[dict[str, Any]]:
    cursor = db.execute(f"SELECT * FROM {_owner(key)}" + (f" ORDER BY {order}" if order else ""))
    return [{k.lower(): v for k, v in dict(row).items()} for row in cursor.fetchall()]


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
    transactions = []
    for r in _rows(db, ("CORE", "CASH_TRANSACTION"), "business_date, transaction_key"):
        if business_date and _text(r.get("business_date")) != business_date:
            continue
        transactions.append({
            "transaction_id": r["transaction_key"], "scenario_id": "", "transaction_date": _text(r.get("transaction_date")),
            "business_date": _text(r.get("business_date")), "transaction_time": _text(r.get("transaction_time")),
            "account_id": _text(r.get("account_key")), "branch_id": _text(r.get("branch_key")),
            "channel": _text(r.get("channel_cd")), "transaction_type": _text(r.get("trans_type_cd")),
            "direction": _text(r.get("direction_cd")), "transaction_amount": _text(r.get("transaction_amount")),
            "currency_amount": _text(r.get("currency_amount")), "currency": _text(r.get("currency_cd")) or "USD",
            "currency_involved": "true" if _flag(r.get("is_currency_involved")) else "false",
            "conductor_party_id": _text(r.get("conductor_party_key")),
            "on_behalf_of_party_id": _text(r.get("on_behalf_of_party_key")),
            "transaction_status": _text(r.get("transaction_status")) or "Posted",
            "exemption_status": _text(r.get("exemption_status")) or "None",
        })
    files = {"parties": parties, "accounts": accounts, "branches": branches, "relationships": relationships,
             "transactions": transactions}
    for name, rows in files.items():
        if not rows and name != "transactions":
            raise RuntimeError(f"{name}: the source table returned no rows; check the schema names and grants")
        fields = list(rows[0]) if rows else list(_HEADERS[name])
        with (out_dir / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    exemptions = out_dir / "exemptions.csv"
    if not exemptions.exists():  # no exemption table in the bank screenshots: keep the file, empty
        exemptions.write_text("designation_id,party_id,exemption_type,effective_date,expiry_date,status,exempt_person_name,tin,tin_type,address,city,state,zip,country\n")
    return {name: len(rows) for name, rows in files.items()} | {"transaction_types_on_file": len(types)}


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


def _insert(db: Any, key: tuple[str, str], rows: list[dict[str, Any]]) -> None:
    columns = [c[0] for c in SPEC[key]]
    sql = f"INSERT INTO {_owner(key)} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})"
    for row in rows:
        db.execute(sql, [row.get(c) for c in columns])


def load_demo(db: Any, data_dir: Path) -> dict[str, int]:
    """DEV ONLY: copy a synthetic CSV folder into the source tables so the extract can be tried end to end."""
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
    _insert(db, ("CORE", "CASH_TRANSACTION"), [{
        "TRANSACTION_KEY": t["transaction_id"], "TRANSACTION_DATE": _d(t["transaction_date"]),
        "BUSINESS_DATE": _d(t["business_date"]), "TRANSACTION_TIME": t["transaction_time"], "ACCOUNT_KEY": t["account_id"],
        "BRANCH_KEY": t["branch_id"], "CHANNEL_CD": t["channel"], "TRANS_TYPE_CD": t["transaction_type"],
        "DIRECTION_CD": t["direction"], "TRANSACTION_AMOUNT": Decimal(t["transaction_amount"]),
        "CURRENCY_AMOUNT": Decimal(t["currency_amount"] or "0"), "CURRENCY_CD": t["currency"],
        "IS_CURRENCY_INVOLVED": 1 if t["currency_involved"].lower() == "true" else 0,
        "CONDUCTOR_PARTY_KEY": t.get("conductor_party_id"), "ON_BEHALF_OF_PARTY_KEY": t.get("on_behalf_of_party_id"),
        "TRANSACTION_STATUS": t.get("transaction_status"), "EXEMPTION_STATUS": t.get("exemption_status"),
    } for t in txs])
    db.commit()
    return {"parties": len(parties), "accounts": len(accounts), "branches": len(branches), "relationships": len(rels),
            "transactions": len(txs)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--extract", metavar="OUT_DIR")
    parser.add_argument("--business-date", help="only transactions of this day (YYYY-MM-DD)")
    parser.add_argument("--load-demo", metavar="CSV_DIR", help="DEV ONLY")
    args = parser.parse_args()
    db = connect()
    try:
        if args.load_demo:
            print(load_demo(db, Path(args.load_demo)))
        if args.extract:
            print(extract(db, Path(args.extract), args.business_date))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
