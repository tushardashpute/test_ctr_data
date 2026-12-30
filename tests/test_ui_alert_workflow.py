from pathlib import Path

from ctr_ui.alert_workflow import (
    AlertWorkflowError,
    can_change_to,
    change_alert_status,
    load_alert_detail,
    refresh_alert_holds,
)
from ctr_ui.data_access import find_ledger, load_operations_view


def _alert_for_party(party_id: str) -> dict:
    ledger = find_ledger()
    assert ledger is not None
    view = load_operations_view(ledger)
    matches = [row for row in view["alerts"] if row["Party"] == party_id and row.get("Alert type", "CTR") == "CTR"]
    assert matches, f"No alert found for {party_id}"
    return matches[0]


def test_role_cannot_skip_filing_steps() -> None:
    assert can_change_to("analyst", "CTR created", "Ready to e-file")
    assert not can_change_to("analyst", "Ready to e-file", "Submitted to FinCEN")
    assert can_change_to("filer", "Ready to e-file", "Submitted to FinCEN")
    assert not can_change_to("viewer", "CTR created", "Ready to e-file")
    assert can_change_to("admin", "Submitted to FinCEN", "FinCEN accepted")


def test_validation_blocks_ready_to_efile() -> None:
    ledger = find_ledger()
    assert ledger is not None
    refresh_alert_holds(ledger, "CTR-UI-MULTIDATE")
    blocked = _alert_for_party("P04A")
    detail = load_alert_detail(ledger, blocked["Alert ID"])
    assert detail is not None
    assert detail["blockingIssues"]
    try:
        change_alert_status(ledger, blocked["Alert ID"], "Ready to e-file", "admin")
        raise AssertionError("Ready to e-file should stop when validations remain")
    except AlertWorkflowError as error:
        assert "validations remain" in str(error)
    held = load_alert_detail(ledger, blocked["Alert ID"])
    assert held is not None
    assert held["filingStatus"] == "Validation hold"


def test_clean_alert_can_move_and_generate_efile_from_packet() -> None:
    ledger = find_ledger()
    assert ledger is not None
    refresh_alert_holds(ledger, "CTR-UI-MULTIDATE")
    clean = _alert_for_party("P03A")
    alert_id = clean["Alert ID"]
    detail = load_alert_detail(ledger, alert_id)
    assert detail is not None
    original = detail["filingStatus"]
    try:
        if detail["filingStatus"] == "Validation hold":
            raise AssertionError("P03A should be a complete alert")
        if detail["filingStatus"] != "CTR created":
            change_alert_status(ledger, alert_id, "CTR created", "admin")
        ready = change_alert_status(ledger, alert_id, "Ready to e-file", "analyst")
        assert ready["filingStatus"] == "Ready to e-file"
        submitted = change_alert_status(ledger, alert_id, "Submitted to FinCEN", "filer")
        assert submitted["filingStatus"] == "Submitted to FinCEN"
        assert submitted["xmlPath"]
        assert Path(submitted["xmlPath"]).exists()
        xml_text = Path(submitted["xmlPath"]).read_text(encoding="utf-8")
        assert "EFilingBatchXML" in xml_text
        accepted = change_alert_status(ledger, alert_id, "FinCEN accepted", "filer")
        assert accepted["filingStatus"] == "FinCEN accepted"
        assert accepted["bsaId"]
    finally:
        change_alert_status(ledger, alert_id, "CTR created", "admin")
        restored = load_alert_detail(ledger, alert_id)
        assert restored is not None
        assert restored["filingStatus"] == "CTR created" or original == restored["filingStatus"]
