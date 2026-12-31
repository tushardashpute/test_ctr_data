"""ctr_permcheck lists the same ledger tables the DDL scripts create."""
import re
from pathlib import Path

import ctr_permcheck


def test_permcheck_covers_every_ledger_table():
    ddl = (Path(__file__).parent.parent / "deploy" / "ddl" / "postgres").glob("0[12]_*.sql")
    created = {name for f in ddl for name in re.findall(r"CREATE TABLE IF NOT EXISTS\s+(\w+)", f.read_text())}
    assert created and set(ctr_permcheck.ledger_tables()) == created

