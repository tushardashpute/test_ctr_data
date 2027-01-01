from datetime import datetime
from decimal import Decimal

import ctr_source


def test_business_day_window_covers_one_calendar_day():
    start, end = ctr_source.business_day_window("2026-12-30")
    assert start == datetime(2026, 12, 30)
    assert end == datetime(2026, 12, 31)


def test_insert_writes_in_bulk_chunks():
    seen: list[int] = []

    class FakeDb:
        def executemany(self, sql, rows):
            seen.append(len(rows))

    rows = [{"PARTY_KEY": f"P{i}", "PARTY_LAST_NAME": "X"} for i in range(ctr_source.SOURCE_BULK_CHUNK + 3)]
    ctr_source._insert(FakeDb(), ("CORE", "PARTY"), rows)
    assert seen == [ctr_source.SOURCE_BULK_CHUNK, 3]


def test_transactions_replace_the_old_proposal():
    assert ("CORE", "TRANSACTIONS") in ctr_source.SPEC
    assert ("CORE", "CASH_TRANSACTION") not in ctr_source.SPEC
    assert ctr_source.PROPOSED == set()
    names = [column[0] for column in ctr_source.SPEC[("CORE", "TRANSACTIONS")]]
    assert "CASH_IN_AMOUNT" in names and "CASH_OUT_AMOUNT" in names
    assert "EXECUTER_PARTY_KEY" in names and "EXECUTION_BRANCH_KEY" in names
    assert "ACTIMIZE_CASH_IN" not in names


def test_map_transactions_skips_deleted_and_splits_both_sides():
    rows = [
        {
            "transaction_key": "TX-BOTH",
            "account_key": "A1",
            "executer_party_key": "P1",
            "execution_branch_key": "B1",
            "transaction_date_time": datetime(2026, 12, 21, 9, 15, 0),
            "trans_type_cd": "Deposit",
            "cash_in_amount": Decimal("12000.00"),
            "cash_out_amount": Decimal("11000.00"),
            "is_atm_deposit": 0,
            "is_deleted": 0,
            "is_unmatched": 0,
        },
        {
            "transaction_key": "TX-DEL",
            "transaction_date_time": datetime(2026, 12, 21, 10, 0, 0),
            "cash_in_amount": Decimal("15000.00"),
            "cash_out_amount": Decimal("0"),
            "is_deleted": 1,
            "is_unmatched": 0,
        },
        {
            "transaction_key": "TX-ATM",
            "account_key": "A2",
            "executer_party_key": "P2",
            "execution_branch_key": "B2",
            "transaction_date_time": datetime(2026, 12, 22, 11, 0, 0),
            "trans_type_cd": "Withdrawal",
            "cash_in_amount": Decimal("0"),
            "cash_out_amount": Decimal("10500.00"),
            "is_atm_deposit": 1,
            "is_deleted": 0,
            "is_unmatched": 0,
        },
        {
            "transaction_key": "TX-CHECK",
            "account_key": "A3",
            "executer_party_key": "P3",
            "execution_branch_key": "B3",
            "transaction_date_time": datetime(2026, 12, 21, 12, 0, 0),
            "trans_type_cd": "CheckDeposit",
            "cash_in_amount": Decimal("0"),
            "cash_out_amount": Decimal("0"),
            "acct_currency_amount": Decimal("4000.00"),
            "is_deleted": 0,
            "is_unmatched": 0,
        },
    ]
    mapped = ctr_source.map_transactions(rows, "2026-12-21")
    assert [row["transaction_id"] for row in mapped] == ["TX-BOTH-IN", "TX-BOTH-OUT", "TX-CHECK"]
    assert mapped[0]["direction"] == "cash-in" and mapped[0]["currency_amount"] == "12000.00"
    assert mapped[1]["direction"] == "cash-out" and mapped[1]["conductor_party_id"] == "P1"
    assert mapped[0]["branch_id"] == "B1" and mapped[0]["channel"] == "Teller"
    assert mapped[2]["currency_involved"] == "false" and mapped[2]["transaction_amount"] == "4000.00"
    next_day = ctr_source.map_transactions(rows, "2026-12-22")
    assert next_day[0]["transaction_id"] == "TX-ATM" and next_day[0]["channel"] == "ATM"
    behalf = ctr_source.map_transactions(
        [{
            "transaction_key": "TX-BEHALF",
            "account_key": "A9",
            "executer_party_key": "COND1",
            "execution_branch_key": "B1",
            "transaction_date_time": datetime(2026, 12, 21, 9, 0, 0),
            "trans_type_cd": "Deposit",
            "cash_in_amount": Decimal("12000.00"),
            "cash_out_amount": Decimal("0"),
            "is_deleted": 0,
            "is_unmatched": 0,
        }],
        "2026-12-21",
        {"A9": "OWN1"},
    )
    assert behalf[0]["conductor_party_id"] == "COND1" and behalf[0]["on_behalf_of_party_id"] == "OWN1"
