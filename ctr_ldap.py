"""Bank LDAP / Active Directory login for the CTR UI and API.

Local demo login stays the default. Set CTR_AUTH_MODE=ldap in the bank so the
signed-in user's mail or userPrincipalName is available for RFI send.

Passwords are never logged. A missing group match denies access unless
CTR_LDAP_DEFAULT_ROLE is set.
"""
from __future__ import annotations

import logging
import os
import ssl
from typing import Any

log = logging.getLogger("ctr_ldap")

ROLE_RANK = {"viewer": 1, "filer": 2, "analyst": 3, "admin": 4}
AUTH_MODES = {"local", "ldap", "ldap_then_local"}


class LdapAuthError(RuntimeError):
    """Raised when LDAP is enabled but the directory cannot be used."""


def auth_mode() -> str:
    mode = os.environ.get("CTR_AUTH_MODE", "local").strip().lower() or "local"
    if mode not in AUTH_MODES:
        raise LdapAuthError("CTR_AUTH_MODE must be local, ldap, or ldap_then_local.")
    return mode


def ldap_enabled() -> bool:
    return auth_mode() in {"ldap", "ldap_then_local"}


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _timeout() -> int:
    try:
        return max(1, int(_env("CTR_LDAP_TIMEOUT_SECONDS", "10")))
    except ValueError:
        return 10


def _escape_filter(value: str) -> str:
    from ldap3.utils.conv import escape_filter_chars

    return escape_filter_chars(value)


def _role_groups() -> dict[str, list[str]]:
    mapping = {
        "admin": _env("CTR_LDAP_ADMIN_GROUP"),
        "analyst": _env("CTR_LDAP_ANALYST_GROUP"),
        "filer": _env("CTR_LDAP_FILER_GROUP"),
        "viewer": _env("CTR_LDAP_VIEWER_GROUP"),
    }
    return {
        role: [item.strip() for item in value.split(",") if item.strip()]
        for role, value in mapping.items()
        if value
    }


def _normalize_dn(value: str) -> str:
    return ",".join(part.strip() for part in value.split(",")).casefold()


def _group_matches(user_groups: list[str], configured: str) -> bool:
    wanted = configured.strip()
    if not wanted:
        return False
    wanted_dn = _normalize_dn(wanted)
    wanted_cn = wanted_dn
    if wanted_dn.startswith("cn="):
        wanted_cn = wanted_dn.split(",", 1)[0][3:]
    elif "=" not in wanted:
        wanted_cn = wanted.casefold()
    for group in user_groups:
        current = _normalize_dn(str(group))
        if current == wanted_dn:
            return True
        if current.startswith("cn=") and current.split(",", 1)[0][3:] == wanted_cn:
            return True
    return False


def role_from_groups(user_groups: list[str]) -> str:
    matched = ""
    for role, groups in _role_groups().items():
        if any(_group_matches(user_groups, group) for group in groups):
            if not matched or ROLE_RANK[role] > ROLE_RANK[matched]:
                matched = role
    if matched:
        return matched
    default = _env("CTR_LDAP_DEFAULT_ROLE").lower()
    return default if default in ROLE_RANK else ""


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if str(item).strip()]
    text = str(value).strip()
    return [text] if text else []


def _first(value: Any) -> str:
    items = _as_list(value)
    return items[0] if items else ""


def _server():
    from ldap3 import ALL, Server, Tls

    url = _env("CTR_LDAP_URL")
    if not url:
        raise LdapAuthError("CTR_LDAP_URL is required when LDAP login is enabled.")
    use_ssl = url.lower().startswith("ldaps://") or _env("CTR_LDAP_USE_SSL").lower() in {"1", "true", "yes"}
    ca_cert = _env("CTR_LDAP_CA_CERT")
    tls = None
    if use_ssl or _env("CTR_LDAP_START_TLS").lower() in {"1", "true", "yes"}:
        tls = Tls(
            validate=ssl.CERT_REQUIRED if _env("CTR_LDAP_TLS_VERIFY", "true").lower() not in {"0", "false", "no"} else ssl.CERT_NONE,
            ca_certs_file=ca_cert or None,
        )
    return Server(url, use_ssl=use_ssl, get_info=ALL, tls=tls, connect_timeout=_timeout())


def _connect(user: str, password: str):
    from ldap3 import Connection

    server = _server()
    connection = Connection(
        server,
        user=user,
        password=password,
        auto_bind=False,
        receive_timeout=_timeout(),
        raise_exceptions=False,
    )
    if _env("CTR_LDAP_START_TLS").lower() in {"1", "true", "yes"} and not server.ssl:
        if not connection.start_tls():
            raise LdapAuthError("LDAP StartTLS failed.")
    if not connection.bind():
        return None
    return connection


