"""Oracle thick-mode Instant Client lookup. No database required."""
from pathlib import Path

import pytest

import ctr_oracle as o


def test_client_lib_dir_uses_explicit_instant_client_folder(tmp_path, monkeypatch):
    lib = tmp_path / "instantclient_23_26"
    lib.mkdir()
    monkeypatch.setenv("CTR_ORACLE_CLIENT_LIB", str(lib))
    assert Path(o.client_lib_dir()) == lib


def test_client_lib_dir_rejects_a_missing_directory(tmp_path, monkeypatch):
    missing = tmp_path / "missing-instant-client"
    monkeypatch.setenv("CTR_ORACLE_CLIENT_LIB", str(missing))
    with pytest.raises(RuntimeError, match="is not an Instant Client directory"):
        o.client_lib_dir()


def test_enable_thick_mode_requires_instant_client(monkeypatch):
    monkeypatch.setattr(o, "_CLIENT_READY", False)
    monkeypatch.setattr(o, "client_lib_dir", lambda: None)
    with pytest.raises(RuntimeError, match="Oracle thick mode needs Instant Client"):
        o.enable_thick_mode()
