from pathlib import Path

from ctr_efile import generate_efile
from ctr_ui.alert_workpaper import (
    delete_alert_attachment,
    load_alert_workpaper,
    record_alert_rfi_reply,
    save_alert_attachment,
    save_alert_note,
    send_alert_rfi,
)
from ctr_ui.data_access import find_ledger, load_operations_view
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
NS = {"fc2": "www.fincen.gov/base"}


def test_generated_ctrx_includes_required_person_filing_tags(tmp_path):
    xml_path = tmp_path / "ctrx.xml"
    validation = generate_efile(DATA, xml_path)
    assert validation["validationStatus"] == "VALID_CTRX"
    assert xml_path.read_text(encoding="utf-8").splitlines()[0] == '<?xml version="1.0" encoding="UTF-8"?>'
    root = etree.parse(str(xml_path)).getroot()
    persons = [
        party
        for party in root.findall(".//fc2:Party", NS)
        if party.findtext("fc2:ActivityPartyTypeCode", namespaces=NS) in {"50", "17", "23", "58"}
        and party.findtext("fc2:PartyAsEntityOrganizationIndicator", namespaces=NS) != "Y"
    ]
    assert persons
    for person in persons:
        genders = [
            person.findtext("fc2:FemaleGenderIndicator", namespaces=NS),
            person.findtext("fc2:MaleGenderIndicator", namespaces=NS),
            person.findtext("fc2:UnknownGenderIndicator", namespaces=NS),
        ]
        assert "Y" in genders
        assert person.find("fc2:PhoneNumber/fc2:PhoneNumberText", NS) is not None
        assert person.find("fc2:ElectronicAddress/fc2:ElectronicAddressText", NS) is not None
        for account in person.findall("fc2:Account/fc2:AccountNumberText", NS):
            assert (account.text or "").isalnum()


def test_alert_notes_attachments_and_rfi_reply_round_trip(tmp_path):
    ledger = find_ledger()
    assert ledger is not None
    view = load_operations_view(ledger)
    alerts = view.get("alerts") or []
    assert alerts
    alert_id = alerts[0]["Alert ID"]
    save_alert_note(ledger, alert_id, "analyst", "analyst", "Workpaper note for review")
    saved = save_alert_attachment(
        ledger,
        alert_id,
        "analyst",
        "analyst",
        "review.txt",
        "text/plain",
        b"synthetic attachment",
    )
    large = save_alert_attachment(
        ledger,
        alert_id,
        "analyst",
        "analyst",
        "large_review.txt",
        "text/plain",
        b"x" * (5 * 1024 * 1024 + 1),
    )
    sent = send_alert_rfi(
        ledger,
        alert_id,
        "analyst",
        "analyst",
        to_address="party@synthetic.test",
        subject="Need source of funds",
        body_text="Please provide the source of the cash deposit.",
        cc_address="ops@synthetic.test",
        bcc_address="audit@synthetic.test",
        rfi_name="Source of funds",
        template_name="Source of funds request",
        attach_pdf=True,
    )
    reply = record_alert_rfi_reply(
        ledger,
        alert_id,
        "analyst",
        "analyst",
        in_reply_to_message_id=sent["messageId"],
        from_address="party@synthetic.test",
        subject="Re: Need source of funds",
        body_text="The cash came from a documented sale.",
    )
    paper = load_alert_workpaper(ledger, alert_id)
    outbound = [item for item in paper["rfiMessages"] if item["message_id"] == sent["messageId"]]
    assert outbound
    assert outbound[0]["cc_address"] == "ops@synthetic.test"
    assert outbound[0]["bcc_address"] == "audit@synthetic.test"
    assert outbound[0]["rfi_name"] == "Source of funds"
    assert outbound[0]["attach_pdf"] == "Y"
    assert any(item["note_text"] == "Workpaper note for review" for item in paper["notes"])
    assert any(item["attachment_id"] == saved["attachmentId"] for item in paper["attachments"])
    assert any(item["attachment_id"] == large["attachmentId"] for item in paper["attachments"])
    delete_alert_attachment(ledger, alert_id, saved["attachmentId"], "analyst", "analyst")
    delete_alert_attachment(ledger, alert_id, large["attachmentId"], "analyst", "analyst")
    paper = load_alert_workpaper(ledger, alert_id)
    assert not any(item["attachment_id"] == saved["attachmentId"] for item in paper["attachments"])
    assert not any(item["attachment_id"] == large["attachmentId"] for item in paper["attachments"])
    inbound = [item for item in paper["rfiMessages"] if item["message_id"] == reply["messageId"]]
    assert inbound
    assert inbound[0]["in_reply_to_message_id"] == sent["messageId"]
    assert inbound[0]["direction"] == "INBOUND"
