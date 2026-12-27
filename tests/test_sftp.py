import json
import re
from pathlib import Path

import paramiko
import pytest

from ctr_sftp import HostKeyMismatch, SftpSubmitter
from mock_fincen.sftp_server import MockFinCenSftpServer, require_loopback

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "data" / "sample_efile_draft.xml"


@pytest.fixture()
def server(tmp_path):
    srv = MockFinCenSftpServer(tmp_path / "sftp", port=0, ack_delay_ms=50).start()
    yield srv
    srv.stop()


def _client(server, **overrides):
    return SftpSubmitter({**server.client_config(), **overrides})


def _submit(server, tmp_path, name, content: bytes):
    local = tmp_path / name
    local.write_bytes(content)
    client = _client(server)
    upload = client.upload(local)
    result = client.fetch_status(name, tmp_path / "down", timeout_seconds=20)
    return upload, result


def test_valid_batch_is_accepted_with_official_ack_and_bsa_ids(server, tmp_path):
    upload, result = _submit(server, tmp_path, "CTRX.valid.xml", SAMPLE.read_bytes())
    assert upload["alreadyPresent"] is False and result["ackWaitMs"] >= 0
    assert result["status"]["status"] in {"ACCEPTED", "ACCEPTED_WITH_WARNINGS"}
    review = json.loads(Path(result["files"]["ack.json"]).read_text())
    activities = len(re.findall(r"<(?:\w+:)?Activity\b", SAMPLE.read_text()))
    assert len(review["reports"]) == activities > 0
    assert review["officialAckSchemaValidated"] is True
    assert len({r["bsaId"] for r in review["reports"]}) == activities  # unique synthetic BSA IDs
    assert Path(result["files"]["ack.xml"]).exists()


def test_invalid_xml_is_rejected_without_acknowledgement_or_bsa_ids(server, tmp_path):
    _, result = _submit(server, tmp_path, "CTRX.bad.xml", b"<not-a-ctr-batch/>")
    assert result["status"]["status"] == "REJECTED"
    assert result["status"]["errors"] and result["status"]["bsaIds"] == 0
    assert "ack.xml" not in result["files"]


def test_malformed_xml_is_rejected_not_a_server_crash(server, tmp_path):
    _, result = _submit(server, tmp_path, "CTRX.broken.xml", b"<unclosed")
    assert result["status"]["status"] == "REJECTED"


def test_accepted_with_warnings_when_a_us_zip_is_not_numeric(server, tmp_path):
    text = SAMPLE.read_text()
    changed = re.sub(r"(<(?:\w+:)?RawZIPCode>)\d+(</)", r"\g<1>12AB5\g<2>", text, count=1)
    assert changed != text
    _, result = _submit(server, tmp_path, "CTRX.warn.xml", changed.encode())
    assert result["status"]["status"] == "ACCEPTED_WITH_WARNINGS"
    assert result["status"]["warningCount"] >= 1


def test_wrong_host_key_is_refused_before_credentials_are_sent(server, tmp_path):
    local = tmp_path / "CTRX.x.xml"
    local.write_bytes(SAMPLE.read_bytes())
    with pytest.raises(HostKeyMismatch):
        _client(server, hostKeyFingerprint="SHA256:" + "0" * 64).upload(local)
    assert not list((server.root / "submissions").glob("*.xml"))


def test_wrong_password_is_refused(server, tmp_path):
    local = tmp_path / "CTRX.x.xml"
    local.write_bytes(SAMPLE.read_bytes())
    with pytest.raises((paramiko.AuthenticationException, RuntimeError)):
        _client(server, password="wrong").upload(local, retries=0)


def test_non_loopback_destination_is_rejected():
    with pytest.raises(ValueError, match="non-loopback"):
        require_loopback("8.8.8.8")
    with pytest.raises(ValueError, match="non-loopback"):
        SftpSubmitter({"host": "8.8.8.8", "port": 22, "username": "u", "password": "p", "hostKeyFingerprint": "x"})


