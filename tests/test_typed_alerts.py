from pathlib import Path

from ctr_mvp.engine import refresh_mvp_coverage
from ctr_mvp.guide_ops import aggregate_mil_groups, alert_id_for, list_ops_alerts
from ctr_ui.data_access import find_ledger, load_operations_view


DATA = Path(__file__).resolve().parents[1] / "data" / "ui_multidate"


def test_alert_ids_share_one_pattern() -> None:
    assert alert_id_for("MIL", "MIL-demo").startswith("ALERT-")
    assert alert_id_for("DOEP", "DOEP-demo").startswith("ALERT-")
    assert alert_id_for("CTR", "ALERT-abc123").startswith("ALERT-")


def test_mil_aggregation_combines_same_day_purchases() -> None:
    groups = aggregate_mil_groups(
        [
            {
                "transaction_id": "T111",
                "business_date": "2026-12-21",
                "transaction_type": "MoneyOrderPurchase",
                "currency_amount": "2000.00",
                "currency_involved": "true",
                "transaction_status": "Posted",
                "exemption_status": "None",
                "conductor_party_id": "P29A",
                "on_behalf_of_party_id": "",
                "account_id": "A2901",
                "branch_id": "B01",
            },
            {
                "transaction_id": "T112",
                "business_date": "2026-12-21",
                "transaction_type": "CashierCheckPurchase",
                "currency_amount": "2000.00",
                "currency_involved": "true",
                "transaction_status": "Posted",
                "exemption_status": "None",
                "conductor_party_id": "P29A",
                "on_behalf_of_party_id": "",
                "account_id": "A2901",
                "branch_id": "B01",
            },
        ],
        {"A2901": {"primary_owner_party_id": "P29A"}},
    )
    assert len(groups) == 1
    assert groups[0]["cash_amount"] == "4000.00"
    assert groups[0]["transaction_ids"] == ["T111", "T112"]


def test_refresh_creates_ctr_mil_and_doep_alerts() -> None:
    ledger = find_ledger()
    assert ledger is not None
    snapshot = refresh_mvp_coverage(ledger, DATA, actor="admin", batch_id="CTR-UI-MULTIDATE")
    missing = [row["id"] for row in snapshot.get("guideRequirements") or [] if not row.get("covered")]
    assert missing == [], missing
    alerts = list_ops_alerts(ledger)
    kinds = {row["alert_kind"] for row in alerts}
    assert kinds == {"CTR", "MIL", "DOEP"}
    assert all(str(row["alert_id"]).startswith("ALERT-") for row in alerts)
    view = load_operations_view(ledger)
    assert {row["Alert type"] for row in view["alerts"]} >= {"CTR", "MIL", "DOEP"}
    for kind in ("CTR", "MIL", "DOEP"):
        typed = [row for row in view["alerts"] if row.get("Alert type") == kind and row.get("Filing status") != "Obsolete"]
        assert typed, kind
        assert all(str(row["Alert ID"]).startswith("ALERT-") for row in typed)
        assert all(row.get("Alert type") == kind for row in typed)
