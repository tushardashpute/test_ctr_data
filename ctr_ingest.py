"""Load source extracts, ingest teller cash activity, and assemble filing packets."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from ctr_a2a.state_store import utc_now
from ctr_columns import (
    ACCOUNT_HOLDER_COLUMNS,
    ACTIVITY_CODE_COLUMNS,
    ACTIVITY_CODE_MAP_COLUMNS,
    BRANCH_OFFICE_COLUMNS,
    CASH_ACTIVITY_COLUMNS,
    CUSTOMER_COLUMNS,
    CUSTOMER_PLACE_COLUMNS,
    DEPOSIT_ACCOUNT_COLUMNS,
    map_account_holder,
    map_activity_code,
    map_activity_code_map,
    map_branch_office,
    map_cash_activity,
    map_customer,
    map_customer_place,
    map_deposit_account,
)


LOADED_TABLES = (
    "loaded_cash_activity",
    "loaded_activity_code_map",
    "loaded_activity_code",
    "loaded_account_holder",
    "loaded_deposit_account",
    "loaded_customer_place",
    "loaded_customer",
    "loaded_branch_office",
)
TELLER_TABLES = (
    "teller_cash_activity",
    "teller_activity_code_map",
    "teller_activity_code",
    "teller_account_holder",
    "teller_deposit_account",
    "teller_customer_place",
    "teller_customer",
    "teller_branch_office",
)


def feed_id_for(data_dir: str | Path) -> str:
    return Path(data_dir).resolve().name


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


BULK_CHUNK = 2000
LOADED_COPY_COLUMNS = {
    "loaded_customer": ("feed_id", *CUSTOMER_COLUMNS),
    "loaded_customer_place": ("feed_id", *CUSTOMER_PLACE_COLUMNS),
    "loaded_deposit_account": ("feed_id", *DEPOSIT_ACCOUNT_COLUMNS),
    "loaded_account_holder": ("feed_id", *ACCOUNT_HOLDER_COLUMNS),
    "loaded_branch_office": ("feed_id", *BRANCH_OFFICE_COLUMNS),
    "loaded_activity_code": ("feed_id", *ACTIVITY_CODE_COLUMNS),
    "loaded_activity_code_map": ("feed_id", *ACTIVITY_CODE_MAP_COLUMNS),
    "loaded_cash_activity": ("feed_id", *CASH_ACTIVITY_COLUMNS),
}


def _insert(db: Any, table: str, feed_id: str, row: dict[str, str], extra: dict[str, str] | None = None) -> None:
    payload = {"feed_id": feed_id, **row, **(extra or {})}
    columns = list(payload)
    placeholders = ",".join("?" for _ in columns)
    db.execute(
        f"INSERT INTO {table}({','.join(columns)}) VALUES({placeholders})",
        tuple(payload[column] for column in columns),
    )


def _insert_many(db: Any, table: str, feed_id: str, rows: list[dict[str, str]], columns: tuple[str, ...]) -> None:
    if not rows:
        return
    payload_columns = ("feed_id", *columns)
    sql = f"INSERT INTO {table}({','.join(payload_columns)}) VALUES({','.join('?' for _ in payload_columns)})"
    params = [tuple([feed_id, *[row.get(column, "") for column in columns]]) for row in rows]
    for start in range(0, len(params), BULK_CHUNK):
        db.executemany(sql, params[start:start + BULK_CHUNK])


def _store_row(row: dict[str, str], columns: tuple[str, ...]) -> dict[str, str]:
    return {column: row.get(column, "") for column in columns}


def load_source_extract(data_dir: str | Path) -> dict[str, Any]:
    data_path = Path(data_dir)
    as_of = utc_now()[:10]
    raw_customers = _read_csv(data_path / "parties.csv")
    customers = [map_customer(row, as_of) for row in raw_customers]
    places = [map_customer_place(row, as_of) for row in raw_customers]
    place_by_id = {row["customer_id"]: row for row in places}
    for customer in customers:
        place = place_by_id.get(customer["customer_id"], {})
        customer.update({
            "address": place.get("address", ""),
            "city": place.get("city", ""),
            "state": place.get("state", ""),
            "zip": place.get("zip", ""),
            "country": place.get("country", ""),
            "street_text": place.get("street_text", ""),
            "city_name": place.get("city_name", ""),
            "region_code": place.get("region_code", ""),
            "postal_code": place.get("postal_code", ""),
            "country_code": place.get("country_code", ""),
        })
    customer_by_id = {row["customer_id"]: row for row in customers}
    accounts = [
        map_deposit_account(row, customer_by_id.get(row.get("primary_owner_party_id", "")), as_of)
        for row in _read_csv(data_path / "accounts.csv")
    ]
    holders = [map_account_holder(row, as_of) for row in _read_csv(data_path / "relationships.csv")]
    branches = [map_branch_office(row) for row in _read_csv(data_path / "branches.csv")]
    activities = [map_cash_activity(row) for row in _read_csv(data_path / "transactions.csv")]
    codes: dict[str, dict[str, str]] = {}
    maps: dict[tuple[str, str], dict[str, str]] = {}
    for row in activities:
        cash_involved = row.get("cash_involved_flag", "").lower() == "true"
        codes[row["activity_code"] or "UNKNOWN"] = map_activity_code(
            row["activity_code"],
            row.get("cash_direction", ""),
            cash_involved,
        )
        maps[(row["activity_code"] or "UNKNOWN", row.get("cash_direction", ""))] = map_activity_code_map(
            row["activity_code"],
            row.get("cash_direction", ""),
            cash_involved,
        )
    return {
        "parties": customers,
        "addresses": places,
        "accounts": accounts,
        "relationships": holders,
        "branches": branches,
        "transactions": activities,
        "transactionTypes": list(codes.values()),
        "transactionTypeMaps": list(maps.values()),
    }


def persist_source_extract(store: Any, data_dir: str | Path) -> str:
    feed_id = feed_id_for(data_dir)
    extract = load_source_extract(data_dir)
    with store.connect() as db:
        for table in LOADED_TABLES:
            db.execute(f"DELETE FROM {table} WHERE feed_id=?", (feed_id,))
        _insert_many(db, "loaded_customer", feed_id, [_store_row(row, CUSTOMER_COLUMNS) for row in extract["parties"]], CUSTOMER_COLUMNS)
        _insert_many(db, "loaded_customer_place", feed_id, [_store_row(row, CUSTOMER_PLACE_COLUMNS) for row in extract["addresses"]], CUSTOMER_PLACE_COLUMNS)
        _insert_many(db, "loaded_deposit_account", feed_id, [_store_row(row, DEPOSIT_ACCOUNT_COLUMNS) for row in extract["accounts"]], DEPOSIT_ACCOUNT_COLUMNS)
        _insert_many(db, "loaded_account_holder", feed_id, [_store_row(row, ACCOUNT_HOLDER_COLUMNS) for row in extract["relationships"]], ACCOUNT_HOLDER_COLUMNS)
        _insert_many(db, "loaded_branch_office", feed_id, [_store_row(row, BRANCH_OFFICE_COLUMNS) for row in extract["branches"]], BRANCH_OFFICE_COLUMNS)
        _insert_many(db, "loaded_activity_code", feed_id, [_store_row(row, ACTIVITY_CODE_COLUMNS) for row in extract["transactionTypes"]], ACTIVITY_CODE_COLUMNS)
        _insert_many(db, "loaded_activity_code_map", feed_id, [_store_row(row, ACTIVITY_CODE_MAP_COLUMNS) for row in extract["transactionTypeMaps"]], ACTIVITY_CODE_MAP_COLUMNS)
        _insert_many(db, "loaded_cash_activity", feed_id, [_store_row(row, CASH_ACTIVITY_COLUMNS) for row in extract["transactions"]], CASH_ACTIVITY_COLUMNS)
    return feed_id


def ingest_teller_feed(store: Any, data_dir: str | Path) -> str:
    feed_id = persist_source_extract(store, data_dir)
    now = utc_now()
    copies = (
        ("loaded_customer", "teller_customer"),
        ("loaded_customer_place", "teller_customer_place"),
        ("loaded_deposit_account", "teller_deposit_account"),
        ("loaded_account_holder", "teller_account_holder"),
        ("loaded_branch_office", "teller_branch_office"),
        ("loaded_activity_code", "teller_activity_code"),
        ("loaded_activity_code_map", "teller_activity_code_map"),
        ("loaded_cash_activity", "teller_cash_activity"),
    )
    with store.connect() as db:
        for table in TELLER_TABLES:
            db.execute(f"DELETE FROM {table} WHERE feed_id=?", (feed_id,))
        for source, target in copies:
            columns = LOADED_COPY_COLUMNS[source]
            column_sql = ",".join(columns)
            db.execute(
                f"INSERT INTO {target}({column_sql},ingested_at) SELECT {column_sql},? FROM {source} WHERE feed_id=?",
                (now, feed_id),
            )
    return feed_id


def load_teller_feed(store: Any, data_dir: str | Path) -> dict[str, Any]:
    feed_id = feed_id_for(data_dir)
    with store.connect() as db:
        customers = db.execute(
            """SELECT c.*, p.line_1, p.city_name, p.region_code, p.postal_code, p.country_code, p.street_text
               FROM teller_customer c
               LEFT JOIN teller_customer_place p
                 ON p.feed_id=c.feed_id AND p.customer_id=c.customer_id
               WHERE c.feed_id=?
               ORDER BY c.customer_id""",
            (feed_id,),
        ).fetchall()
        accounts = db.execute(
            "SELECT * FROM teller_deposit_account WHERE feed_id=? ORDER BY deposit_account_id",
            (feed_id,),
        ).fetchall()
        holders = db.execute(
            "SELECT * FROM teller_account_holder WHERE feed_id=?",
            (feed_id,),
        ).fetchall()
        branches = db.execute(
            "SELECT * FROM teller_branch_office WHERE feed_id=? ORDER BY branch_office_id",
            (feed_id,),
        ).fetchall()
        activities = db.execute(
            "SELECT * FROM teller_cash_activity WHERE feed_id=? ORDER BY activity_id",
            (feed_id,),
        ).fetchall()
        activity_codes = db.execute(
            "SELECT * FROM teller_activity_code WHERE feed_id=?",
            (feed_id,),
        ).fetchall()
    code_by_id = {row["activity_code"]: row for row in activity_codes}
    customer_rows = []
    for row in customers:
        item = _stringify(row)
        item.update({
            "party_id": item.get("customer_id", ""),
            "party_type": item.get("customer_kind", ""),
            "legal_name": item.get("display_name", ""),
            "first_name": item.get("given_name", ""),
            "last_name": item.get("family_name", ""),
            "date_of_birth": item.get("birth_or_formed_on", ""),
            "identification_type": item.get("government_id_kind", ""),
            "identification_number": item.get("government_id_number", ""),
            "identification_issuing_state": item.get("government_id_region", ""),
            "tin": item.get("tax_id", ""),
            "tin_type": item.get("tax_id_kind", ""),
            "occupation": item.get("occupation_text", ""),
            "address": item.get("street_text") or item.get("line_1", ""),
            "city": item.get("city_name", ""),
            "state": item.get("region_code", ""),
            "zip": item.get("postal_code", ""),
            "country": item.get("country_code", ""),
        })
        customer_rows.append(item)
    account_rows = []
    for row in accounts:
        item = _stringify(row)
        item.update({
            "account_id": item.get("deposit_account_id", ""),
            "account_type": item.get("account_notes", ""),
            "primary_owner_party_id": item.get("primary_customer_id", ""),
            "account_number": item.get("deposit_account_number", ""),
            "currency": item.get("currency_code", ""),
            "status": item.get("account_status", ""),
        })
        account_rows.append(item)
    holder_rows = []
    for row in holders:
        item = _stringify(row)
        item.update({
            "account_id": item.get("deposit_account_id", ""),
            "party_id": item.get("customer_id", ""),
            "relationship_type": item.get("holder_role", ""),
        })
        holder_rows.append(item)
    branch_rows = []
    for row in branches:
        item = _stringify(row)
        item.update({
            "branch_id": item.get("branch_office_id", ""),
            "institution_id": item.get("institution_id", ""),
            "name": item.get("office_name", ""),
            "address": item.get("street_text", ""),
            "city": item.get("city_name", ""),
            "state": item.get("region_code", ""),
            "zip": item.get("postal_code", ""),
            "country": item.get("country_code", ""),
        })
        branch_rows.append(item)
    activity_rows = []
    for row in activities:
        item = _stringify(row)
        activity_code = code_by_id.get(item.get("activity_code", ""), {})
        item.update({
            "transaction_id": item.get("activity_id", ""),
            "transaction_date": item.get("activity_date", ""),
            "transaction_time": item.get("activity_time", ""),
            "account_id": item.get("deposit_account_id", ""),
            "branch_id": item.get("branch_office_id", ""),
            "channel": item.get("channel_name", ""),
            "transaction_type": item.get("activity_code", ""),
            "direction": item.get("cash_direction", ""),
            "transaction_amount": item.get("activity_amount", ""),
            "currency_amount": item.get("cash_amount", ""),
            "currency": item.get("currency_code", ""),
            "currency_involved": item.get("cash_involved_flag", ""),
            "conductor_party_id": item.get("conducting_customer_id", ""),
            "on_behalf_of_party_id": item.get("beneficiary_customer_id", ""),
            "transaction_status": item.get("posting_status", ""),
            "is_ctr_reportable": _stringify(activity_code).get("cash_reportable_flag", ""),
        })
        activity_rows.append(item)
    return {
        "feedId": feed_id,
        "parties": customer_rows,
        "accounts": account_rows,
        "relationships": holder_rows,
        "branches": branch_rows,
        "transactions": activity_rows,
        "transactionTypes": [_stringify(row) for row in activity_codes],
    }


def persist_ctr_filing(
    store: Any,
    batch_id: str,
    alert_id: str,
    payload: dict[str, Any],
    filing_status: str,
    completeness_status: str,
    data_dir: str | Path,
    bsa_id: str = "",
    feed: dict[str, Any] | None = None,
) -> None:
    feed = feed or load_teller_feed(store, data_dir)
    maps = feed.get("_filing_maps")
    if maps is None:
        maps = {
            "activity": {row["transaction_id"]: row for row in feed["transactions"]},
            "customer": {row["party_id"]: row for row in feed["parties"]},
            "account": {row["account_id"]: row for row in feed["accounts"]},
            "branch": {row["branch_id"]: row for row in feed["branches"]},
        }
        feed["_filing_maps"] = maps
    activity_by_id = maps["activity"]
    customer_by_id = maps["customer"]
    account_by_id = maps["account"]
    branch_by_id = maps["branch"]
    account_ids = sorted({
        activity_by_id[activity_id]["account_id"]
        for activity_id in payload.get("transactionIds") or []
        if activity_id in activity_by_id and activity_by_id[activity_id].get("account_id")
    })
    branch_ids = sorted({
        activity_by_id[activity_id]["branch_id"]
        for activity_id in payload.get("transactionIds") or []
        if activity_id in activity_by_id and activity_by_id[activity_id].get("branch_id")
    })
    now = utc_now()
    with store.connect() as db:
        db.execute(
            """INSERT INTO filing_packet(
                   alert_id, batch_id, business_date, subject_customer_id, cash_in_total, cash_out_total,
                   filing_status, completeness_status, bsa_id, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(alert_id) DO UPDATE SET
                   filing_status=excluded.filing_status,
                   completeness_status=excluded.completeness_status,
                   bsa_id=excluded.bsa_id,
                   updated_at=excluded.updated_at""",
            (
                alert_id, batch_id, payload.get("businessDate", ""), payload.get("applicablePartyId", ""),
                str(payload.get("totalCashIn", 0)), str(payload.get("totalCashOut", 0)),
                filing_status, completeness_status, bsa_id, now,
            ),
        )
        db.execute("DELETE FROM filing_involved_customer WHERE alert_id=?", (alert_id,))
        db.execute("DELETE FROM filing_packet_account WHERE alert_id=?", (alert_id,))
        db.execute("DELETE FROM filing_packet_branch WHERE alert_id=?", (alert_id,))
        db.execute("DELETE FROM filing_cash_total WHERE alert_id=?", (alert_id,))
        db.execute("DELETE FROM filing_activity_role WHERE alert_id=?", (alert_id,))
        db.execute("DELETE FROM filing_other_name WHERE alert_id=?", (alert_id,))
        involved_rows = []
        other_name_rows = []
        for person in payload.get("parties") or []:
            customer = customer_by_id.get(person.get("partyId", ""), {})
            involved_rows.append((
                alert_id, person.get("partyId", ""), person.get("role", ""),
                str(person.get("cashIn", 0)), str(person.get("cashOut", 0)),
                customer.get("given_name", ""), customer.get("family_name", ""),
                customer.get("tax_id", ""), customer.get("birth_or_formed_on", ""),
                customer.get("occupation_text", ""), customer.get("email_address", ""),
                customer.get("phone_number", ""),
            ))
            display_name = customer.get("display_name", "")
            if display_name:
                other_name_rows.append((alert_id, person.get("partyId", ""), display_name, "DISPLAY"))
            if str(customer.get("customer_kind", "")).lower() in {"entity", "organization", "business"} and display_name:
                other_name_rows.append((alert_id, person.get("partyId", ""), display_name, "TRADE"))
        if involved_rows:
            db.executemany(
                """INSERT INTO filing_involved_customer(
                       alert_id, customer_id, involvement_role, cash_in_total, cash_out_total,
                       given_name, family_name, tax_id, birth_or_formed_on, occupation_text,
                       email_address, phone_number)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                involved_rows,
            )
        if other_name_rows:
            db.executemany(
                "INSERT INTO filing_other_name(alert_id, customer_id, other_name, name_kind) VALUES(?,?,?,?)",
                list(dict.fromkeys(other_name_rows)),
            )
        account_rows = []
        for account_id in account_ids:
            account = account_by_id.get(account_id, {})
            account_rows.append((
                alert_id, account_id, account.get("deposit_account_number", ""),
                account.get("opened_on", ""), account.get("iolta_flag", ""),
            ))
        if account_rows:
            db.executemany(
                """INSERT INTO filing_packet_account(
                       alert_id, deposit_account_id, deposit_account_number, opened_on, iolta_flag)
                   VALUES(?,?,?,?,?)""",
                account_rows,
            )
        branch_rows = []
        for branch_id in branch_ids:
            branch = branch_by_id.get(branch_id, {})
            branch_rows.append((
                alert_id, branch_id, branch.get("branch_tax_id", ""),
                branch.get("institution_identifier", ""), branch.get("regulator_code", ""),
            ))
        if branch_rows:
            db.executemany(
                """INSERT INTO filing_packet_branch(
                       alert_id, branch_office_id, branch_tax_id, institution_identifier, regulator_code)
                   VALUES(?,?,?,?,?)""",
                branch_rows,
            )
        db.execute(
            "INSERT INTO filing_cash_total(alert_id, instrument_kind, cash_in_total, cash_out_total) VALUES(?,?,?,?)",
            (alert_id, "CASH", str(payload.get("totalCashIn", 0)), str(payload.get("totalCashOut", 0))),
        )
        role_rows = []
        for activity_id in payload.get("transactionIds") or []:
            activity = activity_by_id.get(activity_id)
            if not activity:
                continue
            conductor = activity.get("conductor_party_id", "")
            beneficiary = activity.get("on_behalf_of_party_id", "")
            subject = payload.get("applicablePartyId", "")
            if conductor:
                role = "2a" if conductor == subject or not beneficiary else "2b"
                role_rows.append((alert_id, activity_id, conductor, role))
            if beneficiary:
                role_rows.append((alert_id, activity_id, beneficiary, "2c"))
        if role_rows:
            db.executemany(
                """INSERT INTO filing_activity_role(
                       alert_id, activity_id, customer_id, involvement_role)
                   VALUES(?,?,?,?)
                   ON CONFLICT DO NOTHING""",
                role_rows,
            )


def _stringify(row: dict[str, Any]) -> dict[str, str]:
    return {key: "" if value is None else str(value) for key, value in dict(row).items() if key != "feed_id"}
