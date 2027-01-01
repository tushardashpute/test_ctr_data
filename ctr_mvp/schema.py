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
CREATE TABLE IF NOT EXISTS ops_alert (
    alert_id TEXT PRIMARY KEY,
    alert_kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    batch_id TEXT,
    business_date TEXT,
    party_id TEXT,
    filing_status TEXT NOT NULL,
    completeness_status TEXT NOT NULL DEFAULT 'COMPLETE',
    missing_fields_json TEXT NOT NULL DEFAULT '[]',
    cash_amount TEXT,
    instrument_kind TEXT,
    tin TEXT,
    exemption_type TEXT,
    bsa_id TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    legal_hold TEXT NOT NULL DEFAULT 'N',
    legal_hold_until TEXT,
    candidate_for_purge TEXT NOT NULL DEFAULT 'N',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (alert_kind, source_id)
);
CREATE TABLE IF NOT EXISTS related_tin_group (
    group_id TEXT NOT NULL,
    tin TEXT NOT NULL,
    tin_type TEXT NOT NULL,
    party_name TEXT,
    end_date TEXT,
    notes TEXT,
    PRIMARY KEY (group_id, tin, tin_type)
);
CREATE TABLE IF NOT EXISTS alert_note (
    note_id TEXT PRIMARY KEY,
    alert_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    note_text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS alert_note_alert_ix ON alert_note (alert_id);
CREATE TABLE IF NOT EXISTS alert_attachment (
    attachment_id TEXT PRIMARY KEY,
    alert_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    file_name TEXT NOT NULL,
    content_type TEXT NOT NULL,
    byte_size TEXT NOT NULL,
    storage_path TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS alert_attachment_alert_ix ON alert_attachment (alert_id);
CREATE TABLE IF NOT EXISTS alert_rfi_message (
    message_id TEXT PRIMARY KEY,
    alert_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    in_reply_to_message_id TEXT,
    direction TEXT NOT NULL,
    from_address TEXT NOT NULL,
    to_address TEXT NOT NULL,
    subject TEXT NOT NULL,
    body_text TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    send_status TEXT,
    graph_message_id TEXT,
    internet_message_id TEXT,
    send_error TEXT,
    rfi_name TEXT,
    cc_address TEXT,
    bcc_address TEXT,
    template_name TEXT,
    attach_pdf TEXT
);
CREATE INDEX IF NOT EXISTS alert_rfi_alert_ix ON alert_rfi_message (alert_id);
CREATE TABLE IF NOT EXISTS amount_adjustment (
    adjustment_id TEXT PRIMARY KEY,
    transaction_id TEXT NOT NULL,
    original_amount TEXT NOT NULL,
    adjusted_amount TEXT NOT NULL,
    adjustment_date TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orphan_adjustment (
    orphan_id TEXT PRIMARY KEY,
    transaction_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS consolidation_link (
    consolidated_alert_id TEXT NOT NULL,
    source_alert_id TEXT NOT NULL,
    consolidation_kind TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (consolidated_alert_id, source_alert_id)
);
CREATE TABLE IF NOT EXISTS solution_setting (
    setting_key TEXT PRIMARY KEY,
    setting_value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS filing_job (
    job_id TEXT PRIMARY KEY,
    form_kind TEXT NOT NULL,
    job_status TEXT NOT NULL,
    scheduled_for TEXT,
    started_at TEXT,
    finished_at TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS ingested_form (
    ingest_id TEXT PRIMARY KEY,
    form_kind TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    validation_status TEXT NOT NULL,
    alert_id TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
"""
