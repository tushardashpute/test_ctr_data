"""PostgreSQL processing ledger for idempotent local agent workflows."""

from __future__ import annotations

import hashlib
import threading
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ctr_db import UNIQUE_VIOLATIONS, connect
from ctr_mvp.schema import MVP_SCHEMA_SQL

CompatConnection = Any  # backend-specific connection type (PostgreSQL or Oracle)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


BULK_CHUNK = 2000


def _chunks(rows: list[Any], size: int = BULK_CHUNK):
    for start in range(0, len(rows), size):
        yield rows[start:start + size]


def schema_for(path: str | Path | None) -> str:
    if path is None:
        return "public"
    resolved = Path(path)
    if resolved.name in {"ctr_poc.sqlite", "ctr_poc"} and "runtime" in resolved.parts:
        return "public"
    digest = hashlib.sha1(str(resolved.resolve()).encode("utf-8")).hexdigest()[:16]
    return f"t_{digest}"


SCHEMA_SQL = """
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
    error_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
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
CREATE TABLE IF NOT EXISTS regulatory_document (
    document_id TEXT PRIMARY KEY,
    document_type TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    document_version TEXT NOT NULL DEFAULT '',
    sha256_recorded TEXT NOT NULL DEFAULT '',
    sha256_actual TEXT NOT NULL DEFAULT '',
    local_path TEXT NOT NULL,
    status TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS performance_run (
    run_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    configuration TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rule_execution_audit (
    audit_id BIGSERIAL PRIMARY KEY,
    batch_id TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    rule_name TEXT NOT NULL,
    rule_set_version TEXT NOT NULL,
    evaluated_count INTEGER NOT NULL,
    matched_count INTEGER NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    executed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rag_retrieval_audit (
    audit_id BIGSERIAL PRIMARY KEY,
    query_text TEXT NOT NULL,
    purpose TEXT NOT NULL,
    scenario_type TEXT NOT NULL DEFAULT '',
    reused TEXT NOT NULL DEFAULT 'N',
    results_json TEXT NOT NULL,
    retrieved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ui_user (
    username TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    active TEXT NOT NULL DEFAULT 'Y'
);
CREATE TABLE IF NOT EXISTS loaded_customer (
    feed_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    customer_kind TEXT, notes TEXT, industry_code TEXT, occupation_text TEXT,
    given_name TEXT, family_name TEXT, middle_name TEXT, name_suffix TEXT,
    government_id_number TEXT, government_id_kind TEXT, refreshed_on TEXT, tax_id TEXT,
    person_flag TEXT, product_line TEXT, birth_or_formed_on TEXT, email_address TEXT,
    gender_code TEXT, government_id_country TEXT, government_id_region TEXT,
    government_id_other_text TEXT, tax_id_kind TEXT, phone_extension TEXT, phone_number TEXT,
    source_system_id TEXT, source_system_id_kind TEXT, display_name TEXT,
    PRIMARY KEY (feed_id, customer_id)
);
CREATE TABLE IF NOT EXISTS loaded_customer_place (
    feed_id TEXT NOT NULL, customer_id TEXT NOT NULL, place_kind TEXT,
    line_1 TEXT, line_2 TEXT, line_3 TEXT, suite_number TEXT, building_number TEXT,
    city_name TEXT, country_code TEXT, refreshed_on TEXT, region_code TEXT,
    street_text TEXT, postal_code TEXT,
    PRIMARY KEY (feed_id, customer_id)
);
CREATE TABLE IF NOT EXISTS loaded_deposit_account (
    feed_id TEXT NOT NULL, deposit_account_id TEXT NOT NULL, title_given_name TEXT,
    title_family_name TEXT, title_middle_name TEXT, deposit_account_number TEXT,
    primary_customer_id TEXT, refreshed_on TEXT, closed_on TEXT, opened_on TEXT,
    account_notes TEXT, iolta_flag TEXT, payroll_disbursement_flag TEXT,
    currency_code TEXT, account_status TEXT,
    PRIMARY KEY (feed_id, deposit_account_id)
);
CREATE TABLE IF NOT EXISTS loaded_account_holder (
    feed_id TEXT NOT NULL, deposit_account_id TEXT NOT NULL, customer_id TEXT NOT NULL,
    holder_role TEXT NOT NULL, refreshed_on TEXT,
    PRIMARY KEY (feed_id, deposit_account_id, customer_id, holder_role)
);
CREATE TABLE IF NOT EXISTS loaded_branch_office (
    feed_id TEXT NOT NULL, branch_office_id TEXT NOT NULL, notes TEXT, suite_number TEXT,
    branch_code TEXT, branch_tax_id TEXT, office_name TEXT, building_number TEXT, city_name TEXT,
    institution_id TEXT, regulator_code TEXT, region_code TEXT, street_text TEXT, postal_code TEXT,
    alternate_office_name TEXT, institution_kind TEXT, institution_kind_other TEXT,
    institution_id_kind TEXT, institution_identifier TEXT, cash_vault_flag TEXT,
    gaming_kind TEXT, gaming_kind_other TEXT, country_code TEXT,
    PRIMARY KEY (feed_id, branch_office_id)
);
CREATE TABLE IF NOT EXISTS loaded_activity_code (
    feed_id TEXT NOT NULL, activity_code TEXT NOT NULL, activity_label TEXT,
    cash_reportable_flag TEXT, monitor_flag TEXT, activity_flag TEXT,
    PRIMARY KEY (feed_id, activity_code)
);
CREATE TABLE IF NOT EXISTS loaded_activity_code_map (
    feed_id TEXT NOT NULL, source_activity_name TEXT NOT NULL, cash_direction TEXT NOT NULL,
    activity_code TEXT,
    PRIMARY KEY (feed_id, source_activity_name, cash_direction)
);
CREATE TABLE IF NOT EXISTS loaded_cash_activity (
    feed_id TEXT NOT NULL, activity_id TEXT NOT NULL, scenario_id TEXT, activity_date TEXT,
    business_date TEXT, activity_time TEXT, deposit_account_id TEXT, branch_office_id TEXT,
    channel_name TEXT, activity_code TEXT, cash_direction TEXT, activity_amount TEXT,
    cash_amount TEXT, currency_code TEXT, cash_involved_flag TEXT,
    conducting_customer_id TEXT, beneficiary_customer_id TEXT,
    posting_status TEXT, exemption_status TEXT,
    PRIMARY KEY (feed_id, activity_id)
);
CREATE TABLE IF NOT EXISTS teller_customer (
    feed_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    customer_kind TEXT, notes TEXT, industry_code TEXT, occupation_text TEXT,
    given_name TEXT, family_name TEXT, middle_name TEXT, name_suffix TEXT,
    government_id_number TEXT, government_id_kind TEXT, refreshed_on TEXT, tax_id TEXT,
    person_flag TEXT, product_line TEXT, birth_or_formed_on TEXT, email_address TEXT,
    gender_code TEXT, government_id_country TEXT, government_id_region TEXT,
    government_id_other_text TEXT, tax_id_kind TEXT, phone_extension TEXT, phone_number TEXT,
    source_system_id TEXT, source_system_id_kind TEXT, display_name TEXT, ingested_at TEXT,
    PRIMARY KEY (feed_id, customer_id)
);
CREATE TABLE IF NOT EXISTS teller_customer_place (
    feed_id TEXT NOT NULL, customer_id TEXT NOT NULL, place_kind TEXT,
    line_1 TEXT, line_2 TEXT, line_3 TEXT, suite_number TEXT, building_number TEXT,
    city_name TEXT, country_code TEXT, refreshed_on TEXT, region_code TEXT,
    street_text TEXT, postal_code TEXT, ingested_at TEXT,
    PRIMARY KEY (feed_id, customer_id)
);
CREATE TABLE IF NOT EXISTS teller_deposit_account (
    feed_id TEXT NOT NULL, deposit_account_id TEXT NOT NULL, title_given_name TEXT,
    title_family_name TEXT, title_middle_name TEXT, deposit_account_number TEXT,
    primary_customer_id TEXT, refreshed_on TEXT, closed_on TEXT, opened_on TEXT,
    account_notes TEXT, iolta_flag TEXT, payroll_disbursement_flag TEXT,
    currency_code TEXT, account_status TEXT, ingested_at TEXT,
    PRIMARY KEY (feed_id, deposit_account_id)
);
CREATE TABLE IF NOT EXISTS teller_account_holder (
    feed_id TEXT NOT NULL, deposit_account_id TEXT NOT NULL, customer_id TEXT NOT NULL,
    holder_role TEXT NOT NULL, refreshed_on TEXT, ingested_at TEXT,
    PRIMARY KEY (feed_id, deposit_account_id, customer_id, holder_role)
);
CREATE TABLE IF NOT EXISTS teller_branch_office (
    feed_id TEXT NOT NULL, branch_office_id TEXT NOT NULL, notes TEXT, suite_number TEXT,
    branch_code TEXT, branch_tax_id TEXT, office_name TEXT, building_number TEXT, city_name TEXT,
    institution_id TEXT, regulator_code TEXT, region_code TEXT, street_text TEXT, postal_code TEXT,
    alternate_office_name TEXT, institution_kind TEXT, institution_kind_other TEXT,
    institution_id_kind TEXT, institution_identifier TEXT, cash_vault_flag TEXT,
    gaming_kind TEXT, gaming_kind_other TEXT, country_code TEXT, ingested_at TEXT,
    PRIMARY KEY (feed_id, branch_office_id)
);
CREATE TABLE IF NOT EXISTS teller_activity_code (
    feed_id TEXT NOT NULL, activity_code TEXT NOT NULL, activity_label TEXT,
    cash_reportable_flag TEXT, monitor_flag TEXT, activity_flag TEXT, ingested_at TEXT,
    PRIMARY KEY (feed_id, activity_code)
);
CREATE TABLE IF NOT EXISTS teller_activity_code_map (
    feed_id TEXT NOT NULL, source_activity_name TEXT NOT NULL, cash_direction TEXT NOT NULL,
    activity_code TEXT, ingested_at TEXT,
    PRIMARY KEY (feed_id, source_activity_name, cash_direction)
);
CREATE TABLE IF NOT EXISTS teller_cash_activity (
    feed_id TEXT NOT NULL, activity_id TEXT NOT NULL, scenario_id TEXT, activity_date TEXT,
    business_date TEXT, activity_time TEXT, deposit_account_id TEXT, branch_office_id TEXT,
    channel_name TEXT, activity_code TEXT, cash_direction TEXT, activity_amount TEXT,
    cash_amount TEXT, currency_code TEXT, cash_involved_flag TEXT,
    conducting_customer_id TEXT, beneficiary_customer_id TEXT,
    posting_status TEXT, exemption_status TEXT, ingested_at TEXT,
    PRIMARY KEY (feed_id, activity_id)
);
CREATE TABLE IF NOT EXISTS filing_packet (
    alert_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    business_date TEXT,
    subject_customer_id TEXT,
    cash_in_total TEXT,
    cash_out_total TEXT,
    filing_status TEXT,
    completeness_status TEXT,
    bsa_id TEXT,
    xml_path TEXT,
    efile_status TEXT,
    ack_path TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS filing_involved_customer (
    alert_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    involvement_role TEXT NOT NULL,
    cash_in_total TEXT,
    cash_out_total TEXT,
    given_name TEXT,
    family_name TEXT,
    tax_id TEXT,
    birth_or_formed_on TEXT,
    occupation_text TEXT,
    email_address TEXT,
    phone_number TEXT,
    PRIMARY KEY (alert_id, customer_id, involvement_role)
);
CREATE TABLE IF NOT EXISTS filing_packet_account (
    alert_id TEXT NOT NULL,
    deposit_account_id TEXT NOT NULL,
    deposit_account_number TEXT,
    opened_on TEXT,
    iolta_flag TEXT,
    PRIMARY KEY (alert_id, deposit_account_id)
);
CREATE TABLE IF NOT EXISTS filing_packet_branch (
    alert_id TEXT NOT NULL,
    branch_office_id TEXT NOT NULL,
    branch_tax_id TEXT,
    institution_identifier TEXT,
    regulator_code TEXT,
    PRIMARY KEY (alert_id, branch_office_id)
);
CREATE TABLE IF NOT EXISTS filing_cash_total (
    alert_id TEXT NOT NULL,
    instrument_kind TEXT NOT NULL,
    cash_in_total TEXT,
    cash_out_total TEXT,
    PRIMARY KEY (alert_id, instrument_kind)
);
CREATE TABLE IF NOT EXISTS filing_activity_role (
    alert_id TEXT NOT NULL,
    activity_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    involvement_role TEXT NOT NULL,
    PRIMARY KEY (alert_id, activity_id, customer_id, involvement_role)
);
CREATE TABLE IF NOT EXISTS filing_other_name (
    alert_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    other_name TEXT NOT NULL,
    name_kind TEXT NOT NULL,
    PRIMARY KEY (alert_id, customer_id, other_name, name_kind)
);
""" + MVP_SCHEMA_SQL


