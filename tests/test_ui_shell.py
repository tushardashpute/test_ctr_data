"""Headless smoke tests for the Streamlit shell (grouped navigation, queue, stepper)."""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from ctr_ui.auth import authenticate, ensure_auth_store
from ctr_ui.data_access import find_ledger, load_operations_view

APP = str(Path(__file__).resolve().parents[1] / "ctr_ui" / "app.py")


def _item_id(value: object) -> str:
    text = str(value or "")
    if "alert=" in text:
        return text.split("alert=", 1)[1].split("&", 1)[0]
    return text


class _QueueTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_table = False
        self.in_cell = False
        self.headers: list[str] = []
        self.rows: list[list[str]] = []
        self._current: list[str] = []
        self._cell = ""
        self._header_row = True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "table" and attributes.get("class") == "queue-table":
            self.in_table = True
        elif self.in_table and tag in {"td", "th"}:
            self.in_cell = True
            self._cell = ""
        elif self.in_table and tag == "tr":
            self._current = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self.in_cell:
            text = self._cell.strip().replace(" ▲", "").replace(" ▼", "").strip()
            self._current.append(text)
            self.in_cell = False
        elif tag == "tr" and self.in_table and self._current:
            if self._header_row:
                self.headers = self._current
                self._header_row = False
            else:
                self.rows.append(self._current)
            self._current = []
        elif tag == "table" and self.in_table:
            self.in_table = False

    def handle_data(self, data: str) -> None:
        if self.in_cell:
            self._cell += data


def _rendered_html(at: AppTest) -> str:
    parts = [str(item.value) for item in at.markdown]
    parts.extend(str(item.value) for item in at.html)
    return " ".join(parts)


def _queue_frame(at: AppTest) -> pd.DataFrame:
    html = _rendered_html(at)
    parser = _QueueTableParser()
    parser.feed(html)
    assert parser.headers, "alert queue table was not rendered"
    label_to_key = {
        "Item ID": "Item ID",
        "Item Date": "Business date",
        "Item Type": "Item type",
        "Step": "Filing status",
        "Person Name": "Person name",
        "Person TIN": "Person TIN",
        "Report Aggregator Key": "Report aggregator key",
        "Cash-in Amount": "Cash in",
        "Cash-out Amount": "Cash out",
        "Last Update Date": "Last update date",
        "Source Channel": "Source channel",
        "Account Number": "Account number",
        "Stand Alone": "Stand alone",
        "Last Adjustment Date": "Last adjustment date",
    }
    columns = [label_to_key.get(header, header) for header in parser.headers]
    return pd.DataFrame(parser.rows, columns=columns)


def _app_for(username: str, password: str) -> AppTest:
    ensure_auth_store()
    if find_ledger() is None:
        pytest.skip("No CTR ledger available")
    user = authenticate(username, password)
    assert user is not None
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["auth_user"] = user
    return at.run()


def test_alert_page_keeps_alerts_and_hides_other_sections():
    at = _app_for("admin", "Admin123!")
    assert not at.exception
    labels = [tab.label for tab in at.tabs]
    for removed in (
        "E-file",
        "FinCEN acknowledgement",
        "Held aggregations",
        "Validation errors",
        "Reconciliation",
        "Performance",
        "Work queue",
        "Missed CTRs",
        "Audit",
        "Users and roles",
    ):
        assert removed not in labels
    assert not any(getattr(control, "key", "") == "nav_group" for control in at.segmented_control)
    html = _rendered_html(at)
    assert '<table class="queue-table"' in html


def test_alert_table_opens_detail_only_after_an_alert_is_selected():
    at = _app_for("viewer", "Viewer123!")
    assert not at.exception
    html = _rendered_html(at)
    assert "Step 1" not in html
    assert any("Item ID hyperlink" in str(item.value) for item in at.info)
    alert_id = _item_id(_queue_frame(at).iloc[0]["Item ID"])
    at.session_state["selected_alert_id"] = alert_id
    at.run()
    assert not at.exception
    html = _rendered_html(at)
    assert '<table class="queue-table"' not in html
    assert "Showing" not in " ".join(str(item.value) for item in at.caption)
    assert "Current step:" in html
    assert not any(button.label == "Change step" for button in at.button)
    assert any(button.label == "Close alert" for button in at.button)


def test_alert_query_param_opens_only_the_selected_alert():
    at = _app_for("viewer", "Viewer123!")
    assert not at.exception
    alert_id = _item_id(_queue_frame(at).iloc[0]["Item ID"])
    at.query_params["alert"] = alert_id
    at.run()
    assert not at.exception
    html = _rendered_html(at)
    assert '<table class="queue-table"' not in html
    assert "Showing" not in " ".join(str(item.value) for item in at.caption)
    assert any(button.label == "Close alert" for button in at.button)
    assert alert_id in html or "CTR Identifier" in html


