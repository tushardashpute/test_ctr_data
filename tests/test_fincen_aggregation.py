"""FinCEN multi-TIN, related-TIN, beneficiary, and conductor aggregation edge cases."""

from __future__ import annotations

from decimal import Decimal

from ctr_mvp.engine import identify_conductor_groups, identify_multi_tin_groups
from ctr_mvp.guide_ops import (
    identify_common_beneficiary_groups,
    identify_primary_beneficiary_groups,
    identify_related_tin_groups,
)

THRESHOLD = Decimal("10000.00")
DAY = "2026-12-28"
NEXT = "2026-12-29"


def _tx(
    tx_id: str,
    account: str,
    amount: str,
    *,
    party: str = "",
    conductor: str = "",
    on_behalf: str = "",
    direction: str = "cash-in",
    business_date: str = DAY,
    status: str = "Posted",
) -> dict[str, str]:
    return {
        "transaction_id": tx_id,
        "business_date": business_date,
        "currency_amount": amount,
        "direction": direction,
        "currency_involved": "true",
        "transaction_status": status,
        "exemption_status": "None",
        "conductor_party_id": conductor or party,
        "on_behalf_of_party_id": on_behalf,
        "account_id": account,
    }


def _accounts(*pairs: tuple[str, str]) -> dict[str, dict[str, str]]:
    return {account_id: {"primary_owner_party_id": owner} for account_id, owner in pairs}


def test_multi_tin_same_tin_two_parties_over_threshold():
    parties = [
        {"party_id": "A", "tin": "TEST-ONLY-SHARED", "tin_type": "SSN"},
        {"party_id": "B", "tin": "TEST-ONLY-SHARED", "tin_type": "SSN"},
    ]
    groups = identify_multi_tin_groups(
        [_tx("T1", "AA", "6000.00", party="A"), _tx("T2", "BB", "6000.00", party="B")],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        THRESHOLD,
    )
    assert len(groups) == 1
    assert groups[0]["ctrRequired"] is True
    assert groups[0]["cashIn"] == Decimal("12000.00")
    assert groups[0]["tin"] == "TEST-ONLY-SHARED"


def test_multi_tin_exactly_ten_thousand_is_not_reportable():
    parties = [
        {"party_id": "A", "tin": "111-22-3333", "tin_type": "SSN"},
        {"party_id": "B", "tin": "111223333", "tin_type": "SSN"},
    ]
    groups = identify_multi_tin_groups(
        [_tx("T1", "AA", "5000.00", party="A"), _tx("T2", "BB", "5000.00", party="B")],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        THRESHOLD,
    )
    assert groups[0]["ctrRequired"] is False
    assert groups[0]["cashIn"] == Decimal("10000.00")


def test_multi_tin_does_not_mix_ssn_and_ein_or_business_days():
    parties = [
        {"party_id": "A", "tin": "999", "tin_type": "SSN"},
        {"party_id": "B", "tin": "999", "tin_type": "EIN"},
        {"party_id": "C", "tin": "999", "tin_type": "SSN"},
    ]
    groups = identify_multi_tin_groups(
        [
            _tx("T1", "AA", "6000.00", party="A"),
            _tx("T2", "BB", "6000.00", party="B"),
            _tx("T3", "CC", "6000.00", party="C", business_date=NEXT),
        ],
        _accounts(("AA", "A"), ("BB", "B"), ("CC", "C")),
        parties,
        THRESHOLD,
    )
    assert groups == []


def test_multi_tin_cash_in_and_cash_out_are_not_netted():
    parties = [
        {"party_id": "A", "tin": "555", "tin_type": "SSN"},
        {"party_id": "B", "tin": "555", "tin_type": "SSN"},
    ]
    groups = identify_multi_tin_groups(
        [
            _tx("T1", "AA", "6000.00", party="A"),
            _tx("T2", "BB", "6000.00", party="B", direction="cash-out"),
        ],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        THRESHOLD,
    )
    assert groups[0]["cashIn"] == Decimal("6000.00")
    assert groups[0]["cashOut"] == Decimal("6000.00")
    assert groups[0]["ctrRequired"] is False


