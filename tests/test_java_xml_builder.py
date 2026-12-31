"""The Java CTRX builder must produce exactly the same bytes as the Python builder (the reference)."""
import copy
import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from ctr_agent import CTRAgent
from ctr_fincen_xml import build_ctrx_xml, write_ctrx_file
from ctr_fincen_xml_java import build_request, build_with_java

ROOT = Path(__file__).resolve().parents[1]
FIXED_DAY = date(2026, 12, 31)
pytestmark = pytest.mark.skipif(shutil.which("javac") is None, reason="JDK not installed")


@pytest.fixture(scope="module")
def classes(tmp_path_factory):
    out = tmp_path_factory.mktemp("javabuilder")
    subprocess.run(["javac", "-d", str(out), *map(str, (ROOT / "java-xml" / "src").rglob("*.java"))], check=True)
    os.environ["CTR_XML_JAVA_CLASSES"] = str(out)
    yield out
    os.environ.pop("CTR_XML_JAVA_CLASSES", None)


def _datasets():
    return [d for d in ("data/ui_multidate", "data/sample_100", "data/phase1") if (ROOT / d / "transactions.csv").exists()]


@pytest.mark.parametrize("folder", _datasets())
def test_java_output_is_byte_identical(classes, tmp_path, folder):
    data = ROOT / folder
    decisions = [d for d in CTRAgent(data).run().decisions if d.ctr_required]
    assert decisions, folder
    py_doc, py_meta = build_ctrx_xml(data, decisions, filing_date=FIXED_DAY)
    py_file = write_ctrx_file(py_doc, tmp_path / "py.xml")
    java_file = tmp_path / "java.xml"
    java_meta = build_with_java(build_request(data, decisions, filing_date=FIXED_DAY), java_file)
    assert java_file.read_bytes() == py_file.read_bytes()
    for key in ("activityCount", "partyCount", "totalAmount", "formTypeCode", "transmitterControlCode"):
        assert java_meta[key] == py_meta[key], key
    assert java_meta["activityMap"] == py_meta["activityMap"]


def test_amendment_branch_matches(classes, tmp_path):
    data = ROOT / "data" / "ui_multidate"
    decisions = [copy.copy(d) for d in CTRAgent(data).run().decisions if d.ctr_required][:2]
    decisions[0].amends_prior, decisions[0].prior_bsa_id = True, "31509400621862"
    py_doc, _ = build_ctrx_xml(data, decisions, filing_date=FIXED_DAY)
    expected = write_ctrx_file(py_doc, tmp_path / "py.xml").read_bytes()
    build_with_java(build_request(data, decisions, filing_date=FIXED_DAY), tmp_path / "j.xml")
    assert (tmp_path / "j.xml").read_bytes() == expected
    assert b"EFilingPriorDocumentNumber" in expected


def test_no_reportable_cases_and_special_characters(classes, tmp_path):
    data = ROOT / "data" / "ui_multidate"
    py_doc, _ = build_ctrx_xml(data, [], filing_date=FIXED_DAY)
    expected = write_ctrx_file(py_doc, tmp_path / "py.xml").read_bytes()
    build_with_java(build_request(data, [], filing_date=FIXED_DAY), tmp_path / "j.xml")
    assert (tmp_path / "j.xml").read_bytes() == expected
    decisions = [d for d in CTRAgent(data).run().decisions if d.ctr_required][:1]
    request = build_request(data, decisions, filing_date=FIXED_DAY)
    for party in request["parties"]:
        party["legal_name"] = party["last_name"] = "O'Neil & Sons <Ltd> \u00e9\u00fc"
        party["occupation"] = "Caf\u00e9 \"owner\""
    # same mutation for the Python builder: write the changed CSV copy
    import csv
    folder = tmp_path / "copy"
    shutil.copytree(data, folder)
    with (folder / "parties.csv").open(newline="", encoding="utf-8") as h:
        rows = list(csv.DictReader(h)); fields = list(rows[0].keys())
    for r in rows:
        r["legal_name"] = r["last_name"] = "O'Neil & Sons <Ltd> \u00e9\u00fc"; r["occupation"] = "Caf\u00e9 \"owner\""
    with (folder / "parties.csv").open("w", newline="", encoding="utf-8") as h:
        w = csv.DictWriter(h, fieldnames=fields); w.writeheader(); w.writerows(rows)
    py_doc, _ = build_ctrx_xml(folder, decisions, filing_date=FIXED_DAY)
    expected = write_ctrx_file(py_doc, tmp_path / "py2.xml").read_bytes()
    build_with_java(build_request(folder, decisions, filing_date=FIXED_DAY), tmp_path / "j2.xml")
    assert (tmp_path / "j2.xml").read_bytes() == expected


def test_java_engine_reports_missing_classes_clearly(monkeypatch, tmp_path):
    monkeypatch.setenv("CTR_XML_JAVA_CLASSES", str(tmp_path / "nowhere"))
    with pytest.raises(RuntimeError, match="build.sh"):
        build_with_java({}, tmp_path / "x.xml")


def test_engine_selection(monkeypatch):
    import shutil as _shutil
    import ctr_fincen_xml_java as bridge

    monkeypatch.delenv("CTR_XML_ENGINE", raising=False)
    assert bridge.engine() == "auto"
    monkeypatch.setenv("CTR_XML_ENGINE", "python")
    assert bridge.resolve_engine() == "python"
    monkeypatch.setenv("CTR_XML_ENGINE", "bogus")
    with pytest.raises(RuntimeError):
        bridge.engine()
    monkeypatch.setenv("CTR_XML_ENGINE", "auto")
    monkeypatch.setattr(bridge.shutil, "which", lambda name: None)
    with pytest.warns(RuntimeWarning):
        assert bridge.resolve_engine() == "python"
    monkeypatch.setenv("CTR_XML_ENGINE", "java")
    with pytest.raises(RuntimeError):
        bridge.build_with_java({}, Path("/tmp/never.xml"))


def test_auto_picks_java_when_available(monkeypatch):
    import ctr_fincen_xml_java as bridge

    monkeypatch.setenv("CTR_XML_ENGINE", "auto")
    assert bridge.resolve_engine() == "java"
