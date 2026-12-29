"""Local login and role checks for the CTR operations UI."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any

from ctr_postgres import connect


PBKDF2_ROUNDS = 120_000
ROLE_LABELS = {
    "viewer": "Viewer",
    "analyst": "Analyst",
    "filer": "Filer",
    "admin": "Admin",
}
ROLE_PERMISSIONS = {
    "viewer": {"alerts", "coverage", "mil", "doep", "reports", "traceability"},
    "analyst": {"alerts", "validation", "held", "edit", "coverage", "mil", "doep", "queue", "qa", "amendments", "audit", "reports", "reconciliation", "performance", "traceability", "missed"},
    "filer": {"alerts", "efile", "ack", "coverage", "doep", "amendments", "reports", "autofile", "reconciliation", "performance", "traceability", "missed"},
    "admin": {"alerts", "validation", "efile", "ack", "held", "users", "edit", "coverage", "mil", "doep", "queue", "qa", "amendments", "audit", "reports", "purge", "autofile", "reconciliation", "performance", "traceability", "missed"},
}
DEMO_USERS = (
    {
        "username": "viewer",
        "display_name": "Operations Viewer",
        "role": "viewer",
        "password": "Viewer123!",
    },
    {
        "username": "analyst",
        "display_name": "BSA Analyst",
        "role": "analyst",
        "password": "Analyst123!",
    },
    {
        "username": "filer",
        "display_name": "CTR Filer",
        "role": "filer",
        "password": "Filer123!",
    },
    {
        "username": "admin",
        "display_name": "CTR Admin",
        "role": "admin",
        "password": "Admin123!",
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


def ensure_auth_store() -> None:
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


def authenticate(username: str, password: str) -> dict[str, str] | None:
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
    return {
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "role_label": ROLE_LABELS.get(row["role"], row["role"].title()),
    }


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
