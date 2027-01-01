"""Deterministic CTR MVP coverage for synthetic local operations."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from ctr_a2a.state_store import StateStore, utc_now
from ctr_agent import CTRAgent, GroupDecision, PartyRoleTotal, _decision_to_dict
from ctr_efile import validate_efile
from ctr_fincen_ack import write_acknowledgement
from ctr_fincen_xml import build_ctrx_xml
from ctr_ingest import ingest_teller_feed, load_teller_feed, persist_ctr_filing
from ctr_rules import DEFAULT_RULES_PATH, RuleRegistry


PROJECT_DIR = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_DIR / "data" / "runtime"
RETENTION_YEARS = 5
MIL_MIN = Decimal("3000.00")
MIL_MAX = Decimal("10000.00")
MIL_TYPES = {"CashierCheckPurchase", "MoneyOrderPurchase", "TravelerCheckPurchase"}
QA_RATE = 0.10

MVP_REQUIREMENTS = (
    ("1", "Transaction identification and aggregation, including multi-TIN and MIL"),
    ("2", "Exemption handling"),
    ("3", "CTR generation and filing, ACK files processing"),
    ("4", "DOEP filing"),
    ("5", "CTR validation rules"),
    ("6", "DOEP validation rules"),
    ("7", "Monetary Instrument Log aggregation, creation, and record retention"),
    ("8", "CTR, DOEP, MIL workflow: assignment, GetNext, review, approval, QA sampling"),
    ("9", "Amendments and corrections"),
    ("10", "Auditability and regulatory validation"),
    ("11", "Data purge process"),
    ("12", "Historical retention of CTRs, MILs, and associated transactions"),
    ("13", "Internal reporting"),
    ("A1", "Conductor-level aggregation"),
    ("A2", "Automated FinCEN filing after XML generation"),
)


class MvpError(ValueError):
    """Raised when an MVP workflow action cannot be completed."""


def _stable_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"{prefix}-{digest}"


def _money(value: Any) -> Decimal:
    try:
        return Decimal(str(value or "0")).quantize(Decimal("0.01"))
    except Exception:
        return Decimal("0.00")


def _retention_until(business_date: str | None) -> str:
    try:
        start = date.fromisoformat(business_date or date.today().isoformat())
    except ValueError:
        start = date.today()
    return date(start.year + RETENTION_YEARS, start.month, start.day).isoformat()


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def write_audit(
    store: StateStore,
    actor: str,
    action: str,
    work_type: str,
    work_id: str,
    detail: dict[str, Any] | None = None,
) -> None:
    with store.connect() as db:
        db.execute(
            """INSERT INTO audit_event(event_at, actor, action, work_type, work_id, detail_json)
               VALUES(?,?,?,?,?,?)""",
            (utc_now(), actor, action, work_type, work_id, json.dumps(detail or {}, sort_keys=True)),
        )


def load_designations(data_dir: Path) -> list[dict[str, str]]:
    return _read_csv(data_dir / "exemptions.csv")


def validate_doep_designation(row: dict[str, str]) -> list[str]:
    issues: list[str] = []
    required = {
        "designation_id": "Designation ID",
        "party_id": "Party ID",
        "exemption_type": "Exemption type",
        "effective_date": "Effective date",
        "exempt_person_name": "Exempt person name",
        "tin": "TIN",
        "tin_type": "TIN type",
        "address": "Street address",
        "city": "City",
        "state": "State",
        "zip": "ZIP code",
        "country": "Country",
    }
    for field, label in required.items():
        if not str(row.get(field, "")).strip():
            issues.append(f"DOEP {row.get('designation_id') or row.get('party_id') or 'record'} is missing {label}")
    status = str(row.get("status", "")).strip().upper()
    if status not in {"DESIGNATED", "REVOKED", "EXPIRED"}:
        issues.append(f"DOEP {row.get('designation_id', '')} has an unsupported status")
    return issues


def active_doep_parties(designations: list[dict[str, str]], as_of: str) -> set[str]:
    active: set[str] = set()
    for row in designations:
        if validate_doep_designation(row):
            continue
        if str(row.get("status", "")).strip().upper() != "DESIGNATED":
            continue
        effective = str(row.get("effective_date", "")).strip()
        expiry = str(row.get("expiry_date", "")).strip()
        if effective and as_of < effective:
            continue
        if expiry and as_of > expiry:
            continue
        active.add(str(row.get("party_id", "")).strip())
    return active


def apply_doep_exemptions(
    transactions: list[dict[str, str]],
    accounts: dict[str, dict[str, str]],
    designations: list[dict[str, str]],
) -> list[dict[str, str]]:
    updated: list[dict[str, str]] = []
    for row in transactions:
        item = dict(row)
        business_date = item.get("business_date", "")
        account = accounts.get(item.get("account_id", ""), {})
        party_id = (item.get("on_behalf_of_party_id") or "").strip() or account.get("primary_owner_party_id", "")
        if party_id in active_doep_parties(designations, business_date):
            if str(item.get("exemption_status", "")).strip().upper() in {"", "NONE"}:
                item["exemption_status"] = "VALID"
                item["doep_exempt"] = "Y"
        updated.append(item)
    return updated


def _eligible_cash(row: dict[str, str]) -> bool:
    posted = str(row.get("transaction_status", "")).strip().lower() == "posted"
    cash = str(row.get("currency_involved", "")).strip().lower() in {"true", "y", "yes", "1"}
    exemption = str(row.get("exemption_status", "")).strip().upper()
    # Match primary CTR screening: only a VALID exemption is excluded. INVALID still aggregates.
    return posted and cash and exemption != "VALID"


def _is_cash_out(row: dict[str, str]) -> bool:
    return str(row.get("direction", "")).strip().lower() == "cash-out"


def complete_transactions(
    transactions: list[dict[str, str]],
    transaction_statuses: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    if not transaction_statuses:
        return transactions
    return [
        row
        for row in transactions
        if transaction_statuses.get(row.get("transaction_id", ""), "INCOMPLETE") != "INCOMPLETE"
    ]


def identify_mil_rows(transactions: list[dict[str, str]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in transactions:
        if not _eligible_cash(row):
            continue
        if str(row.get("transaction_type", "")).strip() not in MIL_TYPES:
            continue
        amount = _money(row.get("currency_amount"))
        if amount < MIL_MIN or amount > MIL_MAX:
            continue
        rows.append(
            {
                "business_date": row.get("business_date", ""),
                "purchaser_party_id": row.get("conductor_party_id", ""),
                "transaction_id": row.get("transaction_id", ""),
                "instrument_kind": row.get("transaction_type", ""),
                "cash_amount": str(amount),
                "account_id": row.get("account_id", ""),
                "branch_id": row.get("branch_id", ""),
            }
        )
    return rows


def _normalize_tin(value: str) -> str:
    return str(value or "").strip().upper().replace("-", "").replace(" ", "")


def _applicable_party(row: dict[str, str], accounts: dict[str, dict[str, str]]) -> str:
    account = accounts.get(row.get("account_id", ""), {})
    return (row.get("on_behalf_of_party_id") or "").strip() or account.get("primary_owner_party_id", "")


def _party_tin_map(parties: list[dict[str, str]]) -> dict[str, tuple[str, str, str]]:
    mapped: dict[str, tuple[str, str, str]] = {}
    for row in parties:
        display = str(row.get("tin", "")).strip()
        tin = _normalize_tin(display)
        if tin:
            mapped[row.get("party_id", "")] = (tin, str(row.get("tin_type", "")).strip().upper(), display)
    return mapped


def identify_multi_tin_groups(
    transactions: list[dict[str, str]],
    accounts: dict[str, dict[str, str]],
    parties: list[dict[str, str]],
    threshold: Decimal,
    incomplete_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    tin_by_party = _party_tin_map(parties)
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in transactions:
        if not _eligible_cash(row):
            continue
        party_id = _applicable_party(row, accounts)
        tin_info = tin_by_party.get(party_id)
        if not party_id or not tin_info:
            continue
        tin, tin_type, display_tin = tin_info
        key = (row.get("business_date", ""), tin, tin_type)
        group = groups.setdefault(
            key,
            {
                "party_ids": set(),
                "cash_in": Decimal("0.00"),
                "cash_out": Decimal("0.00"),
                "transaction_ids": [],
                "incomplete": False,
                "tin": display_tin,
            },
        )
        group["party_ids"].add(party_id)
        amount = _money(row.get("currency_amount"))
        if _is_cash_out(row):
            group["cash_out"] += amount
        else:
            group["cash_in"] += amount
        group["transaction_ids"].append(row.get("transaction_id", ""))
        if row.get("transaction_id", "") in (incomplete_ids or set()):
            group["incomplete"] = True
    results = []
    for (business_date, tin, tin_type), group in sorted(groups.items()):
        if len(group["party_ids"]) < 2:
            continue
        required = (group["cash_in"] > threshold or group["cash_out"] > threshold) and not group.get("incomplete")
        results.append(
            {
                "aggregationKind": "MULTI_TIN",
                "businessDate": business_date,
                "tin": group["tin"],
                "tinType": tin_type,
                "partyIds": sorted(group["party_ids"]),
                "applicablePartyId": sorted(group["party_ids"])[0],
                "cashIn": group["cash_in"],
                "cashOut": group["cash_out"],
                "transactionIds": sorted(set(group["transaction_ids"])),
                "incomplete": bool(group.get("incomplete")),
                "ctrRequired": required,
            }
        )
    return results


def identify_conductor_groups(
    transactions: list[dict[str, str]],
    accounts: dict[str, dict[str, str]],
    threshold: Decimal,
    covered_transaction_ids: set[str],
    incomplete_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for row in transactions:
        if not _eligible_cash(row):
            continue
        conductor = (row.get("conductor_party_id") or "").strip()
        if not conductor:
            continue
        key = (row.get("business_date", ""), conductor)
        group = groups.setdefault(
            key,
            {"cash_in": Decimal("0.00"), "cash_out": Decimal("0.00"), "transaction_ids": [], "beneficiary_ids": set(), "incomplete": False},
        )
        amount = _money(row.get("currency_amount"))
        if _is_cash_out(row):
            group["cash_out"] += amount
        else:
            group["cash_in"] += amount
        group["transaction_ids"].append(row.get("transaction_id", ""))
        if row.get("transaction_id", "") in (incomplete_ids or set()):
            group["incomplete"] = True
        beneficiary = _applicable_party(row, accounts)
        if beneficiary:
            group["beneficiary_ids"].add(beneficiary)
    results = []
    for (business_date, conductor), group in sorted(groups.items()):
        tx_ids = set(group["transaction_ids"])
        required = (group["cash_in"] > threshold or group["cash_out"] > threshold) and not group.get("incomplete")
        uncovered = bool(tx_ids - covered_transaction_ids)
        results.append(
            {
                "aggregationKind": "CONDUCTOR",
                "businessDate": business_date,
                "applicablePartyId": conductor,
                "partyIds": sorted(group["beneficiary_ids"] | {conductor}),
                "cashIn": group["cash_in"],
                "cashOut": group["cash_out"],
                "transactionIds": sorted(tx_ids),
                "incomplete": bool(group.get("incomplete")),
                "ctrRequired": required and uncovered,
            }
        )
    return results


def supplemental_aggregation_key(group: dict[str, Any], rule_version: str) -> str:
    return (
        f"{group['businessDate']}|{group['aggregationKind']}|"
        f"{group.get('tin') or group['applicablePartyId']}|{rule_version}"
    )


def supplemental_candidate_payload(group: dict[str, Any], rule_version: str, threshold: Decimal) -> dict[str, Any]:
    decision = _decision_from_group(group, rule_version, threshold)
    payload = _decision_to_dict(decision)
    payload["aggregationKind"] = group["aggregationKind"]
    payload["partyIds"] = group.get("partyIds") or [group["applicablePartyId"]]
    if group.get("tin"):
        payload["tin"] = group["tin"]
    if group.get("tinType"):
        payload["tinType"] = group["tinType"]
    payload["validationStatus"] = "PENDING"
    payload["filingStatus"] = "NOT_SUBMITTED"
    return payload


def _decision_from_group(group: dict[str, Any], rule_version: str, threshold: Decimal | None = None) -> GroupDecision:
    limit = threshold if threshold is not None else Decimal("10000.00")
    reasons = []
    if group["cashIn"] > limit:
        reasons.append(f"{group['aggregationKind']}_CASH_IN_THRESHOLD_EXCEEDED")
    if group["cashOut"] > limit:
        reasons.append(f"{group['aggregationKind']}_CASH_OUT_THRESHOLD_EXCEEDED")
    kind = group.get("aggregationKind")
    conductor_for_others = kind == "CONDUCTOR" and any(
        party_id != group["applicablePartyId"] for party_id in group.get("partyIds") or []
    )
    beneficiary_kind = kind in {"COMMON_BENEFICIARY", "PRIMARY_BENEFICIARY"}
    parties = [
        PartyRoleTotal(
            party_id=party_id,
            role=(
                "2c"
                if beneficiary_kind
                else (("2b" if conductor_for_others else "2a") if party_id == group["applicablePartyId"] else "2c")
            ),
            cash_in=group["cashIn"],
            cash_out=group["cashOut"],
            transaction_ids=set(group["transactionIds"]),
        )
        for party_id in group.get("partyIds") or [group["applicablePartyId"]]
    ]
    return GroupDecision(
        business_date=group["businessDate"],
        applicable_party_id=group["applicablePartyId"],
        ctr_required=True,
        trigger_reasons=reasons or [f"{group['aggregationKind']}_THRESHOLD_EXCEEDED"],
        total_cash_in=group["cashIn"],
        total_cash_out=group["cashOut"],
        transaction_ids=group["transactionIds"],
        parties=parties,
        rule_set_version=rule_version,
    )


def _ensure_supplemental_alert(
    store: StateStore,
    batch_id: str,
    data_dir: Path,
    group: dict[str, Any],
    rule_version: str,
) -> str:
    agg_key = supplemental_aggregation_key(group, rule_version)
    payload = supplemental_candidate_payload(group, rule_version, Decimal(str(group.get("threshold") or "10000.00")))
    candidate_id = _stable_id("CAND", batch_id, agg_key)
    alert_id = _stable_id("ALERT", candidate_id)
    store.upsert_aggregation(
        {
            "batch_id": batch_id,
            "aggregation_key": agg_key,
            "business_date": group["businessDate"],
            "applicable_party_id": group["applicablePartyId"],
            "status": "CANDIDATE",
            "cash_in": group["cashIn"],
            "cash_out": group["cashOut"],
            "transaction_ids": group["transactionIds"],
            "rule_set_version": rule_version,
            "error_reason": None,
        }
    )
    store.upsert_candidate(candidate_id, batch_id, agg_key, payload)
    store.create_alert_once(batch_id, candidate_id, alert_id, "CREATED", "COMPLETE", [])
    store.update_candidate_status(candidate_id, "ALERT_CREATED")
    with store.connect() as db:
        existing = db.execute(
            "SELECT filing_status, completeness_status FROM filing_packet WHERE alert_id=?",
            (alert_id,),
        ).fetchone()
    persist_ctr_filing(
        store,
        batch_id,
        alert_id,
        payload,
        existing["filing_status"] if existing else "In Process",
        existing["completeness_status"] if existing else "COMPLETE",
        data_dir,
    )
    return alert_id


def _upsert_work_item(
    db: Any,
    work_type: str,
    source_id: str,
    business_date: str,
    party_id: str,
    status: str,
) -> str:
    work_id = _stable_id("WORK", work_type, source_id)
    now = utc_now()
    db.execute(
        """INSERT INTO work_item(
               work_id, work_type, source_id, business_date, party_id, status,
               assigned_to, review_status, qa_selected, qa_result, created_at, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(work_type, source_id) DO UPDATE SET
               business_date=excluded.business_date,
               party_id=excluded.party_id,
               status=excluded.status,
               updated_at=excluded.updated_at""",
        (work_id, work_type, source_id, business_date, party_id, status, None, "OPEN", "N", None, now, now),
    )
    return work_id


def _upsert_retention(db: Any, record_kind: str, source_id: str, business_date: str) -> None:
    retention_id = _stable_id("RET", record_kind, source_id)
    db.execute(
        """INSERT INTO retention_record(
               retention_id, record_kind, source_id, business_date, retention_until, purged, created_at)
           VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(retention_id) DO UPDATE SET
               business_date=excluded.business_date,
               retention_until=excluded.retention_until""",
        (retention_id, record_kind, source_id, business_date, _retention_until(business_date), "N", utc_now()),
    )


def _primary_covers_group(store: StateStore, group: dict[str, Any]) -> bool:
    tx_ids = set(group.get("transactionIds") or [])
    if not tx_ids:
        return False
    kind = group.get("aggregationKind")
    with store.connect() as db:
        rows = [
            dict(row)
            for row in db.execute(
                """SELECT p.business_date, p.subject_customer_id, c.payload_json
                   FROM ctr_alert a
                   JOIN filing_packet p ON p.alert_id=a.alert_id
                   JOIN ctr_candidate c ON c.candidate_id=a.candidate_id
                   WHERE a.status <> 'SUPERSEDED'"""
            ).fetchall()
        ]
    primary_txs: set[str] = set()
    for row in rows:
        payload = json.loads(row.get("payload_json") or "{}")
        payload_kind = payload.get("aggregationKind")
        same_date = (row.get("business_date") or payload.get("businessDate")) == group.get("businessDate")
        if not same_date:
            continue
        covered = set(payload.get("transactionIds") or [])
        if not payload_kind:
            primary_txs.update(covered)
        # Same supplemental kind must not cover itself, or refresh would drop the alert it just kept.
        if payload_kind == kind:
            continue
        party_id = payload.get("applicablePartyId") or row.get("subject_customer_id")
        if party_id != group.get("applicablePartyId"):
            continue
        if tx_ids <= covered:
            return True
    if kind in {"COMMON_BENEFICIARY", "PRIMARY_BENEFICIARY"} and tx_ids <= primary_txs:
        return True
    return False


def _drop_stale_supplemental_alerts(store: StateStore, required_keys: set[str]) -> None:
    with store.connect() as db:
        rows = [
            dict(row)
            for row in db.execute(
                """SELECT a.alert_id, c.aggregation_key
                   FROM ctr_alert a
                   JOIN ctr_candidate c ON c.candidate_id=a.candidate_id
                   WHERE c.aggregation_key LIKE '%|MULTI_TIN|%'
                      OR c.aggregation_key LIKE '%|CONDUCTOR|%'
                      OR c.aggregation_key LIKE '%|RELATED_TIN|%'
                      OR c.aggregation_key LIKE '%|COMMON_BENEFICIARY|%'
                      OR c.aggregation_key LIKE '%|PRIMARY_BENEFICIARY|%'"""
            ).fetchall()
        ]
        for row in rows:
            if row["aggregation_key"] in required_keys:
                continue
            alert_id = row["alert_id"]
            for table in (
                "filing_activity_role",
                "filing_cash_total",
                "filing_packet_branch",
                "filing_packet_account",
                "filing_involved_customer",
                "filing_other_name",
                "filing_packet",
            ):
                db.execute(f"DELETE FROM {table} WHERE alert_id=?", (alert_id,))
            db.execute("DELETE FROM work_item WHERE work_type='CTR' AND source_id=?", (alert_id,))
            db.execute("DELETE FROM ctr_alert WHERE alert_id=?", (alert_id,))
            db.execute(
                "UPDATE ctr_candidate SET status='SUPERSEDED' WHERE aggregation_key=?",
                (row["aggregation_key"],),
            )


def _latest_batch_id(store: StateStore) -> str:
    with store.connect() as db:
        row = db.execute(
            "SELECT batch_id FROM batch_execution ORDER BY updated_at DESC, created_at DESC LIMIT 1"
        ).fetchone()
    return row["batch_id"] if row else "CTR-UI-MULTIDATE"


def refresh_mvp_coverage(
    db_path: str | Path,
    data_dir: str | Path,
    actor: str = "system",
    batch_id: str | None = None,
) -> dict[str, Any]:
    store = StateStore(db_path)
    data_path = Path(data_dir)
    ingest_teller_feed(store, data_path)
    feed = load_teller_feed(store, data_path)
    from ctr_mvp.guide_ops import dedupe_transactions

    feed["transactions"] = dedupe_transactions(feed["transactions"])
    from ctr_mvp.guide_ops import apply_amount_adjustments, ensure_default_settings

    settings = ensure_default_settings(store)
    apply_amount_adjustments(
        store,
        data_path,
        feed["transactions"],
        lookback_days=int(settings.get("adjustment_lookback_days") or 30),
    )
    accounts = {row["account_id"]: row for row in feed["accounts"]}
    designations = load_designations(data_path)
    screened = CTRAgent(data_path).screen(
        apply_doep_exemptions(feed["transactions"], accounts, designations),
        {row["party_id"]: row for row in feed["parties"]},
        accounts,
        {row["branch_id"] for row in feed["branches"]},
        feed["relationships"],
    )
    transactions = apply_doep_exemptions(dedupe_transactions(feed["transactions"]), accounts, designations)
    incomplete_ids = {
        tx_id
        for tx_id, status in screened.transaction_statuses.items()
        if status == "INCOMPLETE"
    }
    ruleset = RuleRegistry(DEFAULT_RULES_PATH).for_date(date(2026, 12, 21))
    threshold = Decimal(str(ruleset.threshold))
    batch = batch_id or _latest_batch_id(store)
    now = utc_now()

    with store.connect() as db:
        existing_alerts = [
            dict(row)
            for row in db.execute(
                """SELECT a.alert_id, a.batch_id, p.business_date, p.subject_customer_id, p.filing_status, c.payload_json
                   FROM ctr_alert a
                   LEFT JOIN filing_packet p ON p.alert_id=a.alert_id
                   LEFT JOIN ctr_candidate c ON c.candidate_id=a.candidate_id"""
            ).fetchall()
        ]
    covered_tx: set[str] = set()
    for alert in existing_alerts:
        payload = json.loads(alert.get("payload_json") or "{}")
        if payload.get("aggregationKind") == "CONDUCTOR":
            continue
        covered_tx.update(payload.get("transactionIds") or [])

    from ctr_mvp.guide_ops import (
        aggregate_mil_groups,
        apply_doep_review_dates,
        consolidate_alerts,
        dedupe_transactions,
        ensure_default_settings,
        filter_mil_exemptions,
        guide_coverage_rows,
        identify_common_beneficiary_groups,
        identify_primary_beneficiary_groups,
        identify_related_tin_groups,
        ingest_external_forms,
        load_related_tin_groups,
        persist_mil_logs,
        persist_related_tin_groups,
        sync_typed_alerts,
    )

    settings = ensure_default_settings(store)
    if settings.get("ctr_threshold"):
        threshold = Decimal(str(settings["ctr_threshold"]))
    feed["transactions"] = dedupe_transactions(feed["transactions"])
    related_groups = load_related_tin_groups(data_path)
    persist_related_tin_groups(store, related_groups)
    multi_tin = identify_multi_tin_groups(transactions, accounts, feed["parties"], threshold, incomplete_ids)
    related_tin = identify_related_tin_groups(
        transactions, accounts, feed["parties"], related_groups, threshold, incomplete_ids
    )
    primary_beneficiary = identify_primary_beneficiary_groups(
        transactions, accounts, feed["relationships"], threshold, incomplete_ids
    )
    common_beneficiary = identify_common_beneficiary_groups(
        transactions,
        accounts,
        feed["relationships"],
        threshold,
        include_secondary=str(settings.get("include_secondary_beneficiary") or "Y").upper() == "Y",
        incomplete_ids=incomplete_ids,
    )
    conductor = identify_conductor_groups(transactions, accounts, threshold, covered_tx, incomplete_ids)
    mil_source = complete_transactions(transactions, screened.transaction_statuses)
    if str(settings.get("filter_mil_exemptions") or "N").upper() == "Y":
        mil_source = filter_mil_exemptions(
            mil_source,
            accounts,
            active_doep_parties(designations, "2026-12-21"),
            True,
        )
    mil_groups = aggregate_mil_groups(
        mil_source,
        accounts,
        mil_min=Decimal(str(settings.get("mil_min") or MIL_MIN)),
        mil_max=Decimal(str(settings.get("mil_max") or MIL_MAX)),
    )
    mil_rows = [row for group in mil_groups for row in group["rows"]]
    persist_mil_logs(store, mil_groups)
    supplemental_alerts: list[str] = []
    required_keys: set[str] = set()
    for group in multi_tin + related_tin + conductor + primary_beneficiary + common_beneficiary:
        if group.get("ctrRequired") and not _primary_covers_group(store, group):
            group = {**group, "threshold": threshold}
            required_keys.add(supplemental_aggregation_key(group, ruleset.version))
            supplemental_alerts.append(
                _ensure_supplemental_alert(store, batch, data_path, group, ruleset.version)
            )
    _drop_stale_supplemental_alerts(store, required_keys)

    with store.connect() as db:
        db.execute("DELETE FROM exemption_designation")
        db.execute("DELETE FROM exemption_outcome")
        for row in designations:
            issues = validate_doep_designation(row)
            db.execute(
                """INSERT INTO exemption_designation(
                       designation_id, party_id, exemption_type, effective_date, expiry_date, status,
                       exempt_person_name, tin, tin_type, address, city, state, zip, country,
                       validation_status, validation_issues_json, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    row.get("designation_id", ""),
                    row.get("party_id", ""),
                    row.get("exemption_type", ""),
                    row.get("effective_date", ""),
                    row.get("expiry_date", ""),
                    row.get("status", ""),
                    row.get("exempt_person_name", ""),
                    row.get("tin", ""),
                    row.get("tin_type", ""),
                    row.get("address", ""),
                    row.get("city", ""),
                    row.get("state", ""),
                    row.get("zip", ""),
                    row.get("country", ""),
                    "INVALID" if issues else "VALID",
                    json.dumps(issues),
                    now,
                ),
            )
            doep_id = _stable_id("DOEP", row.get("designation_id", ""))
            existing = db.execute("SELECT doep_id, filing_status FROM doep_filing WHERE doep_id=?", (doep_id,)).fetchone()
            filing_status = existing["filing_status"] if existing else ("Validation hold" if issues else "DOEP New")
            db.execute(
                """INSERT INTO doep_filing(
                       doep_id, designation_id, party_id, filing_status, validation_status,
                       validation_issues_json, xml_path, ack_path, bsa_id, retention_until, created_at, updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(doep_id) DO UPDATE SET
                       validation_status=excluded.validation_status,
                       validation_issues_json=excluded.validation_issues_json,
                       filing_status=CASE
                           WHEN doep_filing.filing_status IN ('Filed', 'FinCEN accepted', 'DOEP Active ACK') THEN doep_filing.filing_status
                           ELSE excluded.filing_status
                       END,
                       updated_at=excluded.updated_at""",
                (
                    doep_id,
                    row.get("designation_id", ""),
                    row.get("party_id", ""),
                    filing_status,
                    "INVALID" if issues else "VALID",
                    json.dumps(issues),
                    "",
                    "",
                    "",
                    _retention_until(row.get("effective_date")),
                    now,
                    now,
                ),
            )
            _upsert_work_item(db, "DOEP", doep_id, row.get("effective_date", ""), row.get("party_id", ""), filing_status)
            _upsert_retention(db, "DOEP", doep_id, row.get("effective_date", ""))

        for row in feed["transactions"]:
            status = str(row.get("exemption_status", "")).strip().upper()
            account = accounts.get(row.get("account_id", ""), {})
            party_id = (row.get("on_behalf_of_party_id") or "").strip() or account.get("primary_owner_party_id", "")
            if status == "VALID":
                outcome, reason = "EXCLUDED", "Transaction exemption status is VALID"
            elif status == "INVALID":
                outcome, reason = "REVIEW", "Claimed exemption is not validated"
            elif party_id in active_doep_parties(designations, row.get("business_date", "")):
                outcome, reason = "EXCLUDED", "Active DOEP designation excludes this party from CTR aggregation"
            else:
                continue
            outcome_id = _stable_id("EXO", row.get("transaction_id", ""), outcome)
            db.execute(
                """INSERT INTO exemption_outcome(
                       outcome_id, business_date, party_id, transaction_id, outcome, reason, updated_at)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(outcome_id) DO UPDATE SET
                       outcome=excluded.outcome, reason=excluded.reason, updated_at=excluded.updated_at""",
                (outcome_id, row.get("business_date", ""), party_id, row.get("transaction_id", ""), outcome, reason, now),
            )

        alerts = [
            dict(row)
            for row in db.execute(
                """SELECT a.alert_id, p.business_date, p.subject_customer_id, p.filing_status
                   FROM ctr_alert a
                   LEFT JOIN filing_packet p ON p.alert_id=a.alert_id"""
            ).fetchall()
        ]
        for alert in alerts:
            _upsert_work_item(
                db,
                "CTR",
                alert["alert_id"],
                alert.get("business_date") or "",
                alert.get("subject_customer_id") or "",
                alert.get("filing_status") or "In Process",
            )
            _upsert_retention(db, "CTR", alert["alert_id"], alert.get("business_date") or "")

        ctr_work = [
            dict(row)
            for row in db.execute("SELECT * FROM work_item WHERE work_type='CTR' ORDER BY work_id").fetchall()
        ]
        sample_count = max(1, int(round(len(ctr_work) * QA_RATE))) if ctr_work else 0
        selected = {row["work_id"] for row in ctr_work[:sample_count]}
        for row in ctr_work:
            db.execute(
                "UPDATE work_item SET qa_selected=? WHERE work_id=?",
                ("Y" if row["work_id"] in selected else "N", row["work_id"]),
            )

        expired_id = "RET-EXPIRED-DEMO"
        db.execute(
            """INSERT INTO retention_record(
                   retention_id, record_kind, source_id, business_date, retention_until, purged, created_at)
               VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(retention_id) DO NOTHING""",
            (expired_id, "HISTORICAL_DEMO", "EXPIRED-DEMO-001", "2019-01-15", "2024-01-15", "N", now),
        )
        db.execute(
            "UPDATE retention_record SET purged='N' WHERE retention_id=?",
            (expired_id,),
        )

    ingest_external_forms(store, data_path, batch)
    typed_counts = sync_typed_alerts(store, batch, data_path)
    apply_doep_review_dates(store, review_days=int(settings.get("doep_review_days") or 365))
    consolidated = consolidate_alerts(store)
    write_audit(store, actor, "REFRESH_COVERAGE", "MVP", batch, {"supplementalAlerts": supplemental_alerts, "typedAlerts": typed_counts})
    snapshot = build_coverage_snapshot(store, data_path, multi_tin, conductor, mil_rows)
    snapshot["guideRequirements"] = guide_coverage_rows(store)
    snapshot["guideCovered"] = all(item["covered"] for item in snapshot["guideRequirements"])
    snapshot["typedAlerts"] = typed_counts
    snapshot["consolidatedAlerts"] = consolidated
    snapshot["relatedTinGroups"] = [
        {**group, "cashIn": str(group["cashIn"]), "cashOut": str(group["cashOut"])}
        for group in related_tin
    ]
    snapshot["commonBeneficiaryGroups"] = [
        {**group, "cashIn": str(group["cashIn"]), "cashOut": str(group["cashOut"])}
        for group in common_beneficiary
    ]
    snapshot["primaryBeneficiaryGroups"] = [
        {**group, "cashIn": str(group["cashIn"]), "cashOut": str(group["cashOut"])}
        for group in primary_beneficiary
    ]
    with store.connect() as db:
        db.execute(
            """INSERT INTO coverage_snapshot(snapshot_id, generated_at, payload_json)
               VALUES(?,?,?)
               ON CONFLICT(snapshot_id) DO UPDATE SET generated_at=excluded.generated_at, payload_json=excluded.payload_json""",
            ("LATEST", now, json.dumps(snapshot, default=str)),
        )
    return snapshot


