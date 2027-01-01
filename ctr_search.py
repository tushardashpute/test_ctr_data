"""Full-text search index for CTR alerts.

Every alert is written to ``ctr_search_index`` when it is created, and the UI queries that index instead of
scanning rows in Python. The index uses PostgreSQL full-text search (tsvector + GIN) because the ledger already
runs on PostgreSQL, so there is no extra service to operate. ``SearchBackend`` is the seam: an Elasticsearch or
OpenSearch backend can implement the same ``index_alert`` / ``search`` pair without changing callers.

Only synthetic identifiers, dates, amounts and statuses are indexed. Names, TINs and addresses are not.
"""

from __future__ import annotations

import json

from ctr_db import auto_ddl, is_oracle
import re
from typing import Any, Iterable, Protocol

_NON_ALNUM = re.compile(r"[^0-9a-z]+")
INDEX_SQL = """
CREATE TABLE IF NOT EXISTS ctr_search_index (
    alert_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    business_date TEXT NOT NULL DEFAULT '',
    party_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    doc TEXT NOT NULL,
    tsv tsvector NOT NULL
);
CREATE INDEX IF NOT EXISTS ctr_search_index_tsv ON ctr_search_index USING GIN (tsv);
CREATE INDEX IF NOT EXISTS ctr_search_index_date ON ctr_search_index (business_date);
"""


ORACLE_INDEX_SQL = """
CREATE TABLE IF NOT EXISTS ctr_search_index (
    alert_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    business_date TEXT,
    party_id TEXT,
    status TEXT,
    doc TEXT
)
"""

_READY_SCHEMAS: set[str] = set()


class SearchBackend(Protocol):
    def index_alert(self, alert: dict[str, Any]) -> None: ...
    def search(self, query: str, limit: int = 50000) -> list[str]: ...


def normalize(text: str) -> str:
    """Lower-case and split identifiers such as ALERT-AB12 into tokens so partial IDs match."""
    return _NON_ALNUM.sub(" ", str(text).lower()).strip()


_DATE_KEYS = frozenset({
    "businessdate", "transactiondate", "adjustmentdate", "createdat", "updatedat",
    "lastupdatedate", "creationdate", "itemdate", "caseid",
})
_DATE_QUERY = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b20\d{6}\b")


def without_dates(text: str) -> str:
    """Drop calendar dates from a global-search query. Date filtering stays on the Business date control."""
    return " ".join(_DATE_QUERY.sub(" ", str(text)).split())


