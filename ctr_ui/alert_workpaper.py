"""Alert notes, attachments, and RFI email workpaper for the local CTR UI."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ctr_a2a.state_store import StateStore, utc_now
from ctr_mvp.engine import MvpError, _stable_id, write_audit
from ctr_mvp.guide_ops import add_alert_note

PROJECT_DIR = Path(__file__).resolve().parents[1]
ATTACHMENT_ROOT = PROJECT_DIR / "data" / "runtime" / "alert_attachments"
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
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


def save_alert_attachment(
    db_path: str | Path,
    alert_id: str,
    role: str,
    actor: str,
    file_name: str,
    content_type: str,
    payload: bytes,
) -> dict[str, Any]:
    if role not in ATTACH_ROLES:
        raise MvpError("This role can view attachments and cannot add them.")
    if not payload:
        raise MvpError("Attachment file is empty.")
    if len(payload) > MAX_ATTACHMENT_BYTES:
        raise MvpError("Attachment is larger than 5 MB.")
    guessed = (content_type or "application/octet-stream").split(";")[0].strip().lower()
    if guessed not in ALLOWED_ATTACHMENT_TYPES:
        raise MvpError("Attachment type is not allowed. Use PDF, PNG, JPEG, TXT, CSV, XLSX, or DOCX.")
    attachment_id = _stable_id("ATT", alert_id, actor, utc_now(), file_name, str(len(payload)))
    folder = _safe_alert_dir(alert_id)
    folder.mkdir(parents=True, exist_ok=True)
    stored = folder / f"{attachment_id}_{_safe_name(file_name)}"
    stored.write_bytes(payload)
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
    return {"attachmentId": attachment_id, "path": str(stored)}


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
) -> dict[str, Any]:
    if role not in RFI_ROLES:
        raise MvpError("This role can view RFI mail and cannot send it.")
    to_address = (to_address or "").strip()
    subject = (subject or "").strip()
    body_text = (body_text or "").strip()
    if "@" not in to_address:
        raise MvpError("RFI recipient email is required.")
    if not subject or not body_text:
        raise MvpError("RFI subject and message are required.")
    message_id = _stable_id("RFI", alert_id, actor, utc_now(), subject)
    store = StateStore(db_path)
    with store.connect() as db:
        db.execute(
            """INSERT INTO alert_rfi_message(
                   message_id, alert_id, thread_id, in_reply_to_message_id, direction,
                   from_address, to_address, subject, body_text, actor, created_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                message_id,
                alert_id,
                message_id,
                "",
                "OUTBOUND",
                from_address,
                to_address,
                subject,
                body_text,
                actor,
                utc_now(),
            ),
        )
    write_audit(store, actor, "SEND_RFI", "ALERT", alert_id, {"messageId": message_id, "to": to_address})
    return {"messageId": message_id, "threadId": message_id}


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
                   from_address, to_address, subject, body_text, actor, created_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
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
