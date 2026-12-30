"""100-transaction two-day sample: detection, aggregation, and same-person consolidation."""

from __future__ import annotations

import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from ctr_a2a.agents import AgentConfig, BusinessHandlers
from ctr_a2a.state_store import StateStore
from ctr_agent import CTRAgent
from ctr_mvp.engine import (
    apply_doep_exemptions,
    identify_conductor_groups,
    identify_multi_tin_groups,
    load_designations,
    refresh_mvp_coverage,
)
from ctr_mvp.guide_ops import (
    aggregate_mil_groups,
    identify_common_beneficiary_groups,
    identify_related_tin_groups,
    list_ops_alerts,
    load_related_tin_groups,
)
from generate_sample_100_fixture import DAY1, DAY2, build

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "rules" / "ctr_rules.json"
THRESHOLD = Decimal("10000.00")


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _payload(row: dict[str, Any]) -> dict[str, Any]:
    if isinstance(row.get("payload"), dict):
        return row["payload"]
    try:
        return json.loads(row.get("payload_json") or "{}")
    except json.JSONDecodeError:
        return {}


def _fixture(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("sample_100")
    build(directory)
    return directory


def _load(directory: Path):
    transactions = _rows(directory / "transactions.csv")
    parties = _rows(directory / "parties.csv")
    accounts = {row["account_id"]: row for row in _rows(directory / "accounts.csv")}
    branches = {row["branch_id"] for row in _rows(directory / "branches.csv")}
    relationships = _rows(directory / "relationships.csv")
    designations = load_designations(directory)
    screened_rows = apply_doep_exemptions(transactions, accounts, designations)
    return transactions, parties, accounts, branches, relationships, screened_rows


def test_sample_has_100_keys_split_across_two_days(tmp_path_factory):
    directory = _fixture(tmp_path_factory)
    rows = _rows(directory / "transactions.csv")
    counts = Counter(row["business_date"] for row in rows)
    assert len(rows) == 100
    assert len({row["transaction_id"] for row in rows}) == 100
    assert counts[DAY1] == 50
    assert counts[DAY2] == 50
    summary = json.loads((directory / "expected_summary.json").read_text(encoding="utf-8"))
    assert summary["day1Count"] == 50 and summary["day2Count"] == 50


def test_primary_detection_matches_independent_two_day_expectations(tmp_path_factory):
    directory = _fixture(tmp_path_factory)
    _, parties, accounts, branches, relationships, screened_rows = _load(directory)
    result = CTRAgent(directory, RULES).screen(
        screened_rows,
        {row["party_id"]: row for row in parties},
        accounts,
        branches,
        relationships,
    )
    by_key = {(item.business_date, item.applicable_party_id): item for item in result.decisions}
    expected = json.loads((directory / "expected_primary.json").read_text(encoding="utf-8"))
    for group in expected:
        decision = by_key.get((group["businessDate"], group["applicablePartyId"]))
        if group["cashIn"] == 0 and group["cashOut"] == 0:
            assert decision is None or not decision.ctr_required, group
            continue
        assert decision is not None, group
        assert decision.total_cash_in == Decimal(str(group["cashIn"])), group
        assert decision.total_cash_out == Decimal(str(group["cashOut"])), group
        assert decision.ctr_required is group["reportable"], group
        assert len(decision.transaction_ids) == group["transactionCount"], group

    # Cross-day amounts stay on their own business date.
    assert by_key[(DAY1, "C25A")].ctr_required is False
    assert by_key[(DAY2, "C25A")].ctr_required is False
    assert by_key[(DAY1, "C42A")].total_cash_in == Decimal("6000.00")
    assert by_key[(DAY2, "C42A")].total_cash_in == Decimal("6000.00")
    assert by_key[(DAY1, "C30A")].ctr_required is False
    assert by_key[(DAY2, "C30A")].ctr_required is True
    # Cash-in and cash-out are not netted.
    assert by_key[(DAY1, "C05A")].ctr_required is True
    assert by_key[(DAY1, "C06A")].ctr_required is False
    # Same beneficiary, multiple conductors, same day.
    assert by_key[(DAY1, "C15B")].total_cash_in == Decimal("12000.00")
    assert by_key[(DAY2, "C34B")].total_cash_in == Decimal("12000.00")
    # DOEP designation excludes the day-2 cash deposit.
    assert (DAY2, "C39A") not in by_key or by_key[(DAY2, "C39A")].ctr_required is False


def test_aggregation_methods_match_independent_expectations(tmp_path_factory):
    directory = _fixture(tmp_path_factory)
    transactions, parties, accounts, branches, relationships, screened_rows = _load(directory)
    result = CTRAgent(directory, RULES).screen(
        screened_rows,
        {row["party_id"]: row for row in parties},
        accounts,
        branches,
        relationships,
    )
    incomplete_ids = {tx_id for tx_id, status in result.transaction_statuses.items() if status == "INCOMPLETE"}
    covered = {tx_id for decision in result.cases for tx_id in decision.transaction_ids}
    multi_tin = identify_multi_tin_groups(screened_rows, accounts, parties, THRESHOLD, incomplete_ids)
    related = identify_related_tin_groups(
        screened_rows, accounts, parties, load_related_tin_groups(directory), THRESHOLD, incomplete_ids
    )
    common = identify_common_beneficiary_groups(
        screened_rows, accounts, relationships, THRESHOLD, include_secondary=True, incomplete_ids=incomplete_ids
    )
    conductor = identify_conductor_groups(screened_rows, accounts, THRESHOLD, covered, incomplete_ids)
    mil = aggregate_mil_groups(screened_rows, accounts)
    expected = json.loads((directory / "expected_methods.json").read_text(encoding="utf-8"))

    multi_by_tin = {(row["businessDate"], row["tin"]): row for row in multi_tin}
    related_by_id = {(row["businessDate"], row["tin"]): row for row in related}
    common_by_party = {(row["businessDate"], row["applicablePartyId"]): row for row in common}
    conductor_by_party = {(row["businessDate"], row["applicablePartyId"]): row for row in conductor}
    mil_by_key = {
        (row["business_date"], f"{row['purchaser_party_id']}|{row['beneficiary_party_id']}"): row for row in mil
    }
    primary = {(item.business_date, item.applicable_party_id): item for item in result.decisions}

    for item in expected:
        method = item["method"]
        day = item["businessDate"]
        key = item["key"]
        if method == "MULTI_TIN":
            group = multi_by_tin[(day, key)]
            assert group["ctrRequired"] is item["ctrRequired"], item
            assert group["cashIn"] == Decimal(str(item["cashIn"])), item
        elif method == "RELATED_TIN":
            group = related_by_id[(day, key)]
            assert group["ctrRequired"] is item["ctrRequired"], item
            assert group["cashIn"] == Decimal(str(item["cashIn"])), item
        elif method == "COMMON_BENEFICIARY":
            group = common_by_party[(day, key)]
            assert group["ctrRequired"] is item["ctrRequired"], item
            assert group["cashIn"] == Decimal(str(item["cashIn"])), item
        elif method == "CONDUCTOR":
            group = conductor_by_party[(day, key)]
            assert group["ctrRequired"] is item["ctrRequired"], item
            assert group["cashIn"] == Decimal(str(item["cashIn"])), item
        elif method == "MIL":
            group = mil_by_key.get((day, key))
            if item["ctrRequired"]:
                assert group is not None, item
                assert Decimal(group["cash_amount"]) == Decimal(str(item["cashIn"])), item
            else:
                assert group is None, item
        elif method in {"SAME_BENEFICIARY_MULTI_CONDUCTOR", "JOINT_OWNER_SAME_DAY"}:
            decision = primary[(day, key)]
            assert decision.ctr_required is True, item
            assert decision.total_cash_in == Decimal(str(item["cashIn"])), item
        elif method == "POA_EXCLUDED_FROM_COMMON_BENEFICIARY":
            group = common_by_party.get((day, key))
            assert group is None or group["ctrRequired"] is False, item
        elif method == "CONSOLIDATION_SAME_PERSON":
            continue
        else:
            raise AssertionError(f"Unhandled method {method}")

    # One conductor acting for two parties on the same day is not a primary CTR by itself.
    assert primary[(DAY1, "C17B")].ctr_required is False
    assert primary[(DAY1, "C17C")].ctr_required is False
    assert conductor_by_party[(DAY1, "C17A")]["ctrRequired"] is True


def test_refresh_consolidates_same_person_and_keeps_mil_and_adjustments(tmp_path_factory, tmp_path):
    directory = _fixture(tmp_path_factory)
    ledger = tmp_path / "sample100.sqlite"
    store = StateStore(ledger)
    handlers = BusinessHandlers(
        store,
        AgentConfig(data_dir=directory, db_path=ledger, output_dir=tmp_path / "out", rules_path=RULES),
    )
    detection = handlers.detect_batch({"batchId": "SAMPLE-100"})
    alerts = handlers.create_alerts({"batchId": "SAMPLE-100"})
    snapshot = refresh_mvp_coverage(ledger, directory, actor="admin", batch_id="SAMPLE-100")

    assert detection["totalTransactions"] == 100
    assert alerts["failedAlerts"] == 0
    ops = list_ops_alerts(ledger)
    assert all(str(row["alert_id"]).startswith("ALERT-") for row in ops)

    mil_alerts = [row for row in ops if row["alert_kind"] == "MIL" and row["filing_status"] != "Obsolete"]
    mil_keys = {
        (
            row["business_date"],
            _payload(row).get("purchaser_party_id") or row["party_id"],
            _payload(row).get("beneficiary_party_id") or row["party_id"],
        ): Decimal(str(row.get("cash_amount") or "0"))
        for row in mil_alerts
    }
    assert mil_keys[(DAY1, "C20A", "C20A")] == Decimal("8000.00")
    assert mil_keys[(DAY1, "C23A", "C23A")] == Decimal("4000.00")
    assert mil_keys[(DAY1, "C23A", "C23B")] == Decimal("4000.00")
    assert (DAY1, "C21A", "C21A") not in mil_keys
    assert (DAY1, "C22A", "C22A") not in mil_keys
    assert mil_keys[(DAY2, "C52A", "C52A")] == Decimal("3000.00")
    assert mil_keys[(DAY2, "C53A", "C53A")] == Decimal("10000.00")

    consolidated = [
        row
        for row in ops
        if row["alert_kind"] == "CTR"
        and row["business_date"] == DAY1
        and row["party_id"] == "C24A"
        and _payload(row).get("consolidationKind")
        and row["filing_status"] != "Obsolete"
    ]
    assert consolidated, {
        "note": "same-person MULTI_TIN and COMMON_BENEFICIARY alerts should consolidate",
        "c24": [
            {
                "alertId": row["alert_id"],
                "status": row["filing_status"],
                "kind": _payload(row).get("aggregationKind"),
                "consolidation": _payload(row).get("consolidationKind"),
            }
            for row in ops
            if row["party_id"] in {"C24A", "C24B"}
        ],
        "snapshot": snapshot.get("consolidatedAlerts"),
    }

    with store.connect() as db:
        applied = [
            dict(row)
            for row in db.execute("SELECT transaction_id, adjusted_amount, status FROM amount_adjustment").fetchall()
        ]
        orphans = [dict(row) for row in db.execute("SELECT transaction_id, reason FROM orphan_adjustment").fetchall()]
    assert any(row["transaction_id"] == "T049" and row["status"] == "APPLIED" for row in applied)
    assert any(row["transaction_id"] == "T999" for row in orphans)

    # After the 9,999 -> 10,001 correction, aggregation should treat C28A as reportable.
    adjusted_ctr = [
        row
        for row in ops
        if row["alert_kind"] == "CTR"
        and row["party_id"] == "C28A"
        and row["filing_status"] != "Obsolete"
    ]
    assert adjusted_ctr, "amount adjustment that crosses $10,000 should produce a CTR alert"
    assert any(Decimal(str(row.get("cash_amount") or "0")) == Decimal("10001.00") for row in adjusted_ctr)

    c37_live = [
        row
        for row in ops
        if row["alert_kind"] == "CTR"
        and row["party_id"] == "C37A"
        and row["filing_status"] != "Obsolete"
    ]
    assert c37_live
    assert all(Decimal(str(row.get("cash_amount") or "0")) == Decimal("12000.00") for row in c37_live)
    assert not any(_payload(row).get("consolidationKind") for row in c37_live)
