import json

import pytest

from ctr_a2a.state_store import StateStore
from ctr_reconciliation import reconcile_batch

BATCH = "B1"


def _payload(cash_in, cash_out, ids):
    return {"totalCashIn": cash_in, "totalCashOut": cash_out, "transactionIds": ids}


def _agg(store, key, status, cash_in, cash_out, ids):
    store.upsert_aggregation(
        {
            "batch_id": BATCH, "aggregation_key": key, "business_date": "2026-12-21",
            "applicable_party_id": key, "status": status, "cash_in": cash_in, "cash_out": cash_out,
            "transaction_ids": ids, "rule_set_version": "CTR-POC-1.0.0",
        }
    )


@pytest.fixture()
def store(tmp_path):
    """Two reportable parties (one alert complete, one incomplete) and one below threshold."""
    s = StateStore(tmp_path / "ledger.sqlite")
    s.begin_batch(BATCH, 5)
    for tid in ("T1", "T2", "T3", "T4", "T5"):
        s.upsert_transaction_status(BATCH, tid, "CLASSIFIED")
    _agg(s, "PA", "CANDIDATE", "12000", "0", ["T1", "T2"])
    _agg(s, "PB", "CANDIDATE", "0", "11000", ["T3"])
    _agg(s, "PC", "NOT_REPORTABLE", "10000", "0", ["T4", "T5"])  # exactly 10,000 is not reportable
    s.upsert_candidate("CAND-A", BATCH, "PA", _payload("12000", "0", ["T1", "T2"]))
    s.upsert_candidate("CAND-B", BATCH, "PB", _payload("0", "11000", ["T3"]))
    s.create_alert_once(BATCH, "CAND-A", "ALERT-A")
    s.create_alert_once(BATCH, "CAND-B", "ALERT-B", status="PENDING_REVIEW", completeness_status="INCOMPLETE", missing_fields=["tin"])
    return s


def _by_id(report):
    return {c["id"]: c for c in report["checks"]}


def test_consistent_ledger_reconciles_with_only_manual_review_warning(store):
    report = reconcile_batch(store, BATCH)
    checks = _by_id(report)
    assert report["reconciled"] is True
    assert report["result"] == "WARN"
    assert checks["R08"]["status"] == "WARN"  # the incomplete alert needs a human
    assert all(c["status"] in {"PASS", "WARN", "SKIPPED"} for c in report["checks"])
    assert checks["R09"]["status"] == "SKIPPED"


def test_exactly_threshold_aggregation_marked_candidate_fails_threshold_check(store):
    _agg(store, "PC", "CANDIDATE", "10000", "0", ["T4", "T5"])
    assert _by_id(reconcile_batch(store, BATCH))["R06"]["status"] == "FAIL"


def test_missing_transaction_outcome_fails(tmp_path):
    s = StateStore(tmp_path / "ledger.sqlite")
    s.begin_batch(BATCH, 3)
    s.upsert_transaction_status(BATCH, "T1", "CLASSIFIED")
    report = reconcile_batch(s, BATCH)
    assert _by_id(report)["R01"]["status"] == "FAIL"
    assert report["reconciled"] is False


def test_classified_transaction_not_in_any_aggregation_fails(store):
    _agg(store, "PC", "NOT_REPORTABLE", "5000", "0", ["T4"])  # T5 dropped
    assert _by_id(reconcile_batch(store, BATCH))["R02"]["status"] == "FAIL"


def test_superseded_candidate_leaves_stale_candidate_aggregation(store):
    store.supersede_candidates_not_in(BATCH, {"PB"})
    check = _by_id(reconcile_batch(store, BATCH))["R04"]
    assert check["status"] == "FAIL"
    assert any("PA" in item for item in check["items"])


def test_candidate_total_must_equal_aggregation_total(store):
    store.upsert_candidate("CAND-A", BATCH, "PA", _payload("12001", "0", ["T1", "T2"]))
    assert _by_id(reconcile_batch(store, BATCH))["R05"]["status"] == "FAIL"


def test_candidate_without_alert_is_a_warning_not_a_failure(tmp_path):
    s = StateStore(tmp_path / "ledger.sqlite")
    s.begin_batch(BATCH, 1)
    s.upsert_transaction_status(BATCH, "T1", "CLASSIFIED")
    _agg(s, "PA", "CANDIDATE", "12000", "0", ["T1"])
    s.upsert_candidate("CAND-A", BATCH, "PA", _payload("12000", "0", ["T1"]))
    assert _by_id(reconcile_batch(s, BATCH))["R07"]["status"] == "WARN"


def test_duplicate_bsa_id_fails(store):
    with store.connect() as db:
        for case in ("C1", "C2"):
            db.execute(
                "INSERT INTO fincen_submission(batch_id,case_id,status,bsa_id,file_hash,updated_at) VALUES(?,?,?,?,?,?)",
                (BATCH, case, "ACKNOWLEDGED", "12345678901234", "h", "2026-12-27"),
            )
    check = _by_id(reconcile_batch(store, BATCH))["R09"]
    assert check["status"] == "FAIL"
    assert any("duplicate BSA ID" in item for item in check["items"])


def test_expected_results_are_compared(store):
    expected = {"totalTransactions": 5, "ctrAlertsAfterAggregation": 2,
                "alertsWithAllMandatoryInformation": 1, "alertsWithMissingMandatoryInformation": 1}
    assert _by_id(reconcile_batch(store, BATCH, expected))["R11"]["status"] == "PASS"
    expected["ctrAlertsAfterAggregation"] = 35
    assert _by_id(reconcile_batch(store, BATCH, expected))["R11"]["status"] == "FAIL"


def test_unknown_batch_fails_and_report_is_json_serializable(store):
    report = reconcile_batch(store, "NOPE")
    assert report["result"] == "FAIL"
    json.dumps(reconcile_batch(store, BATCH))


def test_reprocess_supersedes_stale_aggregations_with_their_candidates(store):
    """A rerun that no longer produces PA must retire both its candidate and its aggregation."""
    store.supersede_candidates_not_in(BATCH, {"PB"})
    assert store.supersede_aggregations_not_in(BATCH, {"PB", "PC"}) == 1
    report = reconcile_batch(store, BATCH)
    assert _by_id(report)["R04"]["status"] == "PASS"
    assert report["counts"]["aggregations"]["SUPERSEDED"] == 1


def test_supersede_aggregations_keeps_current_rows_untouched(store):
    assert store.supersede_aggregations_not_in(BATCH, {"PA", "PB", "PC"}) == 0
