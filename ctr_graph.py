"""Send CTR RFI email through Microsoft Graph with a client-credentials app registration.

The bank supplies these at application time. Values come from the environment or the env file;
they are never logged.

    CTR_GRAPH_TENANT_ID
    CTR_GRAPH_CLIENT_ID
    CTR_GRAPH_CLIENT_SECRET

Optional bank QA settings, also accepted under the GRAPH_* names already used in that environment:

    CTR_GRAPH_AUTHORITY / GRAPH_AUTHORITY
    CTR_GRAPH_ENDPOINT / GRAPH_ENDPOINT
    CTR_GRAPH_TIMEOUT
    CTR_GRAPH_RFI_MAILBOX / GRAPH_RFI_MAILBOX
    CTR_GRAPH_ADMIN_EMAIL / GRAPH_ADMIN_EMAIL
    CTR_GRAPH_SENDER_MODE          user | rfi_mailbox
    CTR_GRAPH_PROXY_TYPE / GRAPH_PROXY_TYPE     http | none
    CTR_GRAPH_PROXY_HOST / GRAPH_PROXY_HOST
    CTR_GRAPH_PROXY_PORT / GRAPH_PROXY_PORT

The default sending mailbox is the signed-in user. Bank LDAP login supplies that user's mail
or userPrincipalName. When CTR_GRAPH_SENDER_MODE=rfi_mailbox, sendMail uses the shared RFI
mailbox instead. Graph still needs that mailbox on sendMail.

When any of the three app settings is missing, Graph is treated as not configured and the UI
keeps the local RFI row only.
"""
from __future__ import annotations

import os
import time
from typing import Any
from urllib.parse import urlparse

import httpx

_TOKEN: dict[str, Any] = {"value": "", "expires_at": 0.0, "key": ""}


class GraphMailError(RuntimeError):
    """Raised when Microsoft Graph rejects a token or sendMail request."""


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return default


def graph_authority() -> str:
    return _env("CTR_GRAPH_AUTHORITY", "GRAPH_AUTHORITY", default="https://login.microsoftonline.com").rstrip("/")


def graph_endpoint() -> str:
    return _env("CTR_GRAPH_ENDPOINT", "GRAPH_ENDPOINT", default="https://graph.microsoft.com/v1.0").rstrip("/")


def graph_timeout() -> float:
    raw = _env("CTR_GRAPH_TIMEOUT", default="30")
    try:
        return float(raw)
    except ValueError:
        return 30.0


def graph_scope() -> str:
    host = urlparse(graph_endpoint()).netloc or "graph.microsoft.com"
    return f"https://{host}/.default"


def graph_rfi_mailbox() -> str:
    return _env("CTR_GRAPH_RFI_MAILBOX", "GRAPH_RFI_MAILBOX")


def graph_admin_email() -> str:
    return _env("CTR_GRAPH_ADMIN_EMAIL", "GRAPH_ADMIN_EMAIL")


def graph_sender_mode() -> str:
    mode = _env("CTR_GRAPH_SENDER_MODE", default="user").lower()
    return mode if mode in {"user", "rfi_mailbox"} else "user"


def graph_proxy_url() -> str | None:
    proxy_type = _env("CTR_GRAPH_PROXY_TYPE", "GRAPH_PROXY_TYPE", default="none").lower()
    if proxy_type in {"", "none"}:
        return None
    if proxy_type != "http":
        raise GraphMailError("CTR_GRAPH_PROXY_TYPE must be http or none.")
    host = _env("CTR_GRAPH_PROXY_HOST", "GRAPH_PROXY_HOST")
    port = _env("CTR_GRAPH_PROXY_PORT", "GRAPH_PROXY_PORT", default="8080")
    if not host:
        raise GraphMailError("CTR_GRAPH_PROXY_HOST is required when the Graph proxy is on.")
    return f"http://{host}:{port}"


def _http_client() -> httpx.Client:
    kwargs: dict[str, Any] = {"timeout": graph_timeout()}
    proxy = graph_proxy_url()
    if proxy:
        kwargs["proxy"] = proxy
    return httpx.Client(**kwargs)


