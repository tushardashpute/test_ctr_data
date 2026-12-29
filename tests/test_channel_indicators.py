from pathlib import Path

from lxml import etree

from ctr_efile import generate_efile
from generate_mvp_spec_fixture import build

ROOT = Path(__file__).resolve().parents[1]
NS = {"fc2": "www.fincen.gov/base"}


def _indicators(xml_path):
    result = []
    for detail in etree.parse(str(xml_path)).getroot().iter("{www.fincen.gov/base}CurrencyTransactionActivity"):
        result.append({child.tag.split("}")[1]: (child.text or "") for child in detail if child.tag.endswith("Indicator")})
    return result


def test_atm_and_night_deposit_indicators_are_set_and_still_schema_valid(tmp_path):
    data_dir = tmp_path / "data"
    build(data_dir)
    xml_path = tmp_path / "mvp.xml"
    validation = generate_efile(data_dir, xml_path)
    assert validation.get("officialFinCENSchemaValidated") is True, validation.get("errors")
    rows = _indicators(xml_path)
    assert any(r["ATMIndicator"] == "Y" for r in rows), "an ATM transaction must set ATMIndicator"
    assert any(r["NightDepositIndicator"] == "Y" for r in rows), "a night deposit must set NightDepositIndicator"
    assert any(r["ATMIndicator"] == "" for r in rows), "reports without ATM transactions must leave it empty"
    assert all(r["AggregateTransactionIndicator"] == "" for r in rows)


def test_atm_deposits_with_no_known_conductor_still_aggregate_to_the_account_owner(tmp_path):
    """No conductor is recorded for ATM/night deposits, so the account owner is recorded as the person on whose behalf (2c)."""
    import csv

    from ctr_agent import CTRAgent

    data_dir = tmp_path / "data"
    build(data_dir)
    path = data_dir / "transactions.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
    for row in rows:
        if row["channel"] == "ATM":
            row["conductor_party_id"] = ""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    result = CTRAgent(data_dir, ROOT / "rules" / "ctr_rules.json").run()
    decision = next(d for d in result.decisions if d.applicable_party_id == "S07P01")
    assert decision.ctr_required and str(decision.total_cash_in) == "12500.00"
    assert {p.role for p in decision.parties if p.party_id == "S07P01"} == {"2c"}
