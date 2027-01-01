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
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("ctr_ldap")

ROLE_RANK = {"viewer": 1, "filer": 2, "analyst": 3, "admin": 4}
AUTH_MODES = {"local", "ldap", "ldap_then_local"}
DEFAULT_ATTRIBUTES = ("mail", "displayName", "userPrincipalName", "sAMAccountName", "cn", "memberOf")


def _env_any(*names: str, default: str = "") -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return default


def _flag_any(*names: str, default: bool = False) -> bool:
    raw = _env_any(*names)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes"}


@dataclass
class LdapConfig:
    host: str = ""
    port: int = 636
    use_ssl: bool = True
    bind_user: str = ""
    bind_password: str = ""
    search_base: str = ""
    user_subtree: bool = True
    role_base: str = ""
    role_subtree: bool = True
    ca_file: str = ""
    timeout: int = 10
    attributes: list[str] = field(default_factory=lambda: list(DEFAULT_ATTRIBUTES))

    @property
    def url(self) -> str:
        explicit = _env_any("CTR_LDAP_URL")
        if explicit:
            return explicit
        if not self.host:
            return ""
        scheme = "ldaps" if self.use_ssl else "ldap"
        return f"{scheme}://{self.host}:{self.port}"


def ldap_config() -> LdapConfig:
    url = _env_any("CTR_LDAP_URL")
    host = _env_any("CTR_LDAP_HOST", "LDAP_HOST")
    port_raw = _env_any("CTR_LDAP_PORT", "LDAP_PORT")
    use_ssl = _flag_any("CTR_LDAP_USE_SSL", "USE_SSL", default=True)
    if url:
        if url.lower().startswith("ldaps://"):
            use_ssl = True
        elif url.lower().startswith("ldap://"):
            use_ssl = _flag_any("CTR_LDAP_USE_SSL", "USE_SSL", default=False)
        if _env_any("CTR_LDAP_USE_SSL", "USE_SSL"):
            use_ssl = _flag_any("CTR_LDAP_USE_SSL", "USE_SSL", default=use_ssl)
        if not host:
            host = url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
        if not port_raw and ":" in url.split("://", 1)[-1].split("/", 1)[0]:
            port_raw = url.split("://", 1)[-1].split("/", 1)[0].rsplit(":", 1)[-1]
    try:
        port = int(port_raw or ("636" if use_ssl else "389"))
    except ValueError:
        port = 636 if use_ssl else 389
    try:
        timeout = max(1, int(_env_any("CTR_LDAP_TIMEOUT_SECONDS", "TIMEOUT_SECONDS", default="10")))
    except ValueError:
        timeout = 10
    attributes = [
        item.strip()
        for item in _env_any("CTR_LDAP_ATTRIBUTES", default=",".join(DEFAULT_ATTRIBUTES)).split(",")
        if item.strip()
    ]
    return LdapConfig(
        host=host,
        port=port,
        use_ssl=use_ssl,
        bind_user=_env_any("CTR_LDAP_BIND_DN", "BIND_USER"),
        bind_password=os.environ.get("CTR_LDAP_BIND_PASSWORD") or os.environ.get("BIND_PASSWORD") or "",
        search_base=_env_any("CTR_LDAP_BASE_DN", "SEARCH_BASE"),
        user_subtree=_flag_any("CTR_LDAP_USER_SUBTREE", "USER_SUBTREE", default=True),
        role_base=_env_any("CTR_LDAP_ROLE_BASE", "ROLE_BASE"),
        role_subtree=_flag_any("CTR_LDAP_ROLE_SUBTREE", "ROLE_SUBTREE", default=True),
        ca_file=_env_any("CTR_LDAP_CA_CERT", "CA_FILE"),
        timeout=timeout,
        attributes=attributes or list(DEFAULT_ATTRIBUTES),
    )


