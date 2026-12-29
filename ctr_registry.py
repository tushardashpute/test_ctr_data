"""Regulatory document registry and rule-to-source traceability (MVP Steps 3, 5 and 10).

The registry reads ``rag-documents/MANIFEST.md`` and checks each listed file
on disk: present, and SHA-256 equal to the recorded hash. Nothing here
downloads, generates, or substitutes a regulatory document. A source that is
not on file is reported as such, so a rule that cites it is shown as not
verifiable instead of being silently treated as sourced.
"""

from __future__ import annotations

import csv
import hashlib
import re
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parent
RAG_ROOT = PROJECT_DIR / "rag-documents"
MANIFEST = RAG_ROOT / "MANIFEST.md"
TRACE_CSV = PROJECT_DIR / "reports" / "regulatory_traceability.csv"

ON_FILE, MISSING, HASH_MISMATCH = "VERIFIED", "NOT_ON_FILE", "HASH_MISMATCH"

_ROW = re.compile(r"^\|\s*`(?P<path>[^`]+)`\s*\|(?P<source>[^|]*)\|(?P<version>[^|]*)\|(?P<sha>[^|]*)\|(?P<status>[^|]*)\|\s*$")


def _classify(path: str) -> str:
    if path.startswith("regulations/"):
        return "OFFICIAL_REGULATION"
    if path.startswith("bank-policies/"):
        return "BANK_POLICY_SYNTHETIC"
    if path.startswith("approved-cases/"):
        return "APPROVED_CASE_SYNTHETIC"
    if path.endswith(".xsd"):
        return "OFFICIAL_SCHEMA"
    return "OFFICIAL_GUIDANCE"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_documents(manifest: Path = MANIFEST, root: Path = RAG_ROOT) -> list[dict[str, Any]]:
    """One row per manifest entry with an independently recomputed hash."""
    rows: list[dict[str, Any]] = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        match = _ROW.match(line)
        if not match:
            continue
        rel = match["path"].strip()
        recorded = match["sha"].strip().strip("`")
        target = (root / rel).resolve()
        actual = sha256_of(target) if target.is_file() else ""
        if not target.is_file():
            status = MISSING
        elif recorded and recorded != actual:
            status = HASH_MISMATCH
        elif not recorded:
            status = MISSING  # file exists but the manifest records no hash/intake
        else:
            status = ON_FILE
        rows.append(
            {
                "documentId": rel.replace("../", "").replace("/", "-").rsplit(".", 1)[0].upper(),
                "path": rel,
                "documentType": _classify(rel.replace("../", "")),
                "source": match["source"].strip(),
                "version": match["version"].strip(),
                "recordedSha256": recorded,
                "actualSha256": actual,
                "manifestStatus": match["status"].strip(),
                "status": status,
            }
        )
    return rows


# Internal application rule identifiers (not official FinCEN numbers). Each
# entry names where the logic lives and the source it is meant to implement.
# "implemented" is the honest state of the code today.
RULES: tuple[dict[str, str], ...] = (
    {"id": "CTR001", "name": "Currency transaction eligibility", "implemented": "IMPLEMENTED", "code": "ctr_agent.py CTRAgent.screen",
     "section": "31 CFR 1010.311", "doc": "regulations/31_cfr_1010_311.xml"},
    {"id": "CTR002", "name": "Business date determination", "implemented": "IMPLEMENTED", "code": "ctr_rules.py RuleRegistry.for_date",
     "section": "31 CFR 1010.313", "doc": "regulations/31_cfr_1010_313.xml"},
    {"id": "CTR003", "name": "Conductor identification", "implemented": "IMPLEMENTED", "code": "ctr_mvp/engine.py identify_conductor_groups",
     "section": "CTR XML User Guide, Item 2 person roles", "doc": "fincen/ctr/ctr_xml_filing_guide.pdf"},
    {"id": "CTR004", "name": "On-behalf-of party identification", "implemented": "IMPLEMENTED", "code": "ctr_agent.py applicable-party resolution",
     "section": "CTR XML User Guide, Item 2 person roles", "doc": "fincen/ctr/ctr_xml_filing_guide.pdf"},
    {"id": "CTR005", "name": "Cash-in aggregation", "implemented": "IMPLEMENTED", "code": "ctr_agent.py CTRAgent.screen",
     "section": "31 CFR 1010.313", "doc": "regulations/31_cfr_1010_313.xml"},
    {"id": "CTR006", "name": "Cash-out aggregation", "implemented": "IMPLEMENTED", "code": "ctr_agent.py CTRAgent.screen",
     "section": "31 CFR 1010.313", "doc": "regulations/31_cfr_1010_313.xml"},
    {"id": "CTR007", "name": "Reporting threshold (strictly greater than $10,000)", "implemented": "IMPLEMENTED", "code": "rules/ctr_rules.json thresholdAmount/GT",
     "section": "31 CFR 1010.311", "doc": "regulations/31_cfr_1010_311.xml"},
    {"id": "CTR008", "name": "Multiple accounts", "implemented": "IMPLEMENTED", "code": "ctr_agent.py aggregation by party, not account",
     "section": "31 CFR 1010.313", "doc": "regulations/31_cfr_1010_313.xml"},
    {"id": "CTR009", "name": "Multiple branches", "implemented": "IMPLEMENTED", "code": "ctr_agent.py aggregation by party, not branch",
     "section": "31 CFR 1010.313", "doc": "regulations/31_cfr_1010_313.xml"},
    {"id": "CTR010", "name": "Exemption validation", "implemented": "PARTIAL", "code": "ctr_agent.py exemption_status; ctr_mvp/engine.py exemptions",
     "section": "31 CFR 1020.315", "doc": "regulations/31_cfr_1020_315.xml"},
    {"id": "CTR011", "name": "ATM reporting", "implemented": "PARTIAL", "code": "ATM aggregated like any cash; ATMIndicator=Y in XML; conductor optional via rules conductorOptionalChannels (owner recorded as 2c)",
     "section": "CTR XML User Guide, transaction location indicators", "doc": "fincen/ctr/ctr_xml_filing_guide.pdf"},
    {"id": "CTR012", "name": "Night deposit reporting", "implemented": "PARTIAL", "code": "NightDeposit aggregated like any cash; NightDepositIndicator=Y in XML; conductor optional (owner as 2c); no weekend/holiday next-business-day check",
     "section": "31 CFR 1010.313(b) (night deposits treated as next business day); CTR XML User Guide indicators", "doc": "regulations/31_cfr_1010_313.xml"},
    {"id": "CTR013", "name": "Duplicate prevention", "implemented": "IMPLEMENTED", "code": "ctr_a2a/state_store.py unique constraints and idempotency keys",
     "section": "Application control (no regulatory source)", "doc": ""},
    {"id": "CTR014", "name": "Mandatory filing information", "implemented": "IMPLEMENTED", "code": "ctr_fincen_xml.py + official XSD validation",
     "section": "CTR XML User Guide; EFL_CTRXBatchSchema.xsd", "doc": "../schemas/fincen/EFL_CTRXBatchSchema.xsd"},
    {"id": "CTR015", "name": "Report consolidation", "implemented": "IMPLEMENTED", "code": "ctr_mvp/engine.py identify_multi_tin_groups",
     "section": "31 CFR 1010.313", "doc": "regulations/31_cfr_1010_313.xml"},
)


