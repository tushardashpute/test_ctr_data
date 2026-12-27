"""End-to-end reconciliation of one CTR batch against the ledger (MVP Step 24).

Every check reads committed ledger rows only and never changes them. A check is
PASS, WARN (needs a human, but nothing is inconsistent), FAIL (the ledger is
inconsistent or work was lost), or SKIPPED (the stage has not been reached).
The overall result is the worst individual result. A batch is only
reconciled when there are no FAIL checks.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parent
RULES_PATH = PROJECT_DIR / "rules" / "ctr_rules.json"
DEFAULT_REPORT = PROJECT_DIR / "reports" / "reconciliation_report.json"

PASS, WARN, FAIL, SKIPPED = "PASS", "WARN", "FAIL", "SKIPPED"
_SEVERITY = {SKIPPED: 0, PASS: 0, WARN: 1, FAIL: 2}
_NON_TERMINAL_TX = {"", "PENDING", "RUNNING", "RECEIVED"}


def _check(check_id: str, name: str, status: str, expected: Any, actual: Any, detail: str = "", items: list | None = None) -> dict:
    return {
        "id": check_id,
        "name": name,
        "status": status,
        "expected": expected,
        "actual": actual,
        "detail": detail,
        "items": (items or [])[:25],
    }


def _decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _thresholds() -> dict[str, Decimal]:
    try:
        sets = json.loads(RULES_PATH.read_text(encoding="utf-8")).get("ruleSets", [])
    except (OSError, ValueError):
        return {}
    return {rs["version"]: Decimal(str(rs["thresholdAmount"])) for rs in sets if "version" in rs and "thresholdAmount" in rs}


def _load(store, batch_id: str) -> dict[str, Any]:
    with store.connect() as db:
        def rows(sql: str) -> list[dict]:
            return [dict(r) for r in db.execute(sql, (batch_id,)).fetchall()]

        return {
            "batch": next(iter(rows("SELECT * FROM batch_execution WHERE batch_id=?")), None),
            "tx": rows("SELECT * FROM transaction_processing_status WHERE batch_id=?"),
            "aggs": rows("SELECT * FROM ctr_aggregation WHERE batch_id=?"),
            "cands": rows("SELECT * FROM ctr_candidate WHERE batch_id=?"),
            "alerts": rows("SELECT * FROM ctr_alert WHERE batch_id=?"),
            "subs": rows("SELECT * FROM fincen_submission WHERE batch_id=?"),
            "efile": next(iter(rows("SELECT * FROM efile_batch WHERE batch_id=?")), None),
            "errors": rows("SELECT * FROM processing_error WHERE batch_id=?"),
        }


def reconcile_batch(store, batch_id: str, expected: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a reconciliation report for ``batch_id``.

    ``expected`` optionally carries an independently prepared target in the
    shape of ``data/phase1/expected_phase1_summary.json``.
    """
    started = time.perf_counter_ns()
    data = _load(store, batch_id)
    batch = data["batch"]
    if batch is None:
        return {
            "batchId": batch_id,
            "result": FAIL,
            "reconciled": False,
            "checks": [_check("R00", "Batch exists in ledger", FAIL, "batch row", "none")],
            "counts": {},
        }

    tx, aggs, cands, alerts, subs = data["tx"], data["aggs"], data["cands"], data["alerts"], data["subs"]
    checks: list[dict] = []

    # R01 every input transaction has a recorded, terminal outcome.
    input_count = int(batch["input_count"])
    unresolved = [r["transaction_id"] for r in tx if (r["status"] or "").upper() in _NON_TERMINAL_TX]
    tx_ids = [r["transaction_id"] for r in tx]
    if len(tx) != input_count or unresolved:
        status = FAIL
        detail = f"{input_count - len(tx)} input transaction(s) have no outcome." if len(tx) != input_count else "Some outcomes are not final."
    else:
        status, detail = PASS, ""
    checks.append(_check("R01", "Every input transaction has a final outcome", status, input_count, len(tx), detail, unresolved))
    outcome_counts = dict(Counter(r["status"] for r in tx))

    # R02 no transaction is counted twice in one aggregation; classified ones are all aggregated.
    seen_in_agg: set[str] = set()
    dup_items: list[str] = []
    for agg in aggs:
        ids = json.loads(agg["transaction_ids_json"] or "[]")
        for tid in {i for i in ids if ids.count(i) > 1}:
            dup_items.append(f"{agg['aggregation_key']}: {tid}")
        seen_in_agg.update(ids)
    classified = {r["transaction_id"] for r in tx if r["status"] == "CLASSIFIED"}
    unaggregated = sorted(classified - seen_in_agg)
    unknown = sorted(seen_in_agg - set(tx_ids))
    bad = dup_items + [f"not aggregated: {t}" for t in unaggregated] + [f"unknown transaction: {t}" for t in unknown]
    checks.append(
        _check(
            "R02", "Transactions map to aggregations exactly once", FAIL if bad else PASS,
            "0 duplicates / 0 missing", f"{len(dup_items)} duplicate / {len(unaggregated)} missing / {len(unknown)} unknown",
            "", bad,
        )
    )

    # R03 held aggregations and incomplete transactions need review but are not lost.
    held = [a["aggregation_key"] for a in aggs if a["status"] == "HELD_INCOMPLETE_INPUT"]
    incomplete = [r["transaction_id"] for r in tx if r["status"] == "INCOMPLETE"]
    checks.append(
        _check(
            "R03", "Incomplete input is held and visible", WARN if (held or incomplete) else PASS, 0,
            f"{len(incomplete)} incomplete tx / {len(held)} held aggregations",
            "Held work stays out of CTR candidates until the source data is corrected." if held or incomplete else "", held,
        )
    )

    # R04 aggregation <-> candidate link, both directions.
    active = {c["aggregation_key"]: c for c in cands if c["status"] != "SUPERSEDED"}
    cand_aggs = {a["aggregation_key"]: a for a in aggs if a["status"] == "CANDIDATE"}
    no_candidate = sorted(set(cand_aggs) - set(active))
    no_aggregation = sorted(set(active) - set(cand_aggs))
    bad = [f"aggregation without active candidate: {k}" for k in no_candidate] + [
        f"candidate without candidate aggregation: {k}" for k in no_aggregation
    ]
    checks.append(
        _check(
            "R04", "Candidate aggregations and active candidates match", FAIL if bad else PASS,
            len(cand_aggs), len(active),
            "Stale aggregation rows can remain after a reprocess supersedes their candidates." if bad else "", bad,
        )
    )

    # R05 candidate totals equal aggregation totals.
    mismatches = []
    for key, cand in active.items():
        agg = cand_aggs.get(key)
        if agg is None:
            continue
        payload = json.loads(cand["payload_json"] or "{}")
        for field, column in (("totalCashIn", "cash_in"), ("totalCashOut", "cash_out")):
            left, right = _decimal(payload.get(field)), _decimal(agg[column])
            if left is None or right is None or left != right:
                mismatches.append(f"{key} {field}: candidate {payload.get(field)} vs aggregation {agg[column]}")
    checks.append(
        _check("R05", "Candidate cash totals equal aggregation totals", FAIL if mismatches else PASS, 0, len(mismatches), "", mismatches)
    )

    # R06 threshold: re-test every aggregation independently (strictly greater than).
    thresholds = _thresholds()
    wrong = []
    for agg in aggs:
        if agg["status"] not in {"CANDIDATE", "NOT_REPORTABLE"}:
            continue
        limit = thresholds.get(agg["rule_set_version"])
        cash_in, cash_out = _decimal(agg["cash_in"]), _decimal(agg["cash_out"])
        if limit is None or cash_in is None or cash_out is None:
            wrong.append(f"{agg['aggregation_key']}: cannot evaluate (rule set {agg['rule_set_version']})")
            continue
        over = cash_in > limit or cash_out > limit
        if over != (agg["status"] == "CANDIDATE"):
            wrong.append(f"{agg['aggregation_key']}: {agg['status']} with in={cash_in} out={cash_out} threshold={limit}")
    checks.append(
        _check("R06", "Threshold decision re-verified (strictly greater than)", FAIL if wrong else PASS, 0, len(wrong), "", wrong)
    )

    # R07 every active candidate has an alert; alerts have no orphans.
    alerted = {a["candidate_id"] for a in alerts if a["status"] != "SUPERSEDED"}
    active_ids = {c["candidate_id"] for c in active.values()}
    no_alert = sorted(active_ids - alerted)
    orphan = sorted(alerted - active_ids)
    if orphan:
        status = FAIL
    elif no_alert:
        status = WARN
    else:
        status = PASS
    checks.append(
        _check(
            "R07", "Every active candidate has exactly one alert", status, len(active_ids), len(alerted & active_ids),
            "Candidates without an alert are still waiting for alert creation." if no_alert and not orphan else "",
            [f"no alert: {c}" for c in no_alert] + [f"orphan alert for: {c}" for c in orphan],
        )
    )

    # R08 incomplete alerts routed to manual review.
    review = [a["alert_id"] for a in alerts if a["status"] != "SUPERSEDED" and a["completeness_status"] != "COMPLETE"]
    checks.append(
        _check("R08", "Alerts missing mandatory data are routed to manual review", WARN if review else PASS, 0, len(review), "", review)
    )

    # R09 e-file / submission / acknowledgement consistency.
    if not subs and not data["efile"]:
        checks.append(_check("R09", "Submission and acknowledgement consistency", SKIPPED, "n/a", "not reached", "No e-file has been created for this batch."))
    else:
        problems = []
        acked = [s for s in subs if s["status"] == "ACKNOWLEDGED"]
        bsa_ids = [s["bsa_id"] for s in acked]
        problems += [f"acknowledged without BSA ID: {s['case_id']}" for s in acked if not s["bsa_id"]]
        problems += [f"duplicate BSA ID: {b}" for b, n in Counter(b for b in bsa_ids if b).items() if n > 1]
        complete_alerts = [a for a in alerts if a["status"] != "SUPERSEDED" and a["completeness_status"] == "COMPLETE"]
        if len(subs) > len(complete_alerts):
            problems.append(f"{len(subs)} submissions exceed {len(complete_alerts)} complete alerts")
        checks.append(
            _check("R09", "Submission and acknowledgement consistency", FAIL if problems else PASS, "unique BSA IDs, no extra reports", f"{len(acked)} acknowledged", "", problems)
        )

    # R10 unresolved processing errors.
    errors = data["errors"]
    checks.append(
        _check(
            "R10", "No unresolved processing errors", WARN if errors else PASS, 0, len(errors), "",
            [f"{e['stage']} {e['work_item_id']}: {e['error_code']}" for e in errors],
        )
    )

    # R11 independently prepared target, when supplied.
    if expected:
        complete = sum(1 for a in alerts if a["status"] != "SUPERSEDED" and a["completeness_status"] == "COMPLETE")
        missing = sum(1 for a in alerts if a["status"] != "SUPERSEDED" and a["completeness_status"] != "COMPLETE")
        actual = {
            "totalTransactions": input_count,
            "ctrAlertsAfterAggregation": len(alerted),
            "alertsWithAllMandatoryInformation": complete,
            "alertsWithMissingMandatoryInformation": missing,
        }
        diffs = [f"{k}: expected {expected[k]} actual {v}" for k, v in actual.items() if k in expected and expected[k] != v]
        checks.append(_check("R11", "Matches independently prepared expected results", FAIL if diffs else PASS, {k: expected[k] for k in actual if k in expected}, actual, "", diffs))

    worst = max((c["status"] for c in checks), key=lambda s: _SEVERITY[s])
    return {
        "batchId": batch_id,
        "batchStatus": batch["status"],
        "result": worst if _SEVERITY[worst] else PASS,
        "reconciled": worst != FAIL,
        "checks": checks,
        "counts": {
            "inputTransactions": input_count,
            "transactionOutcomes": outcome_counts,
            "aggregations": dict(Counter(a["status"] for a in aggs)),
            "activeCandidates": len(active),
            "supersededCandidates": sum(1 for c in cands if c["status"] == "SUPERSEDED"),
            "alerts": len(alerted),
            "submissions": len(subs),
            "acknowledged": sum(1 for s in subs if s["status"] == "ACKNOWLEDGED"),
        },
        "reconciliationTimeMs": round((time.perf_counter_ns() - started) / 1_000_000, 3),
    }


def write_report(report: dict[str, Any], path: Path = DEFAULT_REPORT) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    return path


def main() -> int:
    from ctr_a2a.state_store import StateStore
    from ctr_ui.data_access import DEFAULT_LEDGER

    parser = argparse.ArgumentParser(description="Reconcile one CTR batch against the ledger.")
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--expected", type=Path, help="Expected-results JSON, e.g. data/phase1/expected_phase1_summary.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()
    expected = json.loads(args.expected.read_text(encoding="utf-8")) if args.expected else None
    report = reconcile_batch(StateStore(DEFAULT_LEDGER), args.batch_id, expected)
    write_report(report, args.output)
    print(json.dumps({k: report[k] for k in ("batchId", "result", "reconciled")}, indent=2))
    for check in report["checks"]:
        print(f"{check['status']:8} {check['id']} {check['name']}")
    return 0 if report["reconciled"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