def ldap_directory_configured() -> bool:
    config = ldap_config()
    return bool(config.url and config.search_base and config.bind_user)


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
    return ldap_config().timeout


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

    config = ldap_config()
    url = config.url
    if not url:
        raise LdapAuthError("CTR_LDAP_URL or LDAP_HOST is required when LDAP login is enabled.")
    use_ssl = url.lower().startswith("ldaps://") or config.use_ssl
    tls = None
    if use_ssl or _env("CTR_LDAP_START_TLS").lower() in {"1", "true", "yes"}:
        tls = Tls(
            validate=ssl.CERT_REQUIRED if _env("CTR_LDAP_TLS_VERIFY", "true").lower() not in {"0", "false", "no"} else ssl.CERT_NONE,
            ca_certs_file=config.ca_file or None,
        )
    return Server(url, use_ssl=use_ssl, get_info=ALL, tls=tls, connect_timeout=config.timeout)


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
    config = ldap_config()
    base_dn = config.search_base
    if not base_dn:
        raise LdapAuthError("CTR_LDAP_BASE_DN or SEARCH_BASE is required when LDAP login is enabled.")
    attributes = list(
        dict.fromkeys(
            [
                _env("CTR_LDAP_MAIL_ATTR", "mail"),
                _env("CTR_LDAP_UPN_ATTR", "userPrincipalName"),
                _env("CTR_LDAP_NAME_ATTR", "displayName"),
                _env("CTR_LDAP_GROUP_ATTR", "memberOf"),
                *config.attributes,
            ]
        )
    )
    from ldap3 import LEVEL, SUBTREE

    connection.search(
        base_dn,
        _user_filter(username),
        search_scope=SUBTREE if config.user_subtree else LEVEL,
        attributes=attributes,
    )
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
    config = ldap_config()
    base_dn = config.role_base or config.search_base
    nested_filter = f"(member:1.2.840.113556.1.4.1941:={_escape_filter(user_dn)})"
    from ldap3 import LEVEL, SUBTREE

    connection.search(
        base_dn,
        nested_filter,
        search_scope=SUBTREE if config.role_subtree else LEVEL,
        attributes=["distinguishedName", "cn"],
    )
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
    config = ldap_config()
    bind_dn = config.bind_user
    bind_password = config.bind_password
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
            raise LdapAuthError("Set CTR_LDAP_BIND_DN, BIND_USER, or CTR_LDAP_USER_DN_TEMPLATE for LDAP login.")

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


def _person_label(person: dict[str, str]) -> str:
    name = person.get("display_name") or person.get("username") or person.get("mail") or ""
    mail = person.get("mail") or ""
    if name and mail and name.lower() != mail.lower():
        return f"{name} <{mail}>"
    return mail or name


def _person_record(*, display_name: str, mail: str, username: str = "", source: str) -> dict[str, str] | None:
    address = (mail or "").strip()
    if "@" not in address:
        return None
    record = {
        "display_name": (display_name or username or address).strip(),
        "mail": address,
        "username": (username or address.split("@", 1)[0]).strip(),
        "source": source,
    }
    record["label"] = _person_label(record)
    return record


def _local_people() -> list[dict[str, str]]:
    from ctr_ui.auth import DEMO_USERS

    people: list[dict[str, str]] = []
    for row in DEMO_USERS:
        record = _person_record(
            display_name=str(row.get("display_name") or ""),
            mail=str(row.get("email") or ""),
            username=str(row.get("username") or ""),
            source="local",
        )
        if record:
            people.append(record)
    return people


def _matches_query(person: dict[str, str], query: str) -> bool:
    needle = query.strip().lower()
    if not needle:
        return True
    haystack = " ".join(
        str(person.get(key) or "") for key in ("display_name", "mail", "username", "label")
    ).lower()
    return needle in haystack


