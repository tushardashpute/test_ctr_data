"""Generate the MVP-spec fixture: exactly 100 synthetic transactions in the 13 scenarios of the MVP table.

Expected results are declared here, per scenario, from the scenario definition
itself (amount arithmetic against the strict > $10,000 rule). They are NOT
produced by running the detection engine, so a test can compare the engine to
an independent expectation.

    Scenario                                 TX   Expected CTRs
    1  Single cash deposit > $10,000         10   10
    2  Multiple cash deposits                15    5
    3  Multiple cash withdrawals             10    5
    4  Mixed cash-in and cash-out            10    2
    5  Same party, multiple accounts         10    5
    6  Same party, multiple branches         10    5
    7  ATM cash deposits                      5    1
    8  Night deposits                         5    1
    9  Exactly $10,000                        5    0
    10 Below $10,000                          5    0
    11 Non-cash transactions                  5    0
    12 Known business, five conductors        5    1
    13 Valid exempt transactions              5    0
                                            ---   --
                                            100   35

All parties are synthetic (TEST-ONLY identifiers). Every party that must be
reported carries complete mandatory information.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

DEFAULT_OUTPUT = Path(__file__).parent / "data" / "mvp_spec"
BUSINESS_DATE = "2026-12-21"

SCENARIOS = {
    1: "Single cash deposit > $10,000",
    2: "Multiple cash deposits",
    3: "Multiple cash withdrawals",
    4: "Mixed cash-in and cash-out",
    5: "Same party, multiple accounts",
    6: "Same party, multiple branches",
    7: "ATM cash deposits",
    8: "Night deposits",
    9: "Exactly $10,000",
    10: "Below $10,000",
    11: "Non-cash transactions",
    12: "Known business deposit relationships",
    13: "Valid exempt transactions",
}
THRESHOLD = 10_000


def _write(directory: Path, name: str, rows: list[dict[str, object]]) -> None:
    with (directory / name).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def build(output_dir: Path = DEFAULT_OUTPUT) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    transactions: list[dict[str, object]] = []
    parties: dict[str, dict[str, str]] = {}
    accounts: dict[str, dict[str, str]] = {}
    relationships: list[dict[str, str]] = []
    expected_groups: list[dict[str, object]] = []
    counter = 0

    def party(party_id: str, business: bool = False) -> None:
        if party_id in parties:
            return
        parties[party_id] = {
            "party_id": party_id,
            "party_type": "Business" if business else "Individual",
            "legal_name": f"Synthetic {'Business' if business else 'Person'} {party_id}",
            "first_name": "" if business else "Synthetic",
            "last_name": "" if business else party_id,
            "tin_type": "EIN" if business else "SSN",
            "tin": f"TEST-ONLY-{party_id}",
            "date_of_birth": "" if business else "1980-01-01",
            "address": "100 Synthetic Test Street",
            "city": "Atlanta",
            "state": "GA",
            "zip": "30301",
            "country": "US",
            "occupation": "Synthetic test fixture",
            "identification_type": "" if business else "Synthetic test ID",
            "identification_number": "" if business else f"TEST-{party_id}",
            "identification_issuing_state": "" if business else "GA",
        }

    def account(account_id: str, owner: str, business: bool = False) -> None:
        if account_id in accounts:
            return
        accounts[account_id] = {
            "account_id": account_id,
            "account_type": "Business" if business else "Personal",
            "primary_owner_party_id": owner,
            "account_number": f"TEST-ACCOUNT-{account_id}",
            "currency": "USD",
            "status": "Open",
        }
        relationships.append({"account_id": account_id, "party_id": owner, "relationship_type": "OWNER"})

    def tx(
        scenario: int, party_id: str, account_id: str, amount: int, *, direction: str = "cash-in",
        branch: str = "B01", channel: str = "Teller", kind: str = "Deposit", currency: bool = True,
        conductor: str | None = None, on_behalf: str = "", exemption: str = "None", business: bool = False,
    ) -> None:
        nonlocal counter
        counter += 1
        party(party_id, business)
        if conductor:
            party(conductor)
        account(account_id, party_id, business)
        transactions.append({
            "transaction_id": f"T{counter:03d}",
            "scenario_id": f"S{scenario:02d}",
            "transaction_date": BUSINESS_DATE,
            "business_date": BUSINESS_DATE,
            "transaction_time": f"{9 + counter % 8:02d}:{counter % 60:02d}:00",
            "account_id": account_id,
            "branch_id": branch,
            "channel": channel,
            "transaction_type": kind,
            "direction": direction,
            "transaction_amount": f"{amount:.2f}",
            "currency_amount": f"{amount:.2f}" if currency else "0.00",
            "currency": "USD",
            "currency_involved": str(currency).lower(),
            "conductor_party_id": conductor or party_id,
            "on_behalf_of_party_id": on_behalf,
            "transaction_status": "Posted",
            "exemption_status": exemption,
        })

    def expect(scenario: int, party_id: str, cash_in: int, cash_out: int, tx_count: int) -> None:
        # Independent expectation: strictly greater than the threshold in either direction.
        reportable = cash_in > THRESHOLD or cash_out > THRESHOLD
        expected_groups.append({
            "scenario": scenario, "applicablePartyId": party_id, "reportable": reportable,
            "cashIn": cash_in, "cashOut": cash_out, "transactionCount": tx_count,
        })

    # 1: ten independent parties, one $12,000 deposit each.
    for n in range(1, 11):
        p = f"S01P{n:02d}"
        tx(1, p, f"A-{p}", 12_000)
        expect(1, p, 12_000, 0, 1)
    # 2: five parties, $4,000 + $5,000 + $3,000 deposits.
    for n in range(1, 6):
        p = f"S02P{n:02d}"
        for amount in (4_000, 5_000, 3_000):
            tx(2, p, f"A-{p}", amount)
        expect(2, p, 12_000, 0, 3)
    # 3: five parties, $6,000 + $7,000 withdrawals.
    for n in range(1, 6):
        p = f"S03P{n:02d}"
        for amount in (6_000, 7_000):
            tx(3, p, f"A-{p}", amount, direction="cash-out", kind="Withdrawal")
        expect(3, p, 0, 13_000, 2)
    # 4: mixed directions are never netted or added together.
    for n, (cash_in, cash_out) in enumerate([(12_000, 3_000), (3_000, 12_000), (7_000, 6_000), (5_000, 5_000), (9_000, 9_000)], 1):
        p = f"S04P{n:02d}"
        tx(4, p, f"A-{p}", cash_in)
        tx(4, p, f"A-{p}", cash_out, direction="cash-out", kind="Withdrawal")
        expect(4, p, cash_in, cash_out, 2)
    # 5: one party, two accounts, $6,000 and $7,000.
    for n in range(1, 6):
        p = f"S05P{n:02d}"
        tx(5, p, f"A-{p}-1", 6_000)
        tx(5, p, f"A-{p}-2", 7_000)
        # the second account must belong to the same party
        accounts[f"A-{p}-2"]["primary_owner_party_id"] = p
        expect(5, p, 13_000, 0, 2)
    # 6: one party, two branches, $6,000 and $7,000.
    for n in range(1, 6):
        p = f"S06P{n:02d}"
        tx(6, p, f"A-{p}", 6_000, branch="B01")
        tx(6, p, f"A-{p}", 7_000, branch="B02")
        expect(6, p, 13_000, 0, 2)
    # 7: five ATM deposits of $2,500 by one known account holder.
    for _ in range(5):
        tx(7, "S07P01", "A-S07P01", 2_500, channel="ATM", branch="B03")
    expect(7, "S07P01", 12_500, 0, 5)
    # 8: five night deposits of $2,500 for one known business.
    for _ in range(5):
        tx(8, "S08B01", "A-S08B01", 2_500, channel="NightDeposit", branch="B04", business=True)
    expect(8, "S08B01", 12_500, 0, 5)
    # 9: exactly $10,000 does not exceed the threshold.
    for n in range(1, 6):
        p = f"S09P{n:02d}"
        tx(9, p, f"A-{p}", 10_000)
        expect(9, p, 10_000, 0, 1)
    # 10: $9,000 is below the threshold.
    for n in range(1, 6):
        p = f"S10P{n:02d}"
        tx(10, p, f"A-{p}", 9_000)
        expect(10, p, 9_000, 0, 1)
    # 11: non-currency transfers never count, whatever the amount.
    for n in range(1, 6):
        p = f"S11P{n:02d}"
        tx(11, p, f"A-{p}", 15_000, kind="WireTransfer", currency=False)
        expect(11, p, 0, 0, 1)
    # 12: one business, five known conductors depositing $3,000 each on its behalf.
    for n in range(1, 6):
        tx(12, "S12B01", "A-S12B01", 3_000, conductor=f"S12C{n:02d}", on_behalf="S12B01", business=True)
    expect(12, "S12B01", 15_000, 0, 5)
    # 13: valid exemptions exclude the activity.
    for n in range(1, 6):
        p = f"S13B{n:02d}"
        tx(13, p, f"A-{p}", 12_000, exemption="VALID", business=True)
        expect(13, p, 0, 0, 1)

    assert len(transactions) == 100, len(transactions)
    expected_ctrs = {s: sum(1 for g in expected_groups if g["scenario"] == s and g["reportable"]) for s in SCENARIOS}
    summary = {
        "totalTransactions": 100,
        "ctrAlertsAfterAggregation": sum(expected_ctrs.values()),
        "alertsWithAllMandatoryInformation": sum(expected_ctrs.values()),
        "alertsWithMissingMandatoryInformation": 0,
        "ctrReportsGeneratedInEFile": sum(expected_ctrs.values()),
        "expectedCtrsByScenario": {f"S{s:02d}": n for s, n in expected_ctrs.items()},
        "scenarioNames": {f"S{s:02d}": name for s, name in SCENARIOS.items()},
        "testOnly": True,
    }
    _write(output_dir, "transactions.csv", transactions)
    _write(output_dir, "parties.csv", list(parties.values()))
    _write(output_dir, "accounts.csv", list(accounts.values()))
    _write(output_dir, "relationships.csv", relationships)
    _write(output_dir, "branches.csv", [
        {"branch_id": f"B{i:02d}", "institution_id": "TEST-FI-MVP", "name": f"Synthetic MVP Branch {i:02d}",
         "address": "100 Synthetic Test Street", "city": "Atlanta", "state": "GA", "zip": "30301", "country": "US"}
        for i in range(1, 5)
    ])
    (output_dir / "expected_groups.json").write_text(json.dumps(expected_groups, indent=2) + "\n", encoding="utf-8")
    (output_dir / "expected_mvp_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(build(), indent=2))
