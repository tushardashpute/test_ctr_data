from pathlib import Path

from ctr_ui.alert_workflow import (
    FILING_STEPS,
    AlertWorkflowError,
    can_change_to,
    change_alert_status,
    eligible_filing_steps,
    load_alert_detail,
    refresh_alert_holds,
)


def _move_ctr_to(ledger, alert_id: str, target: str, role: str = "admin") -> dict:
    detail = load_alert_detail(ledger, alert_id)
    assert detail is not None
    while detail["filingStatus"] != target:
        current = detail["filingStatus"]
        current_index = FILING_STEPS.index(current)
        target_index = FILING_STEPS.index(target)
        neighbor = FILING_STEPS[current_index + 1] if target_index > current_index else FILING_STEPS[current_index - 1]
        detail = change_alert_status(ledger, alert_id, neighbor, role)
    return detail
from ctr_ui.data_access import find_ledger, load_operations_view


def _alert_for_party(party_id: str) -> dict:
    ledger = find_ledger()
    assert ledger is not None
    view = load_operations_view(ledger)
    matches = [row for row in view["alerts"] if row["Party"] == party_id and row.get("Alert type", "CTR") == "CTR"]
    assert matches, f"No alert found for {party_id}"
    return matches[0]


def test_role_cannot_skip_filing_steps() -> None:
    assert can_change_to("analyst", "In Process", "Ready for QA")
    assert can_change_to("analyst", "In Process", "Validation hold")
    assert not can_change_to("analyst", "Ready for E-File", "IRS")
    assert can_change_to("filer", "Ready for E-File", "IRS")
    assert not can_change_to("viewer", "In Process", "Ready for QA")
    assert can_change_to("admin", "IRS", "ACK")
    assert can_change_to("analyst", "In Process", "Ready for E-File")
    assert can_change_to("admin", "In Process", "Ready for E-File")
    assert can_change_to("analyst", "In Process", "QA In Process", "MIL")
    assert can_change_to("analyst", "DOEP New", "DOEP Compliance Review", "DOEP")
    assert eligible_filing_steps("analyst", "In Process", "CTR") == [
        "Validation hold",
        "Ready for QA",
        "QA In Process",
        "Ready for E-File",
    ]
    assert eligible_filing_steps("admin", "In Process", "CTR") == [
        "Validation hold",
        "Ready for QA",
        "QA In Process",
        "Ready for E-File",
        "IRS",
    ]
    assert "IRS" not in eligible_filing_steps("analyst", "Ready for E-File", "CTR")
    assert eligible_filing_steps("analyst", "DOEP New", "DOEP") == [
        "Validation hold",
        "DOEP Compliance Review",
        "DOEP Compliance Approved",
        "DOEP Active Ready to File",
        "DOEP Active IRS",
    ]
    assert eligible_filing_steps("analyst", "In Process", "MIL") == ["Validation hold", "QA In Process", "Complete"]


def test_validation_blocks_ready_to_efile() -> None:
    ledger = find_ledger()
    assert ledger is not None
    refresh_alert_holds(ledger, "CTR-UI-MULTIDATE")
    blocked = _alert_for_party("P04A")
    detail = load_alert_detail(ledger, blocked["Alert ID"])
    assert detail is not None
    assert detail["blockingIssues"]
    try:
        change_alert_status(ledger, blocked["Alert ID"], "Ready for E-File", "admin")
        raise AssertionError("Ready for E-File should stop when validations remain")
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
        if detail["filingStatus"] != "In Process":
            _move_ctr_to(ledger, alert_id, "In Process", "admin")
        change_alert_status(ledger, alert_id, "Ready for QA", "analyst")
        change_alert_status(ledger, alert_id, "QA In Process", "analyst")
        ready = change_alert_status(ledger, alert_id, "Ready for E-File", "analyst")
        assert ready["filingStatus"] == "Ready for E-File"
        submitted = change_alert_status(ledger, alert_id, "IRS", "filer")
        assert submitted["filingStatus"] == "IRS"
        assert submitted["xmlPath"]
        assert Path(submitted["xmlPath"]).exists()
        xml_text = Path(submitted["xmlPath"]).read_text(encoding="utf-8")
        assert "EFilingBatchXML" in xml_text
        accepted = change_alert_status(ledger, alert_id, "ACK", "filer")
        assert accepted["filingStatus"] == "ACK"
        assert accepted["bsaId"]
    finally:
        _move_ctr_to(ledger, alert_id, "In Process", "admin")
        restored = load_alert_detail(ledger, alert_id)
        assert restored is not None
        assert restored["filingStatus"] == "In Process" or original == restored["filingStatus"]
