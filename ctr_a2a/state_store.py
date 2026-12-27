"""SQLite processing ledger for idempotent local agent workflows."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class StateStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15, isolation_level="IMMEDIATE")
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=15000")
        return connection

    def initialize(self) -> None:
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_health (
                    agent_name TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    last_heartbeat TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS batch_execution (
                    batch_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    input_count INTEGER NOT NULL DEFAULT 0,
                    successful_count INTEGER NOT NULL DEFAULT 0,
                    failed_count INTEGER NOT NULL DEFAULT 0,
                    pending_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    error_reason TEXT
                );
                CREATE TABLE IF NOT EXISTS batch_checkpoint (
                    batch_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    checkpoint_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (batch_id, stage, checkpoint_key)
                );
                CREATE TABLE IF NOT EXISTS transaction_processing_status (
                    batch_id TEXT NOT NULL,
                    transaction_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_code TEXT,
                    error_reason TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (batch_id, transaction_id)
                );
                CREATE TABLE IF NOT EXISTS ctr_aggregation (
                    batch_id TEXT NOT NULL,
                    aggregation_key TEXT NOT NULL,
                    business_date TEXT NOT NULL,
                    applicable_party_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    cash_in TEXT NOT NULL,
                    cash_out TEXT NOT NULL,
                    transaction_ids_json TEXT NOT NULL,
                    rule_set_version TEXT NOT NULL,
                    error_reason TEXT,
                    PRIMARY KEY (batch_id, aggregation_key)
                );
                CREATE TABLE IF NOT EXISTS ctr_candidate (
                    candidate_id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    aggregation_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (batch_id, aggregation_key)
                );
                CREATE TABLE IF NOT EXISTS ctr_alert (
                    alert_id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    completeness_status TEXT NOT NULL DEFAULT 'COMPLETE',
                    missing_fields_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(candidate_id) REFERENCES ctr_candidate(candidate_id)
                );
                CREATE TABLE IF NOT EXISTS a2a_task (
                    task_id TEXT PRIMARY KEY,
                    agent_name TEXT NOT NULL,
                    batch_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    result_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(agent_name, idempotency_key)
                );
                CREATE TABLE IF NOT EXISTS processing_error (
                    error_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    work_item_id TEXT NOT NULL,
                    error_code TEXT NOT NULL,
                    error_reason TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS efile_batch (
                    batch_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    xml_path TEXT,
                    validation_json TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fincen_submission (
                    batch_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    bsa_id TEXT,
                    file_hash TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(batch_id, case_id)
                );
                """
            )
            a2a_columns = {row["name"] for row in db.execute("PRAGMA table_info(a2a_task)")}
            if "retry_count" not in a2a_columns:
                db.execute("ALTER TABLE a2a_task ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
            alert_columns = {row["name"] for row in db.execute("PRAGMA table_info(ctr_alert)")}
            if "completeness_status" not in alert_columns:
                db.execute("ALTER TABLE ctr_alert ADD COLUMN completeness_status TEXT NOT NULL DEFAULT 'COMPLETE'")
            if "missing_fields_json" not in alert_columns:
                db.execute("ALTER TABLE ctr_alert ADD COLUMN missing_fields_json TEXT NOT NULL DEFAULT '[]'")

    def heartbeat(self, agent_name: str, status: str = "RUNNING", details: dict[str, Any] | None = None) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO agent_health(agent_name,status,last_heartbeat,details_json)
                   VALUES(?,?,?,?) ON CONFLICT(agent_name) DO UPDATE SET
                   status=excluded.status,last_heartbeat=excluded.last_heartbeat,
                   details_json=excluded.details_json""",
                (agent_name, status, utc_now(), json.dumps(details or {}, sort_keys=True)),
            )

    def begin_batch(self, batch_id: str, input_count: int) -> None:
        now = utc_now()
        with self.connect() as db:
            db.execute(
                """INSERT INTO batch_execution(batch_id,status,input_count,created_at,updated_at)
                   VALUES(?,?,?,?,?) ON CONFLICT(batch_id) DO UPDATE SET
                   status='RUNNING',input_count=excluded.input_count,updated_at=excluded.updated_at,
                   error_reason=NULL""",
                (batch_id, "RUNNING", input_count, now, now),
            )

    def set_batch_progress(
        self,
        batch_id: str,
        successful_count: int,
        failed_count: int,
        pending_count: int,
    ) -> None:
        with self.connect() as db:
            db.execute(
                """UPDATE batch_execution SET successful_count=?,failed_count=?,pending_count=?,updated_at=?
                   WHERE batch_id=?""",
                (successful_count, failed_count, pending_count, utc_now(), batch_id),
            )

    def set_batch_status(self, batch_id: str, status: str, error_reason: str | None = None) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE batch_execution SET status=?,error_reason=?,updated_at=? WHERE batch_id=?",
                (status, error_reason, utc_now(), batch_id),
            )

    def set_checkpoint(self, batch_id: str, stage: str, key: str, status: str) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO batch_checkpoint(batch_id,stage,checkpoint_key,status,updated_at)
                   VALUES(?,?,?,?,?) ON CONFLICT(batch_id,stage,checkpoint_key) DO UPDATE SET
                   status=excluded.status,updated_at=excluded.updated_at""",
                (batch_id, stage, key, status, utc_now()),
            )

    def upsert_transaction_status(
        self,
        batch_id: str,
        transaction_id: str,
        status: str,
        error_code: str | None = None,
        error_reason: str | None = None,
    ) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO transaction_processing_status
                   (batch_id,transaction_id,status,error_code,error_reason,updated_at)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(batch_id,transaction_id) DO UPDATE SET
                   status=excluded.status,error_code=excluded.error_code,
                   error_reason=excluded.error_reason,updated_at=excluded.updated_at""",
                (batch_id, transaction_id, status, error_code, error_reason, utc_now()),
            )

    def record_error(self, batch_id: str, stage: str, work_item_id: str, code: str, reason: str) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO processing_error
                   (batch_id,stage,work_item_id,error_code,error_reason,created_at)
                   VALUES(?,?,?,?,?,?)""",
                (batch_id, stage, work_item_id, code, reason, utc_now()),
            )

    def upsert_aggregation(self, row: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO ctr_aggregation
                   (batch_id,aggregation_key,business_date,applicable_party_id,status,cash_in,cash_out,
                    transaction_ids_json,rule_set_version,error_reason)
                   VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(batch_id,aggregation_key) DO UPDATE SET
                   status=excluded.status,cash_in=excluded.cash_in,cash_out=excluded.cash_out,
                   transaction_ids_json=excluded.transaction_ids_json,
                   rule_set_version=excluded.rule_set_version,error_reason=excluded.error_reason""",
                (
                    row["batch_id"], row["aggregation_key"], row["business_date"],
                    row["applicable_party_id"], row["status"], str(row["cash_in"]),
                    str(row["cash_out"]), json.dumps(row["transaction_ids"]),
                    row["rule_set_version"], row.get("error_reason"),
                ),
            )

    def upsert_candidate(self, candidate_id: str, batch_id: str, aggregation_key: str, payload: dict[str, Any]) -> None:
        now = utc_now()
        with self.connect() as db:
            db.execute(
                """INSERT INTO ctr_candidate
                   (candidate_id,batch_id,aggregation_key,status,payload_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?) ON CONFLICT(batch_id,aggregation_key) DO UPDATE SET
                   status=excluded.status,payload_json=excluded.payload_json,updated_at=excluded.updated_at""",
                (candidate_id, batch_id, aggregation_key, "READY", json.dumps(payload, sort_keys=True), now, now),
            )

    def create_alert_once(
        self,
        batch_id: str,
        candidate_id: str,
        alert_id: str,
        status: str = "CREATED",
        completeness_status: str = "COMPLETE",
        missing_fields: list[str] | None = None,
    ) -> bool:
        try:
            with self.connect() as db:
                db.execute(
                          """INSERT INTO ctr_alert
                              (alert_id,batch_id,candidate_id,status,completeness_status,missing_fields_json,created_at)
                              VALUES(?,?,?,?,?,?,?)""",
                          (alert_id, batch_id, candidate_id, status, completeness_status,
                            json.dumps(missing_fields or []), utc_now()),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def list_candidates(
        self,
        batch_id: str,
        statuses: tuple[str, ...] = ("READY", "ALERT_CREATED", "ALERT_FAILED", "MANUAL_REVIEW"),
    ) -> list[sqlite3.Row]:
        placeholders = ",".join("?" for _ in statuses)
        with self.connect() as db:
            return db.execute(
                f"SELECT * FROM ctr_candidate WHERE batch_id=? AND status IN ({placeholders}) ORDER BY candidate_id",
                (batch_id, *statuses),
            ).fetchall()

    def update_candidate_status(self, candidate_id: str, status: str) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE ctr_candidate SET status=?,updated_at=? WHERE candidate_id=?",
                (status, utc_now(), candidate_id),
            )

    def supersede_candidates_not_in(self, batch_id: str, active_aggregation_keys: set[str]) -> int:
        with self.connect() as db:
            if active_aggregation_keys:
                placeholders = ",".join("?" for _ in active_aggregation_keys)
                parameters = (batch_id, *sorted(active_aggregation_keys))
                stale_rows = db.execute(
                    f"SELECT candidate_id FROM ctr_candidate WHERE batch_id=? AND aggregation_key NOT IN ({placeholders})",
                    parameters,
                ).fetchall()
            else:
                stale_rows = db.execute(
                    "SELECT candidate_id FROM ctr_candidate WHERE batch_id=?",
                    (batch_id,),
                ).fetchall()
            candidate_ids = [row["candidate_id"] for row in stale_rows]
            if not candidate_ids:
                return 0
            placeholders = ",".join("?" for _ in candidate_ids)
            db.execute(
                f"UPDATE ctr_candidate SET status='SUPERSEDED',updated_at=? WHERE candidate_id IN ({placeholders})",
                (utc_now(), *candidate_ids),
            )
            db.execute(
                f"UPDATE ctr_alert SET status='SUPERSEDED' WHERE candidate_id IN ({placeholders})",
                candidate_ids,
            )
            return len(candidate_ids)

    def set_alert_status(
        self,
        candidate_id: str,
        status: str,
        completeness_status: str | None = None,
        missing_fields: list[str] | None = None,
    ) -> None:
        with self.connect() as db:
            updates = ["status=?"]
            parameters: list[Any] = [status]
            if completeness_status is not None:
                updates.append("completeness_status=?")
                parameters.append(completeness_status)
            if missing_fields is not None:
                updates.append("missing_fields_json=?")
                parameters.append(json.dumps(missing_fields))
            parameters.append(candidate_id)
            db.execute(f"UPDATE ctr_alert SET {','.join(updates)} WHERE candidate_id=?", parameters)

    def start_a2a_task(self, agent_name: str, batch_id: str, idem_key: str, task_id: str) -> tuple[bool, dict[str, Any] | None]:
        with self.connect() as db:
            existing = db.execute(
                "SELECT status,result_json FROM a2a_task WHERE agent_name=? AND idempotency_key=?",
                (agent_name, idem_key),
            ).fetchone()
            if existing:
                if existing["status"] == "COMPLETED" and existing["result_json"]:
                    return False, json.loads(existing["result_json"])
                if existing["status"] == "RUNNING":
                    return False, {"status": "RUNNING", "batchId": batch_id}
                db.execute(
                    "UPDATE a2a_task SET task_id=?,status='RUNNING',retry_count=retry_count+1,updated_at=? WHERE agent_name=? AND idempotency_key=?",
                    (task_id, utc_now(), agent_name, idem_key),
                )
                return True, None
            db.execute(
                "INSERT INTO a2a_task(task_id,agent_name,batch_id,idempotency_key,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                (task_id, agent_name, batch_id, idem_key, "RUNNING", utc_now(), utc_now()),
            )
            return True, None

    def finish_a2a_task(self, agent_name: str, idem_key: str, result: dict[str, Any], status: str = "COMPLETED") -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE a2a_task SET status=?,result_json=?,updated_at=? WHERE agent_name=? AND idempotency_key=?",
                (status, json.dumps(result, sort_keys=True), utc_now(), agent_name, idem_key),
            )

    def mark_agent_offline(self, agent_name: str) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE agent_health SET status='OFFLINE',last_heartbeat=? WHERE agent_name=?",
                (utc_now(), agent_name),
            )

    def recover_agent_tasks(self, agent_name: str) -> int:
        """Make crashed RUNNING tasks retryable; handlers must be idempotent."""
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE a2a_task SET status='RETRY_PENDING',updated_at=? WHERE agent_name=? AND status='RUNNING'",
                (utc_now(), agent_name),
            )
            return cursor.rowcount

    def snapshot(self, batch_id: str, heartbeat_timeout_seconds: int | None = None) -> dict[str, Any]:
        if heartbeat_timeout_seconds is None:
            heartbeat_timeout_seconds = max(1, int(os.environ.get("CTR_HEARTBEAT_TIMEOUT_SECONDS", "20")))
        with self.connect() as db:
            batch = db.execute("SELECT * FROM batch_execution WHERE batch_id=?", (batch_id,)).fetchone()
            tx = db.execute(
                "SELECT status,COUNT(*) AS n FROM transaction_processing_status WHERE batch_id=? GROUP BY status",
                (batch_id,),
            ).fetchall()
            aggregations = db.execute(
                "SELECT status,COUNT(*) AS n FROM ctr_aggregation WHERE batch_id=? GROUP BY status",
                (batch_id,),
            ).fetchall()
            candidate_count = db.execute("SELECT COUNT(*) FROM ctr_candidate WHERE batch_id=?", (batch_id,)).fetchone()[0]
            alert_count = db.execute("SELECT COUNT(*) FROM ctr_alert WHERE batch_id=?", (batch_id,)).fetchone()[0]
            alert_status_rows = db.execute(
                "SELECT status,completeness_status,COUNT(*) AS n FROM ctr_alert WHERE batch_id=? GROUP BY status,completeness_status",
                (batch_id,),
            ).fetchall()
            agents = db.execute("SELECT * FROM agent_health ORDER BY agent_name").fetchall()
            errors = db.execute("SELECT * FROM processing_error WHERE batch_id=? ORDER BY error_id", (batch_id,)).fetchall()
            checkpoints = db.execute("SELECT * FROM batch_checkpoint WHERE batch_id=? ORDER BY stage,checkpoint_key", (batch_id,)).fetchall()
            tasks = db.execute(
                "SELECT * FROM a2a_task WHERE batch_id=? ORDER BY created_at,agent_name",
                (batch_id,),
            ).fetchall()
            efile = db.execute("SELECT * FROM efile_batch WHERE batch_id=?", (batch_id,)).fetchone()
            submissions = db.execute(
                "SELECT status,COUNT(*) AS n FROM fincen_submission WHERE batch_id=? GROUP BY status",
                (batch_id,),
            ).fetchall()
        now = datetime.now(timezone.utc)
        agent_rows = []
        for row in agents:
            details = dict(row)
            try:
                last_heartbeat = datetime.fromisoformat(details["last_heartbeat"])
                age_seconds = max(0.0, (now - last_heartbeat).total_seconds())
            except ValueError:
                age_seconds = float("inf")
            details["heartbeatAgeSeconds"] = round(age_seconds, 3)
            if age_seconds > heartbeat_timeout_seconds:
                details["status"] = "OFFLINE"
            agent_rows.append(details)
        return {
            "batch": dict(batch) if batch else None,
            "transactionCounts": {row["status"]: row["n"] for row in tx},
            "aggregationCounts": {row["status"]: row["n"] for row in aggregations},
            "candidateCount": candidate_count,
            "alertCount": alert_count,
            "alertCounts": {
                f"{row['status']}:{row['completeness_status']}": row["n"]
                for row in alert_status_rows
            },
            "agents": agent_rows,
            "errors": [dict(row) for row in errors],
            "checkpoints": [dict(row) for row in checkpoints],
            "a2aTasks": [dict(row) for row in tasks],
            "efile": dict(efile) if efile else None,
            "submissionCounts": {row["status"]: row["n"] for row in submissions},
        }
