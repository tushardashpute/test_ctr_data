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
        to_address="party@synthetic.test",
        subject="Need source of funds",
        body_text="Please provide the source of the cash deposit.",
        sender="analyst@bank.example",
    )
    assert result["graphMessageId"] == "req-1"
    assert calls[0]["data"]["grant_type"] == "client_credentials"
    assert calls[0]["data"]["client_id"] == "client-1"
    assert "users/analyst@bank.example/sendMail" in calls[1]["url"]
    assert calls[1]["json"]["message"]["toRecipients"][0]["emailAddress"]["address"] == "party@synthetic.test"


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