def _user_filter(username: str) -> str:
    template = _env(
        "CTR_LDAP_USER_FILTER",
        "(&(objectClass=user)(|(sAMAccountName={username})(userPrincipalName={username})(mail={username})))",
    )
    return template.replace("{username}", _escape_filter(username))


def _read_entry(connection, username: str) -> dict[str, Any] | None:
    base_dn = _env("CTR_LDAP_BASE_DN")
    if not base_dn:
        raise LdapAuthError("CTR_LDAP_BASE_DN is required when LDAP login is enabled.")
    attributes = [
        _env("CTR_LDAP_MAIL_ATTR", "mail"),
        _env("CTR_LDAP_UPN_ATTR", "userPrincipalName"),
        _env("CTR_LDAP_NAME_ATTR", "displayName"),
        _env("CTR_LDAP_GROUP_ATTR", "memberOf"),
        "cn",
        "sAMAccountName",
    ]
    connection.search(base_dn, _user_filter(username), attributes=attributes)
    if not connection.entries:
        return None
    entry = connection.entries[0]
    mail_attr = _env("CTR_LDAP_MAIL_ATTR", "mail")
    upn_attr = _env("CTR_LDAP_UPN_ATTR", "userPrincipalName")
    name_attr = _env("CTR_LDAP_NAME_ATTR", "displayName")
    group_attr = _env("CTR_LDAP_GROUP_ATTR", "memberOf")
    groups = _as_list(entry[group_attr].value if group_attr in entry else None)
    if _env("CTR_LDAP_NESTED_GROUPS").lower() in {"1", "true", "yes"}:
        groups.extend(_nested_groups(connection, entry.entry_dn))
    return {
        "dn": entry.entry_dn,
        "username": _first(entry["sAMAccountName"].value if "sAMAccountName" in entry else username) or username,
        "display_name": _first(entry[name_attr].value if name_attr in entry else None) or username,
        "mail": _first(entry[mail_attr].value if mail_attr in entry else None),
        "upn": _first(entry[upn_attr].value if upn_attr in entry else None),
        "groups": groups,
    }


def _nested_groups(connection, user_dn: str) -> list[str]:
    base_dn = _env("CTR_LDAP_BASE_DN")
    nested_filter = f"(member:1.2.840.113556.1.4.1941:={_escape_filter(user_dn)})"
    connection.search(base_dn, nested_filter, attributes=["distinguishedName", "cn"])
    groups = []
    for entry in connection.entries:
        groups.append(entry.entry_dn)
        if "cn" in entry:
            groups.append(_first(entry["cn"].value))
    return groups


def authenticate_ldap(username: str, password: str) -> dict[str, str] | None:
    """Bind as the bank user and return the CTR session, including mailbox."""
    cleaned = (username or "").strip()
    if not cleaned or not password:
        return None
    bind_dn = _env("CTR_LDAP_BIND_DN")
    bind_password = os.environ.get("CTR_LDAP_BIND_PASSWORD", "")
    user_dn_template = _env("CTR_LDAP_USER_DN_TEMPLATE")
    try:
        profile = None
        user_bind = ""
        if bind_dn:
            searcher = _connect(bind_dn, bind_password)
            if searcher is None:
                log.warning("LDAP service bind failed")
                raise LdapAuthError("LDAP service bind failed.")
            try:
                profile = _read_entry(searcher, cleaned)
            finally:
                searcher.unbind()
            if profile is None:
                return None
            user_bind = profile["dn"]
        elif user_dn_template:
            user_bind = user_dn_template.replace("{username}", cleaned)
        elif "@" in cleaned or "=" in cleaned:
            user_bind = cleaned
        else:
            raise LdapAuthError("Set CTR_LDAP_BIND_DN or CTR_LDAP_USER_DN_TEMPLATE for LDAP login.")

        user_connection = _connect(user_bind, password)
        if user_connection is None:
            return None
        try:
            if profile is None:
                profile = _read_entry(user_connection, cleaned)
        finally:
            user_connection.unbind()
        if profile is None:
            return None
        role = role_from_groups(profile["groups"])
        if not role:
            log.warning("LDAP user has no mapped CTR role")
            return None
        mailbox = profile["mail"] or profile["upn"]
        from ctr_ui.auth import ROLE_LABELS

        return {
            "username": str(profile["username"] or cleaned).lower(),
            "display_name": profile["display_name"] or cleaned,
            "role": role,
            "role_label": ROLE_LABELS.get(role, role.title()),
            "email": mailbox,
            "mail": profile["mail"],
            "upn": profile["upn"],
        }
    except LdapAuthError:
        raise
    except Exception:
        log.warning("LDAP login failed")
        raise LdapAuthError("LDAP login failed.") from None
