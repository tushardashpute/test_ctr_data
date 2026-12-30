"""Generate a 100-transaction, two-day synthetic sample for detection and aggregation.

Expected results are declared from the scenario amounts and the strict
> $10,000 rule. They are not produced by running the detection engine.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

DEFAULT_OUTPUT = Path(__file__).parent / "data" / "sample_100"
DAY1 = "2026-12-28"
DAY2 = "2026-12-29"
THRESHOLD = 10_000

PARTY_FIELDS = [
    "party_id", "party_type", "legal_name", "first_name", "last_name", "tin_type", "tin",
    "date_of_birth", "address", "city", "state", "zip", "country", "occupation",
    "identification_type", "identification_number", "identification_issuing_state",
    "middle_name", "name_suffix", "phone_number", "email_address",
]
TX_FIELDS = [
    "transaction_id", "scenario_id", "transaction_date", "business_date", "transaction_time",
    "account_id", "branch_id", "channel", "transaction_type", "direction", "transaction_amount",
    "currency_amount", "currency", "currency_involved", "conductor_party_id",
    "on_behalf_of_party_id", "transaction_status", "exemption_status",
]


def _write(directory: Path, name: str, rows: list[dict[str, object]], fieldnames: list[str] | None = None) -> None:
    names = fieldnames or list(rows[0])
    with (directory / name).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=names)
        writer.writeheader()
        writer.writerows(rows)


def build(output_dir: Path = DEFAULT_OUTPUT) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    parties: dict[str, dict[str, str]] = {}
    accounts: dict[str, dict[str, str]] = {}
    relationships: list[dict[str, str]] = []
    transactions: list[dict[str, object]] = []
    expected_primary: list[dict[str, object]] = []
    expected_methods: list[dict[str, object]] = []
    counter = 0

    def party(
        party_id: str,
        *,
        business: bool = False,
        tin: str | None = None,
        tin_type: str | None = None,
        missing: str | None = None,
    ) -> None:
        if party_id in parties:
            if tin:
                parties[party_id]["tin"] = tin
            return
        individual = not business
        row = {
            "party_id": party_id,
            "party_type": "Business" if business else "Individual",
            "legal_name": f"Synthetic {'Business' if business else 'Person'} {party_id}",
            "first_name": "" if business else "Synthetic",
            "last_name": "" if business else party_id,
            "tin_type": tin_type or ("EIN" if business else "SSN"),
            "tin": tin if tin is not None else f"TEST-ONLY-{party_id}",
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
            "middle_name": "",
            "name_suffix": "",
            "phone_number": "5550100",
            "email_address": f"{party_id.lower()}@synthetic.test",
        }
        if missing:
            row[missing] = ""
        parties[party_id] = row

    def account(account_id: str, owner: str, *, business: bool = False) -> None:
        if account_id in accounts:
            return
        accounts[account_id] = {
            "account_id": account_id,
            "account_type": "Business" if business else "Personal",
            "primary_owner_party_id": owner,
            "account_number": f"TEST-ACCOUNT-{account_id}",
            "currency": "USD",
            "status": "Open",
            "opened_on": "2020-01-01",
        }
        relationships.append({"account_id": account_id, "party_id": owner, "relationship_type": "OWNER"})

    def relate(account_id: str, party_id: str, role: str) -> None:
        relationships.append({"account_id": account_id, "party_id": party_id, "relationship_type": role})

    def tx(
        scenario: str,
        day: str,
        owner: str,
        account_id: str,
        amount: float,
        *,
        direction: str = "cash-in",
        branch: str = "B01",
        channel: str = "Teller",
        kind: str = "Deposit",
        currency: bool = True,
        conductor: str | None = None,
        on_behalf: str = "",
        exemption: str = "None",
        status: str = "Posted",
        business: bool = False,
        owner_business: bool | None = None,
    ) -> str:
        nonlocal counter
        counter += 1
        party(owner, business=owner_business if owner_business is not None else business)
        if conductor:
            party(conductor)
        if on_behalf:
            party(on_behalf, business=business)
        account(account_id, owner, business=owner_business if owner_business is not None else business)
        tx_id = f"T{counter:03d}"
        cash_amount = amount if currency else 0.0
        transactions.append({
            "transaction_id": tx_id,
            "scenario_id": scenario,
            "transaction_date": day,
            "business_date": day,
            "transaction_time": f"{8 + (counter % 9):02d}:{(counter * 3) % 60:02d}:00",
            "account_id": account_id,
            "branch_id": branch,
            "channel": channel,
            "transaction_type": kind,
            "direction": direction,
            "transaction_amount": f"{amount:.2f}",
            "currency_amount": f"{cash_amount:.2f}",
            "currency": "USD",
            "currency_involved": str(currency).lower(),
            "conductor_party_id": conductor or owner,
            "on_behalf_of_party_id": on_behalf,
            "transaction_status": status,
            "exemption_status": exemption,
        })
        return tx_id

    def expect_primary(scenario: str, day: str, party_id: str, cash_in: float, cash_out: float, tx_count: int, *, reportable: bool | None = None) -> None:
        expected_primary.append({
            "scenario": scenario,
            "businessDate": day,
            "applicablePartyId": party_id,
            "cashIn": cash_in,
            "cashOut": cash_out,
            "transactionCount": tx_count,
            "reportable": (cash_in > THRESHOLD or cash_out > THRESHOLD) if reportable is None else reportable,
        })

    def expect_method(method: str, day: str, key: str, cash_in: float, cash_out: float, *, required: bool, tx_ids: list[str] | None = None) -> None:
        expected_methods.append({
            "method": method,
            "businessDate": day,
            "key": key,
            "cashIn": cash_in,
            "cashOut": cash_out,
            "ctrRequired": required,
            "transactionIds": tx_ids or [],
        })

    # Day 1: threshold edges, same-day aggregation, multi-party, MIL, consolidation.
    tx("S01", DAY1, "C01A", "A01", 12_000)
    expect_primary("S01", DAY1, "C01A", 12_000, 0, 1)

    tx("S02", DAY1, "C02A", "A02", 10_000)
    expect_primary("S02", DAY1, "C02A", 10_000, 0, 1)

    tx("S03", DAY1, "C03A", "A03", 10_000.01)
    expect_primary("S03", DAY1, "C03A", 10_000.01, 0, 1)

    for amount in (4_000, 4_000, 3_000):
        tx("S04", DAY1, "C04A", "A04", amount)
    expect_primary("S04", DAY1, "C04A", 11_000, 0, 3)

    tx("S05", DAY1, "C05A", "A05", 11_000)
    tx("S05", DAY1, "C05A", "A05", 11_000, direction="cash-out", kind="Withdrawal")
    expect_primary("S05", DAY1, "C05A", 11_000, 11_000, 2)

    tx("S06", DAY1, "C06A", "A06", 6_000)
    tx("S06", DAY1, "C06A", "A06", 6_000, direction="cash-out", kind="Withdrawal")
    expect_primary("S06", DAY1, "C06A", 6_000, 6_000, 2)

    tx("S07", DAY1, "C07A", "A07A", 6_000)
    tx("S07", DAY1, "C07A", "A07B", 5_500)
    expect_primary("S07", DAY1, "C07A", 11_500, 0, 2)

    tx("S08", DAY1, "C08A", "A08", 6_000, branch="B01")
    tx("S08", DAY1, "C08A", "A08", 5_500, branch="B02")
    expect_primary("S08", DAY1, "C08A", 11_500, 0, 2)

    tx("S09", DAY1, "C09A", "A09", 6_000, channel="ATM")
    tx("S09", DAY1, "C09A", "A09", 5_500, channel="Teller")
    expect_primary("S09", DAY1, "C09A", 11_500, 0, 2)

    tx("S10", DAY2, "C10A", "A10", 8_000, kind="WireTransfer", currency=False)
    tx("S10", DAY2, "C10A", "A10", 7_000, kind="WireTransfer", currency=False)
    expect_primary("S10", DAY2, "C10A", 0, 0, 0, reportable=False)

    tx("S11", DAY1, "C11A", "A11", 12_000, exemption="VALID")
    expect_primary("S11", DAY1, "C11A", 0, 0, 0, reportable=False)

    tx("S12", DAY1, "C12A", "A12", 12_000, exemption="INVALID")
    expect_primary("S12", DAY1, "C12A", 0, 0, 0, reportable=False)

    tx("S13", DAY1, "C13A", "A13", 12_000, status="Pending")
    expect_primary("S13", DAY1, "C13A", 0, 0, 0, reportable=False)

    party("C14A", missing="tin")
    tx("S14", DAY1, "C14A", "A14", 12_000)
    expect_primary("S14", DAY1, "C14A", 12_000, 0, 1)

    party("C15B", business=True)
    tx("S15", DAY1, "C15B", "A15", 6_000, conductor="C15X", on_behalf="C15B", business=True)
    tx("S15", DAY1, "C15B", "A15", 6_000, conductor="C15Y", on_behalf="C15B", business=True)
    expect_primary("S15", DAY1, "C15B", 12_000, 0, 2)
    expect_method("SAME_BENEFICIARY_MULTI_CONDUCTOR", DAY1, "C15B", 12_000, 0, required=True)

    party("C16B")
    tx("S16", DAY1, "C16A", "A16", 6_000, conductor="C16A")
    tx("S16", DAY1, "C16A", "A16", 6_000, conductor="C16B")
    relate("A16", "C16B", "JOINT_OWNER")
    expect_primary("S16", DAY1, "C16A", 12_000, 0, 2)
    expect_method("JOINT_OWNER_SAME_DAY", DAY1, "C16A", 12_000, 0, required=True)

    party("C17B")
    party("C17C")
    tx("S17", DAY1, "C17B", "A17B", 6_000, conductor="C17A", on_behalf="C17B")
    tx("S17", DAY1, "C17C", "A17C", 6_000, conductor="C17A", on_behalf="C17C")
    expect_primary("S17", DAY1, "C17B", 6_000, 0, 1)
    expect_primary("S17", DAY1, "C17C", 6_000, 0, 1)
    expect_method("CONDUCTOR", DAY1, "C17A", 12_000, 0, required=True)

    party("C18A", tin="TEST-ONLY-SHARED18")
    party("C18B", tin="TEST-ONLY-SHARED18")
    tx("S18", DAY1, "C18A", "A18A", 6_000)
    tx("S18", DAY1, "C18B", "A18B", 6_000)
    expect_primary("S18", DAY1, "C18A", 6_000, 0, 1)
    expect_primary("S18", DAY1, "C18B", 6_000, 0, 1)
    expect_method("MULTI_TIN", DAY1, "TEST-ONLY-SHARED18", 12_000, 0, required=True)

    party("C19A")
    tx("S19", DAY1, "C19X", "A19X", 6_000)
    tx("S19", DAY1, "C19Y", "A19Y", 6_000)
    relate("A19X", "C19A", "SECONDARY_BENEFICIARY")
    relate("A19Y", "C19A", "SECONDARY_BENEFICIARY")
    expect_primary("S19", DAY1, "C19X", 6_000, 0, 1)
    expect_primary("S19", DAY1, "C19Y", 6_000, 0, 1)
    expect_method("COMMON_BENEFICIARY", DAY1, "C19A", 12_000, 0, required=True)

    tx("S20", DAY1, "C20A", "A20", 4_000, kind="CashierCheckPurchase")
    tx("S20", DAY1, "C20A", "A20", 4_000, kind="CashierCheckPurchase")
    expect_primary("S20", DAY1, "C20A", 8_000, 0, 2)
    expect_method("MIL", DAY1, "C20A|C20A", 8_000, 0, required=True)

    tx("S21", DAY1, "C21A", "A21", 1_500, kind="MoneyOrderPurchase")
    tx("S21", DAY1, "C21A", "A21", 1_400, kind="MoneyOrderPurchase")
    expect_primary("S21", DAY1, "C21A", 2_900, 0, 2)
    expect_method("MIL", DAY1, "C21A|C21A", 2_900, 0, required=False)

    tx("S22", DAY1, "C22A", "A22", 6_000, kind="CashierCheckPurchase")
    tx("S22", DAY1, "C22A", "A22", 5_500, kind="CashierCheckPurchase")
    expect_primary("S22", DAY1, "C22A", 11_500, 0, 2)
    expect_method("MIL", DAY1, "C22A|C22A", 11_500, 0, required=False)

    party("C23B")
    tx("S23", DAY1, "C23A", "A23", 4_000, kind="CashierCheckPurchase")
    tx("S23", DAY1, "C23B", "A23B", 4_000, kind="CashierCheckPurchase", conductor="C23A", on_behalf="C23B")
    expect_primary("S23", DAY1, "C23A", 4_000, 0, 1)
    expect_primary("S23", DAY1, "C23B", 4_000, 0, 1)
    expect_method("MIL", DAY1, "C23A|C23A", 4_000, 0, required=True)
    expect_method("MIL", DAY1, "C23A|C23B", 4_000, 0, required=True)

    party("C24A", tin="TEST-ONLY-SHARED24")
    party("C24B", tin="TEST-ONLY-SHARED24")
    tx("S24", DAY1, "C24A", "A24A", 6_000)
    tx("S24", DAY1, "C24B", "A24B", 6_000)
    tx("S24", DAY1, "C24X", "A24X", 6_000)
    tx("S24", DAY1, "C24Y", "A24Y", 6_000)
    relate("A24X", "C24A", "SECONDARY_BENEFICIARY")
    relate("A24Y", "C24A", "SECONDARY_BENEFICIARY")
    expect_primary("S24", DAY1, "C24A", 6_000, 0, 1)
    expect_primary("S24", DAY1, "C24B", 6_000, 0, 1)
    expect_primary("S24", DAY1, "C24X", 6_000, 0, 1)
    expect_primary("S24", DAY1, "C24Y", 6_000, 0, 1)
    expect_method("MULTI_TIN", DAY1, "TEST-ONLY-SHARED24", 12_000, 0, required=True)
    expect_method("COMMON_BENEFICIARY", DAY1, "C24A", 18_000, 0, required=True)
    expect_method("CONSOLIDATION_SAME_PERSON", DAY1, "C24A", 0, 0, required=True)

    tx("S25", DAY1, "C25A", "A25", 6_000)
    expect_primary("S25", DAY1, "C25A", 6_000, 0, 1)

    tx("S26", DAY1, "C26A", "A26", 11_000, channel="ArmoredCar")
    expect_primary("S26", DAY1, "C26A", 11_000, 0, 1)

    party("C27B")
    tx("S27", DAY1, "C27A", "A27", 6_000, conductor="C27B")
    tx("S27", DAY1, "C27A", "A27", 6_000, conductor="C27B")
    relate("A27", "C27B", "POWER_OF_ATTORNEY")
    expect_primary("S27", DAY1, "C27A", 12_000, 0, 2)
    expect_method("POA_EXCLUDED_FROM_COMMON_BENEFICIARY", DAY1, "C27B", 12_000, 0, required=False)

    tx("S28", DAY1, "C28A", "A28", 9_999)
    expect_primary("S28", DAY1, "C28A", 9_999, 0, 1)

    tx("S29", DAY1, "C29A", "A29", 10_000, direction="cash-out", kind="Withdrawal")
    expect_primary("S29", DAY1, "C29A", 0, 10_000, 1)

    tx("S30", DAY1, "C30A", "A30", 6_000)
    expect_primary("S30", DAY1, "C30A", 6_000, 0, 1)

    # Day 2: same methods on the second business date, plus cross-day isolation.
    tx("S31", DAY2, "C31A", "A31", 10_000)
    expect_primary("S31", DAY2, "C31A", 10_000, 0, 1)

    tx("S32", DAY2, "C32A", "A32", 9_999.99)
    expect_primary("S32", DAY2, "C32A", 9_999.99, 0, 1)

    tx("S33", DAY2, "C33A", "A33", 6_000, direction="cash-out", kind="Withdrawal")
    tx("S33", DAY2, "C33A", "A33", 5_000.01, direction="cash-out", kind="Withdrawal")
    expect_primary("S33", DAY2, "C33A", 0, 11_000.01, 2)

    party("C34B", business=True)
    tx("S34", DAY2, "C34B", "A34", 4_000, conductor="C34X", on_behalf="C34B", business=True)
    tx("S34", DAY2, "C34B", "A34", 4_000, conductor="C34Y", on_behalf="C34B", business=True)
    tx("S34", DAY2, "C34B", "A34", 4_000, conductor="C34Z", on_behalf="C34B", business=True)
    expect_primary("S34", DAY2, "C34B", 12_000, 0, 3)
    expect_method("SAME_BENEFICIARY_MULTI_CONDUCTOR", DAY2, "C34B", 12_000, 0, required=True)

    party("C35A", business=True, tin="TEST-ONLY-C35A", tin_type="EIN")
    party("C35B", business=True, tin="TEST-ONLY-C35B", tin_type="EIN")
    tx("S35", DAY2, "C35A", "A35A", 6_000, business=True)
    tx("S35", DAY2, "C35B", "A35B", 6_000, business=True)
    expect_primary("S35", DAY2, "C35A", 6_000, 0, 1)
    expect_primary("S35", DAY2, "C35B", 6_000, 0, 1)
    expect_method("RELATED_TIN", DAY2, "RTG-35", 12_000, 0, required=True)

    tx("S25", DAY2, "C25A", "A25", 6_000)
    expect_primary("S25", DAY2, "C25A", 6_000, 0, 1)

    tx("S36", DAY2, "C30A", "A30", 6_000)
    tx("S36", DAY2, "C30A", "A30", 5_000)
    expect_primary("S36", DAY2, "C30A", 11_000, 0, 2)

    tx("S37", DAY2, "C37A", "A37", 6_000, conductor="C37A")
    party("C37B")
    tx("S37", DAY2, "C37B", "A37B", 6_000, conductor="C37A", on_behalf="C37B")
    expect_primary("S37", DAY2, "C37A", 6_000, 0, 1)
    expect_primary("S37", DAY2, "C37B", 6_000, 0, 1)
    expect_method("CONDUCTOR", DAY2, "C37A", 12_000, 0, required=True)

    tx("S38", DAY2, "C38A", "A38", 3_500, kind="MoneyOrderPurchase")
    tx("S38", DAY2, "C38A", "A38", 3_500, kind="TravelerCheckPurchase")
    expect_primary("S38", DAY2, "C38A", 7_000, 0, 2)
    expect_method("MIL", DAY2, "C38A|C38A", 7_000, 0, required=True)

    party("C39A")
    tx("S39", DAY2, "C39A", "A39", 12_000)
    expect_primary("S39", DAY2, "C39A", 0, 0, 0, reportable=False)

    party("C40B", business=True)
    tx("S40", DAY2, "C40B", "A40", 5_500, conductor="C40X", on_behalf="C40B", business=True)
    tx("S40", DAY2, "C40B", "A40", 5_500, conductor="C40Y", on_behalf="C40B", business=True)
    expect_primary("S40", DAY2, "C40B", 11_000, 0, 2)

    tx("S41", DAY2, "C41A", "A41", 10_000.01, direction="cash-out", kind="Withdrawal")
    expect_primary("S41", DAY2, "C41A", 0, 10_000.01, 1)

    tx("S42", DAY2, "C42A", "A42", 6_000)
    expect_primary("S42", DAY2, "C42A", 6_000, 0, 1)

    for _ in range(5):
        tx("S43", DAY2, "C43B", "A43", 2_500, channel="NightDeposit", business=True)
    expect_primary("S43", DAY2, "C43B", 12_500, 0, 5)

    tx("S44", DAY2, "C44A", "A44", 10_001)
    tx("S44", DAY2, "C44A", "A44", 2_000, direction="cash-out", kind="Withdrawal")
    expect_primary("S44", DAY2, "C44A", 10_001, 2_000, 2)

    party("C45A", missing="address")
    tx("S45", DAY2, "C45A", "A45", 12_000)
    expect_primary("S45", DAY2, "C45A", 12_000, 0, 1)

    tx("S46", DAY2, "C46A", "A46A", 6_000)
    tx("S46", DAY2, "C46A", "A46B", 5_500)
    expect_primary("S46", DAY2, "C46A", 11_500, 0, 2)

    tx("S47", DAY2, "C47A", "A47", 6_000, branch="B03")
    tx("S47", DAY2, "C47A", "A47", 5_500, branch="B04")
    expect_primary("S47", DAY2, "C47A", 11_500, 0, 2)

    tx("S48", DAY2, "C48A", "A48", 12_000, exemption="VALID")
    expect_primary("S48", DAY2, "C48A", 0, 0, 0, reportable=False)

    tx("S49", DAY2, "C49A", "A49", 9_000, kind="CheckDeposit", currency=False)
    tx("S49", DAY2, "C49A", "A49", 9_000, kind="CheckDeposit", currency=False)
    expect_primary("S49", DAY2, "C49A", 0, 0, 0, reportable=False)

    party("C50A")
    tx("S50", DAY2, "C50X", "A50X", 6_000)
    tx("S50", DAY2, "C50Y", "A50Y", 6_000)
    relate("A50X", "C50A", "SECONDARY_BENEFICIARY")
    relate("A50Y", "C50A", "BENEFICIARY")
    expect_primary("S50", DAY2, "C50X", 6_000, 0, 1)
    expect_primary("S50", DAY2, "C50Y", 6_000, 0, 1)
    expect_method("COMMON_BENEFICIARY", DAY2, "C50A", 12_000, 0, required=True)

    party("C51A", tin="TEST-ONLY-SHARED51")
    party("C51B", tin="TEST-ONLY-SHARED51")
    tx("S51", DAY2, "C51A", "A51A", 6_000)
    tx("S51", DAY2, "C51B", "A51B", 6_000)
    expect_primary("S51", DAY2, "C51A", 6_000, 0, 1)
    expect_primary("S51", DAY2, "C51B", 6_000, 0, 1)
    expect_method("MULTI_TIN", DAY2, "TEST-ONLY-SHARED51", 12_000, 0, required=True)

    tx("S42", DAY1, "C42A", "A42", 6_000)
    expect_primary("S42", DAY1, "C42A", 6_000, 0, 1)

    tx("S52", DAY2, "C52A", "A52", 3_000, kind="CashierCheckPurchase")
    expect_primary("S52", DAY2, "C52A", 3_000, 0, 1)
    expect_method("MIL", DAY2, "C52A|C52A", 3_000, 0, required=True)

    tx("S53", DAY2, "C53A", "A53", 5_000, kind="MoneyOrderPurchase")
    tx("S53", DAY2, "C53A", "A53", 5_000, kind="TravelerCheckPurchase")
    expect_primary("S53", DAY2, "C53A", 10_000, 0, 2)
    expect_method("MIL", DAY2, "C53A|C53A", 10_000, 0, required=True)

    tx("S54", DAY2, "C54A", "A54", 6_000)
    tx("S54", DAY2, "C54A", "A54", 6_000, status="Pending")
    expect_primary("S54", DAY2, "C54A", 6_000, 0, 1)

    tx("S55", DAY2, "C55A", "A55", 4_000, direction="cash-out", kind="Withdrawal")
    tx("S55", DAY2, "C55A", "A55", 4_000, direction="cash-out", kind="Withdrawal")
    tx("S55", DAY2, "C55A", "A55", 3_000, direction="cash-out", kind="Withdrawal")
    expect_primary("S55", DAY2, "C55A", 0, 11_000, 3)

    day1_count = sum(1 for row in transactions if row["business_date"] == DAY1)
    day2_count = sum(1 for row in transactions if row["business_date"] == DAY2)
    assert len(transactions) == 100, len(transactions)
    assert day1_count == 50 and day2_count == 50, (day1_count, day2_count)
    assert len({row["transaction_id"] for row in transactions}) == 100

    related_tin_groups = [
        {"group_id": "RTG-35", "tin": "TEST-ONLY-C35A", "tin_type": "EIN", "party_name": "Synthetic Business C35A", "end_date": "2027-12-31", "notes": "Related entities that mix funds"},
        {"group_id": "RTG-35", "tin": "TEST-ONLY-C35B", "tin_type": "EIN", "party_name": "Synthetic Business C35B", "end_date": "2027-12-31", "notes": "Related entities that mix funds"},
    ]
    exemptions = [
        {
            "designation_id": "DOEP-C39A",
            "party_id": "C39A",
            "exemption_type": "PHASE_II",
            "effective_date": "2026-01-01",
            "expiry_date": "2027-12-31",
            "status": "DESIGNATED",
            "exempt_person_name": "Synthetic Person C39A",
            "tin": "TEST-ONLY-C39A",
            "tin_type": "SSN",
            "address": "100 Synthetic Test Street",
            "city": "Atlanta",
            "state": "GA",
            "zip": "30301",
            "country": "US",
        }
    ]
    adjustments = [
        {"transaction_id": "T050", "adjusted_amount": "10001.00", "adjustment_date": DAY2, "reason": "Synthetic amount correction that crosses the CTR threshold"},
        {"transaction_id": "T999", "adjusted_amount": "50.00", "adjustment_date": DAY2, "reason": "Unknown original transaction becomes an orphan adjustment"},
    ]
    # T050 is assigned by insertion order; confirm the adjustment target after the day-1 block.
    s28 = next(row["transaction_id"] for row in transactions if row["scenario_id"] == "S28")
    adjustments[0]["transaction_id"] = s28

    branches = [
        {
            "branch_id": f"B{i:02d}",
            "institution_id": "TEST-FI-100",
            "name": f"Synthetic Sample Branch {i:02d}",
            "address": "100 Synthetic Test Street",
            "city": "Atlanta",
            "state": "GA",
            "zip": "30301",
            "country": "US",
            "branch_tax_id": f"00000000{i}",
            "institution_identifier": "TEST-FI-100",
            "regulator_code": "1",
        }
        for i in range(1, 5)
    ]

    reportable_primary = [row for row in expected_primary if row["reportable"]]
    summary = {
        "totalTransactions": 100,
        "day1": DAY1,
        "day2": DAY2,
        "day1Count": day1_count,
        "day2Count": day2_count,
        "primaryCtrs": len(reportable_primary),
        "primaryCtrsByDate": {
            DAY1: sum(1 for row in reportable_primary if row["businessDate"] == DAY1),
            DAY2: sum(1 for row in reportable_primary if row["businessDate"] == DAY2),
        },
        "testOnly": True,
    }

    _write(output_dir, "transactions.csv", transactions, TX_FIELDS)
    _write(output_dir, "parties.csv", list(parties.values()), PARTY_FIELDS)
    _write(output_dir, "accounts.csv", list(accounts.values()))
    _write(output_dir, "relationships.csv", relationships)
    _write(output_dir, "branches.csv", branches)
    _write(output_dir, "related_tin_groups.csv", related_tin_groups)
    _write(output_dir, "exemptions.csv", exemptions)
    _write(output_dir, "adjustments.csv", adjustments)
    (output_dir / "expected_primary.json").write_text(json.dumps(expected_primary, indent=2) + "\n", encoding="utf-8")
    (output_dir / "expected_methods.json").write_text(json.dumps(expected_methods, indent=2) + "\n", encoding="utf-8")
    (output_dir / "expected_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (output_dir / "README.md").write_text(
        "\n".join([
            "# Sample 100 transaction keys",
            "",
            "Synthetic teller extract for detection, aggregation, and consolidation checks.",
            f"The 100 transaction keys are split evenly: 50 on {DAY1} and 50 on {DAY2}.",
            "",
            "Covered cases include threshold edges, cash-in/cash-out kept separate,",
            "same party across accounts/branches/channels, multiple conductors for the",
            "same beneficiary on one day, joint owners, one conductor for two parties,",
            "multi-TIN, related-TIN, common beneficiary, MIL ranges, exemptions,",
            "incomplete parties, cross-day isolation, amount adjustment, and same-person",
            "consolidation of supplemental CTR alerts.",
            "",
            "Expected files are declared from the scenario amounts. They are not",
            "produced by running the detection engine.",
            "",
        ]),
        encoding="utf-8",
    )
    return summary


if __name__ == "__main__":
    print(json.dumps(build(), indent=2))
