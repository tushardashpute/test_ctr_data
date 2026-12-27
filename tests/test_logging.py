import json
import logging

import ctr_logging as cl


def _read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_only_allowlisted_identifier_fields_are_logged(tmp_path):
    logger = cl.get_logger("unit_allow", tmp_path)
    cl.log_event(
        logger, "task_finished", batch_id="B1", processing_time_ms=12.5, retry_count=0,
        customer_name="Jane Roe", tin="123-45-6789", account_number="99887766554", amount="12000",
    )
    (entry,) = _read(tmp_path / "unit_allow.log")
    assert entry["batch_id"] == "B1" and entry["processing_time_ms"] == 12.5
    assert entry["agent_name"] == "unit_allow" and entry["event_name"] == "task_finished"
    assert entry["dropped_fields"] == ["account_number", "amount", "customer_name", "tin"]
    raw = (tmp_path / "unit_allow.log").read_text()
    assert "Jane" not in raw and "123-45-6789" not in raw and "99887766554" not in raw


def test_values_of_allowed_fields_are_still_sanitized(tmp_path):
    logger = cl.get_logger("unit_values", tmp_path)
    cl.log_event(logger, "x", reason_code="bad TIN 123-45-6789 for jane@example.com paid $12,500.00")
    raw = (tmp_path / "unit_values.log").read_text()
    for secret in ("123-45-6789", "jane@example.com", "12,500"):
        assert secret not in raw
    assert "[TIN]" in raw and "[EMAIL]" in raw and "[AMOUNT]" in raw


def test_sanitize_covers_pii_shapes_and_xml():
    text = (
        "SSN 123456789 phone 415-555-0100 acct 123456789012 "
        "<Party><PartyName>Jane Roe</PartyName></Party> password=hunter2"
    )
    cleaned = cl.sanitize(text, limit=1000)
    for secret in ("123456789012", "415-555-0100", "Jane Roe", "hunter2", "<Party>"):
        assert secret not in cleaned
    assert "[XML REDACTED]" in cleaned


def test_exception_messages_are_sanitized_and_keep_the_type():
    message = cl.safe_exception(ValueError("TIN 123-45-6789 invalid for 99887766554"))
    assert message.startswith("ValueError:")
    assert "123-45-6789" not in message and "99887766554" not in message


def test_long_messages_are_truncated():
    assert len(cl.sanitize("x" * 5000)) <= 300


def test_logs_rotate_and_loggers_are_not_duplicated(tmp_path):
    logger = cl.get_logger("unit_rotate", tmp_path, max_bytes=400, backups=2)
    assert cl.get_logger("unit_rotate", tmp_path, max_bytes=400, backups=2) is logger
    assert len(logger.handlers) == 1
    for i in range(60):
        cl.log_event(logger, "task_finished", batch_id=f"B{i}", status="OK")
    assert (tmp_path / "unit_rotate.log.1").exists()
    assert not (tmp_path / "unit_rotate.log.3").exists()


def test_logged_exception_records_only_the_error_class(tmp_path):
    logger = cl.get_logger("unit_exc", tmp_path)
    try:
        raise RuntimeError("customer Jane Roe TIN 123-45-6789")
    except RuntimeError:
        logger.log(logging.ERROR, "task_failed", extra={"ctr_fields": {"batch_id": "B"}}, exc_info=True)
    (entry,) = _read(tmp_path / "unit_exc.log")
    assert entry["error_code"] == "RuntimeError"
    assert "Jane" not in json.dumps(entry)


def test_no_fixture_pii_appears_in_any_agent_log():
    """Run after the pipeline tests: scans every real log file for fixture names and TINs."""
    import csv
    from pathlib import Path

    log_dir = cl.LOG_DIR
    logs = list(log_dir.glob("*.log*")) if log_dir.exists() else []
    root = Path(__file__).resolve().parents[1]
    with (root / "data" / "phase1" / "parties.csv").open(newline="", encoding="utf-8-sig") as handle:
        parties = list(csv.DictReader(handle))
    needles = {value for row in parties for key, value in row.items()
               if key in {"legal_name", "tin", "address", "email", "phone"} and len(value or "") >= 6}
    text = "\n".join(path.read_text(encoding="utf-8", errors="ignore") for path in logs)
    leaked = sorted(n for n in needles if n in text)
    assert not leaked, f"PII found in logs: {leaked[:3]}"
