import json
import sys
from pathlib import Path

from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ctr_efile import generate_efile
from ctr_fincen_ack import write_acknowledgement
from ctr_rag import retrieve


DATA = ROOT / "data"
NS = {"fc2": "www.fincen.gov/base"}


def test_ctrx_batch_uses_official_party_and_activity_structure(tmp_path):
    xml_path = tmp_path / "ctrx.xml"
    validation = generate_efile(DATA, xml_path)
    assert validation["validationStatus"] == "VALID_CTRX"
    root = etree.parse(str(xml_path)).getroot()
    activity = root.find("fc2:Activity", NS)
    party_types = [
        party.findtext("fc2:ActivityPartyTypeCode", namespaces=NS)
        for party in activity.findall("fc2:Party", NS)
    ]
    assert party_types[:4] == ["35", "37", "30", "8"]
    assert "34" in party_types
    assert set(party_types) & {"50", "17", "23"}
    transmitter_ids = [
        node.findtext("fc2:PartyIdentificationTypeCode", namespaces=NS)
        for node in activity.findall("fc2:Party", NS)[0].findall("fc2:PartyIdentification", NS)
    ]
    assert transmitter_ids == ["4", "28"]
    tcc = activity.findall("fc2:Party", NS)[0].findall("fc2:PartyIdentification", NS)[1]
    assert tcc.findtext("fc2:PartyIdentificationNumberText", namespaces=NS) == "TBSATEST"


def test_mock_ack_follows_official_acknowledgement_format(tmp_path):
    xml_path = tmp_path / "ctrx.xml"
    generate_efile(DATA, xml_path)
    ack_path = tmp_path / "ack.xml"
    review = write_acknowledgement(xml_path, ack_path, "TEST-ACK")
    assert ack_path.read_text(encoding="utf-8").splitlines()[0] == '<?xml version="1.0" encoding="UTF-8"?>'
    root = etree.parse(str(ack_path)).getroot()
    assert root.tag == "EFilingBatchXML"
    assert root.get("StatusCode") == "A"
    activities = root.find("EFilingSubmissionXML").findall("EFilingActivityXML")
    assert len(activities) == 19
    assert all(len(activity.findtext("BSAID")) == 14 for activity in activities)
    assert all(activity.find("EFilingActivityErrorXML") is not None for activity in activities)
    assert review["officialAckSchemaValidated"] is True
    sidecar = json.loads(ack_path.with_suffix(".json").read_text(encoding="utf-8"))
    assert sidecar["officialAckFormat"] is True


def test_rag_retrieves_official_ctr_xml_guidance():
    hits = retrieve("EFilingBatchXML FormTypeCode CTRX acknowledgement BSAID")
    assert hits
    assert any("FinCEN CTR XML Schema User Guide" in hit["title"] for hit in hits)
    assert all(hit["sourceUrl"].startswith("https://") for hit in hits)


def test_concurrent_schema_preparation_never_races(tmp_path):
    """Parallel agents must be able to prepare the working schema copy at the same time."""
    import shutil
    from concurrent.futures import ThreadPoolExecutor

    import ctr_fincen_schema as schema

    for stale in schema.OFFICIAL_SCHEMA_DIR.glob("_local_*"):
        shutil.rmtree(stale, ignore_errors=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: schema.prepare_local_schemas(), range(8)))
    assert len(set(results)) == 1 and (results[0] / schema.CTR_SCHEMA_NAME).exists()
    assert not list(schema.OFFICIAL_SCHEMA_DIR.glob("_local_tmp_*")), "staging directories must not be left behind"
