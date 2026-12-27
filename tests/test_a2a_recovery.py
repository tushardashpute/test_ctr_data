import asyncio
import csv
import json
import sys
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ctr_a2a.agents import AgentConfig, BusinessHandlers
from ctr_a2a.orchestrator import _task_idempotency_key, run_batch
from ctr_a2a.state_store import StateStore


DATA = ROOT / "data"
RULES = ROOT / "rules" / "ctr_rules.json"
PHASE1_DATA = DATA / "phase1"


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def test_one_transaction_failure_holds_affected_aggregation_and_continues(tmp_path):
    data_dir = tmp_path / "data"
    import shutil
    shutil.copytree(DATA, data_dir)
    rows = read_rows(data_dir / "transactions.csv")
    rows[0]["transaction_time"] = ""
    write_rows(data_dir / "transactions.csv", rows)
    store = StateStore(tmp_path / "state.sqlite")
    handlers = BusinessHandlers(store, AgentConfig(data_dir, tmp_path / "state.sqlite", tmp_path / "out", RULES))

    detection = handlers.detect_batch({"batchId": "ONE-FAIL"})
    snapshot = store.snapshot("ONE-FAIL")
    alerts = handlers.create_alerts({"batchId": "ONE-FAIL"})
    exceptions = handlers.exception_review({"batchId": "ONE-FAIL"})

    assert detection["totalTransactions"] == 100
    assert detection["evaluatedTransactions"] == 99
    assert detection["failedTransactions"] == 1
    assert detection["heldAggregations"] == 1
    assert detection["candidateCount"] == 21
    assert snapshot["transactionCounts"]["INCOMPLETE"] == 1
    assert snapshot["aggregationCounts"]["HELD_INCOMPLETE_INPUT"] == 1
    assert alerts["createdAlerts"] == 21
    assert exceptions["status"] == "MANUAL_REVIEW_REQUIRED"
    assert exceptions["items"][0]["partyId"] == "P01A"


def test_five_transaction_failures_hold_scopes_but_unrelated_cases_continue(tmp_path):
    data_dir = tmp_path / "data"
    import shutil
    shutil.copytree(DATA, data_dir)
    rows = read_rows(data_dir / "transactions.csv")
    for transaction_id in {"T001", "T005", "T009", "T013", "T017"}:
        next(row for row in rows if row["transaction_id"] == transaction_id)["transaction_time"] = ""
    write_rows(data_dir / "transactions.csv", rows)
    store = StateStore(tmp_path / "state.sqlite")
    handlers = BusinessHandlers(store, AgentConfig(data_dir, tmp_path / "state.sqlite", tmp_path / "out", RULES))

    detection = handlers.detect_batch({"batchId": "FIVE-FAIL"})
    snapshot = store.snapshot("FIVE-FAIL")
    alerts = handlers.create_alerts({"batchId": "FIVE-FAIL"})

    assert detection["totalTransactions"] == 100
    assert detection["evaluatedTransactions"] == 95
    assert detection["failedTransactions"] == 5
    assert detection["heldAggregations"] == 5
    assert detection["candidateCount"] == 18
    assert snapshot["transactionCounts"]["INCOMPLETE"] == 5
    assert alerts["createdAlerts"] == 18


def test_alert_creation_is_idempotent_after_repeat_or_restart(tmp_path):
    store_path = tmp_path / "state.sqlite"
    store = StateStore(store_path)
    handlers = BusinessHandlers(store, AgentConfig(DATA, store_path, tmp_path / "out", RULES))
    handlers.detect_batch({"batchId": "IDEMPOTENT"})

    first = handlers.create_alerts({"batchId": "IDEMPOTENT"})
    second = handlers.create_alerts({"batchId": "IDEMPOTENT"})
    snapshot = store.snapshot("IDEMPOTENT")

    assert first["createdAlerts"] == 22
    assert second["createdAlerts"] == 0
    assert second["alreadyCreated"] == 22
    assert snapshot["alertCount"] == 22


