"""Find business-day totals above the CTR threshold that did not end up as a CTR alert.

An aggregation is "missed" when cash in or cash out for a party and business day is strictly greater than the
threshold (31 CFR 1010.311 / 1010.313) but there is no active alert for it. Each row says why, so a reviewer can
decide whether it is a genuine miss (for example an exemption that was not recorded) or a pending step.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from ctr_reconciliation import _thresholds

DEFAULT_THRESHOLD = Decimal("10000")
SUPERSEDED = {"SUPERSEDED"}


def _dec(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def find_missed(store: Any) -> list[dict[str, Any]]:
    thresholds = _thresholds()
    with store.connect() as db:
        aggregations = [dict(r) for r in db.execute("SELECT * FROM ctr_aggregation ORDER BY business_date, applicable_party_id").fetchall()]
        candidates = {(r["batch_id"], r["aggregation_key"]): dict(r) for r in db.execute(
            "SELECT candidate_id,batch_id,aggregation_key,status FROM ctr_candidate").fetchall()}
        alerted = {r["candidate_id"] for r in db.execute(
            "SELECT candidate_id FROM ctr_alert WHERE status <> 'SUPERSEDED'").fetchall()}
    missed: list[dict[str, Any]] = []
    for agg in aggregations:
        if agg["status"] in SUPERSEDED:
            continue
        limit = thresholds.get(agg["rule_set_version"], DEFAULT_THRESHOLD)
        cash_in, cash_out = _dec(agg["cash_in"]), _dec(agg["cash_out"])
        if cash_in is None or cash_out is None or not (cash_in > limit or cash_out > limit):
            continue
        candidate = candidates.get((agg["batch_id"], agg["aggregation_key"]))
        has_alert = bool(candidate and candidate["candidate_id"] in alerted and candidate["status"] != "SUPERSEDED")
        if agg["status"] == "CANDIDATE" and has_alert:
            continue
        if agg["status"] == "HELD_INCOMPLETE_INPUT":
            reason = "Held: input incomplete, no CTR yet"
        elif agg["status"] == "NOT_REPORTABLE":
            reason = "Over threshold but classified not reportable - check exemption"
        elif agg["status"] == "CANDIDATE":
            reason = "Candidate has no alert"
        else:
            reason = f"Over threshold with status {agg['status']}"
        missed.append({
            "Business date": agg["business_date"],
            "Party": agg["applicable_party_id"],
            "Cash in": float(cash_in),
            "Cash out": float(cash_out),
            "Over by": float(max(cash_in, cash_out) - limit),
            "Aggregation status": agg["status"],
            "Reason": reason,
            "Batch": agg["batch_id"],
        })
    return missed


def by_day(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    days: dict[str, dict[str, Any]] = {}
    for row in rows:
        day = days.setdefault(row["Business date"], {"Business date": row["Business date"], "Missed": 0, "Largest": 0.0})
        day["Missed"] += 1
        day["Largest"] = max(day["Largest"], row["Cash in"], row["Cash out"])
    return [days[key] for key in sorted(days)]
