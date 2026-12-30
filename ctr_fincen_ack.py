"""Simulate a FinCEN CTR batch acknowledgement from the official ACK format.

The acknowledgement XML follows section 4 of the FinCEN CTR XML Schema User
Guide and EFL_BatchAcknowledgementSchema.xsd. BSA IDs are synthetic 14-digit
test values. No file is sent to FinCEN.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from lxml import etree

from ctr_fincen_schema import ACK_SCHEMA_NAME, FC2_NS, validate_against_schema
from ctr_rag import cite, retrieve


ERROR_CATALOG = {
    "C33": {
        "text": "The element contains an invalid number string for a US TIN",
        "level": "WARN",
        "element": "PartyIdentificationNumberText",
    },
    "C57": {
        "text": "The element contains an invalid number string",
        "level": "WARN",
        "element": "PartyIdentificationNumberText",
    },
    "D15": {
        "text": "The sum of all subtotal cash in amounts does not equal the total cash in amount recorded.",
        "level": "WARN",
        "element": "TotalCashInReceiveAmountText",
    },
    "D29": {
        "text": "The sum of all subtotal cash out amounts does not equal the total cash out amount recorded.",
        "level": "WARN",
        "element": "TotalCashOutAmountText",
    },
    "F18": {
        "text": "The value recorded contains non-numeric characters or is in an invalid format and the country is US or a U.S. Territory.",
        "level": "WARN",
        "element": "RawZIPCode",
    },
}


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def synthetic_bsa_id(batch_id: str, activity_seq: str) -> str:
    digest = hashlib.sha256(f"{batch_id}|{activity_seq}".encode("utf-8")).hexdigest()
    digits = "".join(str(int(char, 16) % 10) for char in digest)
    return ("31" + digits)[:14]


def _activity_errors(activity: etree._Element) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    activity_seq = activity.get("SeqNum", "")
    cash_in_total = activity.findtext(f"{{{FC2_NS}}}CurrencyTransactionActivity/{{{FC2_NS}}}TotalCashInReceiveAmountText", "") or "0"
    cash_out_total = activity.findtext(f"{{{FC2_NS}}}CurrencyTransactionActivity/{{{FC2_NS}}}TotalCashOutAmountText", "") or "0"
    cash_in_details = 0
    cash_out_details = 0
    cash_in_codes = {"55", "46", "23", "12", "14", "49", "18", "21", "25", "997", "53"}
    for detail in activity.findall(f"{{{FC2_NS}}}CurrencyTransactionActivity/{{{FC2_NS}}}CurrencyTransactionActivityDetail"):
        code = detail.findtext(f"{{{FC2_NS}}}CurrencyTransactionActivityDetailTypeCode", "")
        amount = detail.findtext(f"{{{FC2_NS}}}DetailTransactionAmountText", "") or "0"
        if amount.isdigit():
            if code in cash_in_codes:
                cash_in_details += int(amount)
            else:
                cash_out_details += int(amount)
    if cash_in_total.isdigit() and int(cash_in_total) != cash_in_details and int(cash_in_total or "0") > 0:
        errors.append({
            "code": "D15",
            "context": f"EFilingBatchXML/Activity[{activity_seq}]",
            **ERROR_CATALOG["D15"],
        })
    if cash_out_total.isdigit() and int(cash_out_total) != cash_out_details and int(cash_out_total or "0") > 0:
        errors.append({
            "code": "D29",
            "context": f"EFilingBatchXML/Activity[{activity_seq}]",
            **ERROR_CATALOG["D29"],
        })

    for party in activity.findall(f"{{{FC2_NS}}}Party"):
        party_seq = party.get("SeqNum", "")
        party_type = party.findtext(f"{{{FC2_NS}}}ActivityPartyTypeCode", "")
        address = party.find(f"{{{FC2_NS}}}Address")
        if address is not None:
            zip_code = address.findtext(f"{{{FC2_NS}}}RawZIPCode", "")
            country = address.findtext(f"{{{FC2_NS}}}RawCountryCodeText", "")
            if zip_code and country == "US" and not zip_code.isdigit():
                errors.append({
                    "code": "F18",
                    "context": (
                        f"EFilingBatchXML/Activity[{activity_seq}]/Party[{party_seq}]/"
                        f"Address[{address.get('SeqNum')}]/RawZIPCode"
                    ),
                    **ERROR_CATALOG["F18"],
                })
        for identification in party.findall(f"{{{FC2_NS}}}PartyIdentification"):
            number = identification.findtext(f"{{{FC2_NS}}}PartyIdentificationNumberText", "")
            type_code = identification.findtext(f"{{{FC2_NS}}}PartyIdentificationTypeCode", "")
            context = (
                f"EFilingBatchXML/Activity[{activity_seq}]/Party[{party_seq}]/"
                f"PartyIdentification[{identification.get('SeqNum')}]/PartyIdentificationNumberText"
            )
            if type_code in {"1", "2", "4"} and number and not number.isdigit():
                errors.append({"code": "C33", "context": context, **ERROR_CATALOG["C33"]})
            if party_type in {"50", "17", "23", "58"} and type_code in {"5", "6", "7"} and number and not number.replace(" ", "").isalnum():
                errors.append({"code": "C57", "context": context, **ERROR_CATALOG["C57"]})
    return errors


def build_acknowledgement_xml(batch_xml_path: str | Path, batch_id: str) -> tuple[etree._ElementTree, list[dict[str, Any]]]:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    batch = etree.parse(str(batch_xml_path), parser)
    # Official acknowledgement files use unprefixed element names from the CTR XML user guide.
    root = etree.Element("EFilingBatchXML", StatusCode="A", SeqNum="1")
    submission = etree.SubElement(root, "EFilingSubmissionXML", StatusCode="A", SeqNum="1")
    records: list[dict[str, Any]] = []
    for activity in batch.getroot().findall(f"{{{FC2_NS}}}Activity"):
        activity_seq = activity.get("SeqNum", "")
        activity_ack = etree.SubElement(submission, "EFilingActivityXML", SeqNum=activity_seq)
        bsa_id = synthetic_bsa_id(batch_id, activity_seq)
        bsa_node = etree.SubElement(activity_ack, "BSAID")
        bsa_node.text = bsa_id
        activity_errors = _activity_errors(activity)
        if not activity_errors:
            etree.SubElement(activity_ack, "EFilingActivityErrorXML", SeqNum="1")
        else:
            for index, error in enumerate(activity_errors, start=1):
                error_node = etree.SubElement(activity_ack, "EFilingActivityErrorXML", SeqNum=str(index))
                for tag, key in (
                    ("ErrorContextText", "context"),
                    ("ErrorElementNameText", "element"),
                    ("ErrorLevelText", "level"),
                    ("ErrorText", "text"),
                    ("ErrorTypeCode", "code"),
                ):
                    child = etree.SubElement(error_node, tag)
                    child.text = error[key]
        records.append({
            "activitySeqNum": activity_seq,
            "bsaId": bsa_id,
            "errors": activity_errors,
            "status": "ACCEPTED_WITH_WARNINGS" if activity_errors else "ACKNOWLEDGED",
        })
    return etree.ElementTree(root), records


def _write_fincen_xml(document: etree._ElementTree, xml_path: Path) -> None:
    """Write FinCEN XML with the required double-quoted UTF-8 declaration."""
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    body = etree.tostring(document, encoding="UTF-8", xml_declaration=False, pretty_print=True)
    xml_path.write_bytes(b'<?xml version="1.0" encoding="UTF-8"?>\n' + body)


def write_acknowledgement(
    batch_xml_path: str | Path,
    ack_xml_path: str | Path,
    batch_id: str,
) -> dict[str, Any]:
    document, records = build_acknowledgement_xml(batch_xml_path, batch_id)
    ack_xml_path = Path(ack_xml_path)
    _write_fincen_xml(document, ack_xml_path)

    namespaced_path = ack_xml_path.with_name(ack_xml_path.stem + "_namespaced.xml")
    namespaced = etree.Element(f"{{{FC2_NS}}}EFilingBatchXML", nsmap={None: FC2_NS})
    namespaced.set("StatusCode", "A")
    namespaced.set("SeqNum", "1")
    submission = etree.SubElement(namespaced, f"{{{FC2_NS}}}EFilingSubmissionXML")
    submission.set("StatusCode", "A")
    submission.set("SeqNum", "1")
    source_submission = document.getroot().find("EFilingSubmissionXML")
    for activity in source_submission.findall("EFilingActivityXML"):
        activity_ack = etree.SubElement(submission, f"{{{FC2_NS}}}EFilingActivityXML")
        activity_ack.set("SeqNum", activity.get("SeqNum", ""))
        bsa = etree.SubElement(activity_ack, f"{{{FC2_NS}}}BSAID")
        bsa.text = activity.findtext("BSAID")
        for error in activity.findall("EFilingActivityErrorXML"):
            error_node = etree.SubElement(activity_ack, f"{{{FC2_NS}}}EFilingActivityErrorXML")
            error_node.set("SeqNum", error.get("SeqNum", "1"))
            for child in error:
                copied = etree.SubElement(error_node, f"{{{FC2_NS}}}{_local(child.tag)}")
                copied.text = child.text
    _write_fincen_xml(etree.ElementTree(namespaced), namespaced_path)
    schema_valid, schema_errors = validate_against_schema(namespaced_path, ACK_SCHEMA_NAME)
    namespaced_path.unlink(missing_ok=True)

    review = {
        "batchId": batch_id,
        "mock": True,
        "officialAckFormat": True,
        "statusCode": "A",
        "ackXmlPath": str(ack_xml_path),
        "officialAckSchemaValidated": schema_valid,
        "schemaErrors": schema_errors,
        "activityCount": len(records),
        "accepted": len(records),
        "warningCount": sum(len(item["errors"]) for item in records),
        "reports": records,
        "ragCitations": retrieve("FinCEN CTR XML Acknowledgement Format EFilingBatchXML BSAID EFilingActivityErrorXML"),
        "citationNotes": cite("acknowledgement file BSA Identifier validation errors"),
    }
    review_path = ack_xml_path.with_suffix(".json")
    review_path.write_text(json.dumps(review, indent=2) + "\n", encoding="utf-8")
    review["ackReviewPath"] = str(review_path)
    return review