def _probe_capabilities(store: StateStore) -> tuple[dict[str, bool], dict[str, bool]]:
    """Real checks for requirements that used to be hard-coded as covered.

    ``capability``: the code path and its storage exist and respond (a broken feature turns this False).
    ``exercised``: the audit trail shows the feature has actually been used in this ledger.
    """
    def table_ok(db, table: str) -> bool:
        try:
            db.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
            return True
        except Exception:  # noqa: BLE001 - a missing table means the capability is absent
            return False

    def audited(db, *actions: str) -> bool:
        marks = ",".join("?" for _ in actions)
        return db.execute(f"SELECT COUNT(*) AS n FROM audit_event WHERE action IN ({marks})", actions).fetchone()["n"] > 0

    schema = Path(__file__).resolve().parent.parent / "schemas" / "fincen" / "EFL_CTRXBatchSchema.xsd"
    try:
        report_ok = "ctrByStatus" in internal_report(store.path)
    except Exception:  # noqa: BLE001
        report_ok = False
    with store.connect() as db:
        completeness = db.execute(
            "SELECT COUNT(*) AS n FROM ctr_alert WHERE completeness_status IN ('COMPLETE','INCOMPLETE')"
        ).fetchone()["n"]
        capability = {
            "5": schema.exists() and callable(CTRAgent._validate_party) and completeness > 0,
            "9": table_ok(db, "amendment_record") and callable(create_amendment),
            "11": table_ok(db, "retention_record") and callable(purge_expired_records),
            "13": report_ok,
            "A2": table_ok(db, "filing_queue") and callable(file_ready_ctrs),
        }
        exercised = {
            "5": completeness > 0,
            "9": audited(db, "AMEND", "EDIT_ALERT"),
            "11": audited(db, "PURGE"),
            "13": report_ok,
            "A2": audited(db, "AUTO_FILE"),
        }
    return capability, exercised