def test_uncertain_upload_is_reconciled_instead_of_resubmitted(server, tmp_path):
    name = "CTRX.once.xml"
    local = tmp_path / name
    local.write_bytes(SAMPLE.read_bytes())
    first = _client(server).upload(local)
    # The caller never saw the response and tries again: the remote copy is detected, nothing is re-sent.
    second = _client(server).upload(local)
    assert first["alreadyPresent"] is False and second["alreadyPresent"] is True
    _client(server).fetch_status(name, tmp_path / "down", timeout_seconds=20)
    assert len(list((server.root / "acks").glob("*.status.json"))) == 1  # processed exactly once


def test_clients_cannot_delete_or_write_outside_submissions(server, tmp_path):
    client = _client(server)._connect()
    try:
        with pytest.raises(IOError):
            client.open("/acks/forged.status.json", "wb")
        with pytest.raises(IOError):
            client.remove("/acks/anything")
    finally:
        client.get_channel().get_transport().close()


def test_full_pipeline_over_sftp_acknowledges_30_reports_and_reconciles(tmp_path):
    """Six real agent processes + loopback SFTP: 100 transactions -> 30 filed reports -> 30 BSA IDs."""
    import asyncio
    from argparse import Namespace

    from ctr_a2a.orchestrator import run_batch
    from ctr_a2a.state_store import StateStore
    from ctr_reconciliation import reconcile_batch

    args = Namespace(
        batch_id="PHASE1-SFTP-E2E", attempt_version="v1", data=ROOT / "data" / "phase1",
        db=tmp_path / "sftp.sqlite", output=tmp_path / "out", rules=ROOT / "rules" / "ctr_rules.json",
        base_port=18381, simulate_approval=True, sftp=True, sftp_port=0, ack_delay_ms=100,
    )
    result = asyncio.run(run_batch(args))
    submission = result["agents"]["submissionAcknowledgment"]
    assert result["simulationFlags"]["sftp"] is True
    assert submission["transport"] == "SFTP_MOCK" and submission["status"] == "ACKNOWLEDGED_SYNTHETIC"
    assert submission["accepted"] == 30 and submission["officialAckSchemaValidated"] is True
    assert submission["sftpUploadMs"] > 0 and submission["ackWaitMs"] >= 100  # synthetic delay is measured separately
    assert submission["uploadAlreadyPresent"] is False
    report = reconcile_batch(StateStore(args.db), "PHASE1-SFTP-E2E")
    assert report["reconciled"] is True
    assert report["counts"]["acknowledged"] == 30


def test_rejected_submission_records_failure_and_creates_no_bsa_ids(tmp_path, server):
    """If the mock rejects the file, the agent must not record acknowledgements and must surface the reason."""
    from ctr_a2a.agents import AgentConfig, BusinessHandlers
    from ctr_a2a.state_store import StateStore
    from ctr_reconciliation import reconcile_batch

    db = tmp_path / "rej.sqlite"
    store = StateStore(db)
    handlers = BusinessHandlers(store, AgentConfig(ROOT / "data" / "phase1", db, tmp_path / "out", ROOT / "rules" / "ctr_rules.json"))
    handlers.detect_batch({"batchId": "REJ"})
    handlers.create_alerts({"batchId": "REJ"})
    with store.connect() as db_conn:
        db_conn.execute("UPDATE ctr_alert SET status='AUTHORIZED' WHERE batch_id=? AND status='CREATED'", ("REJ",))
    efile = handlers.create_efile({"batchId": "REJ"})
    assert efile["status"] == "XML_VALIDATED"
    # Corrupt the validated file after validation, as a transport or storage fault would.
    Path(efile["efilePath"]).write_text("<not-a-ctr-batch/>", encoding="utf-8")

    result = handlers.mock_submit({"batchId": "REJ", "sftpConfig": str(server.root / "client.json")})

    assert result["status"] == "REJECTED_BY_MOCK_FINCEN" and result["accepted"] == 0
    assert result["rejectionErrors"]
    snapshot = store.snapshot("REJ")
    assert snapshot["batch"]["status"] == "SUBMISSION_REJECTED"
    assert snapshot["submissionCounts"] == {}
    assert any(e["error_code"] == "SUBMISSION_REJECTED" for e in snapshot["errors"])
    report = reconcile_batch(store, "REJ")
    assert report["counts"]["acknowledged"] == 0
