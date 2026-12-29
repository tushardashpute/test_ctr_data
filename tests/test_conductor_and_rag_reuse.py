from decimal import Decimal

import ctr_rag
from ctr_mvp.engine import identify_conductor_groups


def _tx(tx_id, account, amount):
    return {"transaction_id": tx_id, "business_date": "2026-12-21", "currency_amount": amount, "direction": "cash-in",
            "currency_involved": "true", "transaction_status": "Posted", "exemption_status": "None",
            "conductor_party_id": "PRASANNA", "on_behalf_of_party_id": "", "account_id": account}


def test_one_conductor_two_account_owners_aggregates_to_one_ctr():
    """Same person deposits $7,000 for a company and $5,000 for himself on one business day."""
    accounts = {"ACCT-ABC": {"primary_owner_party_id": "ABC-RETAIL"}, "ACCT-PRAS": {"primary_owner_party_id": "PRASANNA"}}
    groups = identify_conductor_groups([_tx("TXN001", "ACCT-ABC", "7000.00"), _tx("TXN002", "ACCT-PRAS", "5000.00")],
                                       accounts, Decimal("10000.00"), set())
    assert len(groups) == 1
    group = groups[0]
    assert group["applicablePartyId"] == "PRASANNA"
    assert group["cashIn"] == Decimal("12000.00") and group["cashOut"] == Decimal("0.00")
    assert set(group["partyIds"]) == {"PRASANNA", "ABC-RETAIL"}
    assert group["ctrRequired"] is True


def test_exactly_ten_thousand_is_not_reportable_across_owners():
    accounts = {"ACCT-ABC": {"primary_owner_party_id": "ABC-RETAIL"}, "ACCT-PRAS": {"primary_owner_party_id": "PRASANNA"}}
    groups = identify_conductor_groups([_tx("T1", "ACCT-ABC", "6000.00"), _tx("T2", "ACCT-PRAS", "4000.00")],
                                       accounts, Decimal("10000.00"), set())
    assert groups[0]["ctrRequired"] is False


def test_regulatory_search_is_reused_per_scenario_type():
    ctr_rag.clear_scenario_cache()
    question = "multiple currency transactions by or on behalf of any person on one business day"
    for _ in range(100):  # 100 customers, same scenario type
        results = ctr_rag.retrieve_for_scenario("CONDUCTOR_MULTI_OWNER", question)
    assert results and "1010.313" in results[0]["citation"]
    assert ctr_rag.scenario_cache_stats() == {"searches": 1, "reused": 99}
    ctr_rag.retrieve_for_scenario("NIGHT_DEPOSIT", "deposits made at night treated as next business day")
    assert ctr_rag.scenario_cache_stats()["searches"] == 2
