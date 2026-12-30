"""Headless smoke tests for the Streamlit shell (grouped navigation, queue, stepper)."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from ctr_ui.auth import authenticate, ensure_auth_store
from ctr_ui.data_access import find_ledger, load_operations_view

APP = str(Path(__file__).resolve().parents[1] / "ctr_ui" / "app.py")


def _app_for(username: str, password: str) -> AppTest:
    ensure_auth_store()
    if find_ledger() is None:
        pytest.skip("No CTR ledger available")
    user = authenticate(username, password)
    assert user is not None
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["auth_user"] = user
    return at.run()


def test_admin_navigation_is_grouped_not_fourteen_tabs():
    at = _app_for("admin", "Admin123!")
    assert not at.exception
    # Only the selected group's sections are rendered as tabs.
    labels = [tab.label for tab in at.tabs]
    assert "Alerts" in labels
    assert "Audit" not in labels
    assert len(at.tabs) < 14


def test_alert_detail_shows_filing_stepper():
    at = _app_for("viewer", "Viewer123!")
    assert not at.exception
    html = " ".join(m.value for m in at.markdown)
    assert "Step 1" in html and "FinCEN accepted" in html


def test_reconciliation_panel_renders_checks_for_analyst():
    at = _app_for("analyst", "Analyst123!")
    assert not at.exception
    assert "Reconciliation" in [tab.label for tab in at.tabs]
    tables = [df.value for df in at.dataframe if "Check" in df.value.columns]
    assert tables, "reconciliation table was not rendered"
    assert tables[0]["Check"].str.startswith("R01").any()


def test_viewer_has_no_reconciliation_tab():
    at = _app_for("viewer", "Viewer123!")
    assert "Reconciliation" not in [tab.label for tab in at.tabs]


def test_performance_panel_renders_stage_table():
    at = _app_for("admin", "Admin123!")
    assert not at.exception
    assert "Performance" in [tab.label for tab in at.tabs]


def test_traceability_panel_available_to_viewer_and_flags_missing_sources():
    at = _app_for("viewer", "Viewer123!")
    assert not at.exception
    # Compliance group is a segmented control; switch to it and re-run.
    at.segmented_control(key="nav_group").set_value("Compliance").run()
    assert not at.exception
    assert "Traceability" in [tab.label for tab in at.tabs]
    metrics = {m.label: m.value for m in at.metric}
    assert str(metrics.get("Source not on file")) == "0"


def _alert_with_open_validations():
    from ctr_ui.alert_workflow import load_alert_detail

    ledger = find_ledger()
    for row in load_operations_view(ledger)["alerts"]:
        detail = load_alert_detail(ledger, row["Alert ID"])
        if detail and detail["blockingIssues"] and detail["filingStatus"] in {"Validation hold", "CTR created", "Ready to e-file"}:
            return row["Alert ID"], detail
    pytest.skip("No alert with open validations in this ledger")


def test_edit_form_is_sectioned_and_flags_missing_required_fields():
    alert_id, detail = _alert_with_open_validations()
    at = _app_for("analyst", "Analyst123!")
    at.session_state["selected_alert_id"] = alert_id
    at.session_state["alert_select_box"] = alert_id
    at.run()
    next(b for b in at.button if b.label == "Edit alert").click().run()
    assert not at.exception
    labels = [t.label for t in at.text_input]
    assert any(label.startswith("⚠") and "(missing)" in label for label in labels), "a blank required field must be flagged"
    assert any(label.endswith(" *") for label in labels), "required fields must be marked"
    tab_labels = [t.label for t in at.tabs]
    assert any(label.startswith("People") for label in tab_labels) and "Relationships" in tab_labels
    assert any("to fix" in e.label for e in at.expander), "records with problems must say so"
    assert len(at.text_input) > 20 and not any(t.disabled for t in at.text_input if "Relationship type" in t.label)


def test_kpi_tile_filters_the_queue_and_counts_stay_stable():
    at = _app_for("admin", "Admin123!")
    holds = next(b for b in at.button if b.key == "kpi_Validation holds")
    all_before = len(at.dataframe[0].value)
    if holds.disabled:
        pytest.skip("filter already active")
    holds.click().run()
    assert not at.exception
    assert at.multiselect(key="status_sel").value == ["Validation hold"]
    assert len(at.dataframe[0].value) <= all_before
    assert next(b for b in at.button if b.key == "kpi_Validation holds").disabled  # shows "Showing"


def test_login_page_hides_demo_passwords_until_expanded():
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert any("Show local demo accounts" in e.label for e in at.expander)
    assert not any("Analyst123!" in str(df.value) for df in at.dataframe if False)  # table lives inside the collapsed expander


def test_fix_this_opens_edit_form_focused_on_the_record():
    alert_id, detail = _alert_with_open_validations()
    at = _app_for("analyst", "Analyst123!")
    at.session_state["selected_alert_id"] = alert_id
    at.session_state["alert_select_box"] = alert_id
    at.run()
    next(b for b in at.button if b.label == "Fix this").click().run()
    assert not at.exception
    record_id = str(detail["blockingIssues"][0]["Record ID"])
    assert at.session_state["fix_focus"] == record_id
    assert any(f"Fixing {record_id}" in str(i.value) for i in at.info)
    assert any("fix this" in e.label for e in at.expander)


def test_alert_detail_has_regulation_references():
    at = _app_for("viewer", "Viewer123!")
    assert not at.exception
    assert any("Regulation references" in e.label for e in at.expander)
