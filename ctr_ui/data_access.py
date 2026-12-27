"""Read the CTR workflow ledger and present filing-oriented UI records."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from ctr_a2a.state_store import StateStore
from ctr_postgres import ensure_postgres
from ctr_ui.alert_workflow import FILING_STEPS
from ctr_ui.source_validation import DATA_CANDIDATES, describe_missing_party_field, load_source_validation


PROJECT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_LEDGER = PROJECT_DIR / "data" / "runtime" / "ctr_poc.sqlite"


def find_ledger(explicit: str | Path | None = None) -> Path | None:
    try:
        ensure_postgres()
    except Exception:
        return None
    path = Path(explicit) if explicit else DEFAULT_LEDGER
    StateStore(path)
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
    if stored_status in FILING_STEPS:
        return stored_status
    if completeness_status == "INCOMPLETE" or alert_status == "PENDING_REVIEW":
        return "Validation hold"
    if submission_status == "ACKNOWLEDGED" or alert_status == "ACKNOWLEDGED":
        return "FinCEN accepted"
    if alert_status == "SUBMITTED":
        return "Submitted to FinCEN"
    if efile_status == "VALIDATION_FAILED":
        return "E-file validation failed"
    if alert_status == "AUTHORIZED":
        return "Ready to e-file"
    if alert_status == "CREATED":
        return "CTR created"
    if alert_status == "ALERT_FAILED":
        return "Alert creation failed"
    return alert_status.replace("_", " ").title()


def load_operations_view(db_path: Path) -> dict[str, Any]:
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
        alerts.extend(view["alerts"])
        submissions.extend(view["submissions"])
        aggregations.extend(view["aggregations"])
        if view["efile"]:
            efiles.append(view["efile"])
        validation_errors.extend(view["validationErrors"])
        source = view.get("sourceValidation")
        if source and source["dataDir"] not in seen_sources:
            seen_sources.add(source["dataDir"])
            source_validations.append(source)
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
    accepted = sum(1 for row in alerts if row["Filing status"] == "FinCEN accepted")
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
                      p.xml_path, p.efile_status AS packet_efile_status, p.ack_path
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
        })
        if submission or filing_status == "FinCEN accepted":
            submission_rows_for_ui.append({
                "Alert ID": row["alert_id"],
                "Business date": business_date,
                "Party": payload.get("applicablePartyId", ""),
                "Status": "FinCEN accepted" if (submission and submission["status"] == "ACKNOWLEDGED") or filing_status == "FinCEN accepted" else (submission["status"] if submission else filing_status),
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
        {"step": "Ready to e-file", "done": authorized > 0, "detail": f"{authorized} authorized"},
        {"step": "CTR XML created", "done": efile_status == "XML_VALIDATED", "detail": efile_status or "Not created"},
        {"step": "Submitted to FinCEN", "done": accepted > 0, "detail": "Local mock submission" if accepted else "Not submitted"},
        {"step": "FinCEN accepted", "done": accepted > 0, "detail": f"{accepted} simulated acknowledgements"},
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
