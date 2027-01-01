import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_committed_ddl_matches_generator():
    result = subprocess.run([sys.executable, str(ROOT / "deploy" / "generate_ddl.py"), "--check"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_oracle_scripts_list_created_objects():
    users = (ROOT / "deploy/ddl/oracle/00_create_users_and_grants.sql").read_text()
    ledger = (ROOT / "deploy/ddl/oracle/01_ledger.sql").read_text()
    search = (ROOT / "deploy/ddl/oracle/02_search_index.sql").read_text()
    source = (ROOT / "deploy/ddl/oracle/10_source_tables.sql").read_text()
    assert "user/schema CTR" in users and "user CTR_APP" in users
    assert "Creates these ledger tables:" in ledger
    assert "--   CTR_ALERT" in ledger and "--   UI_USER" in ledger
    assert "--   ALERT_NOTE" in ledger and "--   ALERT_ATTACHMENT" in ledger
    assert "widen_to_clob('ALERT_NOTE', 'NOTE_TEXT')" in ledger
    assert "SEND_STATUS" in ledger and "GRAPH_MESSAGE_ID" in ledger
    assert "--   CTR_SEARCH_INDEX" in search
    assert "--   CORE.PARTY" in source and "--   CORE.TRANSACTIONS" in source


def test_oracle_scripts_portable_and_no_secrets():
    ledger = (ROOT / "deploy/ddl/oracle/01_ledger.sql").read_text()
    search = (ROOT / "deploy/ddl/oracle/02_search_index.sql").read_text()
    users = (ROOT / "deploy/ddl/oracle/00_create_users_and_grants.sql").read_text()
    assert "CREATE OR REPLACE PROCEDURE ctr_ensure_column" in ledger
    assert "create table if not exists agent_health" in ledger.lower()
    assert "CREATE OR REPLACE PROCEDURE ctr_ensure_column" in search
    assert "CREATE USER IF NOT EXISTS CTR" in users
    assert "CREATE PROCEDURE" in users
    for path in (ROOT / "deploy" / "ddl").rglob("*.sql"):
        assert not re.search(r"IDENTIFIED BY \"(?!<)", path.read_text()), path.name
        assert not re.search(r"PASSWORD '(?!<)", path.read_text()), path.name


def test_postgres_scripts_are_rerunnable_with_create_or_replace():
    ledger = (ROOT / "deploy/ddl/postgres/01_ledger.sql").read_text()
    assert "CREATE OR REPLACE FUNCTION ctr.ctr_ensure_column" in ledger
    assert "CREATE TABLE IF NOT EXISTS agent_health" in ledger
    assert "SELECT ctr_ensure_column(" in ledger


def test_every_ledger_table_is_granted():
    ledger = (ROOT / "deploy/ddl/postgres/01_ledger.sql").read_text() + (ROOT / "deploy/ddl/postgres/02_search_index.sql").read_text()
    grants = (ROOT / "deploy/ddl/postgres/03_grants.sql").read_text()
    for table in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", ledger):
        assert f".{table} " in grants, table


def test_source_tables_match_bank_dictionary():
    import ctr_source

    names = {t for _, t in ctr_source.SPEC}
    assert {"PARTY", "PARTY_ACCOUNT_RELATIONS", "PARTY_ADDRESS", "ACCOUNT", "BRANCH", "TRANSACTIONS", "TRANSACTION_TYPE", "TRANSACTION_TYPE_MAPPING"} <= names
    counts = {t: len(c) for (_, t), c in ctr_source.SPEC.items()}
    assert counts["PARTY"] == 24 and counts["ACCOUNT"] == 12 and counts["BRANCH"] == 22
    assert counts["PARTY_ADDRESS"] == 13 and counts["PARTY_ACCOUNT_RELATIONS"] == 4
    assert counts["TRANSACTIONS"] == 39
    assert ctr_source.PROPOSED == set()
    for oracle in (True, False):
        source_sql = ctr_source.ddl(oracle)["10_source_tables.sql"]
        assert "CREATE TABLE IF NOT EXISTS CORE.PARTY" in source_sql


def test_only_ctr_db_talks_to_postgres_directly():
    """Everything else must go through ctr_db so the Oracle backend works (the UI once bypassed it)."""
    allowed = {"ctr_db.py", "ctr_postgres.py"}
    offenders = []
    for path in list(ROOT.glob("*.py")) + list((ROOT / "ctr_ui").glob("*.py")) + list((ROOT / "ctr_a2a").glob("*.py")) + list((ROOT / "ctr_mvp").glob("*.py")):
        if path.name in allowed:
            continue
        if re.search(r"^\s*(from|import)\s+ctr_postgres\b", path.read_text(encoding="utf-8"), re.M):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []
