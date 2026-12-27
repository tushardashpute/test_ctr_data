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
        for page_number, page_text in _extract_pdf_pages(path):
            for chunk_text in _chunk_page(page_text):
                chunks.append({
                    "id": f"{path.stem}-p{page_number}-{len(chunks)+1}",
                    "title": source["title"],
                    "sourceUrl": source["sourceUrl"],
                    "version": source["version"],
                    "page": page_number,
                    "text": chunk_text,
                    "tokens": _tokenize(chunk_text),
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
            "page": chunk["page"],
            "citation": f"{chunk['title']} ({chunk['version']}), page {chunk['page']}",
            "excerpt": chunk["text"][:500],
        })
    return results


def cite(query: str, limit: int = 3) -> list[str]:
    return [item["citation"] for item in retrieve(query, limit=limit)]
