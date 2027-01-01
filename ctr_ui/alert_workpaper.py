"""Alert notes, attachments, and RFI email workpaper for the local CTR UI."""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any

from ctr_a2a.state_store import StateStore, utc_now
from ctr_graph import GraphMailError, graph_configured, resolve_graph_sender, send_graph_mail
from ctr_mvp.engine import MvpError, _stable_id, write_audit
from ctr_mvp.guide_ops import add_alert_note

PROJECT_DIR = Path(__file__).resolve().parents[1]
ATTACHMENT_ROOT = PROJECT_DIR / "data" / "runtime" / "alert_attachments"
ALLOWED_ATTACHMENT_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "text/plain",
    "text/csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
NOTE_ROLES = {"analyst", "filer", "admin"}
ATTACH_ROLES = {"analyst", "filer", "admin"}
RFI_ROLES = {"analyst", "admin"}
DEFAULT_FROM = "ctr-ops@local.test"


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", Path(name or "attachment").name)
    return cleaned[:120] or "attachment"


def _safe_alert_dir(alert_id: str) -> Path:
    return ATTACHMENT_ROOT / re.sub(r"[^A-Za-z0-9._-]", "_", alert_id)


def load_alert_workpaper(db_path: str | Path, alert_id: str) -> dict[str, list[dict[str, Any]]]:
    store = StateStore(db_path)
    with store.connect() as db:
        notes = [
            dict(item)
            for item in db.execute(
                "SELECT * FROM alert_note WHERE alert_id=? ORDER BY created_at",
                (alert_id,),
            ).fetchall()
        ]
        attachments = [
            dict(item)
            for item in db.execute(
                "SELECT * FROM alert_attachment WHERE alert_id=? ORDER BY created_at",
                (alert_id,),
            ).fetchall()
        ]
        messages = [
            dict(item)
            for item in db.execute(
                "SELECT * FROM alert_rfi_message WHERE alert_id=? ORDER BY created_at",
                (alert_id,),
            ).fetchall()
        ]
    return {"notes": notes, "attachments": attachments, "rfiMessages": messages}


def save_alert_note(db_path: str | Path, alert_id: str, role: str, actor: str, note_text: str) -> None:
    if role not in NOTE_ROLES:
        raise MvpError("This role can view notes and cannot add them.")
    add_alert_note(db_path, alert_id, actor, note_text)


def _report_progress(progress, done: int, total: int) -> None:
    if progress is None or total <= 0:
        return
    progress(min(100, int(done * 100 / total)))