def test_related_tin_group_aggregates_distinct_tins():
    parties = [
        {"party_id": "A", "tin": "EIN-A", "tin_type": "EIN"},
        {"party_id": "B", "tin": "EIN-B", "tin_type": "EIN"},
    ]
    related = [
        {"group_id": "RTG-1", "tin": "EIN-A", "tin_type": "EIN", "end_date": "2027-12-31"},
        {"group_id": "RTG-1", "tin": "EIN-B", "tin_type": "EIN", "end_date": "2027-12-31"},
    ]
    groups = identify_related_tin_groups(
        [_tx("T1", "AA", "6000.00", party="A"), _tx("T2", "BB", "6000.01", party="B")],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        related,
        THRESHOLD,
    )
    assert len(groups) == 1
    assert groups[0]["tin"] == "RTG-1"
    assert groups[0]["ctrRequired"] is True
    assert groups[0]["cashIn"] == Decimal("12000.01")


def test_related_tin_ignores_single_party_and_expired_group():
    parties = [
        {"party_id": "A", "tin": "EIN-A", "tin_type": "EIN"},
        {"party_id": "B", "tin": "EIN-B", "tin_type": "EIN"},
    ]
    related = [
        {"group_id": "RTG-1", "tin": "EIN-A", "tin_type": "EIN", "end_date": "2026-12-27"},
        {"group_id": "RTG-1", "tin": "EIN-B", "tin_type": "EIN", "end_date": "2026-12-27"},
    ]
    expired = identify_related_tin_groups(
        [_tx("T1", "AA", "6000.00", party="A"), _tx("T2", "BB", "6000.00", party="B")],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        related,
        THRESHOLD,
    )
    single = identify_related_tin_groups(
        [_tx("T1", "AA", "12000.00", party="A")],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        [
            {"group_id": "RTG-1", "tin": "EIN-A", "tin_type": "EIN", "end_date": ""},
            {"group_id": "RTG-1", "tin": "EIN-B", "tin_type": "EIN", "end_date": ""},
        ],
        THRESHOLD,
    )
    assert expired == []
    assert single == []


def test_primary_beneficiary_aggregates_across_accounts():
    relationships = [
        {"account_id": "AX", "party_id": "BEN", "relationship_type": "PRIMARY_BENEFICIARY"},
        {"account_id": "AY", "party_id": "BEN", "relationship_type": "PRIMARY_BENEFICIARY"},
        {"account_id": "AZ", "party_id": "POA", "relationship_type": "POWER_OF_ATTORNEY"},
    ]
    groups = identify_primary_beneficiary_groups(
        [
            _tx("T1", "AX", "6000.00", party="OWNX"),
            _tx("T2", "AY", "4000.01", party="OWNY"),
            _tx("T3", "AZ", "12000.00", party="OWNZ"),
        ],
        _accounts(("AX", "OWNX"), ("AY", "OWNY"), ("AZ", "OWNZ")),
        relationships,
        THRESHOLD,
    )
    by_party = {row["applicablePartyId"]: row for row in groups}
    assert by_party["BEN"]["ctrRequired"] is True
    assert by_party["BEN"]["cashIn"] == Decimal("10000.01")
    assert "POA" not in by_party


def test_primary_beneficiary_single_deposit_over_threshold():
    groups = identify_primary_beneficiary_groups(
        [_tx("T1", "AX", "10000.01", party="OWN")],
        _accounts(("AX", "OWN")),
        [{"account_id": "AX", "party_id": "BEN", "relationship_type": "PRIMARY_BENEFICIARY"}],
        THRESHOLD,
    )
    assert groups[0]["ctrRequired"] is True
    assert groups[0]["transactionIds"] == ["T1"]


