"""Correct CTR alert source fields and recheck validations."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from ctr_a2a.state_store import StateStore, utc_now
from ctr_ingest import feed_id_for, ingest_teller_feed, load_source_extract, persist_ctr_filing
from ctr_ui.alert_workflow import (
    ALERT_STATUS_FOR,
    load_alert_detail,
    refresh_alert_holds,
)
from ctr_ui.auth import can_access


EDITABLE_STATUSES = {
    "Validation hold",
    "In Process",
    "Ready for QA",
    "QA In Process",
    "Ready for E-File",
    "DOEP New",
    "DOEP Compliance Review",
    "DOEP Compliance Approved",
    "DOEP Active Ready to File",
    "CTR created",
    "Ready to e-file",
    "MIL created",
    "Ready to file",
    "Manual Review",
}
PERSON_CSV_FIELDS = {
    "partyType": "party_type",
    "legalName": "legal_name",
    "firstName": "first_name",
    "lastName": "last_name",
    "middleName": "middle_name",
    "nameSuffix": "name_suffix",
    "tinType": "tin_type",
    "tin": "tin",
    "dateOfBirth": "date_of_birth",
    "address": "address",
    "city": "city",
    "state": "state",
    "zip": "zip",
    "country": "country",
    "occupation": "occupation",
    "identificationType": "identification_type",
    "identificationNumber": "identification_number",
    "identificationIssuingState": "identification_issuing_state",
    "phone": "phone_number",
    "email": "email_address",
}
ACCOUNT_CSV_FIELDS = {
    "accountType": "account_type",
    "ownerPartyId": "primary_owner_party_id",
    "accountNumber": "account_number",
    "currency": "currency",
    "status": "status",
    "openedOn": "opened_on",
}
BRANCH_CSV_FIELDS = {
    "institutionId": "institution_id",
    "name": "name",
    "address": "address",
    "city": "city",
    "state": "state",
    "zip": "zip",
    "country": "country",
    "branchTaxId": "branch_tax_id",
    "institutionIdentifier": "institution_identifier",
    "regulatorCode": "regulator_code",
}
TRANSACTION_CSV_FIELDS = {
    "transactionDate": "transaction_date",
    "transactionTime": "transaction_time",
    "accountId": "account_id",
    "branchId": "branch_id",
    "channel": "channel",
    "transactionType": "transaction_type",
    "direction": "direction",
    "amount": "currency_amount",
    "conductor": "conductor_party_id",
    "onBehalfOf": "on_behalf_of_party_id",
    "status": "transaction_status",
    "exemptionStatus": "exemption_status",
}


class AlertEditError(ValueError):
    """Raised when an alert correction cannot be saved."""


def can_edit_alert(role: str, filing_status: str) -> bool:
    return can_access(role, "edit") and filing_status in EDITABLE_STATUSES


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        return fieldnames, [dict(row) for row in reader]


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _ensure_columns(fieldnames: list[str], columns: list[str]) -> list[str]:
    updated = list(fieldnames)
    for column in columns:
        if column not in updated:
            updated.append(column)
    return updated


def _update_csv_rows(
    path: Path,
    key_name: str,
    updates_by_id: dict[str, dict[str, str]],
    extra_columns: list[str],
) -> None:
    if not path.exists() or not updates_by_id:
        return
    fieldnames, rows = _read_csv(path)
    fieldnames = _ensure_columns(fieldnames, extra_columns)
    for row in rows:
        record_id = _text(row.get(key_name))
        changes = updates_by_id.get(record_id)
        if not changes:
            continue
        for column, value in changes.items():
            row[column] = value
    _write_csv(path, fieldnames, rows)


def load_alert_edit_model(db_path: str | Path, alert_id: str) -> dict[str, Any]:
    detail = load_alert_detail(db_path, alert_id)
    if detail is None:
        raise AlertEditError(f"Alert {alert_id} was not found.")
    data_dir = Path(detail["dataDir"]) if detail.get("dataDir") else None
    if data_dir is None:
        raise AlertEditError("Loaded source data was not found, so this alert cannot be edited.")
    extract = load_source_extract(data_dir)
    party_ids = {
        detail.get("party", ""),
        *(row.get("customer_id", "") for row in detail.get("involvedCustomers") or []),
        *(row.get("customer_id", "") for row in detail.get("activityRoles") or []),
    }
    account_ids = {row.get("deposit_account_id", "") for row in detail.get("accounts") or []}
    branch_ids = {row.get("branch_office_id", "") for row in detail.get("branches") or []}
    transaction_ids = set(detail.get("transactionIds") or [])
    parties = []
    for row in extract["parties"]:
        party_id = row.get("party_id") or row.get("customer_id", "")
        if party_id not in party_ids:
            continue
        parties.append({
            "partyId": party_id,
            "partyType": row.get("party_type") or row.get("customer_kind", ""),
            "legalName": row.get("legal_name") or row.get("display_name", ""),
            "firstName": row.get("first_name") or row.get("given_name", ""),
            "lastName": row.get("last_name") or row.get("family_name", ""),
            "middleName": row.get("middle_name", ""),
            "nameSuffix": row.get("name_suffix", ""),
            "tinType": row.get("tin_type") or row.get("tax_id_kind", ""),
            "tin": row.get("tin") or row.get("tax_id", ""),
            "dateOfBirth": row.get("date_of_birth") or row.get("birth_or_formed_on", ""),
            "address": row.get("address") or row.get("street_text", ""),
            "city": row.get("city") or row.get("city_name", ""),
            "state": row.get("state") or row.get("region_code", ""),
            "zip": row.get("zip") or row.get("postal_code", ""),
            "country": row.get("country") or row.get("country_code", ""),
            "occupation": row.get("occupation") or row.get("occupation_text", ""),
            "identificationType": row.get("identification_type") or row.get("government_id_kind", ""),
            "identificationNumber": row.get("identification_number") or row.get("government_id_number", ""),
            "identificationIssuingState": row.get("identification_issuing_state") or row.get("government_id_region", ""),
            "phone": row.get("phone_number", ""),
            "email": row.get("email_address", ""),
        })
    accounts = []
    for row in extract["accounts"]:
        account_id = row.get("account_id") or row.get("deposit_account_id", "")
        if account_id not in account_ids:
            continue
        accounts.append({
            "accountId": account_id,
            "accountType": row.get("account_type") or row.get("account_notes", ""),
            "ownerPartyId": row.get("primary_owner_party_id") or row.get("primary_customer_id", ""),
            "accountNumber": row.get("account_number") or row.get("deposit_account_number", ""),
            "currency": row.get("currency") or row.get("currency_code", ""),
            "status": row.get("status") or row.get("account_status", ""),
            "openedOn": row.get("opened_on", ""),
        })
    branches = []
    for row in extract["branches"]:
        branch_id = row.get("branch_id") or row.get("branch_office_id", "")
        if branch_id not in branch_ids:
            continue
        branches.append({
            "branchId": branch_id,
            "institutionId": row.get("institution_id", ""),
            "name": row.get("name") or row.get("office_name", ""),
            "address": row.get("address") or row.get("street_text", ""),
            "city": row.get("city") or row.get("city_name", ""),
            "state": row.get("state") or row.get("region_code", ""),
            "zip": row.get("zip") or row.get("postal_code", ""),
            "country": row.get("country") or row.get("country_code", ""),
            "branchTaxId": row.get("branch_tax_id", ""),
            "institutionIdentifier": row.get("institution_identifier", ""),
            "regulatorCode": row.get("regulator_code", ""),
        })
    relationships = []
    for row in extract["relationships"]:
        account_id = row.get("account_id") or row.get("deposit_account_id", "")
        if account_id not in account_ids:
            continue
        relationships.append({
            "accountId": account_id,
            "partyId": row.get("party_id") or row.get("customer_id", ""),
            "relationshipType": row.get("relationship_type") or row.get("holder_role", ""),
        })
    transactions = []
    for row in extract["transactions"]:
        transaction_id = row.get("transaction_id") or row.get("activity_id", "")
        if transaction_id not in transaction_ids:
            continue
        transactions.append({
            "transactionId": transaction_id,
            "transactionDate": row.get("transaction_date") or row.get("activity_date", ""),
            "transactionTime": row.get("transaction_time") or row.get("activity_time", ""),
            "accountId": row.get("account_id") or row.get("deposit_account_id", ""),
            "branchId": row.get("branch_id") or row.get("branch_office_id", ""),
            "channel": row.get("channel") or row.get("channel_name", ""),
            "transactionType": row.get("transaction_type") or row.get("activity_code", ""),
            "direction": row.get("direction") or row.get("cash_direction", ""),
            "amount": row.get("currency_amount") or row.get("cash_amount", ""),
            "conductor": row.get("conductor_party_id") or row.get("conducting_customer_id", ""),
            "onBehalfOf": row.get("on_behalf_of_party_id") or row.get("beneficiary_customer_id", ""),
            "status": row.get("transaction_status") or row.get("posting_status", ""),
            "exemptionStatus": row.get("exemption_status", ""),
        })
    missing_fields = {
        (issue.get("Category", ""), issue.get("Record ID", ""), issue.get("What is missing", ""))
        for issue in detail.get("blockingIssues") or []
    }
    return {
        "alertId": alert_id,
        "filingStatus": detail["filingStatus"],
        "dataDir": str(data_dir),
        "persons": parties,
        "accounts": accounts,
        "branches": branches,
        "relationships": relationships,
        "transactions": transactions,
        "blockingIssues": detail.get("blockingIssues") or [],
        "missingHints": sorted(missing_fields),
    }


def _csv_updates(rows: list[dict[str, str]], id_key: str, field_map: dict[str, str]) -> dict[str, dict[str, str]]:
    updates: dict[str, dict[str, str]] = {}
    for row in rows:
        record_id = _text(row.get(id_key))
        if not record_id:
            continue
        updates[record_id] = {csv_name: _text(row.get(form_name)) for form_name, csv_name in field_map.items()}
    return updates


def _update_relationship_csv(path: Path, relationships: list[dict[str, str]]) -> None:
    if not path.exists():
        return
    fieldnames, rows = _read_csv(path)
    wanted = {
        (_text(item.get("accountId")), _text(item.get("partyId"))): _text(item.get("relationshipType"))
        for item in relationships
    }
    for row in rows:
        key = (_text(row.get("account_id")), _text(row.get("party_id")))
        if key in wanted:
            row["relationship_type"] = wanted[key]
    _write_csv(path, fieldnames, rows)


def _apply_db_overrides(store: StateStore, feed_id: str, payload: dict[str, Any]) -> None:
    now = utc_now()
    with store.connect() as db:
        for person in payload.get("persons") or []:
            party_id = _text(person.get("partyId"))
            values = (
                _text(person.get("middleName")),
                _text(person.get("nameSuffix")),
                _text(person.get("phone")),
                _text(person.get("email")),
                _text(person.get("tin")),
                now,
                feed_id,
                party_id,
            )
            for table in ("loaded_customer", "teller_customer"):
                db.execute(
                    f"""UPDATE {table}
                        SET middle_name=?, name_suffix=?, phone_number=?, email_address=?,
                            tax_id=?, refreshed_on=?
                        WHERE feed_id=? AND customer_id=?""",
                    values,
                )
        for account in payload.get("accounts") or []:
            values = (
                _text(account.get("openedOn")),
                _text(account.get("accountNumber")),
                now,
                feed_id,
                _text(account.get("accountId")),
            )
            for table in ("loaded_deposit_account", "teller_deposit_account"):
                db.execute(
                    f"""UPDATE {table}
                        SET opened_on=?, deposit_account_number=?, refreshed_on=?
                        WHERE feed_id=? AND deposit_account_id=?""",
                    values,
                )
        for branch in payload.get("branches") or []:
            values = (
                _text(branch.get("branchTaxId")),
                _text(branch.get("institutionIdentifier")),
                _text(branch.get("regulatorCode")),
                feed_id,
                _text(branch.get("branchId")),
            )
            for table in ("loaded_branch_office", "teller_branch_office"):
                db.execute(
                    f"""UPDATE {table}
                        SET branch_tax_id=?, institution_identifier=?, regulator_code=?
                        WHERE feed_id=? AND branch_office_id=?""",
                    values,
                )


def _refresh_related_packets(db_path: str | Path, data_dir: Path, party_ids: set[str]) -> None:
    store = StateStore(db_path)
    with store.connect() as db:
        rows = db.execute(
            """SELECT a.alert_id, a.batch_id, a.candidate_id, c.payload_json,
                      p.filing_status, p.completeness_status, p.bsa_id, p.subject_customer_id
               FROM ctr_alert a
               JOIN ctr_candidate c ON c.candidate_id = a.candidate_id
               LEFT JOIN filing_packet p ON p.alert_id = a.alert_id"""
        ).fetchall()
        involved = db.execute("SELECT alert_id, customer_id FROM filing_involved_customer").fetchall()
    involved_by_alert: dict[str, set[str]] = {}
    for row in involved:
        involved_by_alert.setdefault(row["alert_id"], set()).add(row["customer_id"])
    for row in rows:
        related = {row["subject_customer_id"] or ""} | involved_by_alert.get(row["alert_id"], set())
        if not (related & party_ids):
            continue
        payload = json.loads(row["payload_json"] or "{}")
        persist_ctr_filing(
            store,
            row["batch_id"],
            row["alert_id"],
            payload,
            row["filing_status"] or "In Process",
            row["completeness_status"] or "COMPLETE",
            data_dir,
            row["bsa_id"] or "",
        )


def _recompute_after_correction(db_path: str | Path, alert_id: str) -> dict[str, Any]:
    detail = load_alert_detail(db_path, alert_id)
    if detail is None:
        raise AlertEditError(f"Alert {alert_id} was not found after save.")
    refresh_alert_holds(db_path, detail["batchId"])
    detail = load_alert_detail(db_path, alert_id) or detail
    if detail["blockingIssues"] and detail["filingStatus"] == "Ready for E-File":
        store = StateStore(db_path)
        missing = [issue["What is missing"] for issue in detail["blockingIssues"]]
        with store.connect() as db:
            db.execute(
                """UPDATE filing_packet
                   SET filing_status=?, completeness_status=?, xml_path=?, efile_status=?,
                       ack_path=?, bsa_id=?, updated_at=?
                   WHERE alert_id=?""",
                ("Validation hold", "INCOMPLETE", "", "", "", "", utc_now(), alert_id),
            )
            db.execute(
                """UPDATE ctr_alert
                   SET status=?, completeness_status=?, missing_fields_json=?
                   WHERE alert_id=?""",
                (ALERT_STATUS_FOR["Validation hold"], "INCOMPLETE", json.dumps(missing), alert_id),
            )
        detail = load_alert_detail(db_path, alert_id) or detail
    return detail


def save_alert_corrections(
    db_path: str | Path,
    alert_id: str,
    role: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    detail = load_alert_detail(db_path, alert_id)
    if detail is None:
        raise AlertEditError(f"Alert {alert_id} was not found.")
    if not can_edit_alert(role, detail["filingStatus"]):
        raise AlertEditError(f"{role.title()} cannot edit alert {alert_id} in {detail['filingStatus']}.")
    data_dir = Path(detail["dataDir"]) if detail.get("dataDir") else None
    if data_dir is None:
        raise AlertEditError("Loaded source data was not found, so this alert cannot be edited.")

    _update_csv_rows(
        data_dir / "parties.csv",
        "party_id",
        _csv_updates(payload.get("persons") or [], "partyId", PERSON_CSV_FIELDS),
        list(PERSON_CSV_FIELDS.values()),
    )
    _update_csv_rows(
        data_dir / "accounts.csv",
        "account_id",
        _csv_updates(payload.get("accounts") or [], "accountId", ACCOUNT_CSV_FIELDS),
        list(ACCOUNT_CSV_FIELDS.values()),
    )
    _update_csv_rows(
        data_dir / "branches.csv",
        "branch_id",
        _csv_updates(payload.get("branches") or [], "branchId", BRANCH_CSV_FIELDS),
        list(BRANCH_CSV_FIELDS.values()),
    )
    _update_csv_rows(
        data_dir / "transactions.csv",
        "transaction_id",
        _csv_updates(payload.get("transactions") or [], "transactionId", TRANSACTION_CSV_FIELDS),
        list(TRANSACTION_CSV_FIELDS.values()),
    )
    if (data_dir / "transactions.csv").exists():
        fieldnames, rows = _read_csv(data_dir / "transactions.csv")
        amount_by_id = {
            _text(item.get("transactionId")): _text(item.get("amount"))
            for item in payload.get("transactions") or []
        }
        if "transaction_amount" in fieldnames:
            for row in rows:
                amount = amount_by_id.get(_text(row.get("transaction_id")))
                if amount is not None:
                    row["transaction_amount"] = amount
            _write_csv(data_dir / "transactions.csv", fieldnames, rows)
    _update_relationship_csv(data_dir / "relationships.csv", payload.get("relationships") or [])

    store = StateStore(db_path)
    ingest_teller_feed(store, data_dir)
    _apply_db_overrides(store, feed_id_for(data_dir), payload)
    party_ids = {_text(person.get("partyId")) for person in payload.get("persons") or [] if _text(person.get("partyId"))}
    _refresh_related_packets(db_path, data_dir, party_ids or {detail.get("party", "")})
    try:
        from ctr_mvp.engine import write_audit
        write_audit(store, role, "EDIT_ALERT", "CTR", alert_id, {"corrected": True})
    except Exception:
        pass
    return _recompute_after_correction(db_path, alert_id)
