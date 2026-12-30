from io import BytesIO

from pypdf import PdfReader

from ctr_ui.alert_print import alert_pdf_filename, build_alert_pdf
from ctr_ui.alert_workflow import load_alert_detail
from ctr_ui.data_access import find_ledger, load_operations_view, ui_alert_id


def test_alert_pdf_contains_ctr_mil_and_doep_display_content() -> None:
    ledger = find_ledger()
    assert ledger is not None
    view = load_operations_view(ledger)
    for kind in ("CTR", "MIL", "DOEP"):
        row = next(item for item in view["alerts"] if item.get("Alert type") == kind)
        detail = load_alert_detail(ledger, row["Alert ID"])
        assert detail is not None
        pdf = build_alert_pdf(detail)
        assert pdf.startswith(b"%PDF")
        assert alert_pdf_filename(detail) == f"{kind}_{ui_alert_id(detail['alertId'])}.pdf"
        text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf)).pages)
        assert ui_alert_id(detail["alertId"]) in text
        assert kind in text
        assert "Notes" in text
        assert "Validations" in text
