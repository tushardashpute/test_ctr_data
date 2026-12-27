"""Generate and validate a FinCEN CTRX XML batch for synthetic fixtures.

Output follows the official FinCEN CTR XML Schema User Guide and
EFL_CTRXBatchSchema.xsd. The file is a local test batch and is not submitted
to BSA E-Filing.
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path
from typing import Any

from ctr_agent import CTRAgent, GroupDecision
from ctr_fincen_xml import build_ctrx_xml, validate_ctrx_file
from ctr_rules import DEFAULT_RULES_PATH, RuleRegistry


PROJECT_DIR = Path(__file__).parent


def _build_xml(data_dir: Path, decisions: list[GroupDecision]):
    document, _metadata = build_ctrx_xml(Path(data_dir), decisions)
    return document


def validate_efile(
    xml_path: str | Path,
    data_dir: str | Path,
    schema_path: str | Path | None = None,
    rules_path: str | Path = DEFAULT_RULES_PATH,
) -> dict[str, Any]:
    """Validate official CTRX schema structure and fixture business rules."""
    del schema_path
    return validate_ctrx_file(xml_path, data_dir, rules_path)


def generate_efile(
    data_dir: str | Path,
    xml_path: str | Path,
    rules_path: str | Path = DEFAULT_RULES_PATH,
) -> dict[str, Any]:
    data_dir = Path(data_dir)
    xml_path = Path(xml_path)
    result = CTRAgent(data_dir, rules_path).run()
    if result.validation_issues:
        return {
            "validationStatus": "BLOCKED_INCOMPLETE_INPUT",
            "submissionReady": False,
            "incompleteTransactionCount": sum(
                status == "INCOMPLETE" for status in result.transaction_statuses.values()
            ),
            "errors": [f"Input validation issue for {issue.transaction_id}: {issue.code} {issue.message}" for issue in result.validation_issues],
            "warnings": [],
        }
    party_records = {}
    with (data_dir / "parties.csv").open("r", newline="", encoding="utf-8-sig") as handle:
        party_records = {row["party_id"]: row for row in csv.DictReader(handle)}
    rule_registry = RuleRegistry(rules_path)
    missing_party_errors: list[str] = []
    for case in result.cases:
        ruleset = rule_registry.for_date(date.fromisoformat(case.business_date))
        for role_total in case.parties:
            for issue in CTRAgent._validate_party(
                case.transaction_ids[0],
                role_total.party_id,
                party_records.get(role_total.party_id, {}),
                ruleset,
            ):
                missing_party_errors.append(
                    f"{case.case_id}: party {role_total.party_id} is missing required field {issue.message.rsplit('field ', 1)[-1]}"
                )
    if missing_party_errors:
        return {
            "validationStatus": "INVALID_CTRX",
            "pocSchemaValid": False,
            "businessRulesValid": False,
            "officialFinCENSchemaValidated": False,
            "submissionReady": False,
            "errors": missing_party_errors,
            "warnings": ["Incomplete party information is not filled in; official CTRX generation is blocked."],
            "caseCount": len(result.cases),
        }
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    document, metadata = build_ctrx_xml(data_dir, result.cases)
    document.write(str(xml_path), encoding="UTF-8", xml_declaration=True, pretty_print=True)
    map_path = xml_path.with_suffix(".activity_map.json")
    map_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    validation = validate_efile(xml_path, data_dir, rules_path=rules_path)
    validation["caseCount"] = len(result.cases)
    validation["ruleSetVersions"] = sorted({case.rule_set_version for case in result.cases})
    validation["xmlPath"] = str(xml_path)
    validation["activityMapPath"] = str(map_path)
    validation["activityCount"] = metadata["activityCount"]
    validation["partyCount"] = metadata["partyCount"]
    return validation


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a synthetic FinCEN CTRX XML batch (not submitted to FinCEN)")
    parser.add_argument("--data", type=Path, default=PROJECT_DIR / "data")
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES_PATH)
    parser.add_argument("--xml", type=Path, default=PROJECT_DIR / "data" / "sample_efile_draft.xml")
    parser.add_argument("--validation-output", type=Path, default=PROJECT_DIR / "data" / "sample_efile_validation.json")
    args = parser.parse_args()
    result = generate_efile(args.data, args.xml, args.rules)
    args.validation_output.parent.mkdir(parents=True, exist_ok=True)
    args.validation_output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
