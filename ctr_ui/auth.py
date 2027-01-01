"""Local login and role checks for the CTR operations UI."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from pathlib import Path
from typing import Any

from ctr_db import connect


PBKDF2_ROUNDS = 120_000
UI_SESSIONS: dict[str, dict[str, str]] = {}
_SESSION_PATH = Path(__file__).resolve().parents[1] / "data" / "runtime" / "ui_sessions.json"


def _load_ui_sessions() -> None:
    if not _SESSION_PATH.exists():
        return
    try:
        payload = json.loads(_SESSION_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if isinstance(payload, dict):
        UI_SESSIONS.update(
            {str(sid): dict(user) for sid, user in payload.items() if isinstance(user, dict)}
        )


def _save_ui_sessions() -> None:
    _SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if _SESSION_PATH.exists():
        try:
            payload = json.loads(_SESSION_PATH.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                existing = payload
        except (OSError, json.JSONDecodeError):
            existing = {}
    existing.update(UI_SESSIONS)
    _SESSION_PATH.write_text(json.dumps(existing), encoding="utf-8")


def remember_ui_session(sid: str, user: dict[str, str]) -> None:
    _load_ui_sessions()
    UI_SESSIONS[sid] = dict(user)
    _save_ui_sessions()


def load_ui_session(sid: str) -> dict[str, str] | None:
    _load_ui_sessions()
    user = UI_SESSIONS.get(sid)
    return dict(user) if isinstance(user, dict) else None


def forget_ui_session(sid: str) -> None:
    _load_ui_sessions()
    UI_SESSIONS.pop(sid, None)
    existing = {}
    if _SESSION_PATH.exists():
        try:
            payload = json.loads(_SESSION_PATH.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                existing = payload
        except (OSError, json.JSONDecodeError):
            existing = {}
    existing.pop(sid, None)
    existing.update(UI_SESSIONS)
    _SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
    _SESSION_PATH.write_text(json.dumps(existing), encoding="utf-8")


ROLE_LABELS = {
    "viewer": "Viewer",
    "analyst": "Analyst",
    "filer": "Filer",
    "admin": "Admin",
}
ROLE_PERMISSIONS = {
    "viewer": {"alerts", "regulations", "coverage", "mil", "doep", "reports", "traceability"},
    "analyst": {"alerts", "validation", "held", "edit", "coverage", "mil", "doep", "queue", "qa", "amendments", "audit", "reports", "reconciliation", "performance", "traceability", "missed", "regulations"},
    "filer": {"alerts", "efile", "ack", "coverage", "doep", "amendments", "reports", "autofile", "reconciliation", "performance", "traceability", "missed", "regulations"},
    "admin": {"alerts", "validation", "efile", "ack", "held", "users", "edit", "coverage", "mil", "doep", "queue", "qa", "amendments", "audit", "reports", "purge", "autofile", "reconciliation", "performance", "traceability", "missed", "regulations"},
}
DEMO_USERS = (
    {
        "username": "viewer",
        "display_name": "Operations Viewer",
        "role": "viewer",
        "password": "Viewer123!",
        "email": "viewer@synthetic.test",
    },
    {
        "username": "analyst",
        "display_name": "BSA Analyst",
        "role": "analyst",
        "password": "Analyst123!",
        "email": "analyst@synthetic.test",
    },
    {
        "username": "filer",
        "display_name": "CTR Filer",
        "role": "filer",
        "password": "Filer123!",
        "email": "filer@synthetic.test",
    },
    {
        "username": "admin",
        "display_name": "CTR Admin",
        "role": "admin",
        "password": "Admin123!",
        "email": "admin@synthetic.test",
    },
)


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt_value = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_value.encode("utf-8"),
        PBKDF2_ROUNDS,
    ).hex()
    return salt_value, digest


def verify_password(password: str, salt: str, password_hash: str) -> bool:
    _, digest = hash_password(password, salt)
    return hmac.compare_digest(digest, password_hash)


_AUTH_READY = False


def ensure_auth_store() -> None:
    global _AUTH_READY
    if _AUTH_READY:
        return
    from ctr_db import auto_ddl, seed_demo_users

    with connect() as db:
        if auto_ddl():
            db.execute(
                """CREATE TABLE IF NOT EXISTS ui_user (
                       username TEXT PRIMARY KEY,
                       display_name TEXT NOT NULL,
                       role TEXT NOT NULL,
                       password_salt TEXT NOT NULL,
                       password_hash TEXT NOT NULL,
                       active TEXT NOT NULL DEFAULT 'Y'
                   )"""
            )
        if not seed_demo_users():
            _AUTH_READY = True
            return  # real users come from the bank's own process, never from the public demo list
        existing = {
            row["username"]
            for row in db.execute("SELECT username FROM ui_user").fetchall()
        }
        for user in DEMO_USERS:
            if user["username"] in existing:
                continue
            salt, password_hash = hash_password(user["password"])
            db.execute(
                """INSERT INTO ui_user(
                       username, display_name, role, password_salt, password_hash, active)
                   VALUES(?,?,?,?,?,?)""",
                (
                    user["username"],
                    user["display_name"],
                    user["role"],
                    salt,
                    password_hash,
                    "Y",
                ),
            )
    _AUTH_READY = True


def authenticate_local(username: str, password: str) -> dict[str, str] | None:
    ensure_auth_store()
    cleaned = username.strip().lower()
    if not cleaned or not password:
        return None
    with connect() as db:
        row = db.execute(
            "SELECT * FROM ui_user WHERE username=?",
            (cleaned,),
        ).fetchone()
    if row is None or row["active"] != "Y":
        return None
    if not verify_password(password, row["password_salt"], row["password_hash"]):
        return None
    demo = next((user for user in DEMO_USERS if user["username"] == row["username"]), {})
    email = str(row["email"] if "email" in row.keys() else demo.get("email") or "").strip()
    return {
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "role_label": ROLE_LABELS.get(row["role"], row["role"].title()),
        "email": email,
    }


def authenticate(username: str, password: str) -> dict[str, str] | None:
    from ctr_ldap import LdapAuthError, auth_mode, authenticate_ldap

    mode = auth_mode()
    if mode in {"ldap", "ldap_then_local"}:
        try:
            user = authenticate_ldap(username, password)
        except LdapAuthError:
            if mode == "ldap":
                raise
            user = None
        if user is not None:
            return user
        if mode == "ldap":
            return None
    return authenticate_local(username, password)


def list_users() -> list[dict[str, Any]]:
    ensure_auth_store()
    with connect() as db:
        rows = db.execute(
            """SELECT username, display_name, role, active
               FROM ui_user
               ORDER BY role, username"""
        ).fetchall()
    return [
        {
            "Username": row["username"],
            "Name": row["display_name"],
            "Role": ROLE_LABELS.get(row["role"], row["role"].title()),
            "Active": "Yes" if row["active"] == "Y" else "No",
            "Access": ", ".join(sorted(ROLE_PERMISSIONS.get(row["role"], set()))),
        }
        for row in rows
    ]


def can_access(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, set())
