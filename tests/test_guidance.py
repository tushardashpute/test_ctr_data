import ctr_guidance as g


def _detail(**kw):
    base = {"cashIn": 12000, "cashOut": 0, "transactionIds": ["T1", "T2"], "branches": [{}, {}],
            "involvedCustomers": [{}, {}], "missingFields": [], "blockingIssues": []}
    return base | kw


def test_topics_follow_facts_the_engine_computed():
    keys = [k for k, _ in g.topics_for_alert(_detail())]
    assert keys[:4] == ["threshold", "aggregation", "multi_branch", "conductor"]
    assert "cash_direction" not in keys and "missing_field" not in keys
    keys = [k for k, _ in g.topics_for_alert(_detail(cashOut=500, missingFields=["tin"]))]
    assert "cash_direction" in keys and "missing_field" in keys


def test_threshold_topic_not_raised_at_exactly_10000():
    keys = [k for k, _ in g.topics_for_alert(_detail(cashIn=10000, transactionIds=["T1"], branches=[], involvedCustomers=[]))]
    assert "threshold" not in keys


def test_aggregation_cites_1010_313_and_never_unfiled_guidance():
    sources = g.explain_alert(_detail())[1]["sources"]
    assert sources and all("1010.313" in s["citation"] for s in sources[:1])
    for item in g.explain_alert(_detail()):
        for source in item["sources"]:
            assert "FIN-2012-G001" not in source["citation"]


def test_validation_message_maps_to_topic():
    assert g.explain_validation("Missing TIN for party P1")["topic"] == "TIN"
    assert g.explain_validation("something unexpected")["topic"] == "Required information"


def test_ask_requires_a_real_question_and_returns_citations():
    assert g.ask("  ") == []
    hits = g.ask("exempt person bank")
    assert hits and all(h["citation"] for h in hits)


def test_lookups_are_audited_and_reused(tmp_path):
    from ctr_a2a.state_store import StateStore
    import ctr_rag

    ctr_rag.clear_scenario_cache()
    store = StateStore(tmp_path / "g.sqlite")
    g.explain_alert(_detail(), store)
    g.explain_alert(_detail(), store)
    with store.connect() as db:
        rows = db.execute("SELECT reused FROM rag_retrieval_audit").fetchall()
    assert len(rows) == 10 and sum(1 for r in rows if r["reused"] == "Y") == 5
