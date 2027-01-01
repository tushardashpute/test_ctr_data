from ctr_graph import GraphMailError, graph_configured, mailbox_from_user, send_graph_mail
from ctr_mvp.engine import MvpError
from ctr_ui.alert_workpaper import send_alert_rfi
from ctr_ui.data_access import find_ledger, load_operations_view


def test_graph_is_off_until_the_three_app_settings_are_present(monkeypatch):
    for name in ("CTR_GRAPH_TENANT_ID", "CTR_GRAPH_CLIENT_ID", "CTR_GRAPH_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    assert graph_configured() is False


def test_runtime_sender_comes_from_the_signed_in_user():
    assert mailbox_from_user({"username": "analyst", "email": "analyst@bank.example"}) == "analyst@bank.example"
    assert mailbox_from_user({"username": "analyst@bank.example"}) == "analyst@bank.example"
    assert mailbox_from_user({"username": "analyst"}) == "analyst@synthetic.test"
    assert mailbox_from_user({"username": "bank.user"}) == ""


def test_graph_send_uses_client_credentials_and_send_mail(monkeypatch):
    monkeypatch.setenv("CTR_GRAPH_TENANT_ID", "tenant-1")
    monkeypatch.setenv("CTR_GRAPH_CLIENT_ID", "client-1")
    monkeypatch.setenv("CTR_GRAPH_CLIENT_SECRET", "secret-1")
    calls = []

    class FakeResponse:
        def __init__(self, status_code, payload=None, headers=None):
            self.status_code = status_code
            self._payload = payload or {}
            self.headers = headers or {}

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            calls.append({"client": kwargs})

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, data=None, headers=None, json=None, timeout=None):
            calls.append({"url": url, "data": data, "headers": headers, "json": json})
            if url.endswith("/oauth2/v2.0/token"):
                return FakeResponse(200, {"access_token": "tok", "expires_in": 3600})
            return FakeResponse(202, headers={"request-id": "req-1"})

    monkeypatch.setattr("ctr_graph.httpx.Client", FakeClient)
    result = send_graph_mail(
        to_address="party@synthetic.test, ops@synthetic.test",
        subject="Need source of funds",
        body_text="<div>Please provide the source of the cash deposit.</div>",
        sender="analyst@bank.example",
        cc_address="cc@synthetic.test",
        bcc_address="bcc@synthetic.test",
        html_body=True,
        attachments=[
            {
                "name": "note.txt",
                "contentType": "text/plain",
                "contentBytes": "c3ludGhldGlj",
            }
        ],
    )
    assert result["graphMessageId"] == "req-1"
    token_call = next(item for item in calls if item.get("url", "").endswith("/oauth2/v2.0/token"))
    send_call = next(item for item in calls if "sendMail" in item.get("url", ""))
    assert token_call["data"]["grant_type"] == "client_credentials"
    assert token_call["data"]["client_id"] == "client-1"
    assert "login.microsoftonline.com/tenant-1/oauth2/v2.0/token" in token_call["url"]
    assert token_call["data"]["scope"] == "https://graph.microsoft.com/.default"
    assert "https://graph.microsoft.com/v1.0/users/analyst@bank.example/sendMail" == send_call["url"]
    message = send_call["json"]["message"]
    assert [item["emailAddress"]["address"] for item in message["toRecipients"]] == [
        "party@synthetic.test",
        "ops@synthetic.test",
    ]
    assert message["ccRecipients"][0]["emailAddress"]["address"] == "cc@synthetic.test"
    assert message["bccRecipients"][0]["emailAddress"]["address"] == "bcc@synthetic.test"
    assert message["body"]["contentType"] == "HTML"
    assert message["attachments"][0]["name"] == "note.txt"


def test_graph_send_uses_bank_qa_endpoint_proxy_and_rfi_mailbox(monkeypatch):
    monkeypatch.setenv("CTR_GRAPH_TENANT_ID", "tenant-1")
    monkeypatch.setenv("CTR_GRAPH_CLIENT_ID", "client-1")
    monkeypatch.setenv("CTR_GRAPH_CLIENT_SECRET", "secret-1")
    monkeypatch.setenv("GRAPH_AUTHORITY", "https://login.microsoftonline.com")
    monkeypatch.setenv("GRAPH_ENDPOINT", "https://graph.microsoft.us/v1.0")
    monkeypatch.setenv("GRAPH_RFI_MAILBOX", "rfi-qa@bank.example")
    monkeypatch.setenv("GRAPH_ADMIN_EMAIL", "admin-rfi@bank.example")
    monkeypatch.setenv("CTR_GRAPH_SENDER_MODE", "rfi_mailbox")
    monkeypatch.setenv("GRAPH_PROXY_TYPE", "http")
    monkeypatch.setenv("GRAPH_PROXY_HOST", "proxy.bank.example")
    monkeypatch.setenv("GRAPH_PROXY_PORT", "8080")
    calls = []

    class FakeResponse:
        def __init__(self, status_code, payload=None, headers=None):
            self.status_code = status_code
            self._payload = payload or {}
            self.headers = headers or {}

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            calls.append({"client": kwargs})

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, data=None, headers=None, json=None, timeout=None):
            calls.append({"url": url, "data": data, "json": json, "timeout": timeout})
            if url.endswith("/oauth2/v2.0/token"):
                return FakeResponse(200, {"access_token": "tok", "expires_in": 3600})
            return FakeResponse(202, headers={"request-id": "req-qa"})

    monkeypatch.setattr("ctr_graph.httpx.Client", FakeClient)
    monkeypatch.setattr("ctr_graph._TOKEN", {"value": "", "expires_at": 0.0, "key": ""})
    result = send_graph_mail(
        to_address="party@synthetic.test",
        subject="Need source of funds",
        body_text="Please provide the source of the cash deposit.",
        sender="analyst@bank.example",
    )
    assert result["sender"] == "rfi-qa@bank.example"
    client_call = next(item["client"] for item in calls if "client" in item)
    assert client_call["proxy"] == "http://proxy.bank.example:8080"
    token_call = next(item for item in calls if item.get("url", "").endswith("/oauth2/v2.0/token"))
    send_call = next(item for item in calls if "sendMail" in item.get("url", ""))
    assert token_call["data"]["scope"] == "https://graph.microsoft.us/.default"
    assert send_call["url"] == "https://graph.microsoft.us/v1.0/users/rfi-qa@bank.example/sendMail"
    assert send_call["json"]["message"]["replyTo"][0]["emailAddress"]["address"] == "admin-rfi@bank.example"


def test_send_rfi_records_graph_failure(monkeypatch):
    ledger = find_ledger()
    assert ledger is not None
    alerts = (load_operations_view(ledger).get("alerts") or [])
    assert alerts
    monkeypatch.setenv("CTR_GRAPH_TENANT_ID", "tenant-1")
    monkeypatch.setenv("CTR_GRAPH_CLIENT_ID", "client-1")
    monkeypatch.setenv("CTR_GRAPH_CLIENT_SECRET", "secret-1")

    def boom(**kwargs):
        raise GraphMailError("Microsoft Graph sendMail failed.")

    monkeypatch.setattr("ctr_ui.alert_workpaper.send_graph_mail", boom)
    try:
        send_alert_rfi(
            ledger,
            alerts[0]["Alert ID"],
            "analyst",
            "analyst",
            to_address="party@synthetic.test",
            subject="Need source of funds",
            body_text="Please provide the source of the cash deposit.",
            from_address="analyst@bank.example",
        )
        raise AssertionError("expected Graph failure")
    except MvpError as exc:
        assert "Microsoft Graph" in str(exc)
