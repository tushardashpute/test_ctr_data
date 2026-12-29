"""Runs only when CTR_ORACLE_DSN is set (a real Oracle 23ai+). Skipped everywhere else.

If the MiniLM model cannot be downloaded (no access to huggingface.co), a hashed bag-of-words embedder is used
so the Oracle side (table, VECTOR column, VECTOR_DISTANCE search) is still verified. That fallback checks the
database path only, not semantic retrieval quality.
"""
import hashlib
import math
import os
import re

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("CTR_ORACLE_DSN"), reason="no Oracle configured")


def _hash_embedder(texts):
    out = []
    for text in texts:
        vec = [0.0] * 384
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % 384] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        out.append([v / norm for v in vec])
    return out


def _store():
    import oracledb

    import ctr_vector_oracle as vo

    settings = vo.connection_settings()
    try:
        embedder = vo.default_embedder()
        model = "minilm"
    except Exception:  # model not reachable offline
        embedder, model = _hash_embedder, "hash-fallback"
    return vo.OracleVectorStore(oracledb.connect(**settings), embedder), model


def test_ingest_and_search_roundtrip():
    import ctr_vector_oracle as vo

    store, model = _store()
    cursor = store.connection.cursor()
    cursor.execute("BEGIN EXECUTE IMMEDIATE 'DROP TABLE FINCEN_DOCUMENT_VECTORS PURGE'; EXCEPTION WHEN OTHERS THEN NULL; END;")
    cursor.execute(vo.DDL)
    count = vo.ingest_from_keyword_index(store)
    assert count > 300
    hits = store.search("multiple currency transactions by or on behalf of one person in a business day", 5)
    print("embedder:", model, [h["citation"][-30:] for h in hits])
    assert hits and all(0 <= h["distance"] <= 2 for h in hits)
    if model == "minilm":
        assert any("1010.313" in h["citation"] for h in hits)
