import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_committed_ddl_matches_generator():
    result = subprocess.run([sys.executable, str(ROOT / "deploy" / "generate_ddl.py"), "--check"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_oracle_scripts_portable_and_no_secrets():
    for path in (ROOT / "deploy" / "ddl" / "oracle").glob("0[1-4]*.sql"):
        body = "\n".join(l for l in path.read_text().splitlines() if not l.startswith("--"))
        assert "IF NOT EXISTS" not in body.upper(), path.name
    for path in (ROOT / "deploy" / "ddl").rglob("*.sql"):
        assert not re.search(r"IDENTIFIED BY \"(?!<)", path.read_text()), path.name
        assert not re.search(r"PASSWORD '(?!<)", path.read_text()), path.name


def test_every_ledger_table_is_granted():
    ledger = (ROOT / "deploy/ddl/postgres/01_ledger.sql").read_text() + (ROOT / "deploy/ddl/postgres/02_search_index.sql").read_text()
    grants = (ROOT / "deploy/ddl/postgres/03_grants.sql").read_text()
    for table in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", ledger):
        assert f".{table} " in grants, table