def search_local_people(query: str = "", extra: list[dict[str, str]] | None = None, limit: int = 12) -> list[dict[str, str]]:
    seen: set[str] = set()
    matches: list[dict[str, str]] = []
    for person in [*(extra or []), *_local_people()]:
        mail = str(person.get("mail") or "").strip().lower()
        if not mail or mail in seen or not _matches_query(person, query):
            continue
        seen.add(mail)
        labeled = dict(person)
        labeled.setdefault("label", _person_label(labeled))
        matches.append(labeled)
        if len(matches) >= limit:
            break
    return matches


def _ldap_people_filter(query: str) -> str:
    cleaned = _escape_filter(query.strip())
    mail_attr = _env("CTR_LDAP_MAIL_ATTR", "mail")
    name_attr = _env("CTR_LDAP_NAME_ATTR", "displayName")
    upn_attr = _env("CTR_LDAP_UPN_ATTR", "userPrincipalName")
    return (
        "(&(objectClass=user)(|"
        f"({mail_attr}=*{cleaned}*)"
        f"({name_attr}=*{cleaned}*)"
        f"({upn_attr}=*{cleaned}*)"
        f"(sAMAccountName=*{cleaned}*)"
        f"(cn=*{cleaned}*)"
        "))"
    )


def search_ldap_people(query: str, limit: int = 12) -> list[dict[str, str]]:
    if not ldap_directory_configured() or len(query.strip()) < 2:
        return []
    config = ldap_config()
    connection = None
    try:
        connection = _connect(config.bind_user, config.bind_password)
        if connection is None:
            raise LdapAuthError("LDAP directory search could not bind.")
        from ldap3 import LEVEL, SUBTREE

        attributes = list(
            dict.fromkeys(
                [
                    _env("CTR_LDAP_MAIL_ATTR", "mail"),
                    _env("CTR_LDAP_UPN_ATTR", "userPrincipalName"),
                    _env("CTR_LDAP_NAME_ATTR", "displayName"),
                    "cn",
                    "sAMAccountName",
                    *config.attributes,
                ]
            )
        )
        connection.search(
            config.search_base,
            _ldap_people_filter(query),
            search_scope=SUBTREE if config.user_subtree else LEVEL,
            attributes=attributes,
            size_limit=limit,
        )
        people: list[dict[str, str]] = []
        seen: set[str] = set()
        for entry in connection.entries:
            mail_attr = _env("CTR_LDAP_MAIL_ATTR", "mail")
            upn_attr = _env("CTR_LDAP_UPN_ATTR", "userPrincipalName")
            name_attr = _env("CTR_LDAP_NAME_ATTR", "displayName")
            mail = _first(entry[mail_attr].value if mail_attr in entry else None) or _first(
                entry[upn_attr].value if upn_attr in entry else None
            )
            record = _person_record(
                display_name=_first(entry[name_attr].value if name_attr in entry else None)
                or _first(entry["cn"].value if "cn" in entry else None),
                mail=mail,
                username=_first(entry["sAMAccountName"].value if "sAMAccountName" in entry else None)
                or (mail.split("@", 1)[0] if mail else ""),
                source="ldap",
            )
            if not record or record["mail"].lower() in seen:
                continue
            seen.add(record["mail"].lower())
            people.append(record)
            if len(people) >= limit:
                break
        return people
    except LdapAuthError:
        raise
    except Exception:
        log.warning("LDAP people search failed")
        raise LdapAuthError("LDAP people search failed.") from None
    finally:
        if connection is not None:
            connection.unbind()


def search_rfi_people(query: str = "", extra: list[dict[str, str]] | None = None, limit: int = 12) -> list[dict[str, str]]:
    local = search_local_people(query, extra=extra, limit=limit)
    if not ldap_directory_configured():
        return local
    remote = search_ldap_people(query, limit=limit)
    merged = []
    seen: set[str] = set()
    for person in [*remote, *local]:
        mail = str(person.get("mail") or "").strip().lower()
        if not mail or mail in seen:
            continue
        seen.add(mail)
        merged.append(person)
        if len(merged) >= limit:
            break
    return merged
