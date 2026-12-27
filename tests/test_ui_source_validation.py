from pathlib import Path

from ctr_columns import REFERENCE_COLUMNS
from ctr_ui.source_validation import describe_missing_party_field, validate_loaded_data


DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "phase1"
SCENARIO_DIR = Path(__file__).resolve().parents[1] / "data"


def test_phase1_loaded_data_reports_missing_party_tins() -> None:
    result = validate_loaded_data(DATA_DIR)
    party_issues = result["issuesByCategory"]["Party"]
    missing_tins = [row for row in party_issues if row["Missing field"] == "TIN"]
    assert {row["Record ID"] for row in missing_tins} == {"P031", "P032", "P033", "P034", "P035"}
    assert all(row["What is missing"].startswith("Party ") and "missing TIN" in row["What is missing"] for row in missing_tins)
    assert result["issuesByCategory"]["Account"] == []
    assert result["issuesByCategory"]["Branch"] == []
    assert result["issuesByCategory"]["Relationship"] == []
    person_tins = [
        row for row in result["issuesByCategory"]["Person involved"] if row["Missing field"] == "TIN"
    ]
    assert {row["Record ID"] for row in person_tins} == {"P031", "P032", "P033", "P034", "P035"}
    assert all("2a" in row["FinCEN item"] for row in person_tins)
    assert result["loadedCounts"]["parties"] >= 35
    assert result["loadedCounts"]["accounts"] >= 35
    assert result["loadedCounts"]["relationships"] >= 35
    assert result["loadedCounts"]["branches"] >= 4
    assert result["roleCounts"]["2a"] > 0


def test_scenario_fixture_identifies_2b_and_2c_persons() -> None:
    result = validate_loaded_data(SCENARIO_DIR)
    assert result["roleCounts"]["2a"] > 0
    assert result["roleCounts"]["2b"] > 0
    assert result["roleCounts"]["2c"] > 0
    assert result["issuesByCategory"]["Relationship"] == []


def test_missing_party_field_label_is_plain_language() -> None:
    assert describe_missing_party_field("P033.tin") == "Party P033 is missing TIN"


def test_reference_columns_are_considered_in_loaded_flow() -> None:
    result = validate_loaded_data(SCENARIO_DIR)
    assert result["consideredColumns"] == REFERENCE_COLUMNS
    from ctr_ingest import load_source_extract
    extract = load_source_extract(SCENARIO_DIR)
    for column in REFERENCE_COLUMNS["customer"]:
        assert column in extract["parties"][0]
    for column in REFERENCE_COLUMNS["deposit_account"]:
        assert column in extract["accounts"][0]
    for column in REFERENCE_COLUMNS["branch_office"]:
        assert column in extract["branches"][0]
    for column in REFERENCE_COLUMNS["customer_place"]:
        assert column in extract["addresses"][0]
    for column in REFERENCE_COLUMNS["account_holder"]:
        assert column in extract["relationships"][0]
    for column in REFERENCE_COLUMNS["activity_code"]:
        assert column in extract["transactionTypes"][0]
    for column in REFERENCE_COLUMNS["activity_code_map"]:
        assert column in extract["transactionTypeMaps"][0]
    for column in REFERENCE_COLUMNS["cash_activity"]:
        assert column in extract["transactions"][0]


def test_relationship_and_person_involved_gaps_are_reported(tmp_path: Path) -> None:
    (tmp_path / "parties.csv").write_text(
        "party_id,party_type,legal_name,first_name,last_name,tin_type,tin,date_of_birth,address,city,state,zip,country,occupation,identification_type,identification_number,identification_issuing_state\n"
        "P100,Individual,Synthetic Person P100,Synthetic,P100,SSN,TEST-ONLY-P100,1980-01-01,100 Synthetic Test Street,Atlanta,GA,30301,US,Synthetic test fixture,Synthetic test ID,TEST-P100,GA\n"
        "P200,Individual,Synthetic Person P200,Synthetic,P200,SSN,TEST-ONLY-P200,1980-01-01,100 Synthetic Test Street,Atlanta,GA,30301,US,Synthetic test fixture,Synthetic test ID,TEST-P200,GA\n",
        encoding="utf-8",
    )
    (tmp_path / "accounts.csv").write_text(
        "account_id,account_type,primary_owner_party_id,account_number,currency,status\n"
        "A100,Personal,P100,TEST-ACCOUNT-A100,USD,Open\n",
        encoding="utf-8",
    )
    (tmp_path / "relationships.csv").write_text(
        "account_id,party_id,relationship_type\n",
        encoding="utf-8",
    )
    (tmp_path / "branches.csv").write_text(
        "branch_id,institution_id,name,address,city,state,zip,country\n"
        "B01,TEST-FI,Synthetic Branch,100 Synthetic Test Street,Atlanta,GA,30301,US\n",
        encoding="utf-8",
    )
    (tmp_path / "transactions.csv").write_text(
        "transaction_id,scenario_id,transaction_date,business_date,transaction_time,account_id,branch_id,channel,transaction_type,direction,transaction_amount,currency_amount,currency,currency_involved,conductor_party_id,on_behalf_of_party_id,transaction_status,exemption_status\n"
        "T100,S100,2026-12-21,2026-12-21,09:00:00,A100,B01,Teller,Deposit,cash-in,12000.00,12000.00,USD,true,P200,,Posted,None\n",
        encoding="utf-8",
    )
    result = validate_loaded_data(tmp_path)
    relationship_messages = [row["What is missing"] for row in result["issuesByCategory"]["Relationship"]]
    person_messages = [row["What is missing"] for row in result["issuesByCategory"]["Person involved"]]
    assert any("no OWNER or JOINT_OWNER relationship" in message for message in relationship_messages)
    assert any("2b conductor" in message or "no owner relationship" in message for message in person_messages)
