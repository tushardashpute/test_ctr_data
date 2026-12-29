"""Local RAG over official FinCEN CTR e-file and acknowledgement documents.

Retrieval is advisory. Filing values, schema validation, and acknowledgement
error codes remain deterministic and sourced from the official XML user guide.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from pypdf import PdfReader


PROJECT_DIR = Path(__file__).parent
RAG_ROOT = PROJECT_DIR / "rag-documents"
CTR_DOC_DIR = RAG_ROOT / "fincen" / "ctr"
INDEX_PATH = RAG_ROOT / "index" / "fincen_ctr_chunks.json"
TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./-]{1,}")

OFFICIAL_SOURCES = [
    {
        "path": CTR_DOC_DIR / "ctr_xml_filing_guide.pdf",
        "title": "FinCEN CTR XML Schema User Guide",
        "sourceUrl": "https://bsaefiling.fincen.gov/docs/XMLUserGuide_FinCENCTR.pdf",
        "version": "1.8 / August 2021",
    },
    {
        "path": CTR_DOC_DIR / "xml_batch_testing_procedures.pdf",
        "title": "BSA E-Filing XML Batch Testing Procedures",
        "sourceUrl": "https://bsaefiling.fincen.gov/docs/XML_Batch_Testing_Procedures.pdf",
        "version": "1.0 / November 2019",
    },
    {
        "path": CTR_DOC_DIR / "xml_schema_validation_guidance.pdf",
        "title": "Required Schemas for BSA XML Batch Reporting",
        "sourceUrl": "https://bsaefiling.fincen.gov/docs/XMLSchemaGuidance_SchemaValidation.pdf",
        "version": "schema validation guidance",
    },
]

# Official regulation text from the eCFR versioner API, stored byte-for-byte as served.
ECFR_VERSION = "eCFR as of 2026-12-22 (title last amended 2026-12-18)"
REG_DIR = RAG_ROOT / "regulations"
for _section, _topic in (
    ("1010.306", "Filing of reports"),
    ("1010.311", "Filing obligations for reports of transactions in currency"),
    ("1010.312", "Identification required"),
    ("1010.313", "Aggregation"),
    ("1010.430", "Nature of records and retention period"),
    ("1020.315", "Transactions of exempt persons"),
):
    OFFICIAL_SOURCES.append({
        "path": REG_DIR / f"31_cfr_{_section.replace('.', '_')}.xml",
        "title": f"31 CFR {_section} ({_topic})",
        "sourceUrl": f"https://www.ecfr.gov/api/versioner/v1/full/2026-12-22/title-31.xml?section={_section}",
        "version": ECFR_VERSION,
        "kind": "ecfr_xml",
        "section": _section,
    })
OFFICIAL_SOURCES.append({
    "path": CTR_DOC_DIR / "ctr_faqs.html",
    "title": "FinCEN Currency Transaction Report (CTR) FAQs",
    "sourceUrl": "https://www.fincen.gov/resources/frequently-asked-questions-regarding-fincen-currency-transaction-report-ctr",
    "version": "FAQs effective October 3, 2019",
    "kind": "html",
})

_LABEL = re.compile(r"^\(([A-Za-z0-9]+)\)")
_ROMAN = {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii"}


def _label_level(label: str, depth: int) -> int:
    """Nesting level of a paragraph label such as (a), (1) or (i)."""
    if label.isdigit():
        return 2
    if label.lower() in _ROMAN and (depth >= 2 or label.lower() not in {"i", "v", "x"}):
        return 3
    return 1


def _extract_ecfr_units(path: Path, section: str) -> list[tuple[str, str]]:
    """One unit per regulation paragraph, located like ``§ 1010.313(b)`` or ``§ 1020.315(b)(1)``."""
    from lxml import etree

    root = etree.fromstring(path.read_bytes(), etree.XMLParser(resolve_entities=False, no_network=True))
    units: list[tuple[str, str]] = []
    stack: list[str] = []
    for node in root.iter("P"):
        text = re.sub(r"\s+", " ", "".join(node.itertext())).strip()
        if not text:
            continue
        match = _LABEL.match(text)
        if match:
            level = _label_level(match.group(1), len(stack))
            stack = stack[: level - 1] + [match.group(1)]
        locator = f"§ {section}" + "".join(f"({label})" for label in stack)
        units.append((locator, text))
    return units


def _extract_html_units(path: Path) -> list[tuple[str, str]]:
    """Visible text of the FAQ page, one unit per block element."""
    from lxml import html as lxml_html

    tree = lxml_html.fromstring(path.read_bytes())
    for bad in tree.xpath("//script|//style|//nav|//header|//footer"):
        bad.getparent().remove(bad)
    units = []
    for node in tree.xpath("//p|//li|//h2|//h3|//h4"):
        text = re.sub(r"\s+", " ", node.text_content()).strip()
        if len(text) > 25:
            units.append(("FAQ page", text))
    return units


def _tokenize(text: str) -> list[str]:
    return [token.lower() for token in TOKEN_RE.findall(text)]


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_pdf_pages(path: Path) -> list[tuple[int, str]]:
    reader = PdfReader(str(path))
    pages: list[tuple[int, str]] = []
    for index, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        pages.append((index, text))
    return pages


def _chunk_page(text: str, max_chars: int = 1200) -> list[str]:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs or [text.strip()]:
        if not paragraph:
            continue
        if current and len(current) + len(paragraph) + 1 > max_chars:
            chunks.append(current)
            current = paragraph
        else:
            current = f"{current}\n{paragraph}".strip()
    if current:
        chunks.append(current)
    return chunks


def build_index(force: bool = False) -> dict[str, Any]:
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    source_meta = []
    chunks: list[dict[str, Any]] = []
    for source in OFFICIAL_SOURCES:
        path = Path(source["path"])
        if not path.exists():
            raise FileNotFoundError(f"Official FinCEN document is missing: {path}")
        source_meta.append({
            **{key: source[key] for key in ("title", "sourceUrl", "version")},
            "relativePath": str(path.relative_to(PROJECT_DIR)).replace("\\", "/"),
            "sha256": _file_sha256(path),
            "retrievedDate": date.today().isoformat(),
        })
        kind = source.get("kind", "pdf")
        if kind == "pdf":
            units = [(f"page {number}", number, text) for number, text in _extract_pdf_pages(path)]
        elif kind == "ecfr_xml":
            units = [(loc, None, text) for loc, text in _extract_ecfr_units(path, source["section"])]
        else:
            joined = "\n\n".join(text for _, text in _extract_html_units(path))
            units = [("FAQ page", None, piece) for piece in _chunk_page(joined)]
        for locator, page_number, unit_text in units:
            pieces = _chunk_page(unit_text) if kind == "pdf" else [unit_text]
            for chunk_text in pieces:
                searchable = f"{locator} {chunk_text}" if kind == "ecfr_xml" else chunk_text
                chunks.append({
                    "id": f"{path.stem}-{len(chunks)+1}",
                    "documentId": path.stem.upper(),
                    "title": source["title"],
                    "sourceUrl": source["sourceUrl"],
                    "version": source["version"],
                    "documentHash": source_meta[-1]["sha256"],
                    "page": page_number,
                    "locator": locator,
                    "text": chunk_text,
                    "tokens": _tokenize(searchable),
                })
    document_frequency: Counter[str] = Counter()
    for chunk in chunks:
        document_frequency.update(set(chunk["tokens"]))
    payload = {
        "builtOn": date.today().isoformat(),
        "chunkCount": len(chunks),
        "sources": source_meta,
        "documentFrequency": dict(document_frequency),
        "chunks": chunks,
    }
    INDEX_PATH.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def load_index() -> dict[str, Any]:
    if not INDEX_PATH.exists():
        return build_index()
    payload = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    missing = [source["path"] for source in OFFICIAL_SOURCES if not Path(source["path"]).exists()]
    if missing:
        raise FileNotFoundError(f"Official FinCEN documents missing: {missing}")
    return payload


def retrieve(query: str, limit: int = 4) -> list[dict[str, Any]]:
    index = load_index()
    query_tokens = _tokenize(query)
    if not query_tokens:
        return []
    total_docs = max(1, int(index["chunkCount"]))
    df = index.get("documentFrequency", {})
    scored: list[tuple[float, dict[str, Any]]] = []
    query_counts = Counter(query_tokens)
    for chunk in index["chunks"]:
        tokens = chunk.get("tokens") or _tokenize(chunk["text"])
        if not tokens:
            continue
        tf = Counter(tokens)
        score = 0.0
        for token, qtf in query_counts.items():
            if token not in tf:
                continue
            idf = math.log((total_docs + 1) / (1 + int(df.get(token, 0)))) + 1.0
            score += (tf[token] / len(tokens)) * idf * qtf
        if score > 0:
            scored.append((score, chunk))
    scored.sort(key=lambda item: item[0], reverse=True)
    results = []
    for score, chunk in scored[:limit]:
        results.append({
            "score": round(score, 6),
            "title": chunk["title"],
            "sourceUrl": chunk["sourceUrl"],
            "version": chunk["version"],
            "page": chunk.get("page"),
            "locator": chunk.get("locator") or f"page {chunk.get('page')}",
            "chunkId": chunk["id"],
            "documentId": chunk.get("documentId", ""),
            "citation": f"{chunk['title']} ({chunk['version']}), {chunk.get('locator') or 'page ' + str(chunk.get('page'))}",
            "excerpt": chunk["text"][:500],
        })
    return results


def cite(query: str, limit: int = 3) -> list[str]:
    return [item["citation"] for item in retrieve(query, limit=limit)]


# --- Scenario-level reuse -------------------------------------------------------------------------
# Regulatory text depends on the scenario type (IOLTA, joint account, night deposit, ...), not on the
# customer. Retrieve once per (scenario type, question, index version) and reuse for every case of that
# type. Customer facts are never part of the key, and retrieval stays advisory: the deterministic
# rules still decide eligibility.
_SCENARIO_CACHE: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
_SCENARIO_STATS = {"searches": 0, "reused": 0}


def retrieve_for_scenario(scenario_type: str, query: str, limit: int = 4, audit_store: Any = None) -> list[dict[str, Any]]:
    index = load_index()
    version = f"{index['chunkCount']}:{index.get('builtAt', '')}"
    key = (scenario_type, query, version)
    reused = key in _SCENARIO_CACHE
    if reused:
        _SCENARIO_STATS["reused"] += 1
    else:
        _SCENARIO_STATS["searches"] += 1
        _SCENARIO_CACHE[key] = retrieve(query, limit)
    if audit_store is not None:
        from ctr_audit import record_retrieval

        record_retrieval(audit_store, query, "scenario", _SCENARIO_CACHE[key], scenario_type, reused)
    return list(_SCENARIO_CACHE[key])


def scenario_cache_stats() -> dict[str, int]:
    return dict(_SCENARIO_STATS)


def clear_scenario_cache() -> None:
    _SCENARIO_CACHE.clear()
    _SCENARIO_STATS.update(searches=0, reused=0)