def graph_configured() -> bool:
    return all(
        _env(name)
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


def resolve_graph_sender(signed_in_mailbox: str) -> str:
    """Choose the sendMail mailbox. Default is the mailbox passed from Create RFI; bank QA can use the shared RFI mailbox."""
    signed_in = (signed_in_mailbox or "").strip()
    shared = graph_rfi_mailbox()
    if graph_sender_mode() == "rfi_mailbox":
        return shared
    if "@" in signed_in:
        return signed_in
    return shared


def _token(client: httpx.Client) -> str:
    now = time.time()
    tenant = _env("CTR_GRAPH_TENANT_ID")
    cache_key = "|".join((graph_authority(), graph_endpoint(), tenant, _env("CTR_GRAPH_CLIENT_ID")))
    if _TOKEN["value"] and _TOKEN["key"] == cache_key and now < float(_TOKEN["expires_at"]) - 60:
        return str(_TOKEN["value"])
    response = client.post(
        f"{graph_authority()}/{tenant}/oauth2/v2.0/token",
        data={
            "client_id": _env("CTR_GRAPH_CLIENT_ID"),
            "client_secret": _env("CTR_GRAPH_CLIENT_SECRET"),
            "scope": graph_scope(),
            "grant_type": "client_credentials",
        },
        timeout=graph_timeout(),
    )
    if response.status_code >= 400:
        raise GraphMailError("Microsoft Graph token request failed.")
    payload = response.json()
    token = str(payload.get("access_token") or "")
    if not token:
        raise GraphMailError("Microsoft Graph token response had no access token.")
    _TOKEN["value"] = token
    _TOKEN["expires_at"] = now + int(payload.get("expires_in") or 3600)
    _TOKEN["key"] = cache_key
    return token


def _graph_recipients(addresses: str | list[str] | None) -> list[dict[str, dict[str, str]]]:
    if addresses is None:
        values: list[str] = []
    elif isinstance(addresses, str):
        values = [item.strip() for item in addresses.replace(";", ",").split(",") if item.strip()]
    else:
        values = [str(item).strip() for item in addresses if str(item).strip()]
    return [{"emailAddress": {"address": item}} for item in values]


def send_graph_mail(
    *,
    to_address: str,
    subject: str,
    body_text: str,
    sender: str,
    cc_address: str = "",
    bcc_address: str = "",
    attachments: list[dict[str, str]] | None = None,
    html_body: bool = False,
) -> dict[str, str]:
    """Send one RFI message as the resolved sender mailbox. Returns Graph identifiers when present."""
    if not graph_configured():
        raise GraphMailError("Microsoft Graph is not configured.")
    mailbox = resolve_graph_sender(sender)
    if "@" not in mailbox:
        raise GraphMailError("The signed-in user has no mailbox for this RFI email.")
    message: dict[str, object] = {
        "subject": subject,
        "body": {"contentType": "HTML" if html_body else "Text", "content": body_text},
        "toRecipients": _graph_recipients(to_address),
    }
    if cc_address:
        message["ccRecipients"] = _graph_recipients(cc_address)
    if bcc_address:
        message["bccRecipients"] = _graph_recipients(bcc_address)
    admin_email = graph_admin_email()
    if "@" in admin_email:
        message["replyTo"] = _graph_recipients(admin_email)
    if attachments:
        message["attachments"] = [
            {
                "@odata.type": "#microsoft.graph.fileAttachment",
                "name": item["name"],
                "contentType": item.get("contentType") or "application/octet-stream",
                "contentBytes": item["contentBytes"],
            }
            for item in attachments
        ]
    send_url = f"{graph_endpoint()}/users/{mailbox}/sendMail"
    with _http_client() as client:
        token = _token(client)
        response = client.post(
            send_url,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"message": message, "saveToSentItems": True},
            timeout=graph_timeout(),
        )
    if response.status_code not in {202, 200}:
        raise GraphMailError("Microsoft Graph sendMail failed.")
    request_id = response.headers.get("request-id") or response.headers.get("client-request-id") or ""
    return {"graphMessageId": request_id, "sender": mailbox}
