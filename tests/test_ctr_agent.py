import csv
import json
import shutil
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT))

from ctr_agent import CTRAgent
from ctr_efile import generate_efile, validate_efile
from ctr_rules import RuleConfigurationError, RuleRegistry, RuleSetNotFoundError


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def decisions_for_scenario(result, scenario_id: str) -> list:
    transaction_ids = {
        row["transaction_id"]
        for row in load_rows(DATA / "transactions.csv")
        if row["scenario_id"] == scenario_id
    }
    return [decision for decision in result.decisions if transaction_ids.intersection(decision.transaction_ids)]


def test_fixture_has_100_transactions_and_25_scenarios():
    transactions = load_rows(DATA / "transactions.csv")
    assert len(transactions) == 100
    assert len({row["scenario_id"] for row in transactions}) == 25
    assert all(sum(row["scenario_id"] == f"S{number:02d}" for row in transactions) == 4 for number in range(1, 26))


def test_expected_ctr_decisions_match_all_scenarios():
    result = CTRAgent(DATA).run()
    expected = load_rows(DATA / "expected_results.csv")

    assert not result.validation_issues
    for row in expected:
        decisions = decisions_for_scenario(result, row["scenario_id"])
        reportable = [decision for decision in decisions if decision.ctr_required]
        assert bool(reportable) is (row["expected_ctr_required"] == "true"), row["scenario_id"]
        assert len(reportable) == int(row["expected_reportable_case_count"]), row["scenario_id"]
    assert len(result.cases) == 19


def test_party_role_totals_match_expected_fixture():
    result = CTRAgent(DATA).run()
    transaction_scenarios = {
        row["transaction_id"]: row["scenario_id"]
        for row in load_rows(DATA / "transactions.csv")
    }
    actual = defaultdict(lambda: [Decimal("0"), Decimal("0")])
    for decision in result.decisions:
        scenario_ids = {transaction_scenarios[item] for item in decision.transaction_ids}
        assert len(scenario_ids) == 1
        scenario_id = next(iter(scenario_ids))
        for party in decision.parties:
            key = (scenario_id, party.party_id, party.role)
            actual[key][0] += party.cash_in
            actual[key][1] += party.cash_out

    expected = defaultdict(lambda: [Decimal("0"), Decimal("0")])
    for row in load_rows(DATA / "expected_party_transaction_roles.csv"):
        key = (row["scenario_id"], row["party_id"], row["role"])
        expected[key][0] += Decimal(row["expected_cash_in"])
        expected[key][1] += Decimal(row["expected_cash_out"])
    assert {key: tuple(value) for key, value in actual.items()} == {
        key: tuple(value) for key, value in expected.items()
    }


def test_threshold_is_strict_and_cash_directions_do_not_net():
    result = CTRAgent(DATA).run()
    exactly_ten_thousand = decisions_for_scenario(result, "S02")
    both_directions_under = decisions_for_scenario(result, "S07")

    assert len(exactly_ten_thousand) == 1
    assert exactly_ten_thousand[0].total_cash_in == 10000
    assert not exactly_ten_thousand[0].ctr_required
    assert len(both_directions_under) == 1
    assert both_directions_under[0].total_cash_in == 6000
    assert both_directions_under[0].total_cash_out == 6000
    assert not both_directions_under[0].ctr_required


def test_on_behalf_roles_do_not_double_report_totals():
    result = CTRAgent(DATA).run()
    company_case = next(case for case in decisions_for_scenario(result, "S14") if case.ctr_required)
    role_amounts = {(party.party_id, party.role): party.cash_in for party in company_case.parties}

    assert company_case.total_cash_in == 11000
    assert role_amounts[("P14A", "2b")] == 6000
    assert role_amounts[("P14B", "2b")] == 5000
    assert role_amounts[("P14C", "2c")] == 11000
    assert sum(role_amounts.values()) == 22000  # Party-role totals are not CTR totals.


def test_independent_businesses_are_not_rolled_up_by_common_owner():
    result = CTRAgent(DATA).run()
    scenario_15 = decisions_for_scenario(result, "S15")
    scenario_25 = decisions_for_scenario(result, "S25")

    assert sum(case.ctr_required for case in scenario_15) == 1
    assert sorted((case.applicable_party_id, case.total_cash_in) for case in scenario_15) == [
        ("P15B", 11000),
        ("P15C", 6000),
    ]
    assert len(scenario_25) == 2
    assert all(case.total_cash_in == 6000 and not case.ctr_required for case in scenario_25)


