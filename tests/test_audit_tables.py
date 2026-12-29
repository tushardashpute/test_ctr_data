import ctr_rag
from ctr_a2a.state_store import StateStore
from ctr_audit import record_retrieval, record_rule_execution, rule_executions
from ctr_ui.data_access import find_ledger


def test_rule_execution_rows_round_trip():
    store = StateStore(find_ledger())
    record_rule_execution(store, "T-AUDIT-1", "CTR007", "Reporting threshold", "v1", 10, 3, {"operator": "GT"})
    rows = rule_executions(store, "T-AUDIT-1")
    assert rows and rows[0]["evaluated_count"] == 10 and rows[0]["matched_count"] == 3
    with store.connect() as db:
        db.execute("DELETE FROM rule_execution_audit WHERE batch_id=?", ("T-AUDIT-1",))


def test_scenario_retrieval_is_audited_with_reuse_flag():
    store = StateStore(find_ledger())
    ctr_rag.clear_scenario_cache()
    q = "multiple currency transactions by or on behalf of any person on one business day"
    ctr_rag.retrieve_for_scenario("AUDIT_TEST", q, audit_store=store)
    ctr_rag.retrieve_for_scenario("AUDIT_TEST", q, audit_store=store)
    with store.connect() as db:
        rows = db.execute("SELECT reused, results_json FROM rag_retrieval_audit WHERE scenario_type='AUDIT_TEST' ORDER BY audit_id").fetchall()
        db.execute("DELETE FROM rag_retrieval_audit WHERE scenario_type='AUDIT_TEST'")
    assert [r["reused"] for r in rows] == ["N", "Y"] and "1010.313" in rows[0]["results_json"]