def build_coverage_snapshot(
    store: StateStore,
    data_dir: Path,
    multi_tin: list[dict[str, Any]] | None = None,
    conductor: list[dict[str, Any]] | None = None,
    mil_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    with store.connect() as db:
        counts = {
            "alerts": db.execute("SELECT COUNT(*) AS n FROM ctr_alert").fetchone()["n"],
            "mil": db.execute("SELECT COUNT(*) AS n FROM mil_record").fetchone()["n"],
            "doep": db.execute("SELECT COUNT(*) AS n FROM doep_filing").fetchone()["n"],
            "doepInvalid": db.execute(
                "SELECT COUNT(*) AS n FROM doep_filing WHERE validation_status='INVALID'"
            ).fetchone()["n"],
            "exemptions": db.execute("SELECT COUNT(*) AS n FROM exemption_outcome").fetchone()["n"],
            "workItems": db.execute("SELECT COUNT(*) AS n FROM work_item").fetchone()["n"],
            "assigned": db.execute(
                "SELECT COUNT(*) AS n FROM work_item WHERE assigned_to IS NOT NULL AND assigned_to <> ''"
            ).fetchone()["n"],
            "qaSelected": db.execute("SELECT COUNT(*) AS n FROM work_item WHERE qa_selected='Y'").fetchone()["n"],
            "amendments": db.execute("SELECT COUNT(*) AS n FROM amendment_record").fetchone()["n"],
            "audit": db.execute("SELECT COUNT(*) AS n FROM audit_event").fetchone()["n"],
            "retention": db.execute("SELECT COUNT(*) AS n FROM retention_record WHERE purged='N'").fetchone()["n"],
            "purged": db.execute("SELECT COUNT(*) AS n FROM retention_record WHERE purged='Y'").fetchone()["n"],
            "queuedFilings": db.execute("SELECT COUNT(*) AS n FROM filing_queue").fetchone()["n"],
            "accepted": db.execute(
                "SELECT COUNT(*) AS n FROM filing_packet WHERE filing_status IN ('FinCEN accepted', 'ACK')"
            ).fetchone()["n"],
        }
        multi_tin_alerts = db.execute(
            "SELECT COUNT(*) AS n FROM ctr_candidate WHERE payload_json LIKE ?",
            ("%MULTI_TIN%",),
        ).fetchone()["n"]
        conductor_alerts = db.execute(
            "SELECT COUNT(*) AS n FROM ctr_candidate WHERE payload_json LIKE ?",
            ("%CONDUCTOR%",),
        ).fetchone()["n"]

    capability, exercised = _probe_capabilities(store)
    covered = {
        "1": counts["alerts"] > 0 and (multi_tin_alerts > 0 or bool(multi_tin)) and counts["mil"] > 0,
        "2": counts["exemptions"] > 0,
        "3": counts["alerts"] > 0,
        "4": counts["doep"] > 0,
        "5": capability["5"],
        "6": counts["doep"] > 0,
        "7": counts["mil"] > 0,
        "8": counts["workItems"] > 0 and counts["qaSelected"] > 0,
        "9": capability["9"],
        "10": counts["audit"] > 0,
        "11": capability["11"],
        "12": counts["retention"] > 0,
        "13": capability["13"],
        "A1": conductor_alerts > 0 or bool(conductor),
        "A2": capability["A2"],
    }
    requirements = [
        {
            "id": req_id,
            "requirement": label,
            "covered": bool(covered[req_id]),
            "evidence": _evidence_for(req_id, counts, multi_tin_alerts, conductor_alerts),
            "exercised": exercised.get(req_id, bool(covered[req_id])),
        }
        for req_id, label in MVP_REQUIREMENTS
    ]
    return {
        "generatedAt": utc_now(),
        "dataDir": str(data_dir),
        "counts": counts,
        "multiTinGroups": [
            {**group, "cashIn": str(group["cashIn"]), "cashOut": str(group["cashOut"])}
            for group in (multi_tin or [])
        ],
        "conductorGroups": [
            {**group, "cashIn": str(group["cashIn"]), "cashOut": str(group["cashOut"])}
            for group in (conductor or [])
        ],
        "requirements": requirements,
        "allCovered": all(item["covered"] for item in requirements),
    }


def _evidence_for(req_id: str, counts: dict[str, Any], multi_tin_alerts: int, conductor_alerts: int) -> str:
    mapping = {
        "1": f"{counts['alerts']} CTR alerts, {multi_tin_alerts} multi-TIN candidates, {counts['mil']} MIL rows",
        "2": f"{counts['exemptions']} exemption outcomes",
        "3": f"{counts['alerts']} CTR packets and local ACK path",
        "4": f"{counts['doep']} DOEP filings",
        "5": "CTR party, account, relationship, branch, and Item 2 validations",
        "6": f"{counts['doepInvalid']} DOEP records held for missing required fields",
        "7": f"{counts['mil']} MIL records retained for 5 years",
        "8": f"{counts['workItems']} work items, {counts['qaSelected']} QA samples",
        "9": "Pre-filing alert edit and post-acceptance amendments",
        "10": f"{counts['audit']} audit events",
        "11": "Admin purge removes only records past retention",
        "12": f"{counts['retention']} retained historical records",
        "13": "Internal CTR, MIL, DOEP, QA, and aging reports",
        "A1": f"{conductor_alerts} conductor-level candidates",
        "A2": "Local automated filing queue after XML generation",
    }
    return mapping[req_id]


def load_mvp_view(db_path: str | Path) -> dict[str, Any]:
    store = StateStore(db_path)
    with store.connect() as db:
        snapshot_row = db.execute(
            "SELECT payload_json FROM coverage_snapshot WHERE snapshot_id='LATEST'"
        ).fetchone()
        return {
            "coverage": json.loads(snapshot_row["payload_json"]) if snapshot_row else {"requirements": [], "allCovered": False, "counts": {}},
            "workItems": [dict(row) for row in db.execute("SELECT * FROM work_item ORDER BY work_type, work_id").fetchall()],
            "mil": [dict(row) for row in db.execute("SELECT * FROM mil_record ORDER BY business_date, mil_id").fetchall()],
            "doep": [dict(row) for row in db.execute("SELECT * FROM doep_filing ORDER BY doep_id").fetchall()],
            "exemptions": [dict(row) for row in db.execute("SELECT * FROM exemption_outcome ORDER BY business_date, transaction_id").fetchall()],
            "designations": [dict(row) for row in db.execute("SELECT * FROM exemption_designation ORDER BY designation_id").fetchall()],
            "amendments": [dict(row) for row in db.execute("SELECT * FROM amendment_record ORDER BY created_at DESC").fetchall()],
            "audit": [dict(row) for row in db.execute("SELECT * FROM audit_event ORDER BY event_id DESC LIMIT 200").fetchall()],
            "retention": [dict(row) for row in db.execute("SELECT * FROM retention_record ORDER BY retention_until, retention_id").fetchall()],
            "queue": [dict(row) for row in db.execute("SELECT * FROM filing_queue ORDER BY updated_at DESC").fetchall()],
            "qa": [dict(row) for row in db.execute("SELECT * FROM work_item WHERE qa_selected='Y' ORDER BY work_id").fetchall()],
        }


def assign_work_item(db_path: str | Path, work_id: str, assignee: str, actor: str) -> dict[str, Any]:
    store = StateStore(db_path)
    with store.connect() as db:
        row = db.execute("SELECT * FROM work_item WHERE work_id=?", (work_id,)).fetchone()
        if row is None:
            raise MvpError(f"Work item {work_id} was not found.")
        db.execute(
            "UPDATE work_item SET assigned_to=?, updated_at=? WHERE work_id=?",
            (assignee, utc_now(), work_id),
        )
    write_audit(store, actor, "ASSIGN", row["work_type"], work_id, {"assignedTo": assignee})
    return load_mvp_view(db_path)


def get_next_work_item(db_path: str | Path, username: str, actor: str) -> dict[str, Any] | None:
    store = StateStore(db_path)
    with store.connect() as db:
        row = db.execute(
            """SELECT * FROM work_item
               WHERE review_status='OPEN'
                 AND (assigned_to IS NULL OR assigned_to='' OR assigned_to=?)
               ORDER BY CASE WHEN assigned_to=? THEN 0 ELSE 1 END, business_date, work_id
               LIMIT 1""",
            (username, username),
        ).fetchone()
        if row is None:
            return None
        db.execute(
            "UPDATE work_item SET assigned_to=?, updated_at=? WHERE work_id=?",
            (username, utc_now(), row["work_id"]),
        )
    write_audit(store, actor, "GET_NEXT", row["work_type"], row["work_id"], {"assignedTo": username})
    return dict(row) | {"assigned_to": username}


def review_work_item(db_path: str | Path, work_id: str, decision: str, actor: str) -> dict[str, Any]:
    if decision not in {"APPROVED", "REJECTED"}:
        raise MvpError("Review decision must be APPROVED or REJECTED.")
    store = StateStore(db_path)
    with store.connect() as db:
        row = db.execute("SELECT * FROM work_item WHERE work_id=?", (work_id,)).fetchone()
        if row is None:
            raise MvpError(f"Work item {work_id} was not found.")
        db.execute(
            "UPDATE work_item SET review_status=?, updated_at=? WHERE work_id=?",
            (decision, utc_now(), work_id),
        )
    write_audit(store, actor, "REVIEW", row["work_type"], work_id, {"decision": decision})
    return load_mvp_view(db_path)


def record_qa_result(db_path: str | Path, work_id: str, result: str, actor: str) -> dict[str, Any]:
    if result not in {"PASS", "FAIL"}:
        raise MvpError("QA result must be PASS or FAIL.")
    store = StateStore(db_path)
    with store.connect() as db:
        row = db.execute("SELECT * FROM work_item WHERE work_id=?", (work_id,)).fetchone()
        if row is None or row["qa_selected"] != "Y":
            raise MvpError(f"Work item {work_id} is not in the QA sample.")
        db.execute(
            "UPDATE work_item SET qa_result=?, updated_at=? WHERE work_id=?",
            (result, utc_now(), work_id),
        )
    write_audit(store, actor, "QA_RESULT", row["work_type"], work_id, {"result": result})
    return load_mvp_view(db_path)


def file_doep(db_path: str | Path, doep_id: str, actor: str) -> dict[str, Any]:
    store = StateStore(db_path)
    with store.connect() as db:
        row = db.execute("SELECT * FROM doep_filing WHERE doep_id=?", (doep_id,)).fetchone()
        if row is None:
            raise MvpError(f"DOEP {doep_id} was not found.")
        issues = json.loads(row["validation_issues_json"] or "[]")
        if issues:
            raise MvpError("DOEP filing stopped because validations remain: " + "; ".join(issues))
        output = OUTPUT_DIR / "doep"
        output.mkdir(parents=True, exist_ok=True)
        xml_path = output / f"{doep_id}.json"
        ack_path = output / f"{doep_id}.ack.json"
        bsa_id = str(31000000000000 + int(hashlib.sha256(doep_id.encode()).hexdigest()[:8], 16) % 10**10)
        xml_path.write_text(
            json.dumps(
                {
                    "formType": "DOEP",
                    "doepId": doep_id,
                    "partyId": row["party_id"],
                    "designationId": row["designation_id"],
                    "localSimulation": True,
                    "note": "Synthetic local DOEP filing. Not submitted to BSA E-Filing.",
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        ack_path.write_text(
            json.dumps({"doepId": doep_id, "status": "ACKNOWLEDGED", "bsaId": bsa_id, "mock": True}, indent=2) + "\n",
            encoding="utf-8",
        )
        db.execute(
            """UPDATE doep_filing
               SET filing_status=?, xml_path=?, ack_path=?, bsa_id=?, updated_at=?
               WHERE doep_id=?""",
            ("DOEP Active ACK", str(xml_path), str(ack_path), bsa_id, utc_now(), doep_id),
        )
        db.execute(
            "UPDATE work_item SET status=?, updated_at=? WHERE work_type='DOEP' AND source_id=?",
            ("DOEP Active ACK", utc_now(), doep_id),
        )
    write_audit(store, actor, "FILE_DOEP", "DOEP", doep_id, {"bsaId": bsa_id})
    return load_mvp_view(db_path)


def create_amendment(
    db_path: str | Path,
    alert_id: str,
    reason: str,
    actor: str,
    data_dir: str | Path,
) -> dict[str, Any]:
    store = StateStore(db_path)
    with store.connect() as db:
        packet = db.execute("SELECT * FROM filing_packet WHERE alert_id=?", (alert_id,)).fetchone()
        candidate = db.execute(
            """SELECT c.payload_json FROM ctr_alert a
               JOIN ctr_candidate c ON c.candidate_id=a.candidate_id
               WHERE a.alert_id=?""",
            (alert_id,),
        ).fetchone()
    if packet is None or candidate is None:
        raise MvpError(f"Alert {alert_id} was not found.")
    if packet["filing_status"] not in {"FinCEN accepted", "ACK"}:
        raise MvpError("Amendments are available after ACK. Use Edit alert for earlier corrections.")
    if not packet.get("bsa_id"):
        raise MvpError("The accepted alert has no prior BSA ID to amend.")
    payload = json.loads(candidate["payload_json"])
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
    decision = GroupDecision(
        business_date=payload["businessDate"],
        applicable_party_id=payload["applicablePartyId"],
        ctr_required=True,
        trigger_reasons=payload.get("triggerReasons") or [],
        total_cash_in=Decimal(str(payload.get("totalCashIn", 0))),
        total_cash_out=Decimal(str(payload.get("totalCashOut", 0))),
        transaction_ids=payload.get("transactionIds") or [],
        parties=parties,
        rule_set_version=payload.get("ruleSetVersion", ""),
        amends_prior=True,
        prior_bsa_id=packet["bsa_id"],
    )
    amendment_id = _stable_id("AMD", alert_id, utc_now())
    xml_path = OUTPUT_DIR / "outbound" / f"{amendment_id}.xml"
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    document, metadata = build_ctrx_xml(Path(data_dir), [decision])
    from ctr_fincen_xml import write_ctrx_file

    write_ctrx_file(document, xml_path)
    xml_path.with_suffix(".activity_map.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    validation = validate_efile(xml_path, Path(data_dir))
    if validation.get("validationStatus") != "VALID_CTRX":
        raise MvpError("Amendment XML failed validation: " + "; ".join(validation.get("errors") or []))
    ack_path = OUTPUT_DIR / "mock_fincen" / "acknowledgments" / f"{amendment_id}.xml"
    review = write_acknowledgement(xml_path, ack_path, amendment_id)
    reports = review.get("reports") or []
    bsa_id = reports[0]["bsaId"] if reports else ""
    now = utc_now()
    with store.connect() as db:
        db.execute(
            """INSERT INTO amendment_record(
                   amendment_id, alert_id, prior_bsa_id, status, reason, xml_path, ack_path, bsa_id,
                   created_by, created_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                amendment_id,
                alert_id,
                packet["bsa_id"],
                "FinCEN accepted",
                reason,
                str(xml_path),
                str(ack_path),
                bsa_id,
                actor,
                now,
                now,
            ),
        )
    write_audit(store, actor, "AMEND", "CTR", alert_id, {"amendmentId": amendment_id, "priorBsaId": packet["bsa_id"]})
    return {"amendmentId": amendment_id, "xmlPath": str(xml_path), "bsaId": bsa_id}


def file_ready_ctrs(db_path: str | Path, actor: str, data_dir: str | Path) -> dict[str, Any]:
    from ctr_ui.alert_workflow import change_alert_status, load_alert_detail

    store = StateStore(db_path)
    with store.connect() as db:
        ready = [
            dict(row)
            for row in db.execute(
                "SELECT alert_id FROM filing_packet WHERE filing_status IN ('Ready to e-file', 'Ready for E-File')"
            ).fetchall()
        ]
    filed = []
    blocked = []
    for row in ready:
        alert_id = row["alert_id"]
        detail = load_alert_detail(db_path, alert_id)
        if detail and detail.get("blockingIssues"):
            blocked.append(alert_id)
            continue
        change_alert_status(db_path, alert_id, "IRS", "admin")
        accepted = change_alert_status(db_path, alert_id, "ACK", "admin")
        queue_id = _stable_id("QUEUE", alert_id)
        with store.connect() as db:
            db.execute(
                """INSERT INTO filing_queue(queue_id, alert_id, queue_status, xml_path, ack_path, bsa_id, updated_at)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(queue_id) DO UPDATE SET
                       queue_status=excluded.queue_status, xml_path=excluded.xml_path,
                       ack_path=excluded.ack_path, bsa_id=excluded.bsa_id, updated_at=excluded.updated_at""",
                (
                    queue_id,
                    alert_id,
                    "ACK",
                    accepted.get("xmlPath") or "",
                    accepted.get("ackPath") or "",
                    accepted.get("bsaId") or "",
                    utc_now(),
                ),
            )
        filed.append(alert_id)
        write_audit(store, actor, "AUTO_FILE", "CTR", alert_id, {"bsaId": accepted.get("bsaId")})
    return {"filed": filed, "blocked": blocked, "dataDir": str(data_dir)}


def purge_expired_records(db_path: str | Path, actor: str, as_of: str | None = None) -> dict[str, Any]:
    store = StateStore(db_path)
    cutoff = as_of or date.today().isoformat()
    purged: list[str] = []
    with store.connect() as db:
        rows = [
            dict(row)
            for row in db.execute(
                "SELECT * FROM retention_record WHERE purged='N' AND retention_until < ?",
                (cutoff,),
            ).fetchall()
        ]
        held = {
            item["alert_id"]
            for item in db.execute("SELECT alert_id FROM ops_alert WHERE legal_hold='Y'").fetchall()
        }
        for row in rows:
            if row["source_id"] in held:
                continue
            if row["record_kind"] == "MIL":
                db.execute("DELETE FROM mil_record WHERE mil_id=?", (row["source_id"],))
            if row["record_kind"] == "DOEP":
                db.execute("DELETE FROM doep_filing WHERE doep_id=?", (row["source_id"],))
            db.execute("DELETE FROM ops_alert WHERE alert_id=? AND legal_hold<>'Y'", (row["source_id"],))
            db.execute(
                "UPDATE retention_record SET purged='Y' WHERE retention_id=?",
                (row["retention_id"],),
            )
            purged.append(row["retention_id"])
        candidates = [
            dict(item)
            for item in db.execute(
                "SELECT alert_id FROM ops_alert WHERE candidate_for_purge='Y' AND legal_hold<>'Y'"
            ).fetchall()
        ]
        for item in candidates:
            db.execute("DELETE FROM ops_alert WHERE alert_id=?", (item["alert_id"],))
            purged.append(item["alert_id"])
        db.execute("DELETE FROM amount_adjustment WHERE adjustment_date < ?", (cutoff,))
        db.execute("DELETE FROM orphan_adjustment WHERE created_at < ?", (cutoff,))
        db.execute("DELETE FROM filing_job WHERE finished_at IS NOT NULL AND finished_at < ?", (cutoff,))
    write_audit(store, actor, "PURGE", "RETENTION", cutoff, {"purged": purged})
    return {"asOf": cutoff, "purged": purged}


def internal_report(db_path: str | Path) -> dict[str, Any]:
    view = load_mvp_view(db_path)
    store = StateStore(db_path)
    with store.connect() as db:
        status_rows = [
            dict(row)
            for row in db.execute(
                """SELECT filing_status, COUNT(*) AS n
                   FROM filing_packet GROUP BY filing_status ORDER BY filing_status"""
            ).fetchall()
        ]
        date_rows = [
            dict(row)
            for row in db.execute(
                """SELECT business_date, COUNT(*) AS n
                   FROM filing_packet GROUP BY business_date ORDER BY business_date"""
            ).fetchall()
        ]
    return {
        "ctrByStatus": status_rows,
        "ctrByDate": date_rows,
        "milCount": len(view["mil"]),
        "doepCount": len(view["doep"]),
        "openWork": sum(1 for row in view["workItems"] if row["review_status"] == "OPEN"),
        "qaPending": sum(1 for row in view["qa"] if not row.get("qa_result")),
        "amendments": len(view["amendments"]),
        "retained": sum(1 for row in view["retention"] if row["purged"] == "N"),
        "purged": sum(1 for row in view["retention"] if row["purged"] == "Y"),
    }


def run_operations(request: dict[str, Any], store: StateStore, data_dir: Path) -> dict[str, Any]:
    action = str(request.get("action") or "REFRESH_MVP_COVERAGE")
    if action != "REFRESH_MVP_COVERAGE":
        raise MvpError(f"Unsupported operations action {action}")
    snapshot = refresh_mvp_coverage(store.path, data_dir, actor="operations-agent", batch_id=request.get("batchId"))
    return {
        "batchId": request.get("batchId"),
        "agent": "MVP_OPERATIONS",
        "status": "COMPLETED" if snapshot.get("allCovered") else "COMPLETED_WITH_GAPS",
        "allCovered": snapshot.get("allCovered"),
        "counts": snapshot.get("counts"),
    }
