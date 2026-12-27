"""Create the 100-row synthetic CTR test fixture in data/."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path


DATA_DIR = Path(__file__).parent / "data"
BUSINESS_DATE = "2026-12-21"


def _is_business(party_id: str) -> bool:
    return party_id.endswith("C") or party_id in {"P15B", "P25B"}


@dataclass(frozen=True)
class Scenario:
    number: int
    name: str
    expected_ctr: bool
    entries: tuple[tuple[str, int, str, bool], ...]


def _entries(direction: str, amounts: tuple[int, ...], transaction_type: str = "Deposit", cash: bool = True):
    return tuple((direction, amount, transaction_type, cash) for amount in amounts)


SCENARIOS = [
    Scenario(1, "Single large cash deposit", True, _entries("cash-in", (12000, 1, 1, 1))),
    Scenario(2, "Exactly $10,000", False, _entries("cash-in", (2500, 2500, 2500, 2500))),
    Scenario(3, "Multiple cash deposits", True, _entries("cash-in", (4000, 3000, 2000, 2000))),
    Scenario(4, "Multiple cash withdrawals", True, _entries("cash-out", (4000, 3000, 2000, 2000), "Withdrawal")),
    Scenario(5, "Both directions exceed threshold", True, _entries("cash-in", (6000, 5000)) + _entries("cash-out", (6000, 5000), "Withdrawal")),
    Scenario(6, "Cash-in exceeds threshold, cash-out does not", True, _entries("cash-in", (4000, 4000, 4001)) + _entries("cash-out", (5000,), "Withdrawal")),
    Scenario(7, "Both directions below threshold", False, _entries("cash-in", (3000, 3000)) + _entries("cash-out", (3000, 3000), "Withdrawal")),
    Scenario(8, "Same customer, multiple accounts", True, _entries("cash-in", (3000, 3000, 3000, 2000))),
    Scenario(9, "Same customer, multiple branches", True, _entries("cash-in", (3000, 3000, 3000, 2000))),
    Scenario(10, "ATM and teller transactions", True, _entries("cash-in", (3000, 3000, 3000, 2000))),
    Scenario(11, "Weekend and Monday aggregation", True, _entries("cash-in", (3000, 3000, 3000, 2000))),
    Scenario(12, "Transactions on different business days", False, _entries("cash-in", (3000, 3000, 3000, 3000))),
    Scenario(13, "Employee deposits for company", True, _entries("cash-in", (4000, 3000, 2000, 2000))),
    Scenario(14, "Multiple employees deposit for same company", True, _entries("cash-in", (4000, 3000, 2000, 2000))),
    Scenario(15, "Same conductor, different companies", True, _entries("cash-in", (6000, 5000, 3000, 3000))),
    Scenario(16, "Personal and employer cash deposits", True, _entries("cash-in", (11000, 1000, 1000, 1000))),
    Scenario(17, "Joint account deposits", True, _entries("cash-in", (4000, 3000, 2000, 2000))),
    Scenario(18, "Power of Attorney deposits", True, _entries("cash-in", (4000, 3000, 2000, 2000))),
    Scenario(19, "Authorized signer deposits", True, _entries("cash-in", (4000, 3000, 2000, 2000))),
    Scenario(20, "Non-cash check deposits", False, _entries("cash-in", (4000, 3000, 2000, 2000), "CheckDeposit", False)),
    Scenario(21, "Non-cash wire transfers", False, _entries("cash-in", (4000, 3000, 2000, 2000), "WireTransfer", False)),
    Scenario(22, "Cash loan payments", True, _entries("cash-in", (4000, 3000, 2000, 2000), "LoanPayment")),
    Scenario(23, "Cash purchase of cashier's checks", True, _entries("cash-in", (4000, 3000, 2000, 2000), "CashierCheckPurchase")),
    Scenario(24, "Check cashing - cash received", True, _entries("cash-out", (4000, 3000, 2000, 2000), "CheckCashing")),
    Scenario(25, "Independent companies with common owner", False, _entries("cash-in", (3000, 3000, 3000, 3000))),
]


def write_csv(name: str, rows: list[dict[str, object]], columns: list[str]) -> None:
    with (DATA_DIR / name).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def build() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    parties: dict[str, dict[str, str]] = {}
    accounts: dict[str, dict[str, str]] = {}
    relationships: list[dict[str, str]] = []
    transactions: list[dict[str, object]] = []
    expected: list[dict[str, object]] = []
    expected_roles: list[dict[str, object]] = []

    def add_party(party_id: str, is_business: bool = False) -> None:
        if party_id in parties:
            return
        parties[party_id] = {
            "party_id": party_id,
            "party_type": "Entity" if is_business else "Individual",
            "legal_name": f"Synthetic Entity {party_id} LLC" if is_business else f"Synthetic Person {party_id}",
            "first_name": "" if is_business else "Synthetic",
            "last_name": "" if is_business else party_id,
            "tin_type": "EIN" if is_business else "SSN",
            "tin": f"TEST-ONLY-{party_id}",
            "date_of_birth": "" if is_business else "1980-01-01",
            "address": "100 Synthetic Test Street",
            "city": "Atlanta",
            "state": "GA",
            "zip": "30301",
            "country": "US",
            "occupation": "Synthetic test fixture",
            "identification_type": "Synthetic test ID" if not is_business else "",
            "identification_number": f"TEST-{party_id}" if not is_business else "",
            "identification_issuing_state": "GA" if not is_business else "",
        }

    def add_account(account_id: str, primary_owner: str, extra_relationships: list[tuple[str, str]] | None = None) -> None:
        if account_id in accounts:
            return
        accounts[account_id] = {
            "account_id": account_id,
            "account_type": "Business" if _is_business(primary_owner) else "Personal",
            "primary_owner_party_id": primary_owner,
            "account_number": f"TEST-ACCOUNT-{account_id}",
            "currency": "USD",
            "status": "Open",
        }
        add_party(primary_owner, _is_business(primary_owner))
        relationships.append({"account_id": account_id, "party_id": primary_owner, "relationship_type": "OWNER"})
        for party_id, relation_type in extra_relationships or []:
            add_party(party_id, _is_business(party_id))
            relationships.append({"account_id": account_id, "party_id": party_id, "relationship_type": relation_type})

    for scenario in SCENARIOS:
        number = scenario.number
        ids = lambda suffix: f"P{number:02d}{suffix}"
        personal_owner = ids("A")
        company = ids("C")
        add_party(personal_owner)
        add_party(ids("B"), _is_business(ids("B")))
        add_party(company, True)

        for index, (direction, amount, transaction_type, cash) in enumerate(scenario.entries):
            transaction_number = (number - 1) * 4 + index + 1
            transaction_id = f"T{transaction_number:03d}"
            account_id = f"A{number:02d}01"
            branch_id = "B01"
            channel = "Teller"
            business_date = BUSINESS_DATE
            transaction_date = BUSINESS_DATE
            conductor = personal_owner
            on_behalf = ""
            account_owner = personal_owner
            extra: list[tuple[str, str]] = []

            if number == 8:
                account_id = f"A08{index % 2 + 1:02d}"
            elif number == 9:
                branch_id = f"B{index + 1:02d}"
            elif number == 10:
                channel = "ATM" if index % 2 == 0 else "Teller"
            elif number == 11:
                transaction_date = ("2026-12-19", "2026-12-19", "2026-12-21", "2026-12-21")[index]
            elif number == 12:
                business_date = f"2026-12-{21 + index:02d}"
                transaction_date = business_date
            elif number == 13:
                account_owner = company
                conductor = personal_owner
                on_behalf = company
                extra = [(personal_owner, "EMPLOYEE")]
            elif number == 14:
                account_owner = company
                conductor = ids("A") if index % 2 == 0 else ids("B")
                on_behalf = company
                extra = [(ids("A"), "EMPLOYEE"), (ids("B"), "EMPLOYEE")]
            elif number == 15:
                account_owner = ids("B") if index < 2 else company
                conductor = personal_owner
                on_behalf = account_owner
                extra = [(personal_owner, "AUTHORIZED_SIGNER")]
                if index >= 2:
                    account_id = "A1502"
            elif number == 16:
                if index == 0:
                    account_owner = personal_owner
                    conductor = personal_owner
                else:
                    account_id = "A1602"
                    account_owner = company
                    conductor = personal_owner
                    on_behalf = company
                    extra = [(personal_owner, "EMPLOYEE")]
            elif number == 17:
                extra = [(ids("B"), "JOINT_OWNER")]
                conductor = personal_owner if index % 2 == 0 else ids("B")
            elif number == 18:
                account_owner = ids("B")
                conductor = personal_owner
                on_behalf = account_owner
                extra = [(personal_owner, "POWER_OF_ATTORNEY")]
            elif number == 19:
                account_owner = ids("B")
                conductor = personal_owner
                on_behalf = account_owner
                extra = [(personal_owner, "AUTHORIZED_SIGNER")]
            elif number in (20, 21):
                transaction_type = "CheckDeposit" if number == 20 else "WireTransfer"
                cash = False
            elif number == 25:
                account_owner = ids("B") if index < 2 else company
                account_id = "A2501" if index < 2 else "A2502"
                conductor = personal_owner
                extra = [(personal_owner, "COMMON_OWNER")]

            add_account(account_id, account_owner, extra)
            if number == 15 and index >= 2:
                add_account("A1501", ids("B"), [(personal_owner, "AUTHORIZED_SIGNER")])
            if number == 25:
                add_party(personal_owner)

            transactions.append({
                "transaction_id": transaction_id,
                "scenario_id": f"S{number:02d}",
                "transaction_date": transaction_date,
                "business_date": business_date,
                "transaction_time": f"{9 + index:02d}:00:00",
                "account_id": account_id,
                "branch_id": branch_id,
                "channel": channel,
                "transaction_type": transaction_type,
                "direction": direction,
                "transaction_amount": f"{amount:.2f}",
                "currency_amount": f"{amount:.2f}" if cash else "0.00",
                "currency": "USD",
                "currency_involved": str(cash).lower(),
                "conductor_party_id": conductor,
                "on_behalf_of_party_id": on_behalf,
                "transaction_status": "Posted",
                "exemption_status": "None",
            })

        all_in = sum(amount for direction, amount, _, cash in scenario.entries if direction == "cash-in" and cash)
        all_out = sum(amount for direction, amount, _, cash in scenario.entries if direction == "cash-out" and cash)
        expected.append({
            "scenario_id": f"S{number:02d}",
            "scenario_name": scenario.name,
            "expected_ctr_required": str(scenario.expected_ctr).lower(),
            "expected_reportable_case_count": 1 if scenario.expected_ctr else 0,
            "scenario_cash_in_total": f"{all_in:.2f}",
            "scenario_cash_out_total": f"{all_out:.2f}",
        })

        # Role fixture documents expected party-role amounts without treating
        # role totals as report totals (one transaction can have multiple roles).
        role_amounts: dict[tuple[str, str, str], int] = {}
        for index, (direction, amount, _, cash) in enumerate(scenario.entries):
            if not cash:
                continue
            conductor = personal_owner
            subject = personal_owner
            if number in (13, 14, 18, 19):
                conductor = ids("A") if number != 14 or index % 2 == 0 else ids("B")
                subject = company if number in (13, 14) else ids("B")
            elif number == 15:
                subject = ids("B") if index < 2 else company
            elif number == 16 and index > 0:
                subject = company
            elif number == 25:
                subject = ids("B") if index < 2 else company
            elif number == 17 and direction == "cash-in":
                for owner in (ids("A"), ids("B")):
                    key = (owner, "2a", direction)
                    role_amounts[key] = role_amounts.get(key, 0) + amount
                continue
            role = "2a" if conductor == subject else "2b"
            key = (conductor, role, direction)
            role_amounts[key] = role_amounts.get(key, 0) + amount
            if subject != conductor and number in (13, 14, 15, 16, 18, 19):
                key = (subject, "2c", direction)
                role_amounts[key] = role_amounts.get(key, 0) + amount
            if number == 25:
                key = (subject, "2a", direction)
                role_amounts[key] = role_amounts.get(key, 0) + amount
        for (party_id, role, direction), amount in sorted(role_amounts.items()):
            expected_roles.append({
                "scenario_id": f"S{number:02d}",
                "party_id": party_id,
                "role": role,
                "expected_cash_in": f"{amount:.2f}" if direction == "cash-in" else "0.00",
                "expected_cash_out": f"{amount:.2f}" if direction == "cash-out" else "0.00",
            })

    write_csv("transactions.csv", transactions, list(transactions[0]))
    write_csv("parties.csv", list(parties.values()), list(next(iter(parties.values()))))
    write_csv("accounts.csv", list(accounts.values()), list(next(iter(accounts.values()))))
    write_csv("relationships.csv", relationships, ["account_id", "party_id", "relationship_type"])
    write_csv("branches.csv", [
        {"branch_id": f"B{i:02d}", "institution_id": "TEST-FI-001", "name": f"Synthetic Branch {i:02d}", "address": "100 Synthetic Test Street", "city": "Atlanta", "state": "GA", "zip": "30301", "country": "US"}
        for i in range(1, 5)
    ], ["branch_id", "institution_id", "name", "address", "city", "state", "zip", "country"])
    write_csv("expected_results.csv", expected, list(expected[0]))
    write_csv("expected_party_transaction_roles.csv", expected_roles, list(expected_roles[0]))


if __name__ == "__main__":
    build()