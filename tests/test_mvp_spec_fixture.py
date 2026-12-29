"""The MVP's 13-scenario, 100-transaction fixture and its Step 24 baseline (35 CTRs end to end)."""

import asyncio
import csv
import json
from argparse import Namespace
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from ctr_a2a.orchestrator import run_batch
from ctr_a2a.state_store import StateStore
from ctr_agent import CTRAgent
from ctr_reconciliation import reconcile_batch
from generate_mvp_spec_fixture import build

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "rules" / "ctr_rules.json"


@pytest.fixture(scope="module")
def fixture_dir(tmp_path_factory):
    directory = tmp_path_factory.mktemp("mvp_spec")
    build(directory)
    return directory


def _rows(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_fixture_has_exactly_the_specified_shape(fixture_dir):
    rows = _rows(fixture_dir / "transactions.csv")
    per_scenario = Counter(r["scenario_id"] for r in rows)
    assert len(rows) == 100 and len({r["transaction_id"] for r in rows}) == 100
    assert dict(per_scenario) == {
        "S01": 10, "S02": 15, "S03": 10, "S04": 10, "S05": 10, "S06": 10, "S07": 5,
        "S08": 5, "S09": 5, "S10": 5, "S11": 5, "S12": 5, "S13": 5,
    }
    summary = json.loads((fixture_dir / "expected_mvp_summary.json").read_text())
    assert summary["ctrAlertsAfterAggregation"] == 35
    assert sum(summary["expectedCtrsByScenario"].values()) == 35


def test_scenarios_do_not_share_parties_so_nothing_aggregates_across_them(fixture_dir):
    owners: dict[str, set[str]] = {}
    for row in _rows(fixture_dir / "transactions.csv"):
        for key in ("conductor_party_id", "on_behalf_of_party_id"):
            if row[key]:
                owners.setdefault(row[key], set()).add(row["scenario_id"])
    assert all(len(scenarios) == 1 for scenarios in owners.values())


def test_engine_matches_independently_declared_expectation_per_scenario(fixture_dir):
    result = CTRAgent(fixture_dir, RULES).run()
    assert result.validation_issues == []
    assert len(result.transaction_statuses) == 100  # every transaction has an outcome

    scenario_of = {r["transaction_id"]: r["scenario_id"] for r in _rows(fixture_dir / "transactions.csv")}
    actual = Counter()
    for decision in result.cases:
        scenarios = {scenario_of[t] for t in decision.transaction_ids}
        assert len(scenarios) == 1, "a CTR must never mix scenarios"
        actual[scenarios.pop()] += 1
    expected = json.loads((fixture_dir / "expected_mvp_summary.json").read_text())["expectedCtrsByScenario"]
    assert {k: actual.get(k, 0) for k in expected} == expected
    assert sum(actual.values()) == 35


def test_engine_totals_match_expected_amounts_and_never_net_directions(fixture_dir):
    result = CTRAgent(fixture_dir, RULES).run()
    by_party = {d.applicable_party_id: d for d in result.decisions}
    for group in json.loads((fixture_dir / "expected_groups.json").read_text()):
        decision = by_party.get(group["applicablePartyId"])
        if decision is None:
            # Non-currency (S11) and validly exempt (S13) activity is excluded before aggregation.
            assert group["scenario"] in (11, 13) and not group["reportable"] and group["cashIn"] == group["cashOut"] == 0, group
            continue
        assert decision.ctr_required is group["reportable"], group
        assert decision.total_cash_in == Decimal(group["cashIn"]), group
        assert decision.total_cash_out == Decimal(group["cashOut"]), group
    # Scenario 4 spot checks from the specification itself.
    assert by_party["S04P03"].ctr_required is False  # $7,000 in / $6,000 out: not added, not netted
    assert by_party["S04P05"].ctr_required is False  # $9,000 in / $9,000 out
    assert by_party["S09P01"].ctr_required is False  # exactly $10,000
    assert by_party["S12B01"].total_cash_in == Decimal(15_000)  # five $3,000 conductor deposits, one business


def test_full_pipeline_reaches_the_step_24_baseline_of_35(fixture_dir, tmp_path):
    args = Namespace(
        batch_id="MVP-SPEC-BASELINE", attempt_version="v1", data=fixture_dir, db=tmp_path / "mvp.sqlite",
        output=tmp_path / "out", rules=RULES, base_port=18481, simulate_approval=True, sftp=True, sftp_port=0, ack_delay_ms=100,
    )
    result = asyncio.run(run_batch(args))
    agents = result["agents"]
    assert agents["detectionAggregation"]["totalTransactions"] == 100
    assert agents["detectionAggregation"]["candidateCount"] == 35
    assert agents["alertCreation"]["completeAlerts"] == 35
    assert agents["alertCreation"]["pendingReviewAlerts"] == 0
    assert agents["efileCreation"]["status"] == "XML_VALIDATED" and agents["efileCreation"]["reportCount"] == 35
    assert agents["submissionAcknowledgment"]["accepted"] == 35
    assert agents["submissionAcknowledgment"]["officialAckSchemaValidated"] is True

    store = StateStore(args.db)
    expected = json.loads((fixture_dir / "expected_mvp_summary.json").read_text())
    report = reconcile_batch(store, "MVP-SPEC-BASELINE", expected)
    statuses = {c["id"]: c["status"] for c in report["checks"]}
    assert report["reconciled"] is True and statuses["R11"] == "PASS", report["checks"]
    assert report["counts"]["acknowledged"] == 35
    with store.connect() as db:
        bsa = [r["bsa_id"] for r in db.execute("SELECT bsa_id FROM fincen_submission WHERE batch_id=?", ("MVP-SPEC-BASELINE",)).fetchall()]
    assert len(bsa) == 35 and len(set(bsa)) == 35  # 35 unique synthetic BSA IDs, no duplicates
    # Rule execution audit: the threshold rule was evaluated and matched exactly the 35 reportable groups.
    from ctr_audit import rule_executions

    audit = {r["rule_id"]: r for r in rule_executions(store, "MVP-SPEC-BASELINE")}
    assert {"CTR005", "CTR006", "CTR007", "CTR010", "CTR014"} <= set(audit)
    assert audit["CTR007"]["matched_count"] >= 35 and audit["CTR014"]["evaluated_count"] == 100
