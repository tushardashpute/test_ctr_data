"""Original MVP tables. These are not copies of screenshot CTR filing tables."""

MVP_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS audit_event (
    event_id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    work_type TEXT NOT NULL,
    work_id TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS exemption_designation (
    designation_id TEXT PRIMARY KEY,
    party_id TEXT NOT NULL,
    exemption_type TEXT NOT NULL,
    effective_date TEXT,
    expiry_date TEXT,
    status TEXT NOT NULL,
    exempt_person_name TEXT,
    tin TEXT,
    tin_type TEXT,
    address TEXT,
    city TEXT,
    state TEXT,
    zip TEXT,
    country TEXT,
    validation_status TEXT NOT NULL,
    validation_issues_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exemption_outcome (
    outcome_id TEXT PRIMARY KEY,
    business_date TEXT NOT NULL,
    party_id TEXT NOT NULL,
    transaction_id TEXT,
    outcome TEXT NOT NULL,
    reason TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mil_record (
    mil_id TEXT PRIMARY KEY,
    business_date TEXT NOT NULL,
    purchaser_party_id TEXT NOT NULL,
    transaction_id TEXT NOT NULL UNIQUE,
    instrument_kind TEXT NOT NULL,
    cash_amount TEXT NOT NULL,
    account_id TEXT,
    branch_id TEXT,
    status TEXT NOT NULL,
    retention_until TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS doep_filing (
    doep_id TEXT PRIMARY KEY,
    designation_id TEXT NOT NULL,
    party_id TEXT NOT NULL,
    filing_status TEXT NOT NULL,
    validation_status TEXT NOT NULL,
    validation_issues_json TEXT NOT NULL DEFAULT '[]',
    xml_path TEXT,
    ack_path TEXT,
    bsa_id TEXT,
    retention_until TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work_item (
    work_id TEXT PRIMARY KEY,
    work_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    business_date TEXT,
    party_id TEXT,
    status TEXT NOT NULL,
    assigned_to TEXT,
    review_status TEXT NOT NULL DEFAULT 'OPEN',
    qa_selected TEXT NOT NULL DEFAULT 'N',
    qa_result TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (work_type, source_id)
);
CREATE TABLE IF NOT EXISTS amendment_record (
    amendment_id TEXT PRIMARY KEY,
    alert_id TEXT NOT NULL,
    prior_bsa_id TEXT,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    xml_path TEXT,
    ack_path TEXT,
    bsa_id TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS retention_record (
    retention_id TEXT PRIMARY KEY,
    record_kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    business_date TEXT,
    retention_until TEXT NOT NULL,
    purged TEXT NOT NULL DEFAULT 'N',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS coverage_snapshot (
    snapshot_id TEXT PRIMARY KEY,
    generated_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS filing_queue (
    queue_id TEXT PRIMARY KEY,
    alert_id TEXT NOT NULL,
    queue_status TEXT NOT NULL,
    xml_path TEXT,
    ack_path TEXT,
    bsa_id TEXT,
    updated_at TEXT NOT NULL
);
"""
