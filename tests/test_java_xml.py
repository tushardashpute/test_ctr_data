"""Contract test: the Java (JDK-only) validator must reach the same verdict as the Python/lxml validator on the same files."""
import json
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from ctr_fincen_schema import ACK_SCHEMA_NAME, CTR_SCHEMA_NAME, validate_against_schema

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("javac") is None, reason="JDK not installed")


@pytest.fixture(scope="module")
def classes(tmp_path_factory):
    out = tmp_path_factory.mktemp("javaxml")
    subprocess.run(["javac", "-d", str(out), *map(str, (ROOT / "java-xml" / "src").rglob("*.java"))], check=True)
    return out


def _java(classes, kind, *files):
    run = subprocess.run(["java", "-cp", str(classes), "ctr.xml.CtrxValidator", str(ROOT / "schemas" / "fincen"), kind, *map(str, files)],
                         capture_output=True, text=True)
    return [json.loads(line) for line in run.stdout.splitlines()]


def _ctr_files():
    return [ROOT / "data" / "sample_efile_draft.xml", *sorted((ROOT / "data" / "runtime" / "outbound").glob("*.xml"))[:5]]


def test_same_verdict_on_ctr_files(classes):
    files = [f for f in _ctr_files() if f.exists()]
    assert files
    for file, result in zip(files, _java(classes, "ctrx", *files)):
        py_valid, _ = validate_against_schema(file, CTR_SCHEMA_NAME)
        assert result["valid"] == py_valid, (file.name, result["errors"][:1])
        if file.name == "sample_efile_draft.xml":
            assert py_valid is True


def test_same_verdict_on_acknowledgements(classes):
    files = [ROOT / "data" / "sample_ack.xml"]
    for file, result in zip(files, _java(classes, "ack", *files)):
        py_valid, _ = validate_against_schema(file, ACK_SCHEMA_NAME)
        assert result["valid"] == py_valid, file.name


@pytest.mark.parametrize("mutation", [
    ("form code", lambda t: t.replace("<fc2:FormTypeCode>CTRX</fc2:FormTypeCode>", "<fc2:FormTypeCode>NOPE</fc2:FormTypeCode>")),
    ("missing form code", lambda t: t.replace("<fc2:FormTypeCode>CTRX</fc2:FormTypeCode>", "")),
    ("bad count", lambda t: __import__("re").sub(r'ActivityCount="\d+"', 'ActivityCount="x"', t, count=1)),
    ("not xml", lambda t: t[: len(t) // 2]),
])
def test_both_reject_the_same_broken_files(classes, tmp_path, mutation):
    name, change = mutation
    source = (ROOT / "data" / "sample_efile_draft.xml").read_text(encoding="utf-8")
    broken = tmp_path / "broken.xml"
    broken.write_text(change(source), encoding="utf-8")
    java = _java(classes, "ctrx", broken)[0]
    try:
        py_valid, _ = validate_against_schema(broken, CTR_SCHEMA_NAME)
    except Exception:  # lxml raises on malformed XML
        py_valid = False
    assert java["valid"] is False and py_valid is False, name
    assert java["errors"], "the Java validator must say why"


def test_external_entities_are_not_fetched(classes, tmp_path):
    evil = tmp_path / "evil.xml"
    evil.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "http://127.0.0.1:9/never">]><x>&e;</x>')
    result = _java(classes, "ctrx", evil)[0]
    assert result["valid"] is False


def test_http_service_validates_and_rejects(classes):
    port = 18090
    server = subprocess.Popen(["java", "-cp", str(classes), "ctr.xml.ValidatorServer", str(ROOT / "schemas" / "fincen"), str(port)],
                              stdout=subprocess.PIPE, text=True)
    try:
        assert "listening" in server.stdout.readline()
        base = f"http://127.0.0.1:{port}"
        assert json.load(urllib.request.urlopen(base + "/health"))["status"] == "ok"
        good = (ROOT / "data" / "sample_efile_draft.xml").read_bytes()
        reply = json.load(urllib.request.urlopen(urllib.request.Request(base + "/validate?schema=ctrx", data=good, method="POST")))
        assert reply["valid"] is True
        bad = urllib.request.Request(base + "/validate", data=b"<a/>", method="POST")
        assert json.load(urllib.request.urlopen(bad))["valid"] is False
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(base + "/validate")
        assert error.value.code == 405
    finally:
        server.terminate()
        server.wait(timeout=10)
