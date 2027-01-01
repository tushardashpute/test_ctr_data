from ctr_ldap import (
    _user_filter,
    authenticate_ldap,
    auth_mode,
    ldap_config,
    role_from_groups,
    search_ldap_people,
    search_local_people,
    search_rfi_people,
)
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


def test_ldap_config_accepts_host_port_and_search_aliases(monkeypatch):
    monkeypatch.delenv("CTR_LDAP_URL", raising=False)
    monkeypatch.delenv("CTR_LDAP_BASE_DN", raising=False)
    monkeypatch.delenv("CTR_LDAP_BIND_DN", raising=False)
    monkeypatch.delenv("CTR_LDAP_BIND_PASSWORD", raising=False)
    monkeypatch.setenv("LDAP_HOST", "ldap.bank.example")
    monkeypatch.setenv("LDAP_PORT", "636")
    monkeypatch.setenv("USE_SSL", "true")
    monkeypatch.setenv("BIND_USER", "CN=ctr-ldap,OU=Service,DC=bank,DC=example")
    monkeypatch.setenv("BIND_PASSWORD", "service-secret")
    monkeypatch.setenv("SEARCH_BASE", "DC=bank,DC=example")
    monkeypatch.setenv("USER_SUBTREE", "true")
    monkeypatch.setenv("ROLE_BASE", "OU=Groups,DC=bank,DC=example")
    monkeypatch.setenv("ROLE_SUBTREE", "true")
    monkeypatch.setenv("CA_FILE", "C:/certs/bank-ca.pem")
    monkeypatch.setenv("TIMEOUT_SECONDS", "15")
    config = ldap_config()
    assert config.url == "ldaps://ldap.bank.example:636"
    assert config.search_base == "DC=bank,DC=example"
    assert config.bind_user.startswith("CN=ctr-ldap")
    assert config.bind_password == "service-secret"
    assert config.user_subtree is True
    assert config.role_base == "OU=Groups,DC=bank,DC=example"
    assert config.ca_file.endswith("bank-ca.pem")
    assert config.timeout == 15


def test_local_directory_search_finds_demo_users_and_party_emails():
    matches = search_local_people("analyst")
    assert any(item["mail"] == "analyst@synthetic.test" for item in matches)
    party = search_rfi_people(
        "p03a",
        extra=[{"display_name": "Party 03A", "mail": "p03a@synthetic.test", "username": "p03a"}],
    )
    assert party[0]["mail"] == "p03a@synthetic.test"


class _LdapAttr:
    def __init__(self, value):
        self.value = value


class _LdapEntry:
    def __init__(self, **values):
        self._values = values

    def __contains__(self, key):
        return key in self._values

    def __getitem__(self, key):
        return _LdapAttr(self._values[key])


class _SearchConnection:
    def __init__(self):
        self.entries = []
        self.search_kwargs = {}

    def search(self, base, filt, **kwargs):
        self.search_kwargs = {"base": base, "filter": filt, **kwargs}
        self.entries = [
            _LdapEntry(
                mail="pat.analyst@bank.example",
                displayName="Pat Analyst",
                userPrincipalName="pat.analyst@bank.example",
                cn="Pat Analyst",
                sAMAccountName="pat.analyst",
            )
        ]

    def unbind(self) -> None:
        return None


def test_ldap_people_search_uses_directory_matches(monkeypatch):
    monkeypatch.setenv("CTR_LDAP_URL", "ldaps://ldap.bank.example:636")
    monkeypatch.setenv("CTR_LDAP_BASE_DN", "DC=bank,DC=example")
    monkeypatch.setenv("CTR_LDAP_BIND_DN", "CN=ctr-ldap,OU=Service,DC=bank,DC=example")
    monkeypatch.setenv("CTR_LDAP_BIND_PASSWORD", "service-secret")
    connection = _SearchConnection()
    monkeypatch.setattr("ctr_ldap._connect", lambda user, password: connection)
    matches = search_ldap_people("pat")
    assert matches[0]["mail"] == "pat.analyst@bank.example"
    assert matches[0]["label"] == "Pat Analyst <pat.analyst@bank.example>"
    assert connection.search_kwargs["base"] == "DC=bank,DC=example"
    assert "pat" in connection.search_kwargs["filter"]
