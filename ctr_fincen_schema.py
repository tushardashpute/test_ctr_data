"""Load official FinCEN CTR and acknowledgement schemas for local validation.

The published XSD files reference remote schema locations. This module copies
those official files into a working directory and rewrites only the local
schemaLocation values, following FinCEN's XML schema validation guidance.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from pathlib import Path

from lxml import etree


PROJECT_DIR = Path(__file__).parent
OFFICIAL_SCHEMA_DIR = PROJECT_DIR / "schemas" / "fincen"
WORKING_SCHEMA_DIR = PROJECT_DIR / "schemas" / "fincen" / "_local"
CTR_SCHEMA_NAME = "EFL_CTRXBatchSchema.xsd"
ACK_SCHEMA_NAME = "EFL_BatchAcknowledgementSchema.xsd"
FC2_NS = "www.fincen.gov/base"


def _fingerprint(source: Path) -> str:
    """Hash of the official schema files, so the working copy is rebuilt only when they change."""
    digest = hashlib.sha256()
    for path in sorted(source.rglob("*")):
        if path.is_file() and not any(part.startswith("_local") for part in path.relative_to(source).parts):
            digest.update(str(path.relative_to(source)).encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:12]


def prepare_local_schemas() -> Path:
    """Return a local schema set with rewritten relative locations.

    The copy is keyed by a fingerprint of the official files, built in a private temporary directory and moved
    into place atomically, so concurrent agents never delete or half-write a directory another one is reading.
    """
    destination = OFFICIAL_SCHEMA_DIR / f"_local_{_fingerprint(OFFICIAL_SCHEMA_DIR)}"
    if destination.exists():
        return destination
    staging = OFFICIAL_SCHEMA_DIR / f"_local_tmp_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    shutil.copytree(OFFICIAL_SCHEMA_DIR, staging, ignore=shutil.ignore_patterns("_local*"))
    _rewrite_locations(staging)
    try:
        staging.rename(destination)
    except OSError:
        shutil.rmtree(staging, ignore_errors=True)  # another process won the race; use its copy
        if not destination.exists():
            raise
    return destination


def _rewrite_locations(working: Path) -> None:
    replacements = {
        working / CTR_SCHEMA_NAME: [
            (
                'schemaLocation="https://www.fincen.gov/sites/default/files/schema/base/BSA_XML_2.0.xsd"',
                'schemaLocation="BSA_XML_2.0.xsd"',
            ),
            (
                'schemaLocation="https://www.fincen.gov/system/files/schema/base/BSA_XML_2.0.xsd"',
                'schemaLocation="BSA_XML_2.0.xsd"',
            ),
        ],
        working / ACK_SCHEMA_NAME: [
            (
                'schemaLocation="https://www.fincen.gov/base/BSA_XML_2.0.xsd"',
                'schemaLocation="BSA_XML_2.0.xsd"',
            ),
            (
                'schemaLocation="https://www.fincen.gov/sites/default/files/schema/base/BSA_XML_2.0.xsd"',
                'schemaLocation="BSA_XML_2.0.xsd"',
            ),
            (
                'schemaLocation="https://www.fincen.gov/system/files/schema/base/BSA_XML_2.0.xsd"',
                'schemaLocation="BSA_XML_2.0.xsd"',
            ),
        ],
        working / "BSA_XML_2.0.xsd": [
            (
                'schemaLocation="https://www.fincen.gov/system/files/schema/base/Schema/ISM/IC-ISM.xsd"',
                'schemaLocation="Schema/ISM/IC-ISM.xsd"',
            ),
            (
                'schemaLocation="https://www.fincen.gov/codes"',
                'schemaLocation="FinCENReferenceCodes.xsd"',
            ),
        ],
    }
    for path, pairs in replacements.items():
        text = path.read_text(encoding="utf-8")
        for old, new in pairs:
            text = text.replace(old, new)
        path.write_text(text, encoding="utf-8")


def load_schema(schema_name: str) -> etree.XMLSchema:
    working = prepare_local_schemas()
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    schema_doc = etree.parse(str(working / schema_name), parser)
    return etree.XMLSchema(schema_doc)


def validate_against_schema(xml_path: str | Path, schema_name: str) -> tuple[bool, list[str]]:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    document = etree.parse(str(xml_path), parser)
    schema = load_schema(schema_name)
    valid = schema.validate(document)
    errors = [str(error) for error in schema.error_log] if not valid else []
    return valid, errors
