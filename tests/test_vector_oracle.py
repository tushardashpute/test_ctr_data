import pytest

import ctr_vector_oracle as vo


class FakeCursor:
    def __init__(self, log, rows=()):
        self.log, self.rows = log, rows

    def execute(self, sql, **params):
        self.log.append((sql.split()[0], params))

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class FakeConn:
    def __init__(self, rows=()):
        self.log, self.rows, self.commits, self.rollbacks = [], rows, 0, 0

    def cursor(self):
        return FakeCursor(self.log, self.rows)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def embed(texts):
    return [[0.1] * vo.DIMENSIONS for _ in texts]


def test_not_configured_without_dsn():
    assert vo.connection_settings({}) is None
    with pytest.raises(RuntimeError):
        vo.connection_settings({"CTR_ORACLE_DSN": "h:1521/FREEPDB1"})


def test_ingest_replaces_document_and_commits():
    conn = FakeConn()
    chunks = [{"id": "a-1", "documentId": "A", "text": "x"}, {"id": "a-2", "documentId": "A", "text": "y"}]
    assert vo.OracleVectorStore(conn, embed).ingest(chunks) == 2
    assert [verb for verb, _ in conn.log] == ["DELETE", "INSERT", "INSERT"] and conn.commits == 1


def test_wrong_dimension_rolls_back():
    conn = FakeConn()
    with pytest.raises(ValueError):
        vo.OracleVectorStore(conn, lambda t: [[0.1] * 3 for _ in t]).ingest([{"id": "a", "documentId": "A", "text": "x"}])
    assert conn.rollbacks == 1 and conn.commits == 0


def test_search_formats_citation():
    row = ("c1", "D", "31 CFR 1010.313", "eCFR", "u", "§ 1010.313(b)", "text body", 0.12)
    out = vo.OracleVectorStore(FakeConn([row]), embed).search("q")
    assert out[0]["citation"].endswith("§ 1010.313(b)") and out[0]["distance"] == 0.12
