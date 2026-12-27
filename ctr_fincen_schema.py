"""Load official FinCEN CTR and acknowledgement schemas for local validation.

The published XSD files reference remote schema locations. This module copies
those official files into a working directory and rewrites only the local
schemaLocation values, following FinCEN's XML schema validation guidance.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from lxml import etree


PROJECT_DIR = Path(__file__).parent
OFFICIAL_SCHEMA_DIR = PROJECT_DIR / "schemas" / "fincen"
WORKING_SCHEMA_DIR = PROJECT_DIR / "schemas" / "fincen" / "_local"
CTR_SCHEMA_NAME = "EFL_CTRXBatchSchema.xsd"
ACK_SCHEMA_NAME = "EFL_BatchAcknowledgementSchema.xsd"
FC2_NS = "www.fincen.gov/base"


def _copy_tree(source: Path, destination: Path) -> None:
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("_local"))


def prepare_local_schemas() -> Path:
    """Create a local schema set with rewritten relative locations."""
    _copy_tree(OFFICIAL_SCHEMA_DIR, WORKING_SCHEMA_DIR)
    replacements = {
        WORKING_SCHEMA_DIR / CTR_SCHEMA_NAME: [
            (
                'schemaLocation="https://www.fincen.gov/sites/default/files/schema/base/BSA_XML_2.0.xsd"',
                'schemaLocation="BSA_XML_2.0.xsd"',
            ),
            (
                'schemaLocation="https://www.fincen.gov/system/files/schema/base/BSA_XML_2.0.xsd"',
                'schemaLocation="BSA_XML_2.0.xsd"',
            ),
        ],
        WORKING_SCHEMA_DIR / ACK_SCHEMA_NAME: [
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
        WORKING_SCHEMA_DIR / "BSA_XML_2.0.xsd": [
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
    return WORKING_SCHEMA_DIR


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