def test_one_alert_failure_does_not_stop_peers_and_can_retry(tmp_path):
    store_path = tmp_path / "state.sqlite"
    store = StateStore(store_path)
    handlers = BusinessHandlers(store, AgentConfig(DATA, store_path, tmp_path / "out", RULES))
    handlers.detect_batch({"batchId": "ALERT-FAIL"})
    with store.connect() as db:
        candidate_id = db.execute(
            "SELECT candidate_id FROM ctr_candidate WHERE batch_id=? ORDER BY candidate_id LIMIT 1",
            ("ALERT-FAIL",),
        ).fetchone()[0]

    first = handlers.create_alerts({"batchId": "ALERT-FAIL", "failCandidateIds": [candidate_id]})
    with store.connect() as db:
        db.execute("UPDATE ctr_alert SET status='AUTHORIZED' WHERE batch_id=?", ("ALERT-FAIL",))
    blocked = handlers.create_efile({"batchId": "ALERT-FAIL"})
    retry = handlers.create_alerts({"batchId": "ALERT-FAIL"})
    with store.connect() as db:
        db.execute("UPDATE ctr_alert SET status='AUTHORIZED' WHERE batch_id=?", ("ALERT-FAIL",))
    generated = handlers.create_efile({"batchId": "ALERT-FAIL"})
    snapshot = store.snapshot("ALERT-FAIL")

    assert first["createdAlerts"] == 21
    assert first["failedAlerts"] == 1
    assert blocked["status"] == "BLOCKED_PENDING_ALERTS"
    assert retry["createdAlerts"] == 1
    assert generated["status"] == "XML_VALIDATED"
    assert len(snapshot["errors"]) == 1
    assert snapshot["alertCount"] == 22