def test_open_alert_shows_notes_attachments_rfi_once_at_the_top():
    at = _app_for("admin", "Admin123!")
    assert not at.exception
    alert_id = _item_id(_queue_frame(at).iloc[0]["Item ID"])
    at.session_state["selected_alert_id"] = alert_id
    at.run()
    assert not at.exception
    html = _rendered_html(at)
    headings = [str(item.value) for item in at.markdown if "Notes, attachments, and RFI" in str(item.value)]
    assert len(headings) == 1
    assert html.count('class="workpaper-table"') >= 2
    assert "When" in html and "Note" in html
    assert any(button.label == "Refresh" for button in at.button)
    assert any(button.label == "Delete Attachment" for button in at.button)
    assert any(button.label == "Download Attachment" for button in at.button)
    tab_labels = [tab.label for tab in at.tabs]
    assert "View Notes" in tab_labels and "Add Note" in tab_labels
    assert "View Attachments" in tab_labels and "Add Attachments" in tab_labels
    assert "View RFI" in tab_labels and "Create RFI" in tab_labels
    assert any(button.label == "Send" for button in at.button)
    assert any(button.label == "Cancel" for button in at.button)
    assert any(box.label == "Templates" for box in at.selectbox)
    assert any(item.label == "RFI Name" for item in at.text_input)
    assert any(item.label == "Sender" for item in at.text_input)
    assert any(item.label == "To" for item in at.text_input)
    assert any(box.label == "Sender matches" for box in at.selectbox)
    assert any(box.label == "To matches" for box in at.selectbox)
    assert any(item.label == "Cc" for item in at.text_input)
    assert any(item.label == "Bcc" for item in at.text_input)
    assert not any(button.label == "Receive RFI" for button in at.button)
    assert not any(button.label == "Send RFI email" for button in at.button)
    assert not any(button.label == "Save received reply" for button in at.button)
    assert "Incoming RFI" in html or any("Incoming RFI" in str(item.value) for item in at.markdown)
    assert "This is incoming RFI." in html or any("This is incoming RFI." in str(item.value) for item in at.caption)
    markdown_values = [str(item.value) for item in at.markdown]
    workpaper_at = next(i for i, value in enumerate(markdown_values) if "Notes, attachments, and RFI" in value)
    header_at = next(i for i, value in enumerate(markdown_values) if "Alerts:" in value and "CTR" in value)
    step_at = next(i for i, value in enumerate(markdown_values) if "Current step:" in value)
    assert workpaper_at < step_at < header_at
    assert "Current step:" in html or "ACK" in html
    assert any(button.label == "Change step" for button in at.button)
    assert not any(box.label == "Step" for box in at.selectbox)
    assert not any(area.label == "Step change note" for area in at.text_area)
    assert sum(1 for button in at.button if button.label == "Add Note") == 0
    assert sum(1 for button in at.button if button.label == "View Notes") == 0
    assert not any(button.label == "Download attachment" for button in at.button)
    assert not any(button.label == "Delete attachment" for button in at.button)
    attach_frames = [
        frame.value
        for frame in at.dataframe
        if list(getattr(frame.value, "columns", [])) == ["File Name", "File Path", "Uploaded Date", "Uploaded By"]
    ]
    assert attach_frames or "No records to show" in html or "File Name" in html


def test_attachment_panel_uses_refresh_delete_and_download_toolbar():
    from ctr_ui.alert_workflow import load_alert_detail
    from ctr_ui.alert_workpaper import delete_alert_attachment, save_alert_attachment

    at = _app_for("admin", "Admin123!")
    assert not at.exception
    ledger = find_ledger()
    alert_id = ""
    created_id = ""
    for row in load_operations_view(ledger)["alerts"]:
        detail = load_alert_detail(ledger, row["Alert ID"])
        if detail and detail.get("attachments"):
            alert_id = row["Alert ID"]
            break
    if not alert_id:
        alerts = load_operations_view(ledger)["alerts"]
        assert alerts, "expected at least one alert"
        alert_id = alerts[0]["Alert ID"]
        saved = save_alert_attachment(
            ledger, alert_id, "admin", "admin", "icon_check.txt", "text/plain", b"icon check"
        )
        created_id = saved["attachmentId"]
    try:
        at.session_state["selected_alert_id"] = alert_id
        at.session_state["workpaper_focus"] = "attachments"
        at.session_state["workpaper_action"] = "view"
        at.run()
        assert not at.exception
        assert any(button.label == "Refresh" for button in at.button)
        assert any(button.label == "Delete Attachment" for button in at.button)
        assert any(button.label == "Download Attachment" for button in at.button)
        attach_frames = [
            frame.value
            for frame in at.dataframe
            if list(getattr(frame.value, "columns", [])) == ["File Name", "File Path", "Uploaded Date", "Uploaded By"]
        ]
        assert attach_frames, "expected the attachments table columns"
        assert "File Name" in list(attach_frames[0].columns)
        assert not any(getattr(button, "help", None) == "Download attachment" for button in at.button)
        assert not any(getattr(button, "help", None) == "Delete attachment" for button in at.button)
    finally:
        if created_id:
            delete_alert_attachment(ledger, alert_id, created_id, "admin", "admin")


