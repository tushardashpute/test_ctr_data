from ctr_a2a.state_store import StateStore
from ctr_missed import by_day, find_missed
from ctr_search import PostgresSearchIndex, normalize
from ctr_ui.data_access import find_ledger


def test_normalize_splits_identifiers():
    assert normalize("ALERT-AB12_x") == "alert ab12 x"


def test_index_and_prefix_search():
    store = StateStore(find_ledger())
    index = PostgresSearchIndex(store)
    index.index_alert({"alertId": "ALERT-TESTSEARCH1", "batchId": "B-T", "status": "CREATED",
                       "missingFields": [], "payload": {"businessDate": "2099-01-02", "applicablePartyId": "PARTY-ZZ9", "transactionIds": ["TX-ZZ-1"]}})
    try:
        assert "ALERT-TESTSEARCH1" in index.search("zz9")
        assert "ALERT-TESTSEARCH1" in index.search("alert testsea")
        assert "ALERT-TESTSEARCH1" in index.search("tx-zz")
        assert index.search("2099-01-02") == []
        assert "ALERT-TESTSEARCH1" not in index.search("2099-01-02")
        assert index.search("nomatchxyz") == []
        assert index.search("   ") == []
    finally:
        with store.connect() as db:
            db.execute("DELETE FROM ctr_search_index WHERE alert_id=?", ("ALERT-TESTSEARCH1",))


def test_missed_rows_are_over_threshold_without_alert():
    rows = find_missed(StateStore(find_ledger()))
    for row in rows:
        assert max(row["Cash in"], row["Cash out"]) > 10000
        assert row["Over by"] > 0
    assert sum(d["Missed"] for d in by_day(rows)) == len(rows)
