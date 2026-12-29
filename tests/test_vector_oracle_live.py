"""Runs only when CTR_ORACLE_DSN is set (a real Oracle 23ai+). Skipped everywhere else."""
import os

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("CTR_ORACLE_DSN"), reason="no Oracle configured")


def test_ingest_and_search_roundtrip():
    import ctr_vector_oracle as vo

    store = vo.OracleVectorStore.from_env()
    cursor = store.connection.cursor()
    try:
        cursor.execute(vo.DDL)
    except Exception:  # table already exists
        pass
    count = vo.ingest_from_keyword_index(store)
    assert count > 0
    hits = store.search("multiple currency transactions by or on behalf of one person in a business day", 3)
    assert hits and any("1010.313" in h["citation"] for h in hits)