def test_orphaned_a2a_task_can_resume_using_same_idempotency_key(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    owns, cached = store.start_a2a_task("alerts", "RECOVER", "RECOVER:alerts:v1", "task-1")
    assert owns and cached is None

    assert store.recover_agent_tasks("alerts") == 1
    owns_retry, cached_retry = store.start_a2a_task("alerts", "RECOVER", "RECOVER:alerts:v1", "task-2")
    assert owns_retry and cached_retry is None
    store.finish_a2a_task("alerts", "RECOVER:alerts:v1", {"status": "COMPLETED", "created": 4})
    owns_again, cached_again = store.start_a2a_task("alerts", "RECOVER", "RECOVER:alerts:v1", "task-3")

    with store.connect() as db:
        retry_count = db.execute(
            "SELECT retry_count FROM a2a_task WHERE agent_name='alerts' AND idempotency_key='RECOVER:alerts:v1'"
        ).fetchone()[0]
    assert not owns_again
    assert cached_again == {"created": 4, "status": "COMPLETED"}
    assert retry_count == 1


def test_persisted_a2a_task_replay_returns_cached_result(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    payload = {"status": "COMPLETED", "batchId": "REPLAY", "candidateCount": 19}
    owns_first, cached_first = store.start_a2a_task(
        "detection", "REPLAY", "REPLAY:detection:v1", "task-first"
    )
    assert owns_first and cached_first is None
    store.finish_a2a_task("detection", "REPLAY:detection:v1", payload)

    owns_replay, cached_replay = store.start_a2a_task(
        "detection", "REPLAY", "REPLAY:detection:v1", "task-replay"
    )

    assert not owns_replay
    assert cached_replay == payload


def test_new_source_revision_gets_a_new_idempotency_key():
    assert _task_idempotency_key("BATCH-1", "detection", "v1") == "BATCH-1:detection:v1"
    assert _task_idempotency_key("BATCH-1", "detection", "v2") == "BATCH-1:detection:v2"


def test_a2a_batch_is_not_marked_success_when_transaction_failed(tmp_path):
    data_dir = tmp_path / "data"
    import shutil
    shutil.copytree(DATA, data_dir)
    rows = read_rows(data_dir / "transactions.csv")
    rows[0]["account_id"] = "MISSING-ACCOUNT"
    write_rows(data_dir / "transactions.csv", rows)
    store_path = tmp_path / "state.sqlite"
    handlers = BusinessHandlers(StateStore(store_path), AgentConfig(data_dir, store_path, tmp_path / "out", RULES))

    result = handlers.detect_batch({"batchId": "NOT-SUCCESS"})
    snapshot = StateStore(store_path).snapshot("NOT-SUCCESS")

    assert result["status"] == "COMPLETED_WITH_ERRORS"
    assert result["failedTransactions"] == 1
    assert snapshot["batch"]["status"] == "COMPLETED_WITH_ERRORS"
    assert snapshot["batch"]["successful_count"] == 99
    assert snapshot["batch"]["failed_count"] == 1


def test_corrected_failed_transaction_releases_held_aggregation(tmp_path):
    data_dir = tmp_path / "data"
    import shutil
    shutil.copytree(DATA, data_dir)
    tx_path = data_dir / "transactions.csv"
    rows = read_rows(tx_path)
    next(row for row in rows if row["transaction_id"] == "T001")["transaction_time"] = ""
    write_rows(tx_path, rows)
    store_path = tmp_path / "state.sqlite"
    store = StateStore(store_path)
    handlers = BusinessHandlers(store, AgentConfig(data_dir, store_path, tmp_path / "out", RULES))

    first = handlers.detect_batch({"batchId": "CORRECTION"})
    assert first["heldAggregations"] == 1
    rows = read_rows(tx_path)
    next(row for row in rows if row["transaction_id"] == "T001")["transaction_time"] = "09:00:00"
    write_rows(tx_path, rows)
    second = handlers.detect_batch({"batchId": "CORRECTION"})
    alerts = handlers.create_alerts({"batchId": "CORRECTION"})
    snapshot = store.snapshot("CORRECTION")

    assert second["failedTransactions"] == 0
    assert second["heldAggregations"] == 0
    assert second["candidateCount"] == 22
    assert alerts["createdAlerts"] == 22
    assert snapshot["transactionCounts"]["CLASSIFIED"] == 92
    assert "INCOMPLETE" not in snapshot["transactionCounts"]


def test_reprocessed_source_supersedes_stale_candidate_and_authorization(tmp_path):
    data_dir = tmp_path / "data"
    import shutil
    shutil.copytree(DATA, data_dir)
    tx_path = data_dir / "transactions.csv"
    store_path = tmp_path / "state.sqlite"
    store = StateStore(store_path)
    handlers = BusinessHandlers(store, AgentConfig(data_dir, store_path, tmp_path / "out", RULES))

    first = handlers.detect_batch({"batchId": "STALE-CANDIDATE"})
    alerts = handlers.create_alerts({"batchId": "STALE-CANDIDATE"})
    with store.connect() as db:
        db.execute("UPDATE ctr_alert SET status='AUTHORIZED' WHERE batch_id=?", ("STALE-CANDIDATE",))
        stale_candidate = db.execute(
            "SELECT c.candidate_id FROM ctr_candidate c JOIN ctr_alert a ON a.candidate_id=c.candidate_id "
            "WHERE c.batch_id=? AND c.aggregation_key LIKE '%|P01A|%'",
            ("STALE-CANDIDATE",),
        ).fetchone()[0]

    rows = read_rows(tx_path)
    next(row for row in rows if row["transaction_id"] == "T001")["currency_amount"] = "1000.00"
    next(row for row in rows if row["transaction_id"] == "T001")["transaction_amount"] = "1000.00"
    write_rows(tx_path, rows)
    second = handlers.detect_batch({"batchId": "STALE-CANDIDATE"})
    snapshot = store.snapshot("STALE-CANDIDATE")
    with store.connect() as db:
        stale_status = db.execute(
            "SELECT c.status AS candidate_status,a.status AS alert_status FROM ctr_candidate c "
            "JOIN ctr_alert a ON a.candidate_id=c.candidate_id WHERE c.candidate_id=?",
            (stale_candidate,),
        ).fetchone()
    efile = handlers.create_efile({"batchId": "STALE-CANDIDATE"})

    assert first["candidateCount"] == 22
    assert alerts["createdAlerts"] == 22
    assert second["candidateCount"] == 21
    assert second["supersededCandidates"] == 1
    assert stale_status["candidate_status"] == "SUPERSEDED"
    assert stale_status["alert_status"] == "SUPERSEDED"
    assert snapshot["alertCount"] == 22
    assert efile["status"] == "BLOCKED_PENDING_ALERTS"


def test_stale_agent_heartbeat_is_reported_offline(tmp_path):
    store = StateStore(tmp_path / "state.sqlite")
    store.begin_batch("HEALTH", 0)
    store.heartbeat("detection", "RUNNING")
    with store.connect() as db:
        db.execute(
            "UPDATE agent_health SET last_heartbeat='2000-01-01T00:00:00+00:00' WHERE agent_name='detection'"
        )

    snapshot = store.snapshot("HEALTH", heartbeat_timeout_seconds=10)
    assert snapshot["agents"][0]["status"] == "OFFLINE"


def test_database_write_failure_does_not_mark_batch_complete(tmp_path, monkeypatch):
    store_path = tmp_path / "state.sqlite"
    store = StateStore(store_path)
    handlers = BusinessHandlers(store, AgentConfig(DATA, store_path, tmp_path / "out", RULES))
    original_set_checkpoint = store.set_checkpoint

    def fail_checkpoint(*args, **kwargs):
        raise RuntimeError("synthetic database unavailable")

    monkeypatch.setattr(store, "set_checkpoint", fail_checkpoint)
    try:
        handlers.detect_batch({"batchId": "DB-OUTAGE"})
    except RuntimeError:
        pass
    else:
        raise AssertionError("Database outage should pause detection")

    snapshot = store.snapshot("DB-OUTAGE")
    assert snapshot["batch"]["status"] == "RUNNING"
    assert snapshot["transactionCounts"] == {}

    monkeypatch.setattr(store, "set_checkpoint", original_set_checkpoint)
    recovered = handlers.detect_batch({"batchId": "DB-OUTAGE"})
    assert recovered["status"] == "DETECTION_COMPLETED"
    assert store.snapshot("DB-OUTAGE")["batch"]["successful_count"] == 100


def test_phase1_expected_counts_and_manual_review_efile_split(tmp_path):
    expected = json.loads((PHASE1_DATA / "expected_phase1_summary.json").read_text(encoding="utf-8"))
    store_path = tmp_path / "phase1.sqlite"
    store = StateStore(store_path)
    handlers = BusinessHandlers(
        store,
        AgentConfig(PHASE1_DATA, store_path, tmp_path / "phase1-out", RULES),
    )

    detection = handlers.detect_batch({"batchId": "PHASE1-TARGETS"})
    alerts = handlers.create_alerts({"batchId": "PHASE1-TARGETS"})
    exceptions = handlers.exception_review({"batchId": "PHASE1-TARGETS"})
    with store.connect() as db:
        db.execute(
            "UPDATE ctr_alert SET status='AUTHORIZED' WHERE batch_id=? AND status='CREATED'",
            ("PHASE1-TARGETS",),
        )
    efile = handlers.create_efile({"batchId": "PHASE1-TARGETS"})
    snapshot = store.snapshot("PHASE1-TARGETS")

    assert detection["totalTransactions"] == expected["totalTransactions"]
    assert detection["reportableTransactionCount"] == expected["transactionsContributingToReportableCtrActivity"]
    assert detection["nonReportableTransactionCount"] == expected["nonReportableTransactions"]
    assert detection["candidateCount"] == expected["ctrAlertsAfterAggregation"]
    assert alerts["completeAlerts"] == expected["alertsWithAllMandatoryInformation"]
    assert alerts["pendingReviewAlerts"] == expected["alertsWithMissingMandatoryInformation"]
    assert snapshot["alertCount"] == expected["ctrAlertsAfterAggregation"]
    assert snapshot["alertCounts"] == {
        "AUTHORIZED:COMPLETE": expected["alertsWithAllMandatoryInformation"],
        "PENDING_REVIEW:INCOMPLETE": expected["alertsWithMissingMandatoryInformation"],
    }
    assert exceptions["status"] == "MANUAL_REVIEW_REQUIRED"
    assert len(exceptions["items"]) == expected["alertsWithMissingMandatoryInformation"]
    assert efile["status"] == "XML_VALIDATED"
    assert efile["reportCount"] == expected["ctrReportsGeneratedInEFile"]


def test_phase1_five_agent_a2a_flow_emits_only_30_complete_reports(tmp_path):
    args = Namespace(
        batch_id="PHASE1-A2A-E2E",
        attempt_version="v1",
        data=PHASE1_DATA,
        db=tmp_path / "phase1-a2a.sqlite",
        output=tmp_path / "phase1-a2a-out",
        rules=RULES,
        base_port=18281,
        simulate_approval=True,
    )

    result = asyncio.run(run_batch(args))
    agents = result["agents"]

    assert agents["detectionAggregation"]["candidateCount"] == 35
    assert agents["detectionAggregation"]["reportableTransactionCount"] == 75
    assert agents["detectionAggregation"]["nonReportableTransactionCount"] == 25
    assert agents["alertCreation"]["completeAlerts"] == 30
    assert agents["alertCreation"]["pendingReviewAlerts"] == 5
    assert agents["exceptionAnalysis"]["status"] == "MANUAL_REVIEW_REQUIRED"
    assert len(agents["exceptionAnalysis"]["items"]) == 5
    assert agents["efileCreation"]["reportCount"] == 30
    assert agents["efileCreation"]["status"] == "XML_VALIDATED"
    assert agents["submissionAcknowledgment"]["accepted"] == 30
