"""Bridge to the Java CTRX builder (java-xml/). Python still decides the cases and loads the source data; Java renders the XML.

    CTR_XML_ENGINE=auto (default)            Java when a JDK and the compiled classes are available (built on first use), else Python
    CTR_XML_ENGINE=java                      strict: use Java or fail with a clear message
    CTR_XML_ENGINE=python                    force the Python builder
    CTR_XML_JAVA_CLASSES=java-xml/out        compiled classes (run java-xml/build.sh); CTR_JAVA=java to choose the executable

tests/test_java_xml_builder.py requires the Java output to be byte-identical to ctr_fincen_xml.build_ctrx_xml.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import warnings
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from ctr_agent import GroupDecision
from ctr_fincen_xml import load_filer_config
from ctr_ingest import load_source_extract

PROJECT_DIR = Path(__file__).parent


def engine() -> str:
    """The configured engine: auto (default), java or python."""
    value = os.environ.get("CTR_XML_ENGINE", "auto").strip().lower() or "auto"
    if value not in {"auto", "java", "python"}:
        raise RuntimeError(f"CTR_XML_ENGINE must be auto, java or python (got '{value}')")
    return value


def _classes_ready() -> bool:
    return (java_classes() / "ctr" / "xml" / "CtrxBuilder.class").exists()


def _try_build_classes() -> None:
    """Compile java-xml once if javac exists. Builds into a temp dir then renames, so parallel agent processes are safe."""
    javac = os.environ.get("CTR_JAVAC", "javac")
    out = java_classes()
    src = PROJECT_DIR / "java-xml" / "src"
    if _classes_ready() or shutil.which(javac) is None or not src.exists() or out != PROJECT_DIR / "java-xml" / "out":
        return
    tmp = Path(tempfile.mkdtemp(prefix="out-", dir=out.parent))
    try:
        sources = [str(p) for p in src.rglob("*.java")]
        run = subprocess.run([javac, "-d", str(tmp), *sources], capture_output=True, text=True, timeout=300)
        if run.returncode == 0 and not out.exists():
            tmp.rename(out)
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def resolve_engine() -> str:
    """Return 'java' or 'python'. auto falls back to Python (with a warning) when Java is unavailable; java is strict."""
    chosen = engine()
    if chosen == "python":
        return "python"
    java = os.environ.get("CTR_JAVA", "java")
    if chosen == "java":
        return "java"
    if shutil.which(java) is not None:
        _try_build_classes()
        if _classes_ready():
            return "java"
    warnings.warn("CTR_XML_ENGINE=auto: no JDK or compiled java-xml classes, using the Python XML builder", RuntimeWarning, stacklevel=2)
    return "python"


def _row(record: dict[str, Any]) -> dict[str, str]:
    return {key: ("" if value is None else str(value)) for key, value in record.items()}


def _decision(decision: GroupDecision) -> dict[str, Any]:
    return {
        "caseId": decision.case_id, "businessDate": decision.business_date, "applicablePartyId": decision.applicable_party_id,
        "ruleSetVersion": decision.rule_set_version, "ctrRequired": bool(decision.ctr_required),
        "totalCashIn": str(Decimal(decision.total_cash_in)), "totalCashOut": str(Decimal(decision.total_cash_out)),
        "transactionIds": list(decision.transaction_ids), "amendsPrior": bool(getattr(decision, "amends_prior", False)),
        "priorBsaId": getattr(decision, "prior_bsa_id", None),
        "parties": [
            {"partyId": role.party_id, "role": role.role, "cashIn": str(Decimal(role.cash_in)), "cashOut": str(Decimal(role.cash_out)),
             "transactionIds": sorted(role.transaction_ids)}
            for role in decision.parties
        ],
    }


def build_request(data_dir: Path, decisions: list[GroupDecision], filer: dict[str, Any] | None = None,
                  filing_date: date | None = None) -> dict[str, Any]:
    extract = load_source_extract(data_dir)
    return {
        "filingDate": (filing_date or date.today()).isoformat(),
        "filer": filer or load_filer_config(),
        "decisions": [_decision(d) for d in decisions],
        "parties": [_row(r) for r in extract["parties"]],
        "transactions": [_row(r) for r in extract["transactions"]],
        "accounts": [_row(r) for r in extract["accounts"]],
        "branches": [_row(r) for r in extract["branches"]],
    }


def java_classes() -> Path:
    return Path(os.environ.get("CTR_XML_JAVA_CLASSES", PROJECT_DIR / "java-xml" / "out"))


def build_with_java(request: dict[str, Any], xml_path: Path) -> dict[str, Any]:
    """Run the Java builder; writes xml_path and returns the metadata (same keys as build_ctrx_xml, without ragCitations)."""
    java = os.environ.get("CTR_JAVA", "java")
    if shutil.which(java) is None:
        raise RuntimeError(f"CTR_XML_ENGINE=java but '{java}' was not found; install a JDK or set CTR_JAVA")
    _try_build_classes()
    if not _classes_ready():
        raise RuntimeError(f"Java classes not found in {java_classes()}; run java-xml/build.sh")
    xml_path = Path(xml_path)
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        request_file = Path(tmp) / "request.json"
        request_file.write_text(json.dumps(request), encoding="utf-8")
        run = subprocess.run([java, "-cp", str(java_classes()), "ctr.xml.CtrxBuilder", str(request_file), str(xml_path)],
                             capture_output=True, text=True, timeout=300)
    if run.returncode != 0:
        raise RuntimeError("Java XML builder failed: " + (run.stderr.strip().splitlines() or ["no message"])[0])
    return json.loads(run.stdout)
