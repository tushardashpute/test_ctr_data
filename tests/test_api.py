import pytest
from fastapi.testclient import TestClient

from ctr_api.main import app
from ctr_ui.data_access import find_ledger

client = TestClient(app)


def _token(username="admin", password="Admin123!"):
    if find_ledger() is None:
        pytest.skip("No CTR ledger available")
    response = client.post("/api/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["token"]}


def test_health_needs_no_login():
    assert client.get("/api/health").json() == {"status": "ok"}


def test_wrong_password_and_missing_token_are_rejected():
    if find_ledger() is None:
        pytest.skip("No CTR ledger available")
    assert client.post("/api/login", json={"username": "admin", "password": "nope"}).status_code == 401
    assert client.get("/api/alerts").status_code == 401
    assert client.get("/api/alerts", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_queue_pages_filters_and_sorts():
    h = _token()
    body = client.get("/api/alerts?page_size=100", headers=h).json()
    assert body["total"] >= 1 and len(body["rows"]) <= 100 and body["pages"] >= 1
    first = body["rows"][0]
    one = client.get("/api/alerts", params={"status": first["Filing status"]}, headers=h).json()
    assert all(r["Filing status"] == first["Filing status"] for r in one["rows"])
    desc = client.get("/api/alerts?order=desc", headers=h).json()["rows"]
    asc = client.get("/api/alerts?order=asc", headers=h).json()["rows"]
    assert desc[0]["Item ID"] >= asc[0]["Item ID"]
    assert client.get("/api/alerts?page_size=7", headers=h).status_code == 422
    assert client.get("/api/alerts?sort=Nope", headers=h).status_code == 422


def test_search_narrows_results():
    h = _token()
    rows = client.get("/api/alerts?q=P03A", headers=h).json()["rows"]
    assert rows and all("P03A" in str(r) for r in rows)


def test_alert_detail_has_guidance_and_hides_server_paths():
    h = _token()
    first = client.get("/api/alerts", headers=h).json()["rows"][0]
    detail = client.get(f"/api/alerts/{first['Alert ID']}", headers=h).json()
    assert detail["guidance"] and "payload" not in detail and "dataDir" not in detail
    assert client.get("/api/alerts/ALERT-DOES-NOT-EXIST", headers=h).status_code == 404


def test_roles_are_enforced_and_regulation_search_works():
    viewer = _token("viewer", "Viewer123!")
    assert client.get("/api/missed", headers=viewer).status_code == 403
    admin = _token()
    assert "days" in client.get("/api/missed", headers=admin).json()
    hits = client.get("/api/regulations?q=aggregation multiple branches", headers=viewer).json()["results"]
    assert hits and all(h["citation"] for h in hits)


def _p04a_alert(h):
    rows = client.get("/api/alerts?q=P04A", headers=h).json()["rows"]
    return next(r for r in rows if r["Party"] == "P04A")["Alert ID"]


def test_edit_requires_role_and_rejects_unsafe_values():
    admin = _token()
    alert_id = _p04a_alert(admin)
    viewer = _token("viewer", "Viewer123!")
    assert client.get(f"/api/alerts/{alert_id}/edit", headers=viewer).status_code == 403
    model = client.get(f"/api/alerts/{alert_id}/edit", headers=admin).json()
    assert "dataDir" not in model and any(p["partyId"] == "P04A" for p in model["persons"])
    for bad in ("=HYPERLINK(1)", "x" * 501, "a\nb"):
        body = {"persons": [{**model["persons"][0], "occupation": bad}]}
        assert client.put(f"/api/alerts/{alert_id}/edit", json=body, headers=admin).status_code == 422
    assert client.put(f"/api/alerts/{alert_id}/edit", json=model, headers=viewer).status_code == 403


def test_saving_a_missing_tin_clears_the_validation_then_restores():
    admin = _token()
    alert_id = _p04a_alert(admin)
    model = client.get(f"/api/alerts/{alert_id}/edit", headers=admin).json()
    person = next(p for p in model["persons"] if p["partyId"] == "P04A")
    assert person["tin"] == ""
    person["tin"] = "TEST-ONLY-P04A"
    try:
        saved = client.put(f"/api/alerts/{alert_id}/edit", json=model, headers=admin)
        assert saved.status_code == 200, saved.text
        assert saved.json()["filingStatus"] == "In Process" and not saved.json()["blockingIssues"]
    finally:
        person["tin"] = ""
        client.put(f"/api/alerts/{alert_id}/edit", json=model, headers=admin)
        from tests.test_ui_alert_edit import _restore_p04a_tin
        _restore_p04a_tin()
    again = client.get(f"/api/alerts/{alert_id}", headers=admin).json()
    assert again["filingStatus"] == "Validation hold" and again["blockingIssues"]