_INITIALIZED: set[tuple] = set()
_INIT_LOCK = threading.Lock()


class StateStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.schema = schema_for(self.path)
        key = (
            os.environ.get("CTR_DB_BACKEND"), os.environ.get("CTR_DATABASE_URL"), os.environ.get("CTR_ORACLE_DSN"),
            os.environ.get("CTR_DB_SCHEMA"), self.schema,
        )
        # Tables only need creating/migrating once per process and database; the UI builds hundreds of StateStore
        # objects per page view and each used to repeat the migration queries (about 40% of a queue load).
        with _INIT_LOCK:
            if key in _INITIALIZED:
                return
            self.initialize()
            _INITIALIZED.add(key)

    def connect(self) -> CompatConnection:
        return connect(self.schema)

    def initialize(self) -> None:
        from ctr_db import auto_ddl

        with self.connect() as db:
            if not auto_ddl():
                # A DBA created the tables from deploy/ddl/. The app only checks they are there.
                self._verify_tables(db)
                self._verify_workpaper_columns(db)
                return
            self._migrate_legacy_tables(db)
            db.executescript(SCHEMA_SQL)
            self._ensure_filing_columns(db)
            self._ensure_workpaper_columns(db)

    def _verify_tables(self, db: CompatConnection) -> None:
        import re

        expected = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", SCHEMA_SQL))
        present = {
            row["table_name"].lower()
            for row in db.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema=?", (db.schema,)
            ).fetchall()
        }
        missing = sorted(expected - present)
        if missing:
            raise RuntimeError(
                "CTR_DB_AUTO_DDL is off but these tables are missing: " + ", ".join(missing)
                + ". Run the scripts in deploy/ddl/ as the schema owner."
            )

    def _migrate_legacy_tables(self, db: CompatConnection) -> None:
        tables = {
            row["table_name"]
            for row in db.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema=?",
                (db.schema,),
            ).fetchall()
        }
        for legacy in (
            "src_cash_transaction",
            "src_transaction_type",
            "src_party_account_relation",
            "src_account",
            "src_party_address",
            "src_party",
            "src_branch",
            "ctr_cash_transaction",
            "ctr_transaction_type",
            "ctr_party_account_relation",
            "ctr_account",
            "ctr_party_address",
            "ctr_party",
            "ctr_branch",
            "ctr_record_account",
            "ctr_record_branch",
            "ctr_instrument",
            "ctr_trx_person_assignment",
            "ctr_person_aka",
            "ctr_person_dba",
            "ctr_person",
            "ctr_record",
            "teller_cash_transaction",
            "teller_party_account_relation",
            "teller_account",
            "teller_party_address",
            "teller_party",
            "teller_branch",
            "teller_transaction_type",
        ):
            if legacy in tables:
                db.execute(f"DROP TABLE IF EXISTS {legacy}")

    def _ensure_filing_columns(self, db: CompatConnection) -> None:
        columns = {
            row["column_name"]
            for row in db.execute(
                """SELECT column_name FROM information_schema.columns
                   WHERE table_schema=? AND table_name='filing_packet'""",
                (db.schema,),
            ).fetchall()
        }
        if not columns:
            return
        for column in ("xml_path", "efile_status", "ack_path"):
            if column not in columns:
                db.execute(f"ALTER TABLE filing_packet ADD COLUMN {column} TEXT")

    def _workpaper_columns(self, db: CompatConnection) -> set[str]:
        return {
            row["column_name"]
            for row in db.execute(
                """SELECT column_name FROM information_schema.columns
                   WHERE table_schema=? AND table_name='alert_rfi_message'""",
                (db.schema,),
            ).fetchall()
        }

    def _ensure_workpaper_columns(self, db: CompatConnection) -> None:
        columns = self._workpaper_columns(db)
        if not columns:
            return
        for column in (
            "send_status",
            "graph_message_id",
            "internet_message_id",
            "send_error",
            "rfi_name",
            "cc_address",
            "bcc_address",
            "template_name",
            "attach_pdf",
        ):
            if column not in columns:
                db.execute(f"ALTER TABLE alert_rfi_message ADD COLUMN {column} TEXT")

    def _verify_workpaper_columns(self, db: CompatConnection) -> None:
        columns = self._workpaper_columns(db)
        missing = [
            column
            for column in (
                "send_status",
                "graph_message_id",
                "internet_message_id",
                "send_error",
                "rfi_name",
                "cc_address",
                "bcc_address",
                "template_name",
                "attach_pdf",
            )
            if column not in columns
        ]
        if missing:
            raise RuntimeError(
                "CTR_DB_AUTO_DDL is off but alert_rfi_message is missing: "
                + ", ".join(missing)
                + ". Re-run deploy/ddl/<backend>/01_ledger.sql as the schema owner."
            )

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
        self.set_checkpoints([(batch_id, stage, key, status)])

    def set_checkpoints(self, rows: list[tuple[str, str, str, str]]) -> None:
        if not rows:
            return
        now = utc_now()
        sql = """INSERT INTO batch_checkpoint(batch_id,stage,checkpoint_key,status,updated_at)
                   VALUES(?,?,?,?,?) ON CONFLICT(batch_id,stage,checkpoint_key) DO UPDATE SET
                   status=excluded.status,updated_at=excluded.updated_at"""
        with self.connect() as db:
            for chunk in _chunks(rows):
                db.executemany(sql, [(*row, now) for row in chunk])

    def upsert_transaction_status(
        self,
        batch_id: str,
        transaction_id: str,
        status: str,
        error_code: str | None = None,
        error_reason: str | None = None,
    ) -> None:
        self.upsert_transaction_statuses(batch_id, [(transaction_id, status, error_code, error_reason)])

    def upsert_transaction_statuses(
        self,
        batch_id: str,
        rows: list[tuple[str, str, str | None, str | None]],
    ) -> None:
        if not rows:
            return
        now = utc_now()
        sql = """INSERT INTO transaction_processing_status
                   (batch_id,transaction_id,status,error_code,error_reason,updated_at)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(batch_id,transaction_id) DO UPDATE SET
                   status=excluded.status,error_code=excluded.error_code,
                   error_reason=excluded.error_reason,updated_at=excluded.updated_at"""
        with self.connect() as db:
            for chunk in _chunks(rows):
                db.executemany(sql, [(batch_id, tx_id, status, error_code, error_reason, now) for tx_id, status, error_code, error_reason in chunk])

    def record_error(self, batch_id: str, stage: str, work_item_id: str, code: str, reason: str) -> None:
        self.record_errors([(batch_id, stage, work_item_id, code, reason)])

    def record_errors(self, rows: list[tuple[str, str, str, str, str]]) -> None:
        if not rows:
            return
        now = utc_now()
        sql = """INSERT INTO processing_error
                   (batch_id,stage,work_item_id,error_code,error_reason,created_at)
                   VALUES(?,?,?,?,?,?)"""
        with self.connect() as db:
            for chunk in _chunks(rows):
                db.executemany(sql, [(*row, now) for row in chunk])

    def upsert_aggregation(self, row: dict[str, Any]) -> None:
        self.upsert_aggregations([row])

    def upsert_aggregations(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        sql = """INSERT INTO ctr_aggregation
                   (batch_id,aggregation_key,business_date,applicable_party_id,status,cash_in,cash_out,
                    transaction_ids_json,rule_set_version,error_reason)
                   VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(batch_id,aggregation_key) DO UPDATE SET
                   status=excluded.status,cash_in=excluded.cash_in,cash_out=excluded.cash_out,
                   transaction_ids_json=excluded.transaction_ids_json,
                   rule_set_version=excluded.rule_set_version,error_reason=excluded.error_reason"""
        params = [
            (
                row["batch_id"], row["aggregation_key"], row["business_date"],
                row["applicable_party_id"], row["status"], str(row["cash_in"]),
                str(row["cash_out"]), json.dumps(row["transaction_ids"]),
                row["rule_set_version"], row.get("error_reason"),
            )
            for row in rows
        ]
        with self.connect() as db:
            for chunk in _chunks(params):
                db.executemany(sql, chunk)

    def upsert_candidate(self, candidate_id: str, batch_id: str, aggregation_key: str, payload: dict[str, Any]) -> None:
        self.upsert_candidates([(candidate_id, batch_id, aggregation_key, payload)])

    def upsert_candidates(self, rows: list[tuple[str, str, str, dict[str, Any]]]) -> None:
        if not rows:
            return
        now = utc_now()
        sql = """INSERT INTO ctr_candidate
                   (candidate_id,batch_id,aggregation_key,status,payload_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?) ON CONFLICT(batch_id,aggregation_key) DO UPDATE SET
                   status=CASE WHEN ctr_candidate.status='SUPERSEDED' THEN 'READY' ELSE ctr_candidate.status END,
                   payload_json=excluded.payload_json,updated_at=excluded.updated_at"""
        params = [
            (candidate_id, batch_id, aggregation_key, "READY", json.dumps(payload, sort_keys=True), now, now)
            for candidate_id, batch_id, aggregation_key, payload in rows
        ]
        with self.connect() as db:
            for chunk in _chunks(params):
                db.executemany(sql, chunk)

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
        except UNIQUE_VIOLATIONS:
            return False

    def list_candidates(
        self,
        batch_id: str,
        statuses: tuple[str, ...] = ("READY", "ALERT_CREATED", "ALERT_FAILED", "MANUAL_REVIEW"),
    ) -> list[Any]:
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

    def supersede_aggregations_not_in(self, batch_id: str, current_aggregation_keys: set[str]) -> int:
        """Mark aggregation rows left over from an earlier run of this batch as SUPERSEDED.

        A reprocess recomputes every aggregation. Rows whose key was not
        produced again would otherwise keep a stale CANDIDATE or
        NOT_REPORTABLE status and be counted as current work.
        """
        with self.connect() as db:
            if current_aggregation_keys:
                placeholders = ",".join("?" for _ in current_aggregation_keys)
                cursor = db.execute(
                    f"""UPDATE ctr_aggregation SET status='SUPERSEDED'
                        WHERE batch_id=? AND status<>'SUPERSEDED' AND aggregation_key NOT IN ({placeholders})""",
                    (batch_id, *sorted(current_aggregation_keys)),
                )
            else:
                cursor = db.execute(
                    "UPDATE ctr_aggregation SET status='SUPERSEDED' WHERE batch_id=? AND status<>'SUPERSEDED'",
                    (batch_id,),
                )
            return cursor.rowcount or 0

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
