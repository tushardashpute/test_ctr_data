from ctr_ldap import _user_filter, authenticate_ldap, auth_mode, role_from_groups
from ctr_ui.auth import authenticate


class _FakeConnection:
    def unbind(self) -> None:
        return None


def test_auth_mode_defaults_to_local(monkeypatch):
    monkeypatch.delenv("CTR_AUTH_MODE", raising=False)
    assert auth_mode() == "local"


def test_role_from_groups_uses_the_highest_matching_ctr_group(monkeypatch):
    monkeypatch.setenv("CTR_LDAP_VIEWER_GROUP", "CN=CTR-Viewer,OU=Groups,DC=bank,DC=example")
    monkeypatch.setenv("CTR_LDAP_ANALYST_GROUP", "CTR-Analyst")
    monkeypatch.setenv("CTR_LDAP_ADMIN_GROUP", "CN=CTR-Admin,OU=Groups,DC=bank,DC=example")
    role = role_from_groups(
        [
            "CN=CTR-Viewer,OU=Groups,DC=bank,DC=example",
            "CN=CTR-Analyst,OU=Groups,DC=bank,DC=example",
        ]
    )
    assert role == "analyst"


def test_ldap_filter_escapes_username(monkeypatch):
    monkeypatch.setenv("CTR_LDAP_USER_FILTER", "(sAMAccountName={username})")
    assert _user_filter("analyst*)(uid=*") == r"(sAMAccountName=analyst\2a\29\28uid=\2a)"


def test_ldap_login_returns_mailbox_and_role(monkeypatch):
    monkeypatch.setenv("CTR_AUTH_MODE", "ldap")
    monkeypatch.setenv("CTR_LDAP_BIND_DN", "CN=ctr-ldap,OU=Service,DC=bank,DC=example")
    monkeypatch.setenv("CTR_LDAP_BIND_PASSWORD", "service-secret")
    monkeypatch.setenv("CTR_LDAP_ANALYST_GROUP", "CN=CTR-Analyst,OU=Groups,DC=bank,DC=example")

    def fake_connect(user, password):
        if user.startswith("CN=ctr-ldap") and password == "service-secret":
            return _FakeConnection()
        if user == "CN=Pat Analyst,OU=Users,DC=bank,DC=example" and password == "UserPass1":
            return _FakeConnection()
        return None

    monkeypatch.setattr("ctr_ldap._connect", fake_connect)
    monkeypatch.setattr(
        "ctr_ldap._read_entry",
        lambda connection, username: {
            "dn": "CN=Pat Analyst,OU=Users,DC=bank,DC=example",
            "username": "pat.analyst",
            "display_name": "Pat Analyst",
            "mail": "pat.analyst@bank.example",
            "upn": "pat.analyst@bank.example",
            "groups": ["CN=CTR-Analyst,OU=Groups,DC=bank,DC=example"],
        },
    )
    user = authenticate("pat.analyst", "UserPass1")
    assert user is not None
    assert user["role"] == "analyst"
    assert user["email"] == "pat.analyst@bank.example"
    assert user["upn"] == "pat.analyst@bank.example"
    assert authenticate("pat.analyst", "wrong") is None


def test_ldap_mode_does_not_fall_back_to_local_demo_users(monkeypatch):
    monkeypatch.setenv("CTR_AUTH_MODE", "ldap")
    monkeypatch.setenv("CTR_LDAP_BIND_DN", "CN=ctr-ldap,OU=Service,DC=bank,DC=example")
    monkeypatch.setenv("CTR_LDAP_BIND_PASSWORD", "service-secret")
    monkeypatch.setattr("ctr_ldap._connect", lambda user, password: _FakeConnection() if password == "service-secret" else None)
    monkeypatch.setattr("ctr_ldap._read_entry", lambda connection, username: None)
    assert authenticate("admin", "Admin123!") is None


def test_ldap_then_local_keeps_demo_login(monkeypatch):
    monkeypatch.setenv("CTR_AUTH_MODE", "ldap_then_local")
    monkeypatch.setattr("ctr_ldap.authenticate_ldap", lambda username, password: None)
    user = authenticate("admin", "Admin123!")
    assert user is not None and user["role"] == "admin"


def test_unmapped_ldap_group_is_denied(monkeypatch):
    monkeypatch.setenv("CTR_LDAP_BIND_DN", "CN=ctr-ldap,OU=Service,DC=bank,DC=example")
    monkeypatch.setenv("CTR_LDAP_BIND_PASSWORD", "service-secret")
    monkeypatch.setenv("CTR_LDAP_VIEWER_GROUP", "CN=CTR-Viewer,OU=Groups,DC=bank,DC=example")
    monkeypatch.setattr("ctr_ldap._connect", lambda user, password: _FakeConnection())
    monkeypatch.setattr(
        "ctr_ldap._read_entry",
        lambda connection, username: {
            "dn": "CN=Other User,OU=Users,DC=bank,DC=example",
            "username": "other.user",
            "display_name": "Other User",
            "mail": "other.user@bank.example",
            "upn": "other.user@bank.example",
            "groups": ["CN=Unrelated,OU=Groups,DC=bank,DC=example"],
        },
    )
    assert authenticate_ldap("other.user", "UserPass1") is None
