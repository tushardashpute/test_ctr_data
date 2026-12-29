"""Audit trails for rule execution and regulatory retrieval (MVP spec output tables).

``rule_execution_audit``: one row per rule per batch with what was evaluated and what matched, so a
reviewer can see which rule produced which outcome. ``rag_retrieval_audit``: every regulatory lookup
(question, purpose, returned chunks with scores and citations). Neither stores customer names, TINs or
addresses; questions are generic regulatory text.
"""

from __future__ import annotations

import json
from typing import Any

from ctr_a2a.state_store import utc_now



def record_rule_execution(
    store: Any, batch_id: str, rule_id: str, rule_name: str, rule_set_version: str,
    evaluated: int, matched: int, detail: dict[str, Any] | None = None,
) -> None:
    with store.connect() as db:
        db.execute(
            """INSERT INTO rule_execution_audit
               (batch_id,rule_id,rule_name,rule_set_version,evaluated_count,matched_count,detail_json,executed_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (batch_id, rule_id, rule_name, rule_set_version, int(evaluated), int(matched),
             json.dumps(detail or {}, sort_keys=True), utc_now()),
        )


def record_retrieval(
    store: Any, query: str, purpose: str, results: list[dict[str, Any]], scenario_type: str = "", reused: bool = False,
) -> None:
    kept = [
        {"chunkId": r.get("chunkId"), "documentId": r.get("documentId"), "citation": r.get("citation"), "score": r.get("score")}
        for r in results
    ]
    with store.connect() as db:
        db.execute(
            """INSERT INTO rag_retrieval_audit(query_text,purpose,scenario_type,reused,results_json,retrieved_at)
               VALUES(?,?,?,?,?,?)""",
            (query, purpose, scenario_type, "Y" if reused else "N", json.dumps(kept), utc_now()),
        )


def rule_executions(store: Any, batch_id: str) -> list[dict[str, Any]]:
    with store.connect() as db:
        return [dict(r) for r in db.execute(
            "SELECT * FROM rule_execution_audit WHERE batch_id=? ORDER BY rule_id, audit_id", (batch_id,)).fetchall()]
