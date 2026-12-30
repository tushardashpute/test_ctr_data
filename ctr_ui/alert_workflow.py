"""Per-alert filing steps, CTR packet display, and validation-gated transitions."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from ctr_a2a.state_store import StateStore, utc_now
from ctr_agent import GroupDecision, PartyRoleTotal
from ctr_efile import validate_efile
from ctr_fincen_ack import write_acknowledgement
from ctr_fincen_xml import build_ctrx_xml, write_ctrx_file
from ctr_ingest import feed_id_for, load_source_extract, load_teller_feed
from ctr_ui.source_validation import describe_missing_party_field, find_data_dir, load_source_validation


PROJECT_DIR = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_DIR / "data" / "runtime"
FILING_STEPS = (
    "Validation hold",
    "In Process",
    "Ready for QA",
    "QA In Process",
    "Ready for E-File",
    "IRS",
    "ACK",
)
MIL_STEPS = ("Validation hold", "In Process", "QA In Process", "Complete")
DOEP_STEPS = (
    "Validation hold",
    "DOEP New",
    "DOEP Compliance Review",
    "DOEP Compliance Approved",
    "DOEP Active Ready to File",
    "DOEP Active IRS",
    "DOEP Active ACK",
)
STEPS_FOR_KIND = {"CTR": FILING_STEPS, "MIL": MIL_STEPS, "DOEP": DOEP_STEPS}
LEGACY_STATUS = {
    "CTR": {
        "CTR created": "In Process",
        "Ready to e-file": "Ready for E-File",
        "Submitted to FinCEN": "IRS",
        "FinCEN accepted": "ACK",
    },
    "MIL": {
        "MIL created": "In Process",
        "Reviewed": "Complete",
    },
    "DOEP": {
        "Manual Review": "DOEP Compliance Review",
        "Ready to file": "DOEP Active Ready to File",
        "Submitted to FinCEN": "DOEP Active IRS",
        "FinCEN accepted": "DOEP Active ACK",
        "Filed": "DOEP Active ACK",
    },
}
NEXT_STATUS = {
    current: FILING_STEPS[index + 1]
    for index, current in enumerate(FILING_STEPS[:-1])
}
ALERT_STATUS_FOR = {
    "Validation hold": "PENDING_REVIEW",
    "In Process": "CREATED",
    "Ready for QA": "CREATED",
    "QA In Process": "CREATED",
    "Ready for E-File": "AUTHORIZED",
    "IRS": "SUBMITTED",
    "ACK": "ACKNOWLEDGED",
}
ROLE_TARGETS = {
    "viewer": set(),
    "analyst": {"Validation hold", "In Process", "Ready for QA", "QA In Process", "Ready for E-File"},
    "filer": {"IRS", "ACK"},
    "admin": set(FILING_STEPS),
}
READY_STEPS = {"Ready for E-File", "DOEP Active Ready to File", "Complete"}
FILED_STEPS = {"IRS", "ACK", "DOEP Active IRS", "DOEP Active ACK"}
ACK_STEPS = {"ACK", "DOEP Active ACK", "Complete"}
START_STATUS = {"CTR": "In Process", "MIL": "In Process", "DOEP": "DOEP New"}


def normalize_filing_status(kind: str, status: str | None) -> str:
    value = str(status or "").strip()
    return LEGACY_STATUS.get(kind, {}).get(value, value)


class AlertWorkflowError(ValueError):
    """Raised when an alert cannot move to the requested filing step."""


def _json(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def _connect(db_path: str | Path):
    return StateStore(db_path).connect()


def next_filing_status(current: str, kind: str = "CTR") -> str | None:
    steps = STEPS_FOR_KIND.get(kind, FILING_STEPS)
    status = normalize_filing_status(kind, current)
    if status not in steps:
        return None
    index = steps.index(status)
    if index + 1 >= len(steps):
        return None
    return steps[index + 1]


def can_change_to(role: str, current: str, target: str, kind: str = "CTR") -> bool:
    steps = STEPS_FOR_KIND.get(kind, FILING_STEPS)
    current = normalize_filing_status(kind, current)
    target = normalize_filing_status(kind, target)
    if target == current or target not in steps:
        return False
    if role == "admin":
        return True
    if role == "viewer":
        return False
    if kind != "CTR":
        return True
    return target in ROLE_TARGETS.get(role, set())


def eligible_filing_steps(
    role: str,
    current: str,
    kind: str = "CTR",
    *,
    blocking: bool = False,
    has_xml: bool = False,
) -> list[str]:
    steps = STEPS_FOR_KIND.get(kind, FILING_STEPS)
    current = normalize_filing_status(kind, current)
    eligible: list[str] = []
    for target in steps:
        if not can_change_to(role, current, target, kind):
            continue
        if blocking and target != "Validation hold":
            continue
        if kind == "CTR" and target == "ACK" and not has_xml and current != "IRS":
            continue
        if kind == "DOEP" and target == "DOEP Active ACK" and not has_xml and current != "DOEP Active IRS":
            continue
        eligible.append(target)
    return eligible


def _issue_related_ids(issue: dict[str, Any]) -> set[str]:
    values = {str(issue.get("Record ID") or "")}
    related = str(issue.get("Related records") or "")
    for token in related.replace(";", ",").replace("Transactions", "").split(","):
        cleaned = token.strip()
        if cleaned:
            values.add(cleaned.split()[-1])
    return {value for value in values if value}


def alert_blocking_issues(detail: dict[str, Any], source_issues: list[dict[str, Any]] | None = None) -> list[dict[str, str]]:
    related_ids = {
        detail.get("alertId", ""),
        detail.get("party", ""),
        *(detail.get("transactionIds") or []),
        *(row.get("customer_id", "") for row in detail.get("involvedCustomers") or []),
        *(row.get("deposit_account_id", "") for row in detail.get("accounts") or []),
        *(row.get("branch_office_id", "") for row in detail.get("branches") or []),
        *(row.get("activity_id", "") for row in detail.get("activityRoles") or []),
        *(row.get("customer_id", "") for row in detail.get("activityRoles") or []),
    }
    related_ids = {value for value in related_ids if value}
    issues: list[dict[str, str]] = []
    source_available = source_issues is not None
    if not source_available:
        for field in detail.get("missingFields") or []:
            issues.append({
                "Category": "Alert",
                "Record ID": detail.get("alertId", ""),
                "What is missing": describe_missing_party_field(field) if isinstance(field, str) else str(field),
            })
        if detail.get("completeness") == "INCOMPLETE" and not issues:
            issues.append({
                "Category": "Alert",
                "Record ID": detail.get("alertId", ""),
                "What is missing": "Alert is incomplete and cannot move to Ready for E-File",
            })
    for person in detail.get("involvedCustomers") or []:
        if not str(person.get("tax_id") or "").strip():
            issues.append({
                "Category": "Party",
                "Record ID": person.get("customer_id", ""),
                "What is missing": f"Party {person.get('customer_id', '')} is missing TIN",
            })
    for issue in source_issues or []:
        if _issue_related_ids(issue) & related_ids:
            issues.append({
                "Category": issue.get("Category", ""),
                "Record ID": issue.get("Record ID", ""),
                "What is missing": issue.get("What is missing", ""),
            })
    unique: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for issue in issues:
        key = (issue["Category"], issue["Record ID"], issue["What is missing"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(issue)
    return unique


def load_alert_detail(db_path: str | Path, alert_id: str) -> dict[str, Any] | None:
    with _connect(db_path) as db:
        row = db.execute(
            """SELECT a.alert_id, a.batch_id, a.status AS alert_status, a.completeness_status,
                      a.missing_fields_json, a.candidate_id, a.created_at, c.payload_json,
                      p.business_date, p.subject_customer_id, p.cash_in_total, p.cash_out_total,
                      p.filing_status, p.bsa_id, p.xml_path, p.efile_status, p.ack_path, p.updated_at
               FROM ctr_alert a
               JOIN ctr_candidate c ON c.candidate_id = a.candidate_id
               LEFT JOIN filing_packet p ON p.alert_id = a.alert_id
               WHERE a.alert_id=?""",
            (alert_id,),
        ).fetchone()
        involved = accounts = branches = cash_totals = activity_roles = other_names = []
        if row is not None:
            involved = db.execute(
                "SELECT * FROM filing_involved_customer WHERE alert_id=? ORDER BY involvement_role, customer_id",
                (alert_id,),
            ).fetchall()
            accounts = db.execute(
                "SELECT * FROM filing_packet_account WHERE alert_id=? ORDER BY deposit_account_id",
                (alert_id,),
            ).fetchall()
            branches = db.execute(
                "SELECT * FROM filing_packet_branch WHERE alert_id=? ORDER BY branch_office_id",
                (alert_id,),
            ).fetchall()
            cash_totals = db.execute(
                "SELECT * FROM filing_cash_total WHERE alert_id=? ORDER BY instrument_kind",
                (alert_id,),
            ).fetchall()
            activity_roles = db.execute(
                """SELECT * FROM filing_activity_role
                   WHERE alert_id=? ORDER BY activity_id, involvement_role, customer_id""",
                (alert_id,),
            ).fetchall()
            other_names = db.execute(
                "SELECT * FROM filing_other_name WHERE alert_id=? ORDER BY customer_id, name_kind",
                (alert_id,),
            ).fetchall()
    if row is None:
        return _load_typed_alert_detail(db_path, alert_id)
    payload = _json(row["payload_json"], {})
    missing_fields = _json(row["missing_fields_json"], [])
    data_dir = find_data_dir(batch_id=row["batch_id"])
    source = load_source_validation(batch_id=row["batch_id"]) if data_dir else None
    detail = {
        "alertId": row["alert_id"],
        "batchId": row["batch_id"],
        "candidateId": row["candidate_id"],
        "alertStatus": row["alert_status"],
        "completeness": row["completeness_status"],
        "missingFields": missing_fields,
        "missingFieldLabels": [describe_missing_party_field(item) for item in missing_fields],
        "filingStatus": normalize_filing_status("CTR", row["filing_status"] or "In Process"),
        "businessDate": row["business_date"] or payload.get("businessDate", ""),
        "party": row["subject_customer_id"] or payload.get("applicablePartyId", ""),
        "cashIn": row["cash_in_total"] or payload.get("totalCashIn", 0),
        "cashOut": row["cash_out_total"] or payload.get("totalCashOut", 0),
        "bsaId": row["bsa_id"] or "",
        "xmlPath": row["xml_path"] or "",
        "efileStatus": row["efile_status"] or "",
        "ackPath": row["ack_path"] or "",
        "createdAt": row["created_at"] or "",
        "updatedAt": row["updated_at"] or "",
        "acknowledgementDate": row["updated_at"] if normalize_filing_status("CTR", row["filing_status"]) == "ACK" else "",
        "transactionIds": payload.get("transactionIds") or [],
        "payload": payload,
        "involvedCustomers": [dict(item) for item in involved],
        "accounts": [dict(item) for item in accounts],
        "branches": [dict(item) for item in branches],
        "cashTotals": [dict(item) for item in cash_totals],
        "activityRoles": [dict(item) for item in activity_roles],
        "otherNames": [dict(item) for item in other_names],
        "dataDir": str(data_dir) if data_dir else "",
    }
    detail["alertType"] = "CTR"
    detail["blockingIssues"] = alert_blocking_issues(
        detail,
        (source or {}).get("issues") if source else None,
    )
    detail["nextStatus"] = next_filing_status(detail["filingStatus"], "CTR")
    _enrich_alert_packet(detail, db_path)
    try:
        from ctr_mvp.guide_ops import load_ops_alert

        extra = load_ops_alert(db_path, alert_id) or {}
        detail["legalHold"] = extra.get("legal_hold") or "N"
        detail["notes"] = extra.get("notes") or []
        detail["history"] = extra.get("history") or []
        detail["sourceAlerts"] = extra.get("sourceAlerts") or []
    except Exception:
        detail.setdefault("legalHold", "N")
        detail.setdefault("notes", [])
        detail.setdefault("history", [])
        detail.setdefault("sourceAlerts", [])
    try:
        from ctr_ui.alert_workpaper import load_alert_workpaper

        workpaper = load_alert_workpaper(db_path, alert_id)
        detail["notes"] = workpaper["notes"]
        detail["attachments"] = workpaper["attachments"]
        detail["rfiMessages"] = workpaper["rfiMessages"]
    except Exception:
        detail.setdefault("attachments", [])
        detail.setdefault("rfiMessages", [])
    return detail


def _load_typed_alert_detail(db_path: str | Path, alert_id: str) -> dict[str, Any] | None:
    from ctr_mvp.guide_ops import load_ops_alert

    row = load_ops_alert(db_path, alert_id)
    if row is None:
        return None
    payload = row.get("payload") or {}
    missing = _json(row.get("missing_fields_json"), [])
    kind = row.get("alert_kind") or "CTR"
    tx_ids = payload.get("transactionIds") or payload.get("transaction_ids") or []
    designation = payload.get("designation") or {}
    xml_path = ""
    ack_path = ""
    if kind == "DOEP":
        with _connect(db_path) as db:
            filing = db.execute(
                "SELECT xml_path, ack_path, bsa_id FROM doep_filing WHERE doep_id=?",
                (row.get("source_id") or "",),
            ).fetchone()
        if filing:
            xml_path = filing["xml_path"] or ""
            ack_path = filing["ack_path"] or ""
            if filing["bsa_id"]:
                row["bsa_id"] = filing["bsa_id"]
    detail = {
        "alertId": row["alert_id"],
        "alertType": kind,
        "batchId": row.get("batch_id") or "",
        "candidateId": row.get("source_id") or "",
        "alertStatus": normalize_filing_status(kind, row.get("filing_status") or ""),
        "completeness": row.get("completeness_status") or "COMPLETE",
        "missingFields": missing,
        "missingFieldLabels": [str(item) for item in missing],
        "filingStatus": normalize_filing_status(kind, row.get("filing_status") or ""),
        "businessDate": row.get("business_date") or "",
        "party": row.get("party_id") or "",
        "cashIn": row.get("cash_amount") or 0,
        "cashOut": 0,
        "bsaId": row.get("bsa_id") or "",
        "xmlPath": xml_path,
        "efileStatus": "XML_VALIDATED" if xml_path else "",
        "ackPath": ack_path,
        "createdAt": row.get("created_at") or "",
        "updatedAt": row.get("updated_at") or "",
        "acknowledgementDate": row.get("updated_at") if normalize_filing_status(kind, row.get("filing_status")) in ACK_STEPS else "",
        "transactionIds": tx_ids,
        "payload": payload,
        "involvedCustomers": [],
        "accounts": [],
        "branches": [],
        "cashTotals": [],
        "activityRoles": [],
        "otherNames": [],
        "dataDir": "",
        "tin": row.get("tin") or designation.get("tin") or "",
        "exemptionType": row.get("exemption_type") or designation.get("exemption_type") or "",
        "instrumentKind": row.get("instrument_kind") or "",
        "legalHold": row.get("legal_hold") or "N",
        "notes": row.get("notes") or [],
        "attachments": [],
        "rfiMessages": [],
        "history": row.get("history") or [],
        "sourceAlerts": row.get("sourceAlerts") or [],
        "designation": designation,
        "nextCertificationDate": payload.get("nextCertificationDate") or "",
        "standAlone": "Y" if len(tx_ids) <= 1 else "N",
        "adjustmentDate": payload.get("adjustmentDate") or "",
        "acknowledgementErrors": [],
        "branchCode": payload.get("branch_id") or "",
    }
    issues = []
    for item in missing:
        issues.append({"Category": kind, "Record ID": alert_id, "What is missing": str(item)})
    if kind == "DOEP" and not detail["tin"]:
        issues.append({"Category": "DOEP", "Record ID": alert_id, "What is missing": "DOEP is missing TIN"})
    if kind == "MIL" and not detail["party"]:
        issues.append({"Category": "MIL", "Record ID": alert_id, "What is missing": "MIL is missing purchaser"})
    for source in detail.get("sourceAlerts") or []:
        source_id = source.get("source_alert_id") or ""
        if not source_id or source_id == alert_id:
            continue
        source_detail = load_alert_detail(db_path, source_id)
        if source_detail:
            issues.extend(source_detail.get("blockingIssues") or [])
    unique_issues = []
    seen_issues = set()
    for issue in issues:
        key = (issue.get("Category"), issue.get("Record ID"), issue.get("What is missing"))
        if key in seen_issues:
            continue
        seen_issues.add(key)
        unique_issues.append(issue)
    detail["blockingIssues"] = unique_issues
    steps = STEPS_FOR_KIND.get(kind, FILING_STEPS)
    current = detail["filingStatus"]
    detail["nextStatus"] = steps[steps.index(current) + 1] if current in steps and steps.index(current) + 1 < len(steps) else None
    try:
        from ctr_ui.alert_workpaper import load_alert_workpaper

        workpaper = load_alert_workpaper(db_path, alert_id)
        detail["notes"] = workpaper["notes"]
        detail["attachments"] = workpaper["attachments"]
        detail["rfiMessages"] = workpaper["rfiMessages"]
    except Exception:
        detail.setdefault("attachments", [])
        detail.setdefault("rfiMessages", [])
    return detail


def _enrich_alert_packet(detail: dict[str, Any], db_path: str | Path) -> None:
    data_dir = detail.get("dataDir")
    if not data_dir:
        detail.update({
            "branchCode": "",
            "persons": [],
            "institution": {},
            "transactions": [],
            "amountTypes": [],
            "standAlone": "Y",
            "adjustmentDate": "",
            "acknowledgementErrors": [],
        })
        return
    store = StateStore(db_path)
    feed = load_teller_feed(store, data_dir)
    if not feed.get("parties"):
        feed = load_source_extract(data_dir)
    customers = {
        row.get("party_id") or row.get("customer_id", ""): row
        for row in feed.get("parties") or []
    }
    accounts = {
        row.get("account_id") or row.get("deposit_account_id", ""): row
        for row in feed.get("accounts") or []
    }
    branches = {
        row.get("branch_id") or row.get("branch_office_id", ""): row
        for row in feed.get("branches") or []
    }
    activities = {
        row.get("transaction_id") or row.get("activity_id", ""): row
        for row in feed.get("transactions") or []
    }
    persons = []
    for involved in detail.get("involvedCustomers") or []:
        customer = customers.get(involved.get("customer_id", ""), {})
        last_or_entity = (
            customer.get("family_name")
            or involved.get("family_name")
            or customer.get("display_name")
            or customer.get("legal_name", "")
        )
        first_name = customer.get("given_name") or involved.get("given_name") or customer.get("first_name", "")
        persons.append({
            "partyId": involved.get("customer_id", ""),
            "role": involved.get("involvement_role", ""),
            "customerKind": customer.get("customer_kind") or customer.get("party_type", ""),
            "lastOrEntityName": last_or_entity,
            "firstName": first_name,
            "middleName": customer.get("middle_name", ""),
            "nameSuffix": customer.get("name_suffix", ""),
            "displayName": customer.get("display_name") or customer.get("legal_name") or f"{first_name} {last_or_entity}".strip(),
            "taxId": involved.get("tax_id") or customer.get("tax_id") or customer.get("tin", ""),
            "taxIdKind": customer.get("tax_id_kind") or customer.get("tin_type", ""),
            "birthOrFormedOn": involved.get("birth_or_formed_on") or customer.get("birth_or_formed_on", ""),
            "occupation": involved.get("occupation_text") or customer.get("occupation_text", ""),
            "identificationKind": customer.get("government_id_kind") or customer.get("identification_type", ""),
            "identificationNumber": customer.get("government_id_number") or customer.get("identification_number", ""),
            "identificationRegion": customer.get("government_id_region") or customer.get("identification_issuing_state", ""),
            "street": customer.get("street_text") or customer.get("address", ""),
            "city": customer.get("city_name") or customer.get("city", ""),
            "region": customer.get("region_code") or customer.get("state", ""),
            "postalCode": customer.get("postal_code") or customer.get("zip", ""),
            "country": customer.get("country_code") or customer.get("country", ""),
            "phone": involved.get("phone_number") or customer.get("phone_number", ""),
            "email": involved.get("email_address") or customer.get("email_address", ""),
            "cashIn": involved.get("cash_in_total", ""),
            "cashOut": involved.get("cash_out_total", ""),
        })
    branch_ids = [row.get("branch_office_id", "") for row in detail.get("branches") or []]
    institution = branches.get(branch_ids[0], {}) if branch_ids else {}
    transactions = []
    amount_map: dict[str, dict[str, Any]] = {}
    for activity_id in detail.get("transactionIds") or []:
        activity = activities.get(activity_id, {})
        account = accounts.get(activity.get("account_id", ""), {})
        direction = activity.get("direction") or activity.get("cash_direction", "")
        tx_type = activity.get("transaction_type") or activity.get("activity_code", "")
        amount = activity.get("currency_amount") or activity.get("cash_amount") or activity.get("transaction_amount") or "0"
        transactions.append({
            "transactionId": activity_id,
            "transactionDate": activity.get("transaction_date") or activity.get("activity_date", ""),
            "transactionTime": activity.get("transaction_time") or activity.get("activity_time", ""),
            "accountId": activity.get("account_id", ""),
            "accountNumber": account.get("account_number") or account.get("deposit_account_number", ""),
            "branchId": activity.get("branch_id", ""),
            "channel": activity.get("channel", ""),
            "transactionType": tx_type,
            "direction": direction,
            "amount": amount,
            "conductor": activity.get("conductor_party_id", ""),
            "onBehalfOf": activity.get("on_behalf_of_party_id", ""),
            "status": activity.get("transaction_status", ""),
        })
        bucket = amount_map.setdefault(tx_type or "Cash", {"transactionType": tx_type or "Cash", "cashIn": 0.0, "cashOut": 0.0, "count": 0})
        bucket["count"] += 1
        try:
            value = float(amount)
        except ValueError:
            value = 0.0
        if str(direction).lower() in {"cash-out", "out", "withdrawal"}:
            bucket["cashOut"] += value
        else:
            bucket["cashIn"] += value
    detail["persons"] = persons
    detail["institution"] = {
        "branchId": institution.get("branch_id", ""),
        "branchCode": institution.get("branch_code", "") or institution.get("branch_id", ""),
        "officeName": institution.get("office_name") or institution.get("name", ""),
        "street": institution.get("street_text") or institution.get("address", ""),
        "city": institution.get("city_name") or institution.get("city", ""),
        "region": institution.get("region_code") or institution.get("state", ""),
        "postalCode": institution.get("postal_code") or institution.get("zip", ""),
        "country": institution.get("country_code") or institution.get("country", ""),
        "branchTaxId": institution.get("branch_tax_id", ""),
        "institutionId": institution.get("institution_id", ""),
        "institutionIdentifier": institution.get("institution_identifier", ""),
        "regulatorCode": institution.get("regulator_code", ""),
        "institutionKind": institution.get("institution_kind", ""),
    }
    detail["branchCode"] = detail["institution"].get("branchCode", "")
    detail["transactions"] = transactions
    detail["amountTypes"] = list(amount_map.values())
    detail["feedId"] = feed_id_for(data_dir)
    detail["standAlone"] = "Y" if len(detail.get("transactionIds") or []) <= 1 else "N"
    adjustment_dates = []
    adjustments_path = Path(data_dir) / "adjustments.csv"
    if adjustments_path.exists():
        import csv

        with adjustments_path.open(encoding="utf-8", newline="") as handle:
            adjusted = {
                row.get("transaction_id", ""): row.get("adjustment_date", "")
                for row in csv.DictReader(handle)
            }
        adjustment_dates = [
            adjusted[tx_id]
            for tx_id in (detail.get("transactionIds") or [])
            if adjusted.get(tx_id)
        ]
    detail["adjustmentDate"] = max(adjustment_dates) if adjustment_dates else ""
    ack_errors = []
    if detail.get("efileStatus") == "VALIDATION_FAILED":
        ack_errors.append({
            "Error Code": "EFILE_VALIDATION",
            "Entity Type": "E-file",
            "Identification": detail.get("alertId", ""),
            "Error Description": "The alert e-file did not pass local FinCEN XML validation.",
        })
    detail["acknowledgementErrors"] = ack_errors


def _decision_from_payload(payload: dict[str, Any]) -> GroupDecision:
    parties = [
        PartyRoleTotal(
            party_id=item["partyId"],
            role=item["role"],
            cash_in=Decimal(str(item["cashIn"])),
            cash_out=Decimal(str(item["cashOut"])),
            transaction_ids=set(item["transactionIds"]),
        )
        for item in payload.get("parties") or []
    ]
    return GroupDecision(
        business_date=payload["businessDate"],
        applicable_party_id=payload["applicablePartyId"],
        ctr_required=bool(payload.get("ctrRequired", True)),
        trigger_reasons=payload.get("triggerReasons") or [],
        total_cash_in=Decimal(str(payload.get("totalCashIn", 0))),
        total_cash_out=Decimal(str(payload.get("totalCashOut", 0))),
        transaction_ids=payload.get("transactionIds") or [],
        parties=parties,
        rule_set_version=payload.get("ruleSetVersion", ""),
        case_id=payload.get("caseId"),
    )


def _generate_alert_efile(detail: dict[str, Any]) -> dict[str, str]:
    data_dir = Path(detail["dataDir"]) if detail.get("dataDir") else find_data_dir(batch_id=detail["batchId"])
    if data_dir is None:
        raise AlertWorkflowError("Loaded source data was not found, so the CTR e-file cannot be generated.")
    xml_path = OUTPUT_DIR / "outbound" / f"{detail['alertId']}.xml"
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    document, metadata = build_ctrx_xml(data_dir, [_decision_from_payload(detail["payload"])])
    write_ctrx_file(document, xml_path)
    xml_path.with_suffix(".activity_map.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    validation = validate_efile(xml_path, data_dir)
    if validation.get("validationStatus") != "VALID_CTRX":
        errors = "; ".join(validation.get("errors") or ["CTR XML validation failed"])
        raise AlertWorkflowError(f"E-file generation stopped because validation failed: {errors}")
    return {"xmlPath": str(xml_path), "efileStatus": "XML_VALIDATED"}


def _simulate_alert_ack(detail: dict[str, Any]) -> dict[str, str]:
    xml_path = Path(detail.get("xmlPath") or "")
    if not xml_path.exists():
        raise AlertWorkflowError("Generate the CTR e-file before requesting a FinCEN acknowledgement.")
    ack_path = OUTPUT_DIR / "mock_fincen" / "acknowledgments" / f"{detail['alertId']}.xml"
    review = write_acknowledgement(xml_path, ack_path, detail["alertId"])
    reports = review.get("reports") or []
    bsa_id = reports[0]["bsaId"] if reports else ""
    return {"ackPath": str(ack_path), "bsaId": bsa_id}


def change_alert_status(
    db_path: str | Path,
    alert_id: str,
    target_status: str,
    role: str,
) -> dict[str, Any]:
    detail = load_alert_detail(db_path, alert_id)
    if detail is None:
        raise AlertWorkflowError(f"Alert {alert_id} was not found.")
    current = detail["filingStatus"]
    kind = detail.get("alertType") or "CTR"
    target_status = normalize_filing_status(kind, target_status)
    allowed_steps = STEPS_FOR_KIND.get(kind, FILING_STEPS)
    if target_status not in allowed_steps:
        raise AlertWorkflowError(f"{target_status} is not a valid filing step.")
    with _connect(db_path) as db:
        ctr_row = db.execute("SELECT alert_id FROM ctr_alert WHERE alert_id=?", (alert_id,)).fetchone()
    if kind != "CTR" or ctr_row is None:
        if not can_change_to(role, current, target_status, kind):
            raise AlertWorkflowError(
                f"{role.title()} cannot move alert {alert_id} from {current} to {target_status}."
            )
        if target_status != "Validation hold" and detail["blockingIssues"]:
            reasons = "; ".join(issue["What is missing"] for issue in detail["blockingIssues"])
            raise AlertWorkflowError(
                f"Cannot move {alert_id} to {target_status} while validations remain: {reasons}"
            )
        xml_path = detail.get("xmlPath") or ""
        ack_path = detail.get("ackPath") or ""
        bsa_id = detail.get("bsaId") or ""
        if kind == "DOEP" and target_status == "DOEP Active IRS":
            from ctr_mvp.engine import OUTPUT_DIR

            output = OUTPUT_DIR / "doep"
            output.mkdir(parents=True, exist_ok=True)
            packet = output / f"{detail.get('candidateId') or alert_id}.json"
            packet.write_text(
                json.dumps(
                    {
                        "formType": "DOEP",
                        "alertId": alert_id,
                        "doepId": detail.get("candidateId") or "",
                        "partyId": detail.get("party") or "",
                        "tin": detail.get("tin") or "",
                        "localSimulation": True,
                        "note": "Synthetic local DOEP filing. Not submitted to BSA E-Filing.",
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            xml_path = str(packet)
        if kind == "DOEP" and target_status == "DOEP Active ACK":
            from ctr_mvp.engine import OUTPUT_DIR
            import hashlib

            if not xml_path:
                raise AlertWorkflowError("Generate the DOEP e-file before requesting a FinCEN acknowledgement.")
            ack = OUTPUT_DIR / "doep" / f"{detail.get('candidateId') or alert_id}.ack.json"
            bsa_id = str(31000000000000 + int(hashlib.sha256(alert_id.encode()).hexdigest()[:8], 16) % 10**10)
            ack.write_text(
                json.dumps({"alertId": alert_id, "status": "ACKNOWLEDGED", "bsaId": bsa_id, "mock": True}, indent=2) + "\n",
                encoding="utf-8",
            )
            ack_path = str(ack)
        with _connect(db_path) as db:
            db.execute(
                "UPDATE ops_alert SET filing_status=?, bsa_id=?, updated_at=? WHERE alert_id=?",
                (target_status, bsa_id, utc_now(), alert_id),
            )
            if kind == "DOEP":
                db.execute(
                    """UPDATE doep_filing
                       SET filing_status=?, xml_path=?, ack_path=?, bsa_id=?, updated_at=?
                       WHERE doep_id=?""",
                    (target_status, xml_path, ack_path, bsa_id, utc_now(), detail.get("candidateId") or ""),
                )
            from ctr_mvp.engine import write_audit

            write_audit(StateStore(db_path), role, "CHANGE_STEP", kind, alert_id, {"from": current, "to": target_status})
        return load_alert_detail(db_path, alert_id) or detail
    if not can_change_to(role, current, target_status, "CTR"):
        raise AlertWorkflowError(
            f"{role.title()} cannot move alert {alert_id} from {current} to {target_status}."
        )
    if target_status in {"In Process", "Ready for QA", "QA In Process", "Ready for E-File"} and detail["blockingIssues"]:
        reasons = "; ".join(issue["What is missing"] for issue in detail["blockingIssues"])
        raise AlertWorkflowError(
            f"Cannot move {alert_id} to {target_status} while validations remain: {reasons}"
        )
    updates = {
        "filing_status": target_status,
        "completeness_status": "INCOMPLETE" if target_status == "Validation hold" else "COMPLETE",
        "xml_path": detail.get("xmlPath") or "",
        "efile_status": detail.get("efileStatus") or "",
        "ack_path": detail.get("ackPath") or "",
        "bsa_id": detail.get("bsaId") or "",
    }
    if target_status == "IRS":
        generated = _generate_alert_efile(detail)
        updates["xml_path"] = generated["xmlPath"]
        updates["efile_status"] = generated["efileStatus"]
    if target_status == "ACK":
        acknowledged = _simulate_alert_ack({**detail, "xmlPath": updates["xml_path"]})
        updates["ack_path"] = acknowledged["ackPath"]
        updates["bsa_id"] = acknowledged["bsaId"]
    if target_status in {"Validation hold", "In Process"}:
        updates["xml_path"] = ""
        updates["efile_status"] = ""
        updates["ack_path"] = ""
        updates["bsa_id"] = ""
    now = utc_now()
    store = StateStore(db_path)
    with store.connect() as db:
        db.execute(
            """UPDATE filing_packet
               SET filing_status=?, completeness_status=?, xml_path=?, efile_status=?,
                   ack_path=?, bsa_id=?, updated_at=?
               WHERE alert_id=?""",
            (
                updates["filing_status"],
                updates["completeness_status"],
                updates["xml_path"],
                updates["efile_status"],
                updates["ack_path"],
                updates["bsa_id"],
                now,
                alert_id,
            ),
        )
        db.execute(
            "UPDATE ctr_alert SET status=?, completeness_status=? WHERE alert_id=?",
            (ALERT_STATUS_FOR[target_status], updates["completeness_status"], alert_id),
        )
        if target_status == "ACK":
            db.execute(
                """INSERT INTO fincen_submission(batch_id,case_id,status,bsa_id,file_hash,updated_at)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(batch_id,case_id) DO UPDATE SET
                   status=excluded.status,bsa_id=excluded.bsa_id,updated_at=excluded.updated_at""",
                (detail["batchId"], alert_id, "ACKNOWLEDGED", updates["bsa_id"], "", now),
            )
    try:
        from ctr_mvp.engine import write_audit
        write_audit(store, role, "STATUS_CHANGE", "CTR", alert_id, {"from": current, "to": target_status})
    except Exception:
        pass
    return load_alert_detail(db_path, alert_id) or detail


def refresh_alert_holds(db_path: str | Path, batch_id: str | None = None) -> None:
    """Recompute Validation hold vs In Process from current alert validations."""
    store = StateStore(db_path)
    with store.connect() as db:
        if batch_id:
            rows = db.execute("SELECT alert_id FROM ctr_alert WHERE batch_id=?", (batch_id,)).fetchall()
        else:
            rows = db.execute("SELECT alert_id FROM ctr_alert").fetchall()
    for row in rows:
        detail = load_alert_detail(db_path, row["alert_id"])
        if detail is None:
            continue
        if detail["filingStatus"] not in {"Validation hold", "In Process", "Ready for QA", "QA In Process", "Ready for E-File"}:
            continue
        if detail["blockingIssues"]:
            target = "Validation hold"
        elif detail["filingStatus"] in {"Ready for QA", "QA In Process", "Ready for E-File"}:
            continue
        else:
            target = "In Process"
        if target == detail["filingStatus"] and (
            (target == "Validation hold") == (detail["completeness"] == "INCOMPLETE")
        ):
            continue
        missing = [issue["What is missing"] for issue in detail["blockingIssues"]]
        if target == "In Process":
            missing = []
        with store.connect() as db:
            db.execute(
                """UPDATE filing_packet
                   SET filing_status=?, completeness_status=?, updated_at=?
                   WHERE alert_id=?""",
                (target, "INCOMPLETE" if target == "Validation hold" else "COMPLETE", utc_now(), row["alert_id"]),
            )
            db.execute(
                """UPDATE ctr_alert
                   SET status=?, completeness_status=?, missing_fields_json=?
                   WHERE alert_id=?""",
                (
                    ALERT_STATUS_FOR[target],
                    "INCOMPLETE" if target == "Validation hold" else "COMPLETE",
                    json.dumps(missing),
                    row["alert_id"],
                ),
            )
            db.execute(
                """UPDATE ops_alert
                   SET filing_status=?, completeness_status=?, missing_fields_json=?, updated_at=?
                   WHERE alert_id=?""",
                (
                    target,
                    "INCOMPLETE" if target == "Validation hold" else "COMPLETE",
                    json.dumps(missing),
                    utc_now(),
                    row["alert_id"],
                ),
            )
    with store.connect() as db:
        consolidated = [
            dict(item)
            for item in db.execute(
                "SELECT alert_id, alert_kind, filing_status FROM ops_alert WHERE payload_json LIKE ?",
                ("%consolidationKind%",),
            ).fetchall()
        ]
    for item in consolidated:
        kind = item.get("alert_kind") or "CTR"
        stored = normalize_filing_status(kind, item["filing_status"])
        if stored not in {"Validation hold", START_STATUS.get(kind, "In Process")}:
            continue
        detail = load_alert_detail(db_path, item["alert_id"])
        if detail is None:
            continue
        target = "Validation hold" if detail["blockingIssues"] else START_STATUS.get(kind, "In Process")
        missing = [issue["What is missing"] for issue in detail["blockingIssues"]]
        with store.connect() as db:
            db.execute(
                """UPDATE ops_alert
                   SET filing_status=?, completeness_status=?, missing_fields_json=?, updated_at=?
                   WHERE alert_id=?""",
                (
                    target,
                    "INCOMPLETE" if target == "Validation hold" else "COMPLETE",
                    json.dumps(missing),
                    utc_now(),
                    item["alert_id"],
                ),
            )