def test_valid_exemption_removes_transaction_from_aggregation(tmp_path):
    copied_data = tmp_path / "data"
    shutil.copytree(DATA, copied_data)
    transaction_path = copied_data / "transactions.csv"
    rows = load_rows(transaction_path)
    for row in rows:
        if row["transaction_id"] == "T001":
            row["exemption_status"] = "Valid"
    with transaction_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    result = CTRAgent(copied_data).run()
    assert not any(case.ctr_required and "T001" in case.transaction_ids for case in result.decisions)


def test_invalid_branch_is_reported_and_transaction_is_skipped(tmp_path):
    copied_data = tmp_path / "data"
    shutil.copytree(DATA, copied_data)
    transaction_path = copied_data / "transactions.csv"
    rows = load_rows(transaction_path)
    rows[0]["branch_id"] = "UNKNOWN"
    with transaction_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    result = CTRAgent(copied_data).run()
    assert any(issue.code == "UNKNOWN_BRANCH" and issue.transaction_id == "T001" for issue in result.validation_issues)
    assert not any("T001" in decision.transaction_ids for decision in result.decisions)


def test_efile_draft_generates_and_passes_poc_validation(tmp_path):
    xml_path = tmp_path / "sample_efile_draft.xml"
    validation = generate_efile(DATA, xml_path)

    assert validation["validationStatus"] == "VALID_CTRX"
    assert validation["businessRulesValid"]
    assert validation["officialFinCENSchemaValidated"] is True
    assert validation["submissionReady"] is False
    assert validation["caseCount"] == 19
    root = etree.parse(str(xml_path)).getroot()
    ns = {"fc2": "www.fincen.gov/base"}
    assert root.find("fc2:FormTypeCode", ns).text == "CTRX"
    assert root.get("ActivityCount") == "19"
    assert len(root.findall("fc2:Activity", ns)) == 19


def test_efile_validation_rejects_nonreportable_totals(tmp_path):
    xml_path = tmp_path / "sample_efile_draft.xml"
    generate_efile(DATA, xml_path)
    document = etree.parse(str(xml_path))
    ns = {"fc2": "www.fincen.gov/base"}
    for element in document.xpath("//fc2:TotalCashInReceiveAmountText", namespaces=ns):
        if element.text:
            element.text = "10000"
    for element in document.xpath("//fc2:TotalCashOutAmountText", namespaces=ns):
        if element.text:
            element.text = "10000"
    document.write(str(xml_path), encoding="UTF-8", xml_declaration=True, pretty_print=True)

    validation = validate_efile(xml_path, DATA)
    assert not validation["businessRulesValid"]
    assert validation["validationStatus"] == "INVALID_CTRX"
    assert any("neither cash direction exceeds" in error for error in validation["errors"])


def test_transaction_statuses_distinguish_incomplete_and_excluded():
    result = CTRAgent(DATA).run()

    assert result.transaction_statuses["T001"] == "CLASSIFIED"
    assert result.transaction_statuses["T077"] == "NON_CURRENCY"
    assert result.transaction_statuses["T001"] != "INCOMPLETE"


def test_incomplete_transaction_blocks_efile_generation(tmp_path):
    copied_data = tmp_path / "data"
    shutil.copytree(DATA, copied_data)
    transaction_path = copied_data / "transactions.csv"
    rows = load_rows(transaction_path)
    rows[0]["transaction_time"] = ""
    with transaction_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    result = CTRAgent(copied_data).run()
    assert result.transaction_statuses["T001"] == "INCOMPLETE"
    assert result.to_dict()["summary"]["incomplete_transaction_count"] == 1

    xml_path = tmp_path / "blocked.xml"
    validation = generate_efile(copied_data, xml_path)
    assert validation["validationStatus"] == "BLOCKED_INCOMPLETE_INPUT"
    assert validation["incompleteTransactionCount"] == 1
    assert not xml_path.exists()


def test_incomplete_party_does_not_erase_eligible_cash_aggregation(tmp_path):
    copied_data = tmp_path / "data"
    shutil.copytree(DATA, copied_data)
    party_path = copied_data / "parties.csv"
    rows = load_rows(party_path)
    for row in rows:
        if row["party_id"] == "P01A":
            row["tin"] = ""
    with party_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    result = CTRAgent(copied_data).run()
    assert result.transaction_statuses["T001"] == "CLASSIFIED"
    assert not result.validation_issues
    case = next(case for case in result.cases if "T001" in case.transaction_ids)
    assert case.total_cash_in == Decimal("12003.00")
    xml_path = tmp_path / "blocked.xml"
    validation = generate_efile(copied_data, xml_path)
    assert validation["validationStatus"] == "INVALID_CTRX"
    assert not validation["submissionReady"]