def trace(documents: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Each rule with the verification state of the document that sources it."""
    docs = {d["path"]: d for d in (documents if documents is not None else verify_documents())}
    rows = []
    for rule in RULES:
        if not rule["doc"]:
            evidence, detail = "NOT_APPLICABLE", "Application control, not a regulatory requirement."
        else:
            doc = docs.get(rule["doc"])
            if doc is None:
                evidence, detail = MISSING, "Source document is not listed in the manifest."
            elif doc["status"] == ON_FILE:
                evidence, detail = ON_FILE, f"SHA-256 verified ({doc['actualSha256'][:12]}…)."
            elif doc["status"] == HASH_MISMATCH:
                evidence, detail = HASH_MISMATCH, "File on disk differs from the recorded hash."
            else:
                evidence, detail = MISSING, "Source document has not been provided; this rule's source cannot be verified."
        rows.append(
            {
                "ruleId": rule["id"],
                "ruleName": rule["name"],
                "implementation": rule["implemented"],
                "code": rule["code"],
                "sourceSection": rule["section"],
                "sourceDocument": rule["doc"] or "—",
                "evidence": evidence,
                "detail": detail,
                "approval": "SIMULATED (POC); production requires bank compliance approval",
            }
        )
    return rows


def summary(rows: list[dict[str, Any]] | None = None) -> dict[str, int]:
    rows = rows if rows is not None else trace()
    return {
        "rules": len(rows),
        "implemented": sum(r["implementation"] == "IMPLEMENTED" for r in rows),
        "partial": sum(r["implementation"] == "PARTIAL" for r in rows),
        "sourceVerified": sum(r["evidence"] == ON_FILE for r in rows),
        "sourceNotOnFile": sum(r["evidence"] == MISSING for r in rows),
        "sourceHashMismatch": sum(r["evidence"] == HASH_MISMATCH for r in rows),
    }


def write_traceability_csv(rows: list[dict[str, Any]] | None = None, path: Path = TRACE_CSV) -> Path:
    rows = rows if rows is not None else trace()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def sync_ledger(store, documents: list[dict[str, Any]] | None = None) -> int:
    """Persist the verified registry into the ``regulatory_document`` table."""
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()
    documents = documents if documents is not None else verify_documents()
    with store.connect() as db:
        for d in documents:
            db.execute(
                """INSERT INTO regulatory_document(document_id,document_type,source_url,document_version,
                       sha256_recorded,sha256_actual,local_path,status,checked_at)
                   VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(document_id) DO UPDATE SET
                   document_type=excluded.document_type,source_url=excluded.source_url,
                   document_version=excluded.document_version,sha256_recorded=excluded.sha256_recorded,
                   sha256_actual=excluded.sha256_actual,local_path=excluded.local_path,
                   status=excluded.status,checked_at=excluded.checked_at""",
                (d["documentId"], d["documentType"], d["source"], d["version"], d["recordedSha256"],
                 d["actualSha256"], d["path"], d["status"], now),
            )
    return len(documents)


def main() -> int:
    rows = trace()
    path = write_traceability_csv(rows)
    stats = summary(rows)
    print(f"Wrote {path}")
    print(stats)
    for r in rows:
        print(f"{r['evidence']:14} {r['implementation']:12} {r['ruleId']} {r['ruleName']}")
    return 1 if stats["sourceHashMismatch"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
