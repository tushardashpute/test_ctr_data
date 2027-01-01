"""JSON API over the existing CTR logic, for a React (or any) front end. Vertical-slice prototype, synthetic data only.

    python -m uvicorn ctr_api.main:app --port 8000          # settings: --env-file / CTR_ENV_FILE as for every other job
    CTR_API_SECRET must be set for tokens to survive a restart (a random one is used otherwise).

It reuses ctr_ui.* (data access, alert detail, auth), ctr_search, ctr_missed and ctr_guidance: no logic is copied.
Auth: POST /api/login returns a signed, expiring bearer token; each route checks the role with ctr_ui.auth.can_access.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel

import ctr_db  # noqa: F401  (loads --env-file / CTR_ENV_FILE first)
from ctr_ui.auth import authenticate, can_access, ensure_auth_store
from ctr_ui.data_access import find_ledger, load_operations_view

log = logging.getLogger("ctr_api")
TOKEN_HOURS = 8
PAGE_SIZES = (100, 500, 1000, 10000, 50000)
HIDDEN_DETAIL_KEYS = {"payload", "dataDir", "xmlPath", "ackPath"}  # server paths and raw payload stay server side

_secret = os.environ.get("CTR_API_SECRET")
if not _secret:
    _secret = secrets.token_hex(32)
    log.warning("CTR_API_SECRET is not set: using a random secret, tokens stop working when the API restarts")
_signer = URLSafeTimedSerializer(_secret, salt="ctr-api-token")

app = FastAPI(title="CTR API (prototype)", docs_url="/api/docs", openapi_url="/api/openapi.json")


def _clean(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


class Login(BaseModel):
    username: str
    password: str


def _user(authorization: str = Header(default="")) -> dict[str, str]:
    token = authorization.removeprefix("Bearer ").strip()
    try:
        return _signer.loads(token, max_age=TOKEN_HOURS * 3600)
    except SignatureExpired:
        raise HTTPException(401, "Session expired, sign in again") from None
    except BadSignature:
        raise HTTPException(401, "Sign in required") from None


def _allow(user: dict[str, str], page: str) -> None:
    if not can_access(user["role"], page):
        raise HTTPException(403, f"The {user['role']} role cannot open {page}")


_VIEW_CACHE: dict[str, Any] = {"at": 0.0, "value": None, "holds_at": 0.0}
VIEW_TTL_SECONDS = float(os.environ.get("CTR_API_VIEW_TTL_SECONDS", "30"))
HOLD_REFRESH_SECONDS = float(os.environ.get("CTR_API_HOLD_REFRESH_SECONDS", "300"))


def invalidate_view() -> None:
    """Call after a write (edit, step change) so the next read is fresh."""
    _VIEW_CACHE["value"] = None


def _view(ledger: Path) -> dict[str, Any]:
    """Queue data, cached briefly. Re-validating every alert's hold costs about 35 ms per alert, so it runs at
    most every CTR_API_HOLD_REFRESH_SECONDS (and on the first read); plain reads skip it."""
    now = time.monotonic()
    if _VIEW_CACHE["value"] is None or now - _VIEW_CACHE["at"] > VIEW_TTL_SECONDS:
        refresh = now - _VIEW_CACHE["holds_at"] > HOLD_REFRESH_SECONDS
        _VIEW_CACHE.update(at=now, value=load_operations_view(ledger, refresh_holds=refresh))
        if refresh:
            _VIEW_CACHE["holds_at"] = now
    return _VIEW_CACHE["value"]


def _ledger() -> Path:
    ledger = find_ledger()
    if ledger is None:
        raise HTTPException(503, "The ledger database is not available")
    return ledger


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/login")
def login(body: Login) -> dict[str, Any]:
    try:
        ensure_auth_store()
        user = authenticate(body.username, body.password)
    except Exception:  # noqa: BLE001 - database down must not look like a wrong password
        raise HTTPException(503, "The ledger database is not available") from None
    if user is None:
        raise HTTPException(401, "Wrong username or password")
    safe = {k: user[k] for k in ("username", "display_name", "role", "role_label", "email", "mail", "upn") if k in user}
    return {"token": _signer.dumps(safe), "user": safe, "expiresInHours": TOKEN_HOURS}


@app.get("/api/alerts")
def alerts(
    user: dict = Depends(_user),
    q: str = "",
    status: list[str] = Query(default=[]),
    business_date: str = "",
    kind: str = "",
    page: int = Query(1, ge=1),
    page_size: int = Query(100),
    sort: str = "Item ID",
    order: str = Query("asc", pattern="^(asc|desc)$"),
) -> dict[str, Any]:
    _allow(user, "alerts")
    if page_size not in PAGE_SIZES:
        raise HTTPException(422, f"page_size must be one of {PAGE_SIZES}")
    ledger = _ledger()
    view = _view(ledger)
    rows = view["alerts"]
    from ctr_search import without_dates

    q = without_dates(q)
    if q.strip():
        ids = _search_ids(ledger, q.strip(), len(rows))
        rows = [r for r in rows if r["Alert ID"] in ids] if ids is not None else [
            r for r in rows if q.strip().lower() in json.dumps({k: v for k, v in r.items() if "date" not in k.lower()}, default=str).lower()
        ]
    if status:
        rows = [r for r in rows if r.get("Filing status") in status]
    if business_date:
        rows = [r for r in rows if r.get("Business date") == business_date]
    if kind:
        rows = [r for r in rows if r.get("Alert type") == kind]
    if rows and sort not in rows[0]:
        raise HTTPException(422, f"Cannot sort by {sort!r}")
    rows = sorted(rows, key=lambda r: (str(r.get(sort) or "") == "", str(r.get(sort) or "")), reverse=(order == "desc"))
    total = len(rows)
    start = (page - 1) * page_size
    return _clean({
        "total": total, "page": page, "pageSize": page_size, "pages": max(1, -(-total // page_size)),
        "dates": view["dates"], "statuses": sorted({r.get("Filing status") for r in view["alerts"] if r.get("Filing status")}),
        "columns": list(rows[0].keys()) if rows else [],
        "rows": rows[start:start + page_size],
    })


def _search_ids(ledger: Path, query: str, alert_count: int) -> frozenset[str] | None:
    try:
        from ctr_a2a.state_store import StateStore
        from ctr_search import PostgresSearchIndex

        index = PostgresSearchIndex(StateStore(ledger))
        if index.count() == 0:
            index.reindex_all()
        return frozenset(index.search(query))
    except Exception:  # noqa: BLE001 - search must never break the queue
        return None


@app.get("/api/alerts/{alert_id}")
def alert(alert_id: str, user: dict = Depends(_user)) -> dict[str, Any]:
    _allow(user, "alerts")
    from ctr_guidance import explain_alert
    from ctr_a2a.state_store import StateStore
    from ctr_ui.alert_workflow import load_alert_detail

    ledger = _ledger()
    detail = load_alert_detail(ledger, alert_id)
    if detail is None:
        raise HTTPException(404, "Alert not found")
    body = {k: v for k, v in detail.items() if k not in HIDDEN_DETAIL_KEYS}
    body["guidance"] = explain_alert(detail, StateStore(ledger))
    from ctr_ui.alert_edit import can_edit_alert

    body["canEdit"] = can_edit_alert(user["role"], detail["filingStatus"])
    return _clean(body)


EDIT_SECTIONS = ("persons", "accounts", "branches", "relationships", "transactions")
MAX_VALUE_LENGTH = 500


class EditBody(BaseModel):
    persons: list[dict[str, str]] = []
    accounts: list[dict[str, str]] = []
    branches: list[dict[str, str]] = []
    relationships: list[dict[str, str]] = []
    transactions: list[dict[str, str]] = []


def _check_edit_values(body: EditBody) -> None:
    """Reject values that are too long, contain control characters, or start like a spreadsheet formula (the data is CSV)."""
    for section in EDIT_SECTIONS:
        for record in getattr(body, section):
            for key, value in record.items():
                if len(value) > MAX_VALUE_LENGTH or any(ord(c) < 32 for c in value):
                    raise HTTPException(422, f"{section}.{key}: value is too long or has control characters")
                if value[:1] in {"=", "+", "@"}:
                    raise HTTPException(422, f"{section}.{key}: value may not start with {value[:1]!r}")


@app.get("/api/alerts/{alert_id}/edit")
def edit_model(alert_id: str, user: dict = Depends(_user)) -> dict[str, Any]:
    _allow(user, "edit")
    from ctr_ui.alert_edit import AlertEditError, can_edit_alert, load_alert_edit_model

    try:
        model = load_alert_edit_model(_ledger(), alert_id)
    except AlertEditError as error:
        raise HTTPException(404, str(error)) from None
    if not can_edit_alert(user["role"], model["filingStatus"]):
        raise HTTPException(403, f"An alert in {model['filingStatus']} cannot be edited by the {user['role']} role")
    model.pop("dataDir", None)
    return _clean(model)


@app.put("/api/alerts/{alert_id}/edit")
def save_edit(alert_id: str, body: EditBody, user: dict = Depends(_user)) -> dict[str, Any]:
    _allow(user, "edit")
    from ctr_ui.alert_edit import AlertEditError, save_alert_corrections

    _check_edit_values(body)
    try:
        updated = save_alert_corrections(_ledger(), alert_id, user["role"], body.model_dump())
    except AlertEditError as error:
        raise HTTPException(409, str(error)) from None
    invalidate_view()
    log.info("alert %s corrected by %s", alert_id, user["username"])
    return _clean({
        "alertId": alert_id, "filingStatus": updated["filingStatus"],
        "blockingIssues": updated.get("blockingIssues") or [], "nextStatus": updated.get("nextStatus"),
    })


@app.get("/api/missed")
def missed(user: dict = Depends(_user)) -> dict[str, Any]:
    _allow(user, "missed")
    from ctr_a2a.state_store import StateStore
    from ctr_missed import by_day, find_missed

    rows = find_missed(StateStore(_ledger()))
    return _clean({"total": len(rows), "days": by_day(rows), "rows": rows})


@app.get("/api/regulations")
def regulations(q: str = "", user: dict = Depends(_user)) -> dict[str, Any]:
    _allow(user, "regulations")
    from ctr_guidance import ask
    from ctr_a2a.state_store import StateStore

    return {"query": q, "results": ask(q, StateStore(_ledger())) if q.strip() else []}


# Built React app (npm run build in ctr_web) is served from the same port when present.
_DIST = Path(__file__).resolve().parents[1] / "ctr_web" / "dist"
if _DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        return FileResponse(_DIST / "index.html")