def read_attachment_bytes(path: str | Path, progress=None) -> bytes:
    file_path = Path(path)
    total = file_path.stat().st_size
    chunks: list[bytes] = []
    done = 0
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(256 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
            done += len(chunk)
            _report_progress(progress, done, total)
    _report_progress(progress, total or 1, total or 1)
    return b"".join(chunks)


def save_alert_attachment(
    db_path: str | Path,
    alert_id: str,
    role: str,
    actor: str,
    file_name: str,
    content_type: str,
    payload: bytes,
    progress=None,
) -> dict[str, Any]:
    if role not in ATTACH_ROLES:
        raise MvpError("This role can view attachments and cannot add them.")
    if not payload:
        raise MvpError("Attachment file is empty.")
    guessed = (content_type or "application/octet-stream").split(";")[0].strip().lower()
    if guessed not in ALLOWED_ATTACHMENT_TYPES:
        raise MvpError("Attachment type is not allowed. Use PDF, PNG, JPEG, TXT, CSV, XLSX, or DOCX.")
    attachment_id = _stable_id("ATT", alert_id, actor, utc_now(), file_name, str(len(payload)))
    folder = _safe_alert_dir(alert_id)
    folder.mkdir(parents=True, exist_ok=True)
    stored = folder / f"{attachment_id}_{_safe_name(file_name)}"
    total = len(payload)
    with stored.open("wb") as handle:
        for offset in range(0, total, 256 * 1024):
            handle.write(payload[offset : offset + 256 * 1024])
            _report_progress(progress, min(total, offset + 256 * 1024), total)
    store = StateStore(db_path)
    with store.connect() as db:
        db.execute(
            """INSERT INTO alert_attachment(
                   attachment_id, alert_id, actor, file_name, content_type, byte_size, storage_path, created_at
               ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                attachment_id,
                alert_id,
                actor,
                _safe_name(file_name),
                guessed,
                str(len(payload)),
                str(stored),
                utc_now(),
            ),
        )
    write_audit(store, actor, "ADD_ATTACHMENT", "ALERT", alert_id, {"attachmentId": attachment_id, "fileName": _safe_name(file_name)})
    _report_progress(progress, total, total)
    return {"attachmentId": attachment_id, "path": str(stored)}


def delete_alert_attachment(
    db_path: str | Path,
    alert_id: str,
    attachment_id: str,
    role: str,
    actor: str,
) -> None:
    if role not in ATTACH_ROLES:
        raise MvpError("This role can view attachments and cannot delete them.")
    store = StateStore(db_path)
    with store.connect() as db:
        row = db.execute(
            "SELECT * FROM alert_attachment WHERE alert_id=? AND attachment_id=?",
            (alert_id, attachment_id),
        ).fetchone()
        if row is None:
            raise MvpError("The selected attachment was not found on this alert.")
        db.execute(
            "DELETE FROM alert_attachment WHERE alert_id=? AND attachment_id=?",
            (alert_id, attachment_id),
        )
    stored = Path(row["storage_path"])
    try:
        stored.resolve().relative_to(ATTACHMENT_ROOT.resolve())
    except ValueError:
        stored = None
    if stored is not None and stored.exists():
        stored.unlink()
    write_audit(
        store,
        actor,
        "DELETE_ATTACHMENT",
        "ALERT",
        alert_id,
        {"attachmentId": attachment_id, "fileName": row["file_name"]},
    )


def split_rfi_addresses(value: str) -> list[str]:
    return [item.strip() for item in (value or "").replace(";", ",").split(",") if item.strip()]


def _require_rfi_addresses(value: str, label: str, required: bool = False) -> str:
    addresses = split_rfi_addresses(value)
    if required and not addresses:
        raise MvpError(f"RFI {label} email is required.")
    for address in addresses:
        if "@" not in address:
            raise MvpError(f"RFI {label} email is not valid: {address}")
    return ", ".join(addresses)


def _insert_rfi_message(db, values: dict[str, Any]) -> None:
    db.execute(
        """INSERT INTO alert_rfi_message(
               message_id, alert_id, thread_id, in_reply_to_message_id, direction,
               from_address, to_address, subject, body_text, actor, created_at,
               send_status, graph_message_id, internet_message_id, send_error,
               rfi_name, cc_address, bcc_address, template_name, attach_pdf
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            values["message_id"],
            values["alert_id"],
            values["thread_id"],
            values.get("in_reply_to_message_id") or "",
            values["direction"],
            values["from_address"],
            values["to_address"],
            values["subject"],
            values["body_text"],
            values["actor"],
            values["created_at"],
            values.get("send_status") or "",
            values.get("graph_message_id") or "",
            values.get("internet_message_id") or "",
            values.get("send_error") or "",
            values.get("rfi_name") or "",
            values.get("cc_address") or "",
            values.get("bcc_address") or "",
            values.get("template_name") or "",
            values.get("attach_pdf") or "N",
        ),
    )


def send_alert_rfi(
    db_path: str | Path,
    alert_id: str,
    role: str,
    actor: str,
    *,
    to_address: str,
    subject: str,
    body_text: str,
    from_address: str = DEFAULT_FROM,
    cc_address: str = "",
    bcc_address: str = "",
    rfi_name: str = "",
    template_name: str = "",
    attach_pdf: bool = False,
    attachments: list[dict[str, Any]] | None = None,
    html_body: bool = False,
    html_text: str = "",
) -> dict[str, Any]:
    if role not in RFI_ROLES:
        raise MvpError("This role can view RFI mail and cannot send it.")
    to_address = _require_rfi_addresses(to_address, "recipient", required=True)
    cc_address = _require_rfi_addresses(cc_address, "CC")
    bcc_address = _require_rfi_addresses(bcc_address, "BCC")
    subject = (subject or "").strip()
    body_text = (body_text or "").strip()
    rfi_name = (rfi_name or "").strip()
    template_name = (template_name or "").strip()
    if not subject or not body_text:
        raise MvpError("RFI subject and message are required.")
    message_id = _stable_id("RFI", alert_id, actor, utc_now(), subject)
    send_status = "LOCAL"
    graph_message_id = ""
    send_error = ""
    created_at = utc_now()
    row = {
        "message_id": message_id,
        "alert_id": alert_id,
        "thread_id": message_id,
        "direction": "OUTBOUND",
        "from_address": from_address,
        "to_address": to_address,
        "subject": subject,
        "body_text": body_text,
        "actor": actor,
        "created_at": created_at,
        "send_status": send_status,
        "graph_message_id": graph_message_id,
        "rfi_name": rfi_name,
        "cc_address": cc_address,
        "bcc_address": bcc_address,
        "template_name": template_name,
        "attach_pdf": "Y" if attach_pdf else "N",
    }
    graph_attachments = []
    for item in attachments or []:
        payload = item.get("payload") or b""
        if not payload:
            continue
        graph_attachments.append(
            {
                "name": str(item.get("name") or "attachment"),
                "contentType": str(item.get("contentType") or "application/octet-stream"),
                "contentBytes": base64.b64encode(payload).decode("ascii"),
            }
        )
    if graph_configured():
        from_address = resolve_graph_sender(from_address)
        row["from_address"] = from_address
        if "@" not in from_address:
            raise MvpError("The signed-in user has no mailbox for this RFI email.")
        try:
            sent = send_graph_mail(
                to_address=to_address,
                subject=subject,
                body_text=(html_text or body_text) if html_body else body_text,
                sender=from_address,
                cc_address=cc_address,
                bcc_address=bcc_address,
                attachments=graph_attachments,
                html_body=html_body,
            )
            send_status = "SENT"
            graph_message_id = sent.get("graphMessageId") or ""
            row["send_status"] = send_status
            row["graph_message_id"] = graph_message_id
        except GraphMailError as exc:
            send_status = "FAILED"
            send_error = str(exc)
            row["send_status"] = send_status
            row["send_error"] = send_error
            store = StateStore(db_path)
            with store.connect() as db:
                _insert_rfi_message(db, row)
            write_audit(store, actor, "SEND_RFI_FAILED", "ALERT", alert_id, {"messageId": message_id, "to": to_address})
            raise MvpError("Microsoft Graph could not send this RFI email.") from exc
    store = StateStore(db_path)
    with store.connect() as db:
        _insert_rfi_message(db, row)
    write_audit(store, actor, "SEND_RFI", "ALERT", alert_id, {"messageId": message_id, "to": to_address, "sendStatus": send_status})
    return {"messageId": message_id, "threadId": message_id, "sendStatus": send_status}


def record_alert_rfi_reply(
    db_path: str | Path,
    alert_id: str,
    role: str,
    actor: str,
    *,
    in_reply_to_message_id: str,
    from_address: str,
    subject: str,
    body_text: str,
) -> dict[str, Any]:
    if role not in RFI_ROLES:
        raise MvpError("This role can view RFI mail and cannot record a reply.")
    from_address = (from_address or "").strip()
    subject = (subject or "").strip()
    body_text = (body_text or "").strip()
    if not in_reply_to_message_id:
        raise MvpError("Select the previously sent RFI email that this reply belongs to.")
    if "@" not in from_address:
        raise MvpError("Reply sender email is required.")
    if not subject or not body_text:
        raise MvpError("Reply subject and message are required.")
    store = StateStore(db_path)
    with store.connect() as db:
        original = db.execute(
            "SELECT * FROM alert_rfi_message WHERE message_id=? AND alert_id=?",
            (in_reply_to_message_id, alert_id),
        ).fetchone()
        if original is None:
            raise MvpError("The previously sent RFI email was not found on this alert.")
        if original["direction"] != "OUTBOUND":
            raise MvpError("A reply must be linked to a previously sent RFI email.")
        message_id = _stable_id("RFI-IN", alert_id, actor, utc_now(), in_reply_to_message_id, body_text)
        db.execute(
            """INSERT INTO alert_rfi_message(
                   message_id, alert_id, thread_id, in_reply_to_message_id, direction,
                   from_address, to_address, subject, body_text, actor, created_at,
                   send_status, graph_message_id, internet_message_id, send_error
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                message_id,
                alert_id,
                original["thread_id"],
                in_reply_to_message_id,
                "INBOUND",
                from_address,
                original["from_address"],
                subject,
                body_text,
                actor,
                utc_now(),
                "RECEIVED",
                "",
                "",
                "",
            ),
        )
    write_audit(
        store,
        actor,
        "RECEIVE_RFI_REPLY",
        "ALERT",
        alert_id,
        {"messageId": message_id, "inReplyTo": in_reply_to_message_id},
    )
    return {"messageId": message_id, "threadId": original["thread_id"]}
