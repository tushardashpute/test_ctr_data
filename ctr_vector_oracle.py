"""Oracle Database 23ai/26ai vector store for the CTR RAG chunks (optional backend, off by default).

Reuses the section-level chunks already built by ``ctr_rag`` (so citations like "§ 1010.313(b)" and document
hashes carry over) and stores them with a 384-dim MiniLM embedding in a VECTOR column. Retrieval uses exact
COSINE distance. Nothing here runs unless ``CTR_ORACLE_DSN`` is set; the keyword index remains the fallback.

Connection settings come from the environment only:
  CTR_ORACLE_DSN (e.g. host:1521/FREEPDB1), CTR_ORACLE_USER, CTR_ORACLE_PASSWORD
Use a dedicated least-privilege schema user (CREATE SESSION, CREATE TABLE, quota) - never SYSTEM/SYS.

This module has been tested with a fake cursor only. It has not been run against a live Oracle instance.
"""

from __future__ import annotations

import array
import os
from typing import Any, Callable, Mapping, Sequence

EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DIMENSIONS = 384

DDL = f"""
CREATE TABLE FINCEN_DOCUMENT_VECTORS (
    ID            NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    CHUNK_ID      VARCHAR2(200) NOT NULL,
    DOCUMENT_ID   VARCHAR2(200) NOT NULL,
    TITLE         VARCHAR2(500),
    VERSION       VARCHAR2(200),
    SOURCE_URL    VARCHAR2(1000),
    LOCATOR       VARCHAR2(200),
    DOCUMENT_HASH VARCHAR2(64),
    CHUNK_TEXT    CLOB NOT NULL,
    EMBEDDING     VECTOR({DIMENSIONS}, FLOAT32) NOT NULL,
    CREATED_AT    TIMESTAMP DEFAULT SYSTIMESTAMP,
    CONSTRAINT UQ_FINCEN_CHUNK UNIQUE (CHUNK_ID)
)"""

INSERT = """INSERT INTO FINCEN_DOCUMENT_VECTORS
    (CHUNK_ID, DOCUMENT_ID, TITLE, VERSION, SOURCE_URL, LOCATOR, DOCUMENT_HASH, CHUNK_TEXT, EMBEDDING)
    VALUES (:chunk_id, :document_id, :title, :version, :source_url, :locator, :document_hash, :chunk_text, :embedding)"""

SEARCH = """SELECT CHUNK_ID, DOCUMENT_ID, TITLE, VERSION, SOURCE_URL, LOCATOR, CHUNK_TEXT,
       VECTOR_DISTANCE(EMBEDDING, :query_vector, COSINE) AS DISTANCE
  FROM FINCEN_DOCUMENT_VECTORS
 ORDER BY DISTANCE
 FETCH FIRST :top_k ROWS ONLY"""

Embedder = Callable[[Sequence[str]], Sequence[Sequence[float]]]


def connection_settings(env: Mapping[str, str] | None = None) -> dict[str, str] | None:
    env = env if env is not None else os.environ
    if not env.get("CTR_ORACLE_DSN"):
        return None
    missing = [k for k in ("CTR_ORACLE_USER", "CTR_ORACLE_PASSWORD") if not env.get(k)]
    if missing:
        raise RuntimeError("Missing Oracle settings: " + ", ".join(missing))
    return {"dsn": env["CTR_ORACLE_DSN"], "user": env["CTR_ORACLE_USER"], "password": env["CTR_ORACLE_PASSWORD"]}


def default_embedder() -> Embedder:
    from sentence_transformers import SentenceTransformer  # optional dependency

    model = SentenceTransformer(EMBEDDING_MODEL)
    return lambda texts: model.encode(list(texts), normalize_embeddings=True, batch_size=32)


def _vector(values: Sequence[float]) -> array.array:
    if len(values) != DIMENSIONS:
        raise ValueError(f"Embedding has {len(values)} values; expected {DIMENSIONS}")
    return array.array("f", [float(v) for v in values])


class OracleVectorStore:
    def __init__(self, connection: Any, embedder: Embedder) -> None:
        self.connection = connection
        self.embedder = embedder

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "OracleVectorStore | None":
        settings = connection_settings(env)
        if settings is None:
            return None
        import oracledb  # optional dependency

        return cls(oracledb.connect(**settings), default_embedder())

    def ingest(self, chunks: Sequence[dict[str, Any]]) -> int:
        """Replace stored chunks for the documents in ``chunks``. Idempotent per document id."""
        embeddings = self.embedder([c["text"] for c in chunks])
        cursor = self.connection.cursor()
        try:
            for document_id in sorted({c.get("documentId", "") for c in chunks}):
                cursor.execute("DELETE FROM FINCEN_DOCUMENT_VECTORS WHERE DOCUMENT_ID = :d", d=document_id)
            for chunk, vector in zip(chunks, embeddings):
                cursor.execute(
                    INSERT, chunk_id=chunk["id"], document_id=chunk.get("documentId", ""), title=chunk.get("title", ""),
                    version=chunk.get("version", ""), source_url=chunk.get("sourceUrl", ""),
                    locator=chunk.get("locator", ""), document_hash=chunk.get("documentHash", ""),
                    chunk_text=chunk["text"], embedding=_vector(vector),
                )
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise
        finally:
            cursor.close()
        return len(chunks)

    def search(self, question: str, top_k: int = 3) -> list[dict[str, Any]]:
        vector = _vector(self.embedder([question])[0])
        cursor = self.connection.cursor()
        try:
            cursor.execute(SEARCH, query_vector=vector, top_k=int(top_k))
            rows = cursor.fetchall()
        finally:
            cursor.close()
        results = []
        for chunk_id, document_id, title, version, url, locator, text, distance in rows:
            body = text.read() if hasattr(text, "read") else text
            results.append({
                "chunkId": chunk_id, "documentId": document_id, "sourceUrl": url, "locator": locator,
                "citation": f"{title} ({version}), {locator}", "excerpt": body[:500], "distance": float(distance),
            })
        return results


def ingest_from_keyword_index(store: OracleVectorStore) -> int:
    """Copy the chunks that ctr_rag already built (with citations and hashes) into Oracle."""
    import ctr_rag

    return store.ingest(ctr_rag.load_index()["chunks"])