def test_common_beneficiary_secondary_and_common_owner():
    relationships = [
        {"account_id": "AX", "party_id": "BEN", "relationship_type": "SECONDARY_BENEFICIARY"},
        {"account_id": "AY", "party_id": "BEN", "relationship_type": "BENEFICIARY"},
        {"account_id": "C1", "party_id": "COM", "relationship_type": "COMMON_OWNER"},
        {"account_id": "C2", "party_id": "COM", "relationship_type": "COMMON_OWNER"},
    ]
    groups = identify_common_beneficiary_groups(
        [
            _tx("T1", "AX", "6000.00", party="OWNX"),
            _tx("T2", "AY", "6000.00", party="OWNY"),
            _tx("T3", "C1", "3000.00", party="COM", conductor="COM"),
            _tx("T4", "C2", "7000.01", party="OWN2", conductor="COM"),
        ],
        _accounts(("AX", "OWNX"), ("AY", "OWNY"), ("C1", "COM"), ("C2", "OWN2")),
        relationships,
        THRESHOLD,
        include_secondary=True,
    )
    by_party = {row["applicablePartyId"]: row for row in groups}
    assert by_party["BEN"]["ctrRequired"] is True
    assert by_party["BEN"]["cashIn"] == Decimal("12000.00")
    assert by_party["COM"]["ctrRequired"] is True
    assert by_party["COM"]["cashIn"] == Decimal("10000.01")


def test_common_beneficiary_excludes_poa_and_own_account_only_activity():
    groups = identify_common_beneficiary_groups(
        [
            _tx("T1", "OWN", "6000.00", party="SELF"),
            _tx("T2", "OWN", "6000.00", party="SELF"),
            _tx("T3", "POAACC", "12000.00", party="OWNER"),
        ],
        _accounts(("OWN", "SELF"), ("POAACC", "OWNER")),
        [
            {"account_id": "OWN", "party_id": "SELF", "relationship_type": "OWNER"},
            {"account_id": "POAACC", "party_id": "ATTORNEY", "relationship_type": "POWER_OF_ATTORNEY"},
        ],
        THRESHOLD,
    )
    parties = {row["applicablePartyId"] for row in groups}
    assert "SELF" not in parties
    assert "ATTORNEY" not in parties


def test_common_beneficiary_can_ignore_secondary_when_setting_off():
    groups = identify_common_beneficiary_groups(
        [_tx("T1", "AX", "6000.00", party="OWNX"), _tx("T2", "AY", "6000.00", party="OWNY")],
        _accounts(("AX", "OWNX"), ("AY", "OWNY")),
        [
            {"account_id": "AX", "party_id": "BEN", "relationship_type": "SECONDARY_BENEFICIARY"},
            {"account_id": "AY", "party_id": "BEN", "relationship_type": "SECONDARY_BENEFICIARY"},
        ],
        THRESHOLD,
        include_secondary=False,
    )
    assert groups == []


def test_conductor_aggregates_own_and_on_behalf_cash_out():
    accounts = _accounts(("OWN", "COND"), ("OTH", "OTHER"))
    groups = identify_conductor_groups(
        [
            _tx("T1", "OWN", "6000.00", conductor="COND", direction="cash-out"),
            _tx("T2", "OTH", "4000.01", conductor="COND", on_behalf="OTHER", direction="cash-out"),
        ],
        accounts,
        THRESHOLD,
        set(),
    )
    assert groups[0]["applicablePartyId"] == "COND"
    assert groups[0]["cashOut"] == Decimal("10000.01")
    assert groups[0]["ctrRequired"] is True
    assert set(groups[0]["partyIds"]) == {"COND", "OTHER"}


