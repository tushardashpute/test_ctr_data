import csv
import shutil
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT))

from ctr_agent import CTRAgent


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