from pathlib import Path

from ctr_mvp.engine import (
    get_next_work_item,
    identify_mil_rows,
    load_mvp_view,
    purge_expired_records,
    refresh_mvp_coverage,
    validate_doep_designation,
)
from ctr_ui.data_access import find_ledger


DATA = Path(__file__).resolve().parents[1] / "data" / "ui_multidate"


def test_doep_validation_requires_tin() -> None:
    issues = validate_doep_designation(
        {
            "designation_id": "DOEP-P28A",
            "party_id": "P28A",
            "exemption_type": "PHASE_II",
            "effective_date": "2026-01-01",
            "status": "DESIGNATED",
            "exempt_person_name": "Synthetic Person P28A",
            "tin": "",
            "tin_type": "SSN",
            "address": "100 Synthetic Test Street",
            "city": "Atlanta",
            "state": "GA",
            "zip": "30301",
            "country": "US",
        }
    )
    assert any("TIN" in issue for issue in issues)


def test_mil_identifies_qualifying_cashier_checks() -> None:
    rows = identify_mil_rows(
        [
            {
                "transaction_id": "T089",
                "business_date": "2026-12-21",
                "transaction_type": "CashierCheckPurchase",
                "currency_amount": "4000.00",
                "currency_involved": "true",
                "transaction_status": "Posted",
                "exemption_status": "None",
                "conductor_party_id": "P23A",
                "account_id": "A2301",
                "branch_id": "B01",
            },
            {
                "transaction_id": "T091",
                "business_date": "2026-12-21",
                "transaction_type": "CashierCheckPurchase",
                "currency_amount": "2000.00",
                "currency_involved": "true",
                "transaction_status": "Posted",
                "exemption_status": "None",
                "conductor_party_id": "P23A",
                "account_id": "A2301",
                "branch_id": "B01",
            },
        ]
    )
    assert [row["transaction_id"] for row in rows] == ["T089"]


def test_refresh_covers_mvp_requirements() -> None:
    ledger = find_ledger()
    assert ledger is not None
    snapshot = refresh_mvp_coverage(ledger, DATA, actor="admin", batch_id="CTR-UI-MULTIDATE")
    missing = [row["id"] for row in snapshot["requirements"] if not row["covered"]]
    assert missing == [], missing
    view = load_mvp_view(ledger)
    assert any(row["transaction_id"] == "T089" for row in view["mil"])
    assert any(row["party_id"] == "P20A" for row in view["exemptions"])
    assert any(row["designation_id"] == "DOEP-P28A" and row["validation_status"] == "INVALID" for row in view["designations"])
    next_item = get_next_work_item(ledger, "analyst", "analyst")
    assert next_item is not None
    purged = purge_expired_records(ledger, "admin")
    assert "RET-EXPIRED-DEMO" in purged["purged"]


def test_coverage_reports_whether_each_feature_was_actually_used():
    ledger = find_ledger()
    snapshot = refresh_mvp_coverage(ledger, DATA, actor="admin", batch_id="CTR-UI-MULTIDATE")
    assert all("exercised" in row for row in snapshot["requirements"])