def test_conductor_exactly_ten_thousand_and_covered_transactions():
    accounts = _accounts(("A1", "P1"), ("A2", "P2"))
    exact = identify_conductor_groups(
        [
            _tx("T1", "A1", "6000.00", conductor="COND", on_behalf="P1"),
            _tx("T2", "A2", "4000.00", conductor="COND", on_behalf="P2"),
        ],
        accounts,
        THRESHOLD,
        set(),
    )
    covered = identify_conductor_groups(
        [_tx("T3", "A1", "12000.00", conductor="COND", on_behalf="P1")],
        accounts,
        THRESHOLD,
        {"T3"},
    )
    assert exact[0]["ctrRequired"] is False
    assert covered[0]["ctrRequired"] is False


def test_incomplete_transaction_holds_supplemental_groups():
    parties = [
        {"party_id": "A", "tin": "777", "tin_type": "SSN"},
        {"party_id": "B", "tin": "777", "tin_type": "SSN"},
    ]
    groups = identify_multi_tin_groups(
        [_tx("T1", "AA", "6000.00", party="A"), _tx("T2", "BB", "6000.00", party="B")],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        THRESHOLD,
        incomplete_ids={"T2"},
    )
    assert groups[0]["ctrRequired"] is False
    assert groups[0]["incomplete"] is True


def test_invalid_exemption_still_aggregates_multi_tin():
    parties = [
        {"party_id": "A", "tin": "888", "tin_type": "SSN"},
        {"party_id": "B", "tin": "888", "tin_type": "SSN"},
    ]
    tx_b = _tx("T2", "BB", "6000.00", party="B")
    tx_b["exemption_status"] = "Invalid"
    groups = identify_multi_tin_groups(
        [_tx("T1", "AA", "6000.00", party="A"), tx_b],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        THRESHOLD,
    )
    assert groups[0]["ctrRequired"] is True
    assert groups[0]["cashIn"] == Decimal("12000.00")


def test_related_tin_normalizes_dashed_tin_and_member_end_date():
    parties = [
        {"party_id": "A", "tin": "12-3456789", "tin_type": "EIN"},
        {"party_id": "B", "tin": "987654321", "tin_type": "EIN"},
    ]
    related = [
        {"group_id": "RTG-1", "tin": "123456789", "tin_type": "EIN", "end_date": "2027-12-31"},
        {"group_id": "RTG-1", "tin": "98-7654321", "tin_type": "EIN", "end_date": "2026-12-27"},
    ]
    expired_member = identify_related_tin_groups(
        [_tx("T1", "AA", "6000.00", party="A"), _tx("T2", "BB", "6000.00", party="B")],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        related,
        THRESHOLD,
    )
    live = identify_related_tin_groups(
        [_tx("T1", "AA", "6000.00", party="A"), _tx("T2", "BB", "6000.01", party="B")],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        [
            {"group_id": "RTG-1", "tin": "123456789", "tin_type": "EIN", "end_date": "2027-12-31"},
            {"group_id": "RTG-1", "tin": "98-7654321", "tin_type": "EIN", "end_date": "2027-12-31"},
        ],
        THRESHOLD,
    )
    assert expired_member == []
    assert live[0]["ctrRequired"] is True
    assert live[0]["cashIn"] == Decimal("12000.01")


def test_related_tin_does_not_net_cash_in_and_cash_out():
    parties = [
        {"party_id": "A", "tin": "EIN-A", "tin_type": "EIN"},
        {"party_id": "B", "tin": "EIN-B", "tin_type": "EIN"},
    ]
    groups = identify_related_tin_groups(
        [
            _tx("T1", "AA", "6000.00", party="A"),
            _tx("T2", "BB", "6000.00", party="B", direction="cash-out"),
        ],
        _accounts(("AA", "A"), ("BB", "B")),
        parties,
        [
            {"group_id": "RTG-1", "tin": "EIN-A", "tin_type": "EIN", "end_date": ""},
            {"group_id": "RTG-1", "tin": "EIN-B", "tin_type": "EIN", "end_date": ""},
        ],
        THRESHOLD,
    )
    assert groups[0]["cashIn"] == Decimal("6000.00")
    assert groups[0]["cashOut"] == Decimal("6000.00")
    assert groups[0]["ctrRequired"] is False