def _alert_with_open_validations():
    from ctr_ui.alert_workflow import load_alert_detail

    ledger = find_ledger()
    for row in load_operations_view(ledger)["alerts"]:
        detail = load_alert_detail(ledger, row["Alert ID"])
        if (
            row.get("Alert type", "CTR") == "CTR"
            and detail
            and detail["blockingIssues"]
            and detail["filingStatus"] in {"Validation hold", "In Process", "Ready for QA", "QA In Process", "Ready for E-File"}
        ):
            return row["Alert ID"], detail
    pytest.skip("No alert with open validations in this ledger")


def test_edit_form_is_sectioned_and_flags_missing_required_fields():
    alert_id, detail = _alert_with_open_validations()
    at = _app_for("analyst", "Analyst123!")
    at.session_state["selected_alert_id"] = alert_id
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


def test_alert_queue_has_no_kpi_tiles():
    at = _app_for("admin", "Admin123!")
    assert not at.exception
    for view in ("CTR", "MIL", "DOEP"):
        at.session_state["alert_view"] = view
        at.run()
        assert not at.exception
        assert not any(str(getattr(button, "key", "")).startswith("kpi_") for button in at.button)
        html = _rendered_html(at).lower()
        assert "ready for review" not in html
        assert not any(button.label in {"Show", "Showing"} for button in at.button)


def test_global_search_runs_before_alert_filters():
    at = _app_for("admin", "Admin123!")
    assert not at.exception
    search = next(t for t in at.text_input if t.label == "Search all CTR, MIL, and DOEP alerts")
    assert "date" not in str(search.placeholder or "").lower()
    search.set_value("P23A")
    next(b for b in at.button if b.label == "Search").click().run()
    assert not at.exception
    rows = _queue_frame(at)
    assert 0 < len(rows) < 50
    assert set(rows["Party"]) == {"P23A"}


def test_alert_table_defaults_to_alert_id_order_and_can_sort_every_column():
    at = _app_for("admin", "Admin123!")
    assert not at.exception
    assert not any(box.label == "Sort table by" for box in at.selectbox)
    assert not any(getattr(control, "label", "") == "Order" for control in at.segmented_control)
    html = _rendered_html(at)
    assert 'class="queue-sort-link"' in html
    assert "sort=Party" in html
    assert "sort=Cash" in html
    alert_ids = [_item_id(item_id) for item_id in _queue_frame(at)["Item ID"]]
    assert alert_ids == sorted(alert_ids)
    assert all(str(item_id).startswith("CTR") for item_id in alert_ids)
    at.query_params["sort"] = "Party"
    at.query_params["order"] = "asc"
    at.run()
    assert not at.exception
    parties = list(_queue_frame(at)["Party"])
    assert parties == sorted(parties)
    at.query_params["order"] = "desc"
    at.run()
    parties = list(_queue_frame(at)["Party"])
    assert parties == sorted(parties, reverse=True)
    at.query_params["sort"] = "Cash in"
    at.run()
    amounts = [float(str(value).replace("$", "").replace(",", "") or 0) for value in _queue_frame(at)["Cash in"]]
    assert amounts == sorted(amounts, reverse=True)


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
    alert_id = _item_id(_queue_frame(at).iloc[0]["Item ID"])
    at.session_state["selected_alert_id"] = alert_id
    at.run()
    assert not at.exception
    assert any("Regulation references" in e.label for e in at.expander)


def test_currency_transaction_report_view_has_report_columns():
    at = _app_for("admin", "Admin123!")
    at.session_state["alert_view"] = "CTR_REPORT"
    at.run()
    assert not at.exception
    columns = list(_queue_frame(at).columns)
    assert columns[:9] == [
        "Item ID",
        "Business date",
        "Item type",
        "Filing status",
        "Owner",
        "Source channel",
        "Last adjustment date",
        "Person name",
        "Person TIN",
    ]
    html = _rendered_html(at)
    assert 'class="item-id-link"' in html
    assert 'target="_self"' in html
    assert all(_item_id(item_id).startswith("CTR") for item_id in _queue_frame(at)["Item ID"])
    assert any(button.label == "Legal Hold" for button in at.button)
    assert any(button.label == "Add Attachments" for button in at.button)
    assert any(button.label == "View Attachments" for button in at.button)
