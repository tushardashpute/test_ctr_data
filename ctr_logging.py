"""Structured, PII-safe JSON logging shared by every agent (MVP Step 19).

Only allowlisted, identifier-style fields can be logged. Anything else is
dropped and only its *name* is noted. String values and exception messages are
sanitised so that SSN/TIN-like numbers, account-like numbers, emails, phone
numbers, dollar amounts and XML documents cannot reach the log by accident.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

LOG_DIR = Path(__file__).resolve().parent / "logs"

ALLOWED_FIELDS = frozenset(
    {
        "agent_name", "event_name", "batch_id", "correlation_id", "a2a_task_id", "transaction_key",
        "business_date", "ctr_agg_key", "candidate_id", "alert_id", "report_id", "efile_id",
        "rule_id", "rule_version", "document_id", "document_version", "decision", "reason_code",
        "processing_time_ms", "retry_count", "error_code", "status", "stage", "count",
        "total_count", "processed_count", "pending_count", "failed_count", "party_id",
    }
)

IDENTIFIER_FIELDS = frozenset(
    {
        "batch_id", "correlation_id", "a2a_task_id", "transaction_key", "ctr_agg_key",
        "candidate_id", "alert_id", "report_id", "efile_id", "party_id", "document_id",
    }
)

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"<\?xml.*", re.S | re.I), "[XML REDACTED]"),
    (re.compile(r"<([A-Za-z][\w:.-]*)(\s[^>]*)?>.*?</\1\s*>", re.S), "[XML REDACTED]"),
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "[EMAIL]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[TIN]"),
    (re.compile(r"\b\d{2}-\d{7}\b"), "[TIN]"),
    (re.compile(r"\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b"), "[PHONE]"),
    (re.compile(r"\$\s?\d[\d,]*(\.\d+)?"), "[AMOUNT]"),
    (re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key)\s*[=:]\s*\S+"), r"\1=[REDACTED]"),
    (re.compile(r"\b\d{8,}\b"), "[NUMBER]"),
)


def sanitize(text: Any, limit: int = 300) -> str:
    value = str(text)
    for pattern, replacement in _PATTERNS:
        value = pattern.sub(replacement, value)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def sanitize_identifier(text: Any, limit: int = 120) -> str:
    """Keep operational keys intact, including long numeric transaction keys."""
    value = str(text)
    for pattern, replacement in _PATTERNS:
        if pattern.pattern == r"\b\d{8,}\b":
            continue
        value = pattern.sub(replacement, value)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def safe_exception(error: BaseException) -> str:
    """Exception text safe to log or persist: type name plus a sanitised message."""
    return f"{type(error).__name__}: {sanitize(error)}"


def filter_fields(fields: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    kept: dict[str, Any] = {}
    dropped: list[str] = []
    for key, value in fields.items():
        if key not in ALLOWED_FIELDS or isinstance(value, (dict, list, tuple, set, bytes)):
            dropped.append(key)
        elif isinstance(value, (int, float, bool)) or value is None:
            kept[key] = value
        elif key in IDENTIFIER_FIELDS:
            kept[key] = sanitize_identifier(value, limit=120)
        else:
            kept[key] = sanitize(value, limit=120)
    return kept, sorted(dropped)


class JsonFormatter(logging.Formatter):
    def __init__(self, agent_name: str) -> None:
        super().__init__()
        self.agent_name = agent_name

    def format(self, record: logging.LogRecord) -> str:
        fields, dropped = filter_fields(getattr(record, "ctr_fields", {}))
        entry: dict[str, Any] = {
            "log_timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "log_level": record.levelname,
            "agent_name": self.agent_name,
            "event_name": sanitize(record.getMessage(), limit=80),
            **{k: v for k, v in fields.items() if k not in {"agent_name", "event_name"}},
        }
        if dropped:
            entry["dropped_fields"] = dropped
        if record.exc_info and record.exc_info[1] is not None:
            entry["error_code"] = type(record.exc_info[1]).__name__
        return json.dumps(entry, sort_keys=True)


def get_logger(agent_name: str, log_dir: Path | None = None, max_bytes: int = 5_000_000, backups: int = 5) -> logging.Logger:
    """Rotating JSON logger writing to ``logs/<agent>.log``; safe to call repeatedly."""
    logger = logging.getLogger(f"ctr.{agent_name}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    directory = Path(log_dir) if log_dir else LOG_DIR
    target = str((directory / f"{agent_name}.log").resolve())
    if not any(getattr(h, "baseFilename", None) == target for h in logger.handlers):
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(target, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")
        handler.setFormatter(JsonFormatter(agent_name))
        logger.addHandler(handler)
    return logger


def log_event(logger: logging.Logger, event: str, level: int = logging.INFO, **fields: Any) -> None:
    logger.log(level, event, extra={"ctr_fields": fields})