def test_effective_rule_version_controls_threshold_and_is_audited(tmp_path):
    rules = json.loads((ROOT / "rules" / "ctr_rules.json").read_text(encoding="utf-8"))
    first = rules["ruleSets"][0]
    first["effectiveTo"] = "2026-12-20"
    second = json.loads(json.dumps(first))
    second["version"] = "CTR-POC-1.1.0"
    second["effectiveFrom"] = "2026-12-21"
    second["effectiveTo"] = None
    second["thresholdAmount"] = "11000.00"
    rules["ruleSets"].append(second)
    rules_path = tmp_path / "versioned_rules.json"
    rules_path.write_text(json.dumps(rules), encoding="utf-8")

    result = CTRAgent(DATA, rules_path).run()
    scenario_three = decisions_for_scenario(result, "S03")
    assert len(scenario_three) == 1
    assert scenario_three[0].total_cash_in == 11000
    assert not scenario_three[0].ctr_required  # strict GT: equal to configured threshold
    assert scenario_three[0].rule_set_version == "CTR-POC-1.1.0"
    assert result.to_dict()["decisions"]
    assert all(
        item["ruleSetVersion"] == "CTR-POC-1.1.0"
        for item in result.to_dict()["decisions"]
    )
    assert result.to_dict()["summary"]["rule_set_versions"] == ["CTR-POC-1.1.0"]

    xml_path = tmp_path / "versioned_sample.xml"
    validation = generate_efile(DATA, xml_path, rules_path)
    assert validation["validationStatus"] == "VALID_CTRX"
    assert validation["ruleSetVersions"] == ["CTR-POC-1.1.0"]
    xml_root = etree.parse(str(xml_path)).getroot()
    ns = {"fc2": "www.fincen.gov/base"}
    assert xml_root.find("fc2:FormTypeCode", ns).text == "CTRX"
    activity_map = json.loads(xml_path.with_suffix(".activity_map.json").read_text(encoding="utf-8"))
    assert all(item["ruleSetVersion"] == "CTR-POC-1.1.0" for item in activity_map["activityMap"])


def test_rule_configuration_rejects_overlapping_effective_periods(tmp_path):
    rules = json.loads((ROOT / "rules" / "ctr_rules.json").read_text(encoding="utf-8"))
    second = json.loads(json.dumps(rules["ruleSets"][0]))
    second["version"] = "CTR-POC-1.1.0"
    second["effectiveFrom"] = "2026-12-20"
    rules["ruleSets"].append(second)
    rules_path = tmp_path / "overlapping_rules.json"
    rules_path.write_text(json.dumps(rules), encoding="utf-8")

    try:
        RuleRegistry(rules_path)
    except RuleConfigurationError as error:
        assert "overlap" in str(error)
    else:
        raise AssertionError("Overlapping effective periods should be rejected")


def test_rule_configuration_requires_explicit_nonempty_fields(tmp_path):
    rules = json.loads((ROOT / "rules" / "ctr_rules.json").read_text(encoding="utf-8"))
    rules["ruleSets"][0]["validPartyRoles"] = []
    rules_path = tmp_path / "incomplete_rules.json"
    rules_path.write_text(json.dumps(rules), encoding="utf-8")

    try:
        RuleRegistry(rules_path)
    except RuleConfigurationError as error:
        assert "validPartyRoles" in str(error)
    else:
        raise AssertionError("Missing rule configuration should be rejected")


def test_missing_effective_ruleset_marks_transactions_incomplete(tmp_path):
    rules = json.loads((ROOT / "rules" / "ctr_rules.json").read_text(encoding="utf-8"))
    rules["ruleSets"][0]["effectiveFrom"] = "2027-01-01"
    rules_path = tmp_path / "future_rules.json"
    rules_path.write_text(json.dumps(rules), encoding="utf-8")

    result = CTRAgent(DATA, rules_path).run()
    assert result.transaction_statuses["T001"] == "INCOMPLETE"
    assert any(issue.code == "RULE_SET_NOT_FOUND" for issue in result.validation_issues)