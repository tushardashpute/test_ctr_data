"""Read the CTR workflow ledger and present filing-oriented UI records."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

from ctr_a2a.state_store import StateStore
from ctr_db import ensure_database
from ctr_ui.alert_workflow import FILING_STEPS, normalize_filing_status
from ctr_ui.source_validation import DATA_CANDIDATES, describe_missing_party_field, find_data_dir, load_source_validation


PROJECT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER = PROJECT_DIR / "data" / "runtime" / "ctr_poc.sqlite"
_READY_LEDGER: Path | None = None


def ui_alert_id(alert_id: str) -> str:
    """UI alert IDs use the CTR######## format. Stored ledger IDs stay unchanged."""
    text = str(alert_id or "").strip()
    if text.upper().startswith("CTR") and text[3:].isdigit():
        return text.upper()
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
    return f"CTR{int(digest[:12], 16) % 10**10:010d}"


def resolve_alert_id(token: str, alerts: list[dict[str, Any]] | None = None) -> str:
    """Accept either the stored alert ID or the CTR UI ID."""
    value = str(token or "").strip()
    if not value:
        return ""
    if "alert=" in value:
        value = value.split("alert=", 1)[1].split("&", 1)[0].strip() or value
    for row in alerts or []:
        stored = str(row.get("Internal alert ID") or row.get("Alert ID") or "")
        display = str(row.get("Item ID") or row.get("Display ID") or ui_alert_id(stored))
        if value in {stored, display, ui_alert_id(stored)}:
            return stored or value
    return value


def find_ledger(explicit: str | Path | None = None) -> Path | None:
    global _READY_LEDGER
    path = Path(explicit) if explicit else DEFAULT_LEDGER
    if explicit is None and _READY_LEDGER is not None:
        return _READY_LEDGER
    try:
        ensure_database()
    except Exception:
        return None
    StateStore(path)
    if explicit is None:
        _READY_LEDGER = path
    return path


def _connect(db_path: Path):
    return StateStore(db_path).connect()


def list_batches(db_path: Path) -> list[dict[str, Any]]:
    with _connect(db_path) as db:
        rows = db.execute(
            "SELECT * FROM batch_execution ORDER BY updated_at DESC, created_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def _json(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def _alert_filing_status(
    alert_status: str,
    completeness_status: str,
    efile_status: str | None,
    submission_status: str | None,
    stored_status: str | None = None,
) -> str:
    mapped = normalize_filing_status("CTR", stored_status)
    if mapped in FILING_STEPS:
        return mapped
    if completeness_status == "INCOMPLETE" or alert_status == "PENDING_REVIEW":
        return "Validation hold"
    if submission_status == "ACKNOWLEDGED" or alert_status == "ACKNOWLEDGED":
        return "ACK"
    if alert_status == "SUBMITTED":
        return "IRS"
    if efile_status == "VALIDATION_FAILED":
        return "E-file validation failed"
    if alert_status == "AUTHORIZED":
        return "Ready for E-File"
    if alert_status == "CREATED":
        return "In Process"
    if alert_status == "ALERT_FAILED":
        return "Alert creation failed"
    return alert_status.replace("_", " ").title()


def _typed_alert_row(row: dict[str, Any]) -> dict[str, Any]:
    missing = _json(row.get("missing_fields_json"), [])
    kind = row.get("alert_kind") or "CTR"
    cash = row.get("cash_amount") or 0
    return {
        "Alert ID": row["alert_id"],
        "Alert type": kind,
        "Business date": row.get("business_date") or "",
        "Party": row.get("party_id") or "",
        "Filing status": normalize_filing_status(kind, row.get("filing_status") or ""),
        "Validation errors": len(missing) if isinstance(missing, list) else 0,
        "Missing fields": "; ".join(str(item) for item in missing) if isinstance(missing, list) else str(missing),
        "Completeness": row.get("completeness_status") or "",
        "Alert status": row.get("filing_status") or "",
        "Cash in": cash if kind != "DOEP" else "",
        "Cash out": 0 if kind == "CTR" else "",
        "Amount": cash,
        "TIN": row.get("tin") or "",
        "Exemption type": row.get("exemption_type") or "",
        "Instrument": row.get("instrument_kind") or "",
        "BSA ID": row.get("bsa_id") or "",
        "Legal hold": row.get("legal_hold") or "N",
        "Transactions": ", ".join((json.loads(row.get("payload_json") or "{}").get("transactionIds")
                                  or json.loads(row.get("payload_json") or "{}").get("transaction_ids")
                                  or [])),
        "XML path": "",
        "Batch": row.get("batch_id") or "",
        "Source ID": row.get("source_id") or "",
        "Report aggregator key": row.get("party_id") or row.get("tin") or "",
        "Last update date": row.get("updated_at") or row.get("created_at") or "",
        "Creation date": row.get("created_at") or "",
        "Branch": "",
        "Person TIN": row.get("tin") or "",
        "Owner": "",
        "Source channel": "",
        "Account number": "",
        "Has notes": "N",
        "Stand alone": "Y",
        "Adjustment date": "",
    }


def load_operations_view(db_path: Path) -> dict[str, Any]:
    from ctr_ui.alert_workflow import refresh_alert_holds

    refresh_alert_holds(db_path)
    batches = list_batches(db_path)
    batch_views = [load_batch_view(db_path, row["batch_id"]) for row in batches]
    alerts: list[dict[str, Any]] = []
    submissions: list[dict[str, Any]] = []
    aggregations: list[dict[str, Any]] = []
    efiles: list[dict[str, Any]] = []
    validation_errors: list[dict[str, Any]] = []
    source_validations: list[dict[str, Any]] = []
    seen_sources: set[str] = set()
    for view in batch_views:
        for row in view["alerts"]:
            row["Alert type"] = "CTR"
            alerts.append(row)
        submissions.extend(view["submissions"])
        aggregations.extend(view["aggregations"])
        if view["efile"]:
            efiles.append(view["efile"])
        validation_errors.extend(view["validationErrors"])
        source = view.get("sourceValidation")
        if source and source["dataDir"] not in seen_sources:
            seen_sources.add(source["dataDir"])
            source_validations.append(source)
    try:
        from ctr_a2a.state_store import StateStore
        from ctr_mvp.guide_ops import list_ops_alerts, sync_typed_alerts
        from ctr_ui.source_validation import find_data_dir

        store = StateStore(db_path)
        latest_batch = batches[0]["batch_id"] if batches else "CTR-UI-MULTIDATE"
        data_dir = find_data_dir(batch_id=latest_batch) or (PROJECT_DIR / "data" / "ui_multidate")
        sync_typed_alerts(store, latest_batch, Path(data_dir))
        typed = list_ops_alerts(db_path)
        seen_ids = {row["Alert ID"] for row in alerts}
        ops_by_id = {row["alert_id"]: row for row in typed}
        kept_alerts = []
        for alert in alerts:
            ops = ops_by_id.get(alert["Alert ID"])
            if ops:
                alert["Alert type"] = "CTR"
                alert["Legal hold"] = ops.get("legal_hold") or "N"
                if ops.get("filing_status") == "Obsolete":
                    continue
            kept_alerts.append(alert)
        alerts = kept_alerts
        seen_ids = {row["Alert ID"] for row in alerts}
        for row in typed:
            if row.get("filing_status") == "Obsolete":
                continue
            if row["alert_id"] in seen_ids:
                continue
            alerts.append(_typed_alert_row(row))
            seen_ids.add(row["alert_id"])
    except Exception:
        for row in alerts:
            row.setdefault("Alert type", "CTR")
    dates = {row["Business date"] for row in alerts if row.get("Business date")}
    dates.update(row.get("business_date") for row in aggregations if row.get("business_date"))
    source_dirs = [Path(source["dataDir"]) for source in source_validations]
    source_dirs.extend(path for path in DATA_CANDIDATES if (path / "transactions.csv").exists())
    seen_dirs: set[Path] = set()
    for data_dir in source_dirs:
        resolved = data_dir.resolve()
        if resolved in seen_dirs:
            continue
        seen_dirs.add(resolved)
        tx_path = resolved / "transactions.csv"
        if not tx_path.exists():
            continue
        with tx_path.open(encoding="utf-8", newline="") as handle:
            dates.update(
                row.get("business_date", "")
                for row in csv.DictReader(handle)
                if row.get("business_date")
            )
    dates = sorted(dates)
    _enrich_alert_list_rows(db_path, alerts, source_validations)
    accepted = sum(1 for row in alerts if row["Filing status"] in {"ACK", "DOEP Active ACK", "Complete"})
    authorized = sum(1 for row in alerts if row["Alert status"] == "AUTHORIZED")
    created = len(alerts)
    holds = sum(1 for row in alerts if row["Filing status"] == "Validation hold")
    return {
        "batches": batches,
        "alerts": alerts,
        "submissions": submissions,
        "aggregations": aggregations,
        "efiles": efiles,
        "validationErrors": validation_errors,
        "sourceValidations": source_validations,
        "dates": dates,
        "metrics": {
            "alerts": created,
            "readyToEfile": authorized,
            "validationHolds": holds,
            "ctrCreated": created - holds,
            "submitted": accepted,
            "accepted": accepted,
            "errors": len({(row.get("Category"), row.get("Record ID"), row.get("What is missing")) for row in validation_errors}),
        },
    }


def load_batch_view(db_path: Path, batch_id: str) -> dict[str, Any]:
    with _connect(db_path) as db:
        batch = db.execute("SELECT * FROM batch_execution WHERE batch_id=?", (batch_id,)).fetchone()
        alerts = db.execute(
            """SELECT a.alert_id, a.status AS alert_status, a.completeness_status, a.missing_fields_json,
                      a.created_at, c.candidate_id, c.status AS candidate_status, c.aggregation_key,
                      c.payload_json, p.filing_status AS stored_filing_status, p.bsa_id AS packet_bsa_id,
                      p.xml_path, p.efile_status AS packet_efile_status, p.ack_path, p.updated_at
               FROM ctr_alert a
               JOIN ctr_candidate c ON c.candidate_id = a.candidate_id
               LEFT JOIN filing_packet p ON p.alert_id = a.alert_id
               WHERE a.batch_id=?
               ORDER BY a.created_at, a.alert_id""",
            (batch_id,),
        ).fetchall()
        errors = db.execute(
            "SELECT * FROM processing_error WHERE batch_id=? ORDER BY error_id",
            (batch_id,),
        ).fetchall()
        transactions = db.execute(
            """SELECT * FROM transaction_processing_status
               WHERE batch_id=? AND status='INCOMPLETE'
               ORDER BY transaction_id""",
            (batch_id,),
        ).fetchall()
        aggregations = db.execute(
            "SELECT * FROM ctr_aggregation WHERE batch_id=? ORDER BY business_date, applicable_party_id",
            (batch_id,),
        ).fetchall()
        efile = db.execute("SELECT * FROM efile_batch WHERE batch_id=?", (batch_id,)).fetchone()
        submissions = db.execute(
            "SELECT * FROM fincen_submission WHERE batch_id=? ORDER BY case_id",
            (batch_id,),
        ).fetchall()
        checkpoints = db.execute(
            "SELECT * FROM batch_checkpoint WHERE batch_id=? ORDER BY updated_at, stage",
            (batch_id,),
        ).fetchall()
        tx_counts = db.execute(
            "SELECT status, COUNT(*) AS n FROM transaction_processing_status WHERE batch_id=? GROUP BY status",
            (batch_id,),
        ).fetchall()

    efile_row = dict(efile) if efile else None
    efile_status = efile_row["status"] if efile_row else None
    validation = _json(efile_row.get("validation_json") if efile_row else None, {})
    submission_rows = [dict(row) for row in submissions]
    submission_by_case = {row["case_id"]: row for row in submission_rows}

    alert_rows: list[dict[str, Any]] = []
    submission_rows_for_ui: list[dict[str, Any]] = []
    for row in alerts:
        payload = _json(row["payload_json"], {})
        case_id = payload.get("caseId") or ""
        submission = submission_by_case.get(case_id)
        missing_fields = _json(row["missing_fields_json"], [])
        missing_field_labels = [describe_missing_party_field(item) for item in missing_fields]
        filing_status = _alert_filing_status(
            row["alert_status"],
            row["completeness_status"],
            row["packet_efile_status"] or efile_status,
            submission["status"] if submission else None,
            row["stored_filing_status"],
        )
        business_date = payload.get("businessDate", "")
        alert_rows.append({
            "Alert ID": row["alert_id"],
            "Business date": business_date,
            "Party": payload.get("applicablePartyId", ""),
            "Filing status": filing_status,
            "Validation errors": len(missing_field_labels),
            "Missing fields": "; ".join(missing_field_labels) if missing_field_labels else "",
            "Completeness": row["completeness_status"],
            "Alert status": row["alert_status"],
            "Cash in": payload.get("totalCashIn", 0),
            "Cash out": payload.get("totalCashOut", 0),
            "BSA ID": row["packet_bsa_id"] or (submission["bsa_id"] if submission else ""),
            "Transactions": ", ".join(payload.get("transactionIds") or []),
            "XML path": row["xml_path"] or "",
            "Batch": batch_id,
            "Report aggregator key": row["aggregation_key"] or payload.get("applicablePartyId", ""),
            "Last update date": row["updated_at"] or row["created_at"] or "",
            "Creation date": row["created_at"] or "",
        })
        if submission or filing_status == "ACK":
            submission_rows_for_ui.append({
                "Alert ID": row["alert_id"],
                "Business date": business_date,
                "Party": payload.get("applicablePartyId", ""),
                "Status": "ACK" if (submission and submission["status"] == "ACKNOWLEDGED") or filing_status == "ACK" else (submission["status"] if submission else filing_status),
                "BSA ID": row["packet_bsa_id"] or (submission["bsa_id"] if submission else ""),
                "Updated": submission["updated_at"] if submission else "",
                "Batch": batch_id,
            })

    source_validation = load_source_validation(
        batch_id=batch_id,
        input_count=batch["input_count"] if batch else None,
    )
    validation_errors: list[dict[str, Any]] = []
    if source_validation:
        validation_errors.extend(source_validation["issues"])
    for row in transactions:
        validation_errors.append({
            "Category": "Transaction",
            "Record ID": row["transaction_id"],
            "Record name": row["transaction_id"],
            "Missing field": "",
            "What is missing": row["error_reason"] or "Transaction marked incomplete",
            "Related records": row["error_code"] or "INCOMPLETE",
        })
    for error in validation.get("errors") or []:
        validation_errors.append({
            "Category": "E-file",
            "Record ID": batch_id,
            "Record name": batch_id,
            "Missing field": "",
            "What is missing": error,
            "Related records": validation.get("validationStatus", "EFILE_VALIDATION"),
        })
    for row in errors:
        validation_errors.append({
            "Category": row["stage"].replace("_", " ").title(),
            "Record ID": row["work_item_id"],
            "Record name": row["work_item_id"],
            "Missing field": "",
            "What is missing": row["error_reason"],
            "Related records": row["error_code"],
        })

    accepted = sum(1 for row in submission_rows if row["status"] == "ACKNOWLEDGED")
    authorized = sum(1 for row in alert_rows if row["Alert status"] == "AUTHORIZED")
    created = len(alert_rows)
    holds = sum(1 for row in alert_rows if row["Filing status"] == "Validation hold")
    pipeline = [
        {"step": "Transactions screened", "done": bool(batch), "detail": f"{(batch['successful_count'] if batch else 0)} evaluated"},
        {"step": "CTR alerts created", "done": created > 0, "detail": f"{created} alerts"},
        {"step": "Ready for E-File", "done": authorized > 0, "detail": f"{authorized} authorized"},
        {"step": "CTR XML created", "done": efile_status == "XML_VALIDATED", "detail": efile_status or "Not created"},
        {"step": "IRS", "done": accepted > 0, "detail": "Local mock submission" if accepted else "Not submitted"},
        {"step": "ACK", "done": accepted > 0, "detail": f"{accepted} simulated acknowledgements"},
    ]
    return {
        "batch": dict(batch) if batch else {},
        "alerts": alert_rows,
        "validationErrors": validation_errors,
        "sourceValidation": source_validation,
        "aggregations": [{**dict(row), "batch_id": batch_id} for row in aggregations],
        "efile": ({**efile_row, "batch_id": batch_id} if efile_row else None),
        "validation": validation,
        "submissions": submission_rows_for_ui,
        "checkpoints": [dict(row) for row in checkpoints],
        "transactionCounts": {row["status"]: row["n"] for row in tx_counts},
        "pipeline": pipeline,
        "metrics": {
            "alerts": created,
            "readyToEfile": authorized,
            "validationHolds": holds,
            "ctrCreated": created - holds,
            "submitted": accepted,
            "accepted": accepted,
            "errors": len(validation_errors),
        },
    }


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _enrich_alert_list_rows(
    db_path: Path,
    alerts: list[dict[str, Any]],
    source_validations: list[dict[str, Any]],
) -> None:
    """Fill work-queue columns used on the alert list: branch, TIN, owner, notes, account."""
    data_dir = None
    if source_validations:
        data_dir = Path(source_validations[0]["dataDir"])
    if data_dir is None or not (data_dir / "transactions.csv").exists():
        data_dir = find_data_dir() or (PROJECT_DIR / "data" / "ui_multidate")
    parties = {row.get("party_id", ""): row for row in _read_csv_rows(data_dir / "parties.csv")}
    accounts = {row.get("account_id", ""): row for row in _read_csv_rows(data_dir / "accounts.csv")}
    transactions = {row.get("transaction_id", ""): row for row in _read_csv_rows(data_dir / "transactions.csv")}
    adjustments = {
        row.get("transaction_id", ""): row.get("adjustment_date", "")
        for row in _read_csv_rows(data_dir / "adjustments.csv")
        if row.get("transaction_id")
    }
    notes_by_alert: dict[str, int] = {}
    owner_by_alert: dict[str, str] = {}
    try:
        with _connect(db_path) as db:
            for row in db.execute("SELECT alert_id, COUNT(*) AS n FROM alert_note GROUP BY alert_id").fetchall():
                notes_by_alert[row["alert_id"]] = int(row["n"] or 0)
            for row in db.execute(
                "SELECT source_id, assigned_to FROM work_item WHERE assigned_to IS NOT NULL AND assigned_to <> ''"
            ).fetchall():
                owner_by_alert[row["source_id"]] = row["assigned_to"] or ""
    except Exception:
        notes_by_alert = {}
        owner_by_alert = {}
    for alert in alerts:
        tx_ids = [item.strip() for item in str(alert.get("Transactions") or "").split(",") if item.strip()]
        tx_rows = [transactions[tx_id] for tx_id in tx_ids if tx_id in transactions]
        party_id = str(alert.get("Party") or "")
        party = parties.get(party_id, {})
        account_ids = []
        channels = []
        branches = []
        adjustment_dates = []
        for tx in tx_rows:
            account_id = tx.get("account_id", "")
            if account_id and account_id not in account_ids:
                account_ids.append(account_id)
            channel = tx.get("channel", "")
            if channel and channel not in channels:
                channels.append(channel)
            branch = tx.get("branch_id", "")
            if branch and branch not in branches:
                branches.append(branch)
            if tx.get("transaction_id") in adjustments:
                adjustment_dates.append(adjustments[tx["transaction_id"]])
        account_numbers = [
            accounts.get(account_id, {}).get("account_number") or account_id
            for account_id in account_ids
        ]
        alert.setdefault("Report aggregator key", party_id)
        alert["Branch"] = ", ".join(branches)
        alert["Person TIN"] = alert.get("TIN") or party.get("tin") or ""
        alert["TIN"] = alert.get("TIN") or alert["Person TIN"]
        alert["Owner"] = owner_by_alert.get(alert.get("Alert ID", ""), "")
        alert["Source channel"] = ", ".join(channels)
        alert["Account number"] = ", ".join(account_numbers)
        alert["Has notes"] = "Y" if notes_by_alert.get(alert.get("Alert ID", ""), 0) else "N"
        alert["Stand alone"] = "Y" if len(tx_ids) <= 1 else "N"
        alert["Adjustment date"] = max(adjustment_dates) if adjustment_dates else ""
        alert["Last adjustment date"] = alert["Adjustment date"]
        kind = str(alert.get("Alert type") or "CTR")
        alert["Item type"] = {
            "CTR": "Currency Transaction Report",
            "MIL": "Monetary Instrument Log",
            "DOEP": "Designation of Exempt Person",
        }.get(kind, kind)
        stored_id = str(alert.get("Alert ID") or "")
        alert["Internal alert ID"] = stored_id
        alert["Display ID"] = ui_alert_id(stored_id)
        alert["Item ID"] = alert["Display ID"]
        alert["Person name"] = (
            party.get("legal_name")
            or " ".join(part for part in (party.get("first_name"), party.get("last_name")) if part)
            or party_id
        )
        alert.setdefault("Last update date", alert.get("Creation date") or "")
        alert.setdefault("Creation date", "")
