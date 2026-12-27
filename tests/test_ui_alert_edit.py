import csv
from pathlib import Path

from ctr_a2a.state_store import StateStore
from ctr_ingest import ingest_teller_feed
from ctr_ui.alert_edit import AlertEditError, can_edit_alert, load_alert_edit_model, save_alert_corrections
from ctr_ui.alert_workflow import load_alert_detail, refresh_alert_holds
from ctr_ui.data_access import find_ledger, load_operations_view


PARTIES_CSV = Path(__file__).resolve().parents[1] / "data" / "ui_multidate" / "parties.csv"


def _alert_for_party(party_id: str) -> dict:
    ledger = find_ledger()
    assert ledger is not None
    view = load_operations_view(ledger)
    matches = [row for row in view["alerts"] if row["Party"] == party_id]
    assert matches, f"No alert found for {party_id}"
    return matches[0]


def _restore_p04a_tin() -> None:
    with PARTIES_CSV.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = [dict(row) for row in reader]
    for row in rows:
        if row.get("party_id") == "P04A":
            row["tin"] = ""
    with PARTIES_CSV.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    ledger = find_ledger()
    assert ledger is not None
    ingest_teller_feed(StateStore(ledger), PARTIES_CSV.parent)
    refresh_alert_holds(ledger, "CTR-UI-MULTIDATE")


def test_only_analyst_and_admin_can_edit_open_alerts() -> None:
    assert can_edit_alert("analyst", "Validation hold")
    assert can_edit_alert("admin", "CTR created")
    assert not can_edit_alert("viewer", "Validation hold")
    assert not can_edit_alert("filer", "CTR created")
    assert not can_edit_alert("analyst", "Submitted to FinCEN")


def test_saving_missing_tin_clears_p04a_validations() -> None:
    ledger = find_ledger()
    assert ledger is not None
    refresh_alert_holds(ledger, "CTR-UI-MULTIDATE")
    blocked = _alert_for_party("P04A")
    model = load_alert_edit_model(ledger, blocked["Alert ID"])
    person = next(row for row in model["persons"] if row["partyId"] == "P04A")
    assert person["tin"] == ""
    try:
        save_alert_corrections(ledger, blocked["Alert ID"], "viewer", model)
        raise AssertionError("Viewer should not be able to edit an alert")
    except AlertEditError as error:
        assert "cannot edit" in str(error)
    person["tin"] = "TEST-ONLY-P04A"
    updated = save_alert_corrections(ledger, blocked["Alert ID"], "analyst", model)
    try:
        assert updated["filingStatus"] == "CTR created"
        assert not updated["blockingIssues"]
        detail = load_alert_detail(ledger, blocked["Alert ID"])
        assert detail is not None
        assert detail["persons"][0]["taxId"] == "TEST-ONLY-P04A"
    finally:
        restore_model = load_alert_edit_model(ledger, blocked["Alert ID"])
        for row in restore_model["persons"]:
            if row["partyId"] == "P04A":
                row["tin"] = ""
        try:
            save_alert_corrections(ledger, blocked["Alert ID"], "admin", restore_model)
        except Exception:
            _restore_p04a_tin()
        restored = load_alert_detail(ledger, blocked["Alert ID"])
        assert restored is not None
        assert restored["filingStatus"] == "Validation hold"
        assert restored["blockingIssues"]
