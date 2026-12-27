from ctr_ui.auth import authenticate, can_access, ensure_auth_store, hash_password, list_users, verify_password


def test_password_hash_is_not_plaintext() -> None:
    salt, digest = hash_password("Admin123!")
    assert digest != "Admin123!"
    assert verify_password("Admin123!", salt, digest)
    assert not verify_password("wrong", salt, digest)


def test_demo_users_authenticate_with_roles() -> None:
    ensure_auth_store()
    admin = authenticate("admin", "Admin123!")
    analyst = authenticate("analyst", "Analyst123!")
    assert admin is not None and admin["role"] == "admin"
    assert analyst is not None and analyst["role"] == "analyst"
    assert authenticate("admin", "bad-password") is None
    assert authenticate("missing", "Admin123!") is None


def test_role_permissions_limit_ui_areas() -> None:
    assert can_access("viewer", "alerts")
    assert not can_access("viewer", "validation")
    assert not can_access("viewer", "efile")
    assert can_access("analyst", "validation")
    assert can_access("analyst", "edit")
    assert not can_access("analyst", "efile")
    assert not can_access("viewer", "edit")
    assert not can_access("filer", "edit")
    assert can_access("admin", "edit")
    assert can_access("filer", "efile")
    assert can_access("filer", "ack")
    assert not can_access("filer", "users")
    assert can_access("admin", "users")
    users = {row["Username"]: row["Role"] for row in list_users()}
    assert users["viewer"] == "Viewer"
    assert users["admin"] == "Admin"
