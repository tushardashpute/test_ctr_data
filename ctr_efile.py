"""Generate and validate an internal CTR XML draft for synthetic fixtures only.

The local XSD in schemas/ctr_poc.xsd is an application test schema, not a
FinCEN schema. Output from this module is never submission-ready.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from lxml import etree

from ctr_agent import CTRAgent, GroupDecision
from ctr_rules import DEFAULT_RULES_PATH, RuleRegistry


PROJECT_DIR = Path(__file__).parent
POC_SCHEMA_PATH = PROJECT_DIR / "schemas" / "ctr_poc.xsd"
POC_FORMAT = "CTR-POC-v1"


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def _add_text(parent: etree._Element, name: str, value: str | Decimal | int) -> etree._Element:
    element = etree.SubElement(parent, name)
    element.text = str(value)
    return element


def _address(parent: etree._Element, record: dict[str, str]) -> None:
    address = etree.SubElement(parent, "Address")
    _add_text(address, "Street", record.get("address", ""))
    _add_text(address, "City", record.get("city", ""))
    _add_text(address, "State", record.get("state", ""))
    _add_text(address, "ZIP", record.get("zip", ""))
    _add_text(address, "Country", record.get("country", ""))


def _build_xml(data_dir: Path, decisions: list[GroupDecision]) -> etree._ElementTree:
    parties = {row["party_id"]: row for row in _read_csv(data_dir / "parties.csv")}
    transactions = {row["transaction_id"]: row for row in _read_csv(data_dir / "transactions.csv")}
    branches = {row["branch_id"]: row for row in _read_csv(data_dir / "branches.csv")}

    root = etree.Element("CTRBatch", format=POC_FORMAT, officialSubmission="false")
    for decision in decisions:
        if not decision.ctr_required:
            continue
        ctr = etree.SubElement(
            root,
            "CTR",
            caseId=decision.case_id or "",
            businessDate=decision.business_date,
            ruleSetVersion=decision.rule_set_version,
        )

        part_i = etree.SubElement(ctr, "PartI")
        for role_total in decision.parties:
            party = parties[role_total.party_id]
            record = etree.SubElement(
                part_i,
                "Party",
                partyId=role_total.party_id,
                role=role_total.role,
            )
            for tag, key in (
                ("EntityType", "party_type"),
                ("LegalName", "legal_name"),
                ("FirstName", "first_name"),
                ("LastName", "last_name"),
                ("TINType", "tin_type"),
                ("TIN", "tin"),
                ("DateOfBirth", "date_of_birth"),
            ):
                _add_text(record, tag, party.get(key, ""))
            _address(record, party)
            for tag, key in (
                ("Occupation", "occupation"),
                ("IdentificationType", "identification_type"),
                ("IdentificationNumber", "identification_number"),
                ("IdentificationIssuingState", "identification_issuing_state"),
            ):
                _add_text(record, tag, party.get(key, ""))
            _add_text(record, "CashInAmount", role_total.cash_in)
            _add_text(record, "CashOutAmount", role_total.cash_out)
            tx_ids = etree.SubElement(record, "TransactionIDs")
            for transaction_id in sorted(role_total.transaction_ids):
                _add_text(tx_ids, "TransactionID", transaction_id)

        case_transactions = [transactions[item] for item in decision.transaction_ids]
        part_ii = etree.SubElement(ctr, "PartII")
        _add_text(part_ii, "TotalCashIn", decision.total_cash_in)
        _add_text(part_ii, "TotalCashOut", decision.total_cash_out)
        tx_parent = etree.SubElement(part_ii, "Transactions")
        for transaction in case_transactions:
            tx = etree.SubElement(tx_parent, "Transaction", transactionId=transaction["transaction_id"])
            for tag, key in (
                ("TransactionDate", "transaction_date"),
                ("BusinessDate", "business_date"),
                ("TransactionTime", "transaction_time"),
                ("AccountID", "account_id"),
                ("BranchID", "branch_id"),
                ("Channel", "channel"),
                ("TransactionType", "transaction_type"),
                ("Direction", "direction"),
                ("CashAmount", "currency_amount"),
                ("Currency", "currency"),
            ):
                _add_text(tx, tag, transaction[key])

        used_branch_ids = sorted({row["branch_id"] for row in case_transactions})
        branch_records = [branches[branch_id] for branch_id in used_branch_ids]
        institution_ids = {row["institution_id"] for row in branch_records}
        part_iii = etree.SubElement(ctr, "PartIII")
        _add_text(part_iii, "FinancialInstitutionID", sorted(institution_ids)[0] if institution_ids else "")
        branch_parent = etree.SubElement(part_iii, "Branches")
        for branch in branch_records:
            branch_element = etree.SubElement(branch_parent, "Branch", branchId=branch["branch_id"])
            _add_text(branch_element, "Name", branch["name"])
            _address(branch_element, branch)

        # Explicit test placeholders prevent synthetic output from being
        # mistaken for a filing. Real filer/contact values are not in the fixture.
        part_iv = etree.SubElement(ctr, "PartIV")
        _add_text(part_iv, "FilingInstitutionID", sorted(institution_ids)[0] if institution_ids else "TEST-FI-001")
        _add_text(part_iv, "FilingContactName", "NOT_CONFIGURED_TEST_ONLY")
        _add_text(part_iv, "FilingContactPhone", "NOT_CONFIGURED_TEST_ONLY")
        _add_text(part_iv, "FilingDate", date.today().isoformat())

    return etree.ElementTree(root)


def validate_efile(
    xml_path: str | Path,
    data_dir: str | Path,
    schema_path: str | Path = POC_SCHEMA_PATH,
    rules_path: str | Path = DEFAULT_RULES_PATH,
) -> dict[str, Any]:
    """Validate local POC XSD structure and fixture-specific business rules."""
    xml_path = Path(xml_path)
    data_dir = Path(data_dir)
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    schema_doc = etree.parse(str(schema_path), parser)
    schema = etree.XMLSchema(schema_doc)
    document = etree.parse(str(xml_path), parser)
    schema_valid = schema.validate(document)
    schema_errors = [str(error) for error in schema.error_log] if not schema_valid else []
    business_errors = _business_errors(document, data_dir, rules_path)
    warnings = [
        "Validated only against the project's CTR-POC XSD; the official FinCEN CTR XSD was not used.",
        "Part IV contains synthetic placeholders; replace with approved filer/contact data before any production workflow.",
    ]
    return {
        "validationStatus": "VALID_POC" if schema_valid and not business_errors else "INVALID_POC",
        "pocSchemaValid": schema_valid,
        "businessRulesValid": not business_errors,
        "officialFinCENSchemaValidated": False,
        "submissionReady": False,
        "errors": schema_errors + business_errors,
        "warnings": warnings,
    }


def _business_errors(
    document: etree._ElementTree,
    data_dir: Path,
    rules_path: str | Path = DEFAULT_RULES_PATH,
) -> list[str]:
    errors: list[str] = []
    rule_registry = RuleRegistry(rules_path)
    parties = {row["party_id"] for row in _read_csv(data_dir / "parties.csv")}
    transactions = {row["transaction_id"]: row for row in _read_csv(data_dir / "transactions.csv")}
    seen_case_ids: set[str] = set()
    seen_transaction_ids: set[str] = set()
    for ctr in document.getroot().findall("CTR"):
        case_id = ctr.get("caseId", "")
        if not case_id or case_id in seen_case_ids:
            errors.append(f"CTR caseId is blank or duplicated: {case_id!r}")
        seen_case_ids.add(case_id)
        business_date = date.fromisoformat(ctr.get("businessDate", ""))
        ruleset = rule_registry.for_date(business_date)
        if ctr.get("ruleSetVersion") != ruleset.version:
            errors.append(f"{case_id}: rule-set version does not match effective version {ruleset.version}")
        part_ii = ctr.find("PartII")
        if part_ii is None:
            errors.append(f"{case_id}: PartII is missing")
            continue
        cash_in = Decimal(part_ii.findtext("TotalCashIn", "0"))
        cash_out = Decimal(part_ii.findtext("TotalCashOut", "0"))
        if cash_in <= ruleset.threshold and cash_out <= ruleset.threshold:
            errors.append(
                f"{case_id}: neither cash direction exceeds configured threshold {ruleset.threshold}"
            )

        tx_elements = part_ii.findall("./Transactions/Transaction")
        summed_in = Decimal("0.00")
        summed_out = Decimal("0.00")
        local_ids: set[str] = set()
        for element in tx_elements:
            transaction_id = element.get("transactionId", "")
            if transaction_id not in transactions:
                errors.append(f"{case_id}: unknown transaction ID {transaction_id!r}")
                continue
            if transaction_id in local_ids or transaction_id in seen_transaction_ids:
                errors.append(f"{case_id}: duplicate transaction counted: {transaction_id}")
            local_ids.add(transaction_id)
            seen_transaction_ids.add(transaction_id)
            source = transactions[transaction_id]
            if source["currency_involved"].lower() != "true" or source["exemption_status"].upper() == "VALID":
                errors.append(f"{case_id}: non-currency or exempt transaction included: {transaction_id}")
            amount = Decimal(element.findtext("CashAmount", "0"))
            if element.findtext("Direction") == "cash-in":
                summed_in += amount
            elif element.findtext("Direction") == "cash-out":
                summed_out += amount
            else:
                errors.append(f"{case_id}: invalid transaction direction for {transaction_id}")
        if summed_in != cash_in or summed_out != cash_out:
            errors.append(f"{case_id}: PartII totals do not reconcile to transaction details")

        part_i = ctr.find("PartI")
        if part_i is None or not part_i.findall("Party"):
            errors.append(f"{case_id}: at least one PartI party is required")
        else:
            for party in part_i.findall("Party"):
                party_id = party.get("partyId", "")
                if party_id not in parties:
                    errors.append(f"{case_id}: unknown PartI party {party_id!r}")
                if party.get("role") not in ruleset.valid_party_roles:
                    errors.append(f"{case_id}: unsupported prototype role {party.get('role')!r}")
                required_party_fields = [
                    "EntityType",
                    "LegalName",
                    "TINType",
                    "TIN",
                ]
                if party.findtext("EntityType", "").lower() == "individual":
                    required_party_fields.extend(
                        [
                            "FirstName",
                            "LastName",
                            "DateOfBirth",
                            "IdentificationType",
                            "IdentificationNumber",
                            "IdentificationIssuingState",
                        ]
                    )
                for field_name in required_party_fields:
                    if not party.findtext(field_name, "").strip():
                        errors.append(f"{case_id}: party {party_id} is missing required field {field_name}")
                for field_name in ("Street", "City", "State", "ZIP", "Country"):
                    if not party.findtext(f"Address/{field_name}", "").strip():
                        errors.append(f"{case_id}: party {party_id} is missing required field Address/{field_name}")

        source_branch_ids = {transactions[item]["branch_id"] for item in local_ids if item in transactions}
        xml_branch_ids = {
            branch.get("branchId", "")
            for branch in ctr.findall("./PartIII/Branches/Branch")
        }
        if source_branch_ids != xml_branch_ids:
            errors.append(f"{case_id}: PartIII branches do not match included transactions")
        if ctr.find("PartIV") is None:
            errors.append(f"{case_id}: PartIV is missing")
    return errors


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
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    document = _build_xml(data_dir, result.cases)
    document.write(str(xml_path), encoding="UTF-8", xml_declaration=True, pretty_print=True)
    validation = validate_efile(xml_path, data_dir, rules_path=rules_path)
    validation["caseCount"] = len(result.cases)
    validation["ruleSetVersions"] = sorted({case.rule_set_version for case in result.cases})
    validation["xmlPath"] = str(xml_path)
    return validation


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a synthetic CTR XML draft (not for FinCEN submission)")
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