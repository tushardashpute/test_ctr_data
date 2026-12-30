"""Build a printable PDF of one CTR, MIL, or DOEP alert."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ctr_ui.data_access import ui_alert_id


def _text(value: object) -> str:
    text = "" if value is None else str(value).strip()
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _money(value: object) -> str:
    if value is None or str(value).strip() == "":
        return ""
    try:
        return f"${float(str(value).replace(',', '').replace('$', '')):,.2f}"
    except ValueError:
        return str(value)


def _section(title: str, styles) -> list:
    return [Spacer(1, 0.16 * inch), Paragraph(title, styles["SectionHead"]), Spacer(1, 0.06 * inch)]


def _kv_table(rows: list[tuple[str, object]], styles) -> Table:
    data = [
        [Paragraph(f"<b>{_text(label)}</b>", styles["Cell"]), Paragraph(_text(value) or "—", styles["Cell"])]
        for label, value in rows
    ]
    table = Table(data, colWidths=[2.3 * inch, 4.9 * inch])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#eef3f7")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c5d0da")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _grid(headers: list[str], rows: list[list[object]], styles) -> Table | Paragraph:
    if not rows:
        return Paragraph("None stored on this alert.", styles["BodyText"])
    data = [[Paragraph(f"<b>{_text(header)}</b>", styles["Cell"]) for header in headers]]
    for row in rows:
        data.append([Paragraph(_text(value) or "—", styles["Cell"]) for value in row])
    width = 7.2 * inch
    table = Table(data, colWidths=[width / len(headers)] * len(headers), repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef3f7")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c5d0da")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


def build_alert_pdf(detail: dict[str, Any]) -> bytes:
    kind = str(detail.get("alertType") or "CTR")
    display_id = ui_alert_id(detail.get("alertId") or "")
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
        title=f"{kind} alert {display_id}",
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="SectionHead", parent=styles["Heading2"], fontSize=12, spaceAfter=0, textColor=colors.HexColor("#0b3a5b")))
    styles.add(ParagraphStyle(name="Cell", parent=styles["BodyText"], fontSize=8, leading=10))
    story: list = [
        Paragraph(f"{kind} Alert {display_id}", styles["Title"]),
        Paragraph("Local synthetic CTR prototype. This PDF is the alert display content.", styles["BodyText"]),
    ]

    header_rows = [
        ("Item ID", display_id),
        ("Alert type", kind),
        ("Current step", detail.get("filingStatus")),
        ("Business date", detail.get("businessDate")),
        ("Party", detail.get("party")),
        ("Creation date", detail.get("createdAt")),
        ("Last update", detail.get("updatedAt")),
        ("BSA ID", detail.get("bsaId")),
        ("Legal hold", detail.get("legalHold") or "N"),
        ("Cash in", _money(detail.get("cashIn"))),
        ("Cash out", _money(detail.get("cashOut"))),
    ]
    if kind == "MIL":
        header_rows.extend(
            [
                ("Instrument", detail.get("instrumentKind")),
                ("Stand alone", detail.get("standAlone") or "Y"),
            ]
        )
    if kind == "DOEP":
        designation = detail.get("designation") or {}
        header_rows.extend(
            [
                ("TIN", detail.get("tin")),
                ("Exemption type", detail.get("exemptionType")),
                ("Exempt person", designation.get("exempt_person_name") or detail.get("party")),
                ("Next certification", detail.get("nextCertificationDate")),
            ]
        )
    if kind == "CTR":
        header_rows.extend(
            [
                ("Branch code", detail.get("branchCode")),
                ("Stand alone", detail.get("standAlone") or "N"),
                ("Acknowledgement date", detail.get("acknowledgementDate")),
            ]
        )
    story.extend(_section("Alert", styles))
    story.append(_kv_table(header_rows, styles))

    story.extend(_section("Notes", styles))
    story.append(
        _grid(
            ["When", "By", "Note"],
            [[item.get("created_at"), item.get("actor"), item.get("note_text")] for item in detail.get("notes") or []],
            styles,
        )
    )

    story.extend(_section("Attachments", styles))
    story.append(
        _grid(
            ["When", "By", "File", "Type"],
            [
                [item.get("created_at"), item.get("actor"), item.get("file_name"), item.get("content_type")]
                for item in detail.get("attachments") or []
            ],
            styles,
        )
    )

    story.extend(_section("RFI", styles))
    story.append(
        _grid(
            ["When", "Direction", "Subject", "Body"],
            [
                [item.get("created_at"), item.get("direction"), item.get("subject"), item.get("body_text") or item.get("body")]
                for item in detail.get("rfiMessages") or []
            ],
            styles,
        )
    )

    story.extend(_section("Validations", styles))
    issues = detail.get("blockingIssues") or []
    if issues:
        story.append(
            _grid(
                ["Category", "Record", "What is missing"],
                [[item.get("Category"), item.get("Record ID"), item.get("What is missing")] for item in issues],
                styles,
            )
        )
    else:
        story.append(Paragraph("No validations are open on this alert.", styles["BodyText"]))

    persons = detail.get("persons") or []
    if persons or kind == "CTR":
        story.extend(_section("Person(s) involved", styles))
        story.append(
            _grid(
                ["Party", "Role", "Name", "TIN", "Cash in", "Cash out"],
                [
                    [
                        person.get("partyId"),
                        person.get("role"),
                        person.get("displayName") or person.get("lastOrEntityName"),
                        person.get("taxId"),
                        _money(person.get("cashIn")),
                        _money(person.get("cashOut")),
                    ]
                    for person in persons
                ],
                styles,
            )
        )

    institution = detail.get("institution") or {}
    if institution.get("branchId") or kind == "CTR":
        story.extend(_section("Financial institution", styles))
        story.append(
            _kv_table(
                [
                    ("Branch", institution.get("branchId")),
                    ("Office", institution.get("officeName")),
                    ("Street", institution.get("street")),
                    ("City, state, ZIP", ", ".join(x for x in (institution.get("city"), institution.get("region"), institution.get("postalCode")) if x)),
                    ("Institution ID", institution.get("institutionId")),
                ],
                styles,
            )
        )
        accounts = detail.get("accounts") or []
        if accounts:
            story.append(Spacer(1, 0.08 * inch))
            story.append(
                _grid(
                    ["Account", "Account number", "Opened", "IOLTA"],
                    [
                        [
                            row.get("deposit_account_id") or row.get("account_id"),
                            row.get("deposit_account_number") or row.get("account_number"),
                            row.get("opened_on"),
                            row.get("iolta_flag"),
                        ]
                        for row in accounts
                    ],
                    styles,
                )
            )

    transactions = detail.get("transactions") or []
    if transactions or detail.get("transactionIds"):
        story.extend(_section("Transactions", styles))
        if transactions:
            story.append(
                _grid(
                    ["Transaction", "Date", "Account", "Type", "Amount", "Conductor"],
                    [
                        [
                            row.get("transactionId"),
                            row.get("transactionDate"),
                            row.get("accountNumber") or row.get("accountId"),
                            row.get("transactionType"),
                            _money(row.get("amount")),
                            row.get("conductor"),
                        ]
                        for row in transactions
                    ],
                    styles,
                )
            )
        else:
            story.append(Paragraph(", ".join(str(item) for item in detail.get("transactionIds") or []) or "None stored on this alert.", styles["BodyText"]))

    if detail.get("amountTypes") or kind == "CTR":
        story.extend(_section("Amount and type", styles))
        story.append(
            _kv_table(
                [
                    ("Total cash in", _money(detail.get("cashIn"))),
                    ("Total cash out", _money(detail.get("cashOut"))),
                    ("Transaction count", len(transactions) or len(detail.get("transactionIds") or [])),
                ],
                styles,
            )
        )

    story.extend(_section("Acknowledgement", styles))
    story.append(
        _kv_table(
            [
                ("E-file status", detail.get("efileStatus")),
                ("XML path", detail.get("xmlPath")),
                ("Acknowledgement path", detail.get("ackPath")),
                ("BSA ID", detail.get("bsaId")),
            ],
            styles,
        )
    )

    document.build(story)
    return buffer.getvalue()


def alert_pdf_filename(detail: dict[str, Any]) -> str:
    kind = str(detail.get("alertType") or "CTR")
    return f"{kind}_{ui_alert_id(detail.get('alertId') or '')}.pdf"
