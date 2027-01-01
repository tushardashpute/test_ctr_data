"""Send CTR RFI email through Microsoft Graph with a client-credentials app registration.

The bank supplies these at application time. Values come from the environment or the env file;
they are never logged.

    CTR_GRAPH_TENANT_ID
    CTR_GRAPH_CLIENT_ID
    CTR_GRAPH_CLIENT_SECRET

The sending mailbox is chosen at runtime from the signed-in user. Bank LDAP login supplies
that user's mail or userPrincipalName. Graph still needs that mailbox on sendMail.

When any of the three app settings is missing, Graph is treated as not configured and the UI
keeps the local RFI row only.
"""
from __future__ import annotations

import os
import time
from typing import Any

import httpx

GRAPH_SCOPE = "https://graph.microsoft.com/.default"
GRAPH_SEND_URL = "https://graph.microsoft.com/v1.0/users/{sender}/sendMail"
_TOKEN: dict[str, Any] = {"value": "", "expires_at": 0.0}


class GraphMailError(RuntimeError):
    """Raised when Microsoft Graph rejects a token or sendMail request."""


def graph_configured() -> bool:
    return all(
        os.environ.get(name, "").strip()
        for name in (
            "CTR_GRAPH_TENANT_ID",
            "CTR_GRAPH_CLIENT_ID",
            "CTR_GRAPH_CLIENT_SECRET",
        )
    )


def mailbox_from_user(user: dict[str, Any] | None) -> str:
    """Return the signed-in user's mailbox. LDAP login is expected to supply mail or UPN."""
    user = user or {}
    for key in ("email", "mail", "upn", "userPrincipalName", "username"):
        value = str(user.get(key) or "").strip()
        if "@" in value:
            return value
    username = str(user.get("username") or "").strip().lower()
    try:
        from ctr_ui.auth import DEMO_USERS
    except Exception:
        return ""
    demo = next((item for item in DEMO_USERS if item["username"] == username), {})
    return str(demo.get("email") or "").strip()


def _token(client: httpx.Client) -> str:
    now = time.time()
    if _TOKEN["value"] and now < float(_TOKEN["expires_at"]) - 60:
        return str(_TOKEN["value"])
    tenant = os.environ["CTR_GRAPH_TENANT_ID"].strip()
    response = client.post(
        f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        data={
            "client_id": os.environ["CTR_GRAPH_CLIENT_ID"].strip(),
            "client_secret": os.environ["CTR_GRAPH_CLIENT_SECRET"].strip(),
            "scope": GRAPH_SCOPE,
            "grant_type": "client_credentials",
        },
        timeout=30,
    )
    if response.status_code >= 400:
        raise GraphMailError("Microsoft Graph token request failed.")
    payload = response.json()
    token = str(payload.get("access_token") or "")
    if not token:
        raise GraphMailError("Microsoft Graph token response had no access token.")
    _TOKEN["value"] = token
    _TOKEN["expires_at"] = now + int(payload.get("expires_in") or 3600)
    return token


def send_graph_mail(*, to_address: str, subject: str, body_text: str, sender: str) -> dict[str, str]:
    """Send one RFI message as the runtime sender mailbox. Returns Graph identifiers when present."""
    if not graph_configured():
        raise GraphMailError("Microsoft Graph is not configured.")
    mailbox = (sender or "").strip()
    if "@" not in mailbox:
        raise GraphMailError("The signed-in user has no mailbox for this RFI email.")
    with httpx.Client() as client:
        token = _token(client)
        response = client.post(
            GRAPH_SEND_URL.format(sender=mailbox),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={
                "message": {
                    "subject": subject,
                    "body": {"contentType": "Text", "content": body_text},
                    "toRecipients": [{"emailAddress": {"address": to_address}}],
                },
                "saveToSentItems": True,
            },
            timeout=30,
        )
    if response.status_code not in {202, 200}:
        raise GraphMailError("Microsoft Graph sendMail failed.")
    request_id = response.headers.get("request-id") or response.headers.get("client-request-id") or ""
    return {"graphMessageId": request_id, "sender": mailbox}
