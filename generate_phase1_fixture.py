"""Generate Phase 1 fixture: 100 transactions, 35 candidates, 5 incomplete alerts."""

from __future__ import annotations

import csv
import json
from pathlib import Path


OUTPUT_DIR = Path(__file__).parent / "data" / "phase1"
BUSINESS_DATE = "2026-12-21"


def write_csv(name: str, rows: list[dict[str, object]]) -> None:
    path = OUTPUT_DIR / name
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def build() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    transactions: list[dict[str, object]] = []
    parties: dict[str, dict[str, str]] = {}
    accounts: dict[str, dict[str, str]] = {}
    relationships: list[dict[str, str]] = []
    expected: list[dict[str, object]] = []
    expected_roles: list[dict[str, object]] = []
    transaction_number = 1

    def add_party(party_id: str, incomplete: bool = False) -> None:
        if party_id in parties:
            return
        parties[party_id] = {
            "party_id": party_id,
            "party_type": "Individual",
            "legal_name": f"Synthetic Person {party_id}",
            "first_name": "Synthetic",
            "last_name": party_id,
            "tin_type": "SSN",
            "tin": "" if incomplete else f"TEST-ONLY-{party_id}",
            "date_of_birth": "1980-01-01",
            "address": "100 Synthetic Test Street",
            "city": "Atlanta",
            "state": "GA",
            "zip": "30301",
            "country": "US",
            "occupation": "Synthetic test fixture",
            "identification_type": "Synthetic test ID",
            "identification_number": f"TEST-{party_id}",
            "identification_issuing_state": "GA",
        }

    def add_account(account_id: str, owner_id: str) -> None:
        if account_id in accounts:
            return
        accounts[account_id] = {
            "account_id": account_id,
            "account_type": "Personal",
            "primary_owner_party_id": owner_id,
            "account_number": f"TEST-ACCOUNT-{account_id}",
            "currency": "USD",
            "status": "Open",
        }
        relationships.append({"account_id": account_id, "party_id": owner_id, "relationship_type": "OWNER"})

    def add_transaction(
        group_id: str,
        party_id: str,
        amount: int,
        is_currency: bool,
        transaction_type: str,
        index: int,
        incomplete_party: bool = False,
    ) -> None:
        nonlocal transaction_number
        transaction_id = f"T{transaction_number:03d}"
        account_id = f"A-{group_id}"
        branch_id = f"B{index % 4 + 1:02d}"
        add_party(party_id, incomplete_party)
        add_account(account_id, party_id)
        direction = "cash-in" if transaction_type != "Withdrawal" else "cash-out"
        channel = ("Teller", "ATM", "NightDeposit")[index % 3]
        transactions.append({
            "transaction_id": transaction_id,
            "scenario_id": group_id,
            "transaction_date": BUSINESS_DATE,
            "business_date": BUSINESS_DATE,
            "transaction_time": f"{9 + index % 8:02d}:00:00",
            "account_id": account_id,
            "branch_id": branch_id,
            "channel": channel,
            "transaction_type": transaction_type,
            "direction": direction,
            "transaction_amount": f"{amount:.2f}",
            "currency_amount": f"{amount:.2f}" if is_currency else "0.00",
            "currency": "USD",
            "currency_involved": str(is_currency).lower(),
            "conductor_party_id": party_id,
            "on_behalf_of_party_id": "",
            "transaction_status": "Posted",
            "exemption_status": "None",
        })
        expected_roles.append({
            "scenario_id": group_id,
            "party_id": party_id,
            "role": "2a",
            "expected_cash_in": f"{amount:.2f}" if direction == "cash-in" and is_currency else "0.00",
            "expected_cash_out": f"{amount:.2f}" if direction == "cash-out" and is_currency else "0.00",
        })
        transaction_number += 1

    # 75 transactions contribute to 35 independent reportable aggregations.
    for candidate_number in range(1, 36):
        group_id = f"C{candidate_number:03d}"
        party_id = f"P{candidate_number:03d}"
        is_incomplete = candidate_number > 30
        count = 3 if candidate_number <= 5 else 2
        amount = 4000 if count == 3 else 6000
        for index in range(count):
            add_transaction(group_id, party_id, amount, True, "Deposit", index, is_incomplete)
        expected.append({
            "aggregation_id": group_id,
            "business_date": BUSINESS_DATE,
            "applicable_party_id": party_id,
            "expected_reportable": "true",
            "expected_alert": "true",
            "expected_complete_information": str(not is_incomplete).lower(),
            "expected_cash_in": f"{count * amount:.2f}",
            "expected_cash_out": "0.00",
            "expected_transaction_count": count,
        })

    # 25 non-reportable rows: 19 below-threshold cash rows and 6 non-currency.
    nonreport_groups = [
        ("N001", 3, 1500, True, "Deposit"),
        ("N002", 3, 1500, True, "Deposit"),
        ("N003", 3, 1500, True, "Deposit"),
        ("N004", 2, 4000, True, "Deposit"),
        ("N005", 2, 4000, True, "Deposit"),
        ("N006", 2, 4000, True, "Deposit"),
        ("N007", 1, 9000, True, "Deposit"),
        ("N008", 1, 9000, True, "Deposit"),
        ("N009", 1, 9000, True, "Deposit"),
        ("N010", 1, 9000, True, "Deposit"),
        ("N011", 1, 12000, False, "CheckDeposit"),
        ("N012", 1, 15000, False, "WireTransfer"),
        ("N013", 1, 11000, False, "CheckDeposit"),
        ("N014", 1, 13000, False, "WireTransfer"),
        ("N015", 1, 12000, False, "CheckDeposit"),
        ("N016", 1, 15000, False, "WireTransfer"),
    ]
    for group_id, count, amount, is_currency, transaction_type in nonreport_groups:
        party_id = f"P-{group_id}"
        group_cash_total = 0
        for index in range(count):
            add_transaction(group_id, party_id, amount, is_currency, transaction_type, index)
            if is_currency:
                group_cash_total += amount
        expected.append({
            "aggregation_id": group_id,
            "business_date": BUSINESS_DATE,
            "applicable_party_id": party_id,
            "expected_reportable": "false",
            "expected_alert": "false",
            "expected_complete_information": "true",
            "expected_cash_in": f"{group_cash_total:.2f}",
            "expected_cash_out": "0.00",
            "expected_transaction_count": count,
        })

    write_csv("transactions.csv", transactions)
    write_csv("parties.csv", list(parties.values()))
    write_csv("accounts.csv", list(accounts.values()))
    write_csv("relationships.csv", relationships)
    write_csv("branches.csv", [
        {
            "branch_id": f"B{index:02d}",
            "institution_id": "TEST-FI-PHASE1",
            "name": f"Synthetic Phase 1 Branch {index:02d}",
            "address": "100 Synthetic Test Street",
            "city": "Atlanta",
            "state": "GA",
            "zip": "30301",
            "country": "US",
        }
        for index in range(1, 5)
    ])
    write_csv("expected_results.csv", expected)
    write_csv("expected_party_transaction_roles.csv", expected_roles)
    (OUTPUT_DIR / "expected_phase1_summary.json").write_text(
        json.dumps({
            "totalTransactions": 100,
            "transactionsContributingToReportableCtrActivity": 75,
            "nonReportableTransactions": 25,
            "ctrAlertsAfterAggregation": 35,
            "alertsWithAllMandatoryInformation": 30,
            "alertsWithMissingMandatoryInformation": 5,
            "ctrReportsGeneratedInEFile": 30,
            "expectedManualReviewPartyIds": [f"P{index:03d}" for index in range(31, 36)],
            "testOnly": True,
        }, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    build()