def _flatten(value: Any) -> Iterable[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).replace("_", "").lower() in _DATE_KEYS:
                continue
            yield from _flatten(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _flatten(item)
    elif value is not None:
        yield str(value)


def build_document(alert_id: str, batch_id: str, payload: dict[str, Any], status: str, missing_fields: list[str]) -> str:
    parts = [alert_id, batch_id, status, *missing_fields, *_flatten(payload)]
    return normalize(" ".join(parts))


class PostgresSearchIndex:
    def __init__(self, store: Any) -> None:
        self.store = store
        if auto_ddl() and store.schema not in _READY_SCHEMAS:
            with store.connect() as db:
                db.executescript(ORACLE_INDEX_SQL if is_oracle() else INDEX_SQL)
            _READY_SCHEMAS.add(store.schema)

    def index_alert(self, alert: dict[str, Any]) -> None:
        self.index_alerts([alert])

    def index_alerts(self, alerts: list[dict[str, Any]]) -> None:
        if not alerts:
            return
        with self.store.connect() as db:
            for alert in alerts:
                payload = alert.get("payload") or {}
                doc = build_document(
                    alert["alertId"], alert["batchId"], payload, alert.get("status", ""), alert.get("missingFields") or []
                )
                if is_oracle():
                    db.execute(
                        """INSERT INTO ctr_search_index (alert_id,batch_id,business_date,party_id,status,doc)
                           VALUES (?,?,?,?,?,?)
                           ON CONFLICT (alert_id) DO UPDATE SET status=excluded.status, doc=excluded.doc,
                             business_date=excluded.business_date, party_id=excluded.party_id""",
                        (alert["alertId"], alert["batchId"], payload.get("businessDate", ""),
                         payload.get("applicablePartyId", ""), alert.get("status", ""), doc),
                    )
                else:
                    db.execute(
                        """INSERT INTO ctr_search_index (alert_id,batch_id,business_date,party_id,status,doc,tsv)
                           VALUES (?,?,?,?,?,?,to_tsvector('simple', ?))
                           ON CONFLICT (alert_id) DO UPDATE SET status=excluded.status, doc=excluded.doc,
                             business_date=excluded.business_date, party_id=excluded.party_id, tsv=excluded.tsv""",
                        (alert["alertId"], alert["batchId"], payload.get("businessDate", ""),
                         payload.get("applicablePartyId", ""), alert.get("status", ""), doc, doc),
                    )

    def search(self, query: str, limit: int = 50000) -> list[str]:
        """Return matching alert ids, best match first. Every word is a prefix match and all words must match."""
        terms = normalize(without_dates(query)).split()
        if not terms:
            return []
        if is_oracle():
            # Words are matched as substrings of the normalised document; all words must be present.
            clause = " AND ".join("doc LIKE ?" for _ in terms)
            with self.store.connect() as db:
                rows = db.execute(
                    f"SELECT alert_id FROM ctr_search_index WHERE {clause} ORDER BY alert_id FETCH FIRST {int(limit)} ROWS ONLY",
                    [f"%{term}%" for term in terms],
                ).fetchall()
            return [row["alert_id"] for row in rows]
        tsquery = " & ".join(f"{term}:*" for term in terms)
        with self.store.connect() as db:
            rows = db.execute(
                """SELECT alert_id FROM ctr_search_index WHERE tsv @@ to_tsquery('simple', ?)
                   ORDER BY ts_rank(tsv, to_tsquery('simple', ?)) DESC, alert_id LIMIT ?""",
                (tsquery, tsquery, limit),
            ).fetchall()
        return [row["alert_id"] for row in rows]

    def count(self) -> int:
        with self.store.connect() as db:
            return db.execute("SELECT COUNT(*) AS n FROM ctr_search_index").fetchone()["n"]

    def reindex_all(self) -> int:
        """Rebuild the index from the ledger (used for alerts created before the index existed)."""
        with self.store.connect() as db:
            rows = db.execute(
                """SELECT a.alert_id, a.batch_id, a.status, a.missing_fields_json, c.payload_json
                   FROM ctr_alert a JOIN ctr_candidate c ON c.candidate_id = a.candidate_id"""
            ).fetchall()
            for row in rows:
                alert = {
                    "alertId": row["alert_id"], "batchId": row["batch_id"], "status": row["status"],
                    "missingFields": json.loads(row["missing_fields_json"] or "[]"),
                    "payload": json.loads(row["payload_json"]),
                }
                payload = alert["payload"]
                doc = build_document(
                    alert["alertId"], alert["batchId"], payload, alert.get("status", ""), alert.get("missingFields") or []
                )
                if is_oracle():
                    db.execute(
                        """INSERT INTO ctr_search_index (alert_id,batch_id,business_date,party_id,status,doc)
                           VALUES (?,?,?,?,?,?)
                           ON CONFLICT (alert_id) DO UPDATE SET status=excluded.status, doc=excluded.doc,
                             business_date=excluded.business_date, party_id=excluded.party_id""",
                        (alert["alertId"], alert["batchId"], payload.get("businessDate", ""),
                         payload.get("applicablePartyId", ""), alert.get("status", ""), doc),
                    )
                else:
                    db.execute(
                        """INSERT INTO ctr_search_index (alert_id,batch_id,business_date,party_id,status,doc,tsv)
                           VALUES (?,?,?,?,?,?,to_tsvector('simple', ?))
                           ON CONFLICT (alert_id) DO UPDATE SET status=excluded.status, doc=excluded.doc,
                             business_date=excluded.business_date, party_id=excluded.party_id, tsv=excluded.tsv""",
                        (alert["alertId"], alert["batchId"], payload.get("businessDate", ""),
                         payload.get("applicablePartyId", ""), alert.get("status", ""), doc, doc),
                    )
        return len(rows)


if __name__ == "__main__":
    from ctr_a2a.state_store import StateStore
    from ctr_ui.data_access import find_ledger

    index = PostgresSearchIndex(StateStore(find_ledger()))
    print(f"Indexed {index.reindex_all()} alerts; index now holds {index.count()}.")