def test_primary_beneficiary_cash_out_and_exact_threshold():
    relationships = [
        {"account_id": "AX", "party_id": "BEN", "relationship_type": "PRIMARY_BENEFICIARY"},
        {"account_id": "AY", "party_id": "BEN", "relationship_type": "PRIMARY_BENEFICIARY"},
    ]
    over = identify_primary_beneficiary_groups(
        [
            _tx("T1", "AX", "6000.00", party="OWNX", direction="cash-out"),
            _tx("T2", "AY", "4000.01", party="OWNY", direction="cash-out"),
        ],
        _accounts(("AX", "OWNX"), ("AY", "OWNY")),
        relationships,
        THRESHOLD,
    )
    exact = identify_primary_beneficiary_groups(
        [
            _tx("T1", "AX", "5000.00", party="OWNX"),
            _tx("T2", "AY", "5000.00", party="OWNY"),
        ],
        _accounts(("AX", "OWNX"), ("AY", "OWNY")),
        relationships,
        THRESHOLD,
    )
    assert over[0]["cashOut"] == Decimal("10000.01")
    assert over[0]["ctrRequired"] is True
    assert exact[0]["ctrRequired"] is False


def test_joint_owner_aggregates_with_own_account_cash():
    groups = identify_common_beneficiary_groups(
        [
            _tx("T1", "JOINT", "6000.00", party="OWN"),
            _tx("T2", "OWNACC", "6000.01", party="JOINT"),
        ],
        _accounts(("JOINT", "OWN"), ("OWNACC", "JOINT")),
        [
            {"account_id": "JOINT", "party_id": "OWN", "relationship_type": "OWNER"},
            {"account_id": "JOINT", "party_id": "JOINT", "relationship_type": "JOINT_OWNER"},
            {"account_id": "OWNACC", "party_id": "JOINT", "relationship_type": "OWNER"},
        ],
        THRESHOLD,
    )
    by_party = {row["applicablePartyId"]: row for row in groups}
    assert by_party["JOINT"]["ctrRequired"] is True
    assert by_party["JOINT"]["cashIn"] == Decimal("12000.01")


def test_common_beneficiary_exactly_ten_thousand_is_not_reportable():
    groups = identify_common_beneficiary_groups(
        [_tx("T1", "AX", "5000.00", party="OWNX"), _tx("T2", "AY", "5000.00", party="OWNY")],
        _accounts(("AX", "OWNX"), ("AY", "OWNY")),
        [
            {"account_id": "AX", "party_id": "BEN", "relationship_type": "SECONDARY_BENEFICIARY"},
            {"account_id": "AY", "party_id": "BEN", "relationship_type": "SECONDARY_BENEFICIARY"},
        ],
        THRESHOLD,
    )
    assert groups[0]["cashIn"] == Decimal("10000.00")
    assert groups[0]["ctrRequired"] is False


def test_multi_tin_uses_on_behalf_party_tin():
    parties = [
        {"party_id": "A", "tin": "SHARED", "tin_type": "SSN"},
        {"party_id": "B", "tin": "SHARED", "tin_type": "SSN"},
        {"party_id": "C", "tin": "OTHER", "tin_type": "SSN"},
    ]
    groups = identify_multi_tin_groups(
        [
            _tx("T1", "AA", "6000.00", party="C", conductor="C", on_behalf="A"),
            _tx("T2", "BB", "6000.00", party="B"),
        ],
        _accounts(("AA", "C"), ("BB", "B")),
        parties,
        THRESHOLD,
    )
    assert groups[0]["ctrRequired"] is True
    assert set(groups[0]["partyIds"]) == {"A", "B"}
