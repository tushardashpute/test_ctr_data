"""Local A2A 1.0 workflow launcher and batch orchestrator."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import new_text_message
from a2a.types import Role, SendMessageRequest

import ctr_perf

from .state_store import StateStore

PROJECT_DIR = Path(__file__).parents[1]
DEFAULT_PORTS = {
    "detection": 8081,
    "alerts": 8082,
    "efile": 8083,
    "submission": 8084,
    "exceptions": 8085,
    "operations": 8086,
}


def _task_idempotency_key(batch_id: str, stage: str, attempt_version: str) -> str:
    return f"{batch_id}:{stage}:{attempt_version}"


async def _wait_until_ready(base_url: str, process: asyncio.subprocess.Process, timeout: float = 25.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    async with httpx.AsyncClient(timeout=1.5) as http:
        while asyncio.get_running_loop().time() < deadline:
            if process.returncode is not None:
                raise RuntimeError(f"Agent process exited before startup: {base_url}")
            try:
                response = await http.get(f"{base_url}/.well-known/agent-card.json")
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.2)
    raise TimeoutError(f"Agent did not become ready: {base_url}")


async def _send_a2a(
    base_url: str,
    payload: dict[str, Any],
    idempotency_key: str,
    retries: int = 2,
) -> dict[str, Any]:
    request_payload = {**payload, "idempotencyKey": idempotency_key}
    async with httpx.AsyncClient(timeout=90.0) as http:
        resolver = A2ACardResolver(httpx_client=http, base_url=base_url)
        agent_card = await resolver.get_agent_card()
        client = await create_client(
            agent=agent_card,
            client_config=ClientConfig(streaming=False, httpx_client=http),
        )
        try:
            last_error: Exception | None = None
            for attempt in range(retries + 1):
                try:
                    request = SendMessageRequest(
                        message=new_text_message(
                            json.dumps(request_payload, sort_keys=True),
                            media_type="application/json",
                            role=Role.ROLE_USER,
                        )
                    )
                    artifact_text: str | None = None
                    async for event in client.send_message(request):
                        payload_kind = event.WhichOneof("payload")
                        if payload_kind == "task":
                            for artifact in event.task.artifacts:
                                for part in artifact.parts:
                                    if part.WhichOneof("content") == "text":
                                        artifact_text = part.text
                        elif payload_kind == "artifact_update":
                            for part in event.artifact_update.artifact.parts:
                                if part.WhichOneof("content") == "text":
                                    artifact_text = part.text
                    if artifact_text is None:
                        raise RuntimeError(f"A2A agent returned no result artifact: {base_url}")
                    result = json.loads(artifact_text)
                    if result.get("status") in {"FAILED", "FAILED_RETRYABLE"}:
                        raise RuntimeError(result.get("error", "Agent reported a retryable task failure"))
                    return result
                except (httpx.HTTPError, TimeoutError, RuntimeError) as error:
                    last_error = error
                    if attempt >= retries:
                        break
                    # Reuse the same business idempotency key after uncertain outcomes.
                    await asyncio.sleep(min(0.25 * (2**attempt), 2.0))
            raise RuntimeError(f"A2A call failed after retries: {last_error}") from last_error
        finally:
            await client.close()


async def run_batch(args: argparse.Namespace) -> dict[str, Any]:
    batch_id = args.batch_id or f"CTRPOC-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
    ports = {name: args.base_port + index for index, name in enumerate(DEFAULT_PORTS)}
    services: list[asyncio.subprocess.Process] = []
    store = StateStore(args.db)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    py = sys.executable
    use_sftp = bool(getattr(args, "sftp", False))
    sftp_server = None
    if use_sftp:
        from mock_fincen.sftp_server import MockFinCenSftpServer

        sftp_server = MockFinCenSftpServer(
            args.output / "mock_fincen_sftp",
            port=int(getattr(args, "sftp_port", 2222)),
            ack_delay_ms=int(getattr(args, "ack_delay_ms", 500)),
        ).start()
    sampler = ctr_perf.ResourceSampler().start()
    startup_started = ctr_perf.now_ns()
    stages: list[dict[str, Any]] = []

    async def call(stage: str, payload: dict[str, Any]) -> dict[str, Any]:
        started = ctr_perf.now_ns()
        result = await _send_a2a(
            f"http://127.0.0.1:{ports[stage]}",
            payload,
            _task_idempotency_key(batch_id, stage, args.attempt_version),
        )
        stages.append(ctr_perf.stage_metrics(stage, ctr_perf.ms_since(started), result))
        return result

    try:
        for agent_name, port in ports.items():
            process = await asyncio.create_subprocess_exec(
                py,
                "-m",
                "ctr_a2a.service",
                "--agent",
                agent_name,
                "--port",
                str(port),
                "--data",
                str(args.data),
                "--db",
                str(args.db),
                "--output",
                str(args.output),
                "--rules",
                str(args.rules),
                cwd=PROJECT_DIR,
                env=env,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            services.append(process)
        for process, (agent_name, port) in zip(services, ports.items()):
            await _wait_until_ready(f"http://127.0.0.1:{port}", process)

        startup_ms = ctr_perf.ms_since(startup_started)
        batch_started = ctr_perf.now_ns()

        detection = await call("detection", {"action": "DETECT_AND_AGGREGATE", "batchId": batch_id})
        alerts = await call("alerts", {"action": "CREATE_ALERTS", "batchId": batch_id})
        exception_result = await call("exceptions", {"action": "REVIEW_HELD_AGGREGATIONS", "batchId": batch_id})
        operations = await call("operations", {"action": "REFRESH_MVP_COVERAGE", "batchId": batch_id})

        approval_status = "WAITING_FOR_AUTHORIZATION"
        efile: dict[str, Any] = {"status": approval_status}
        submission: dict[str, Any] = {"status": "NOT_SUBMITTED"}
        if args.simulate_approval:
            # Test-only explicit control; not production authorization.
            with store.connect() as db:
                db.execute(
                    "UPDATE ctr_alert SET status='AUTHORIZED' WHERE batch_id=? AND status='CREATED'",
                    (batch_id,),
                )
            efile = await call("efile", {"action": "GENERATE_AND_VALIDATE_POC_XML", "batchId": batch_id})
            if efile.get("status") == "XML_VALIDATED":
                submit_payload: dict[str, Any] = {"action": "MOCK_SUBMIT_AND_ACK", "batchId": batch_id}
                if sftp_server is not None:
                    submit_payload["sftpConfig"] = str(sftp_server.root / "client.json")
                if getattr(args, "sdtm", False):
                    submit_payload["sdtm"] = True
                    submit_payload["confirmRealFiling"] = bool(getattr(args, "confirm_real_filing", False))
                submission = await call("submission", submit_payload)

        if submission.get("status") == "ACKNOWLEDGED_SYNTHETIC":
            store.set_batch_status(batch_id, "ACKNOWLEDGED_SYNTHETIC")
        elif submission.get("status") == "REJECTED_BY_MOCK_FINCEN":
            store.set_batch_status(batch_id, "SUBMISSION_REJECTED")
        elif efile.get("status") == "VALIDATION_FAILED":
            store.set_batch_status(batch_id, "EFILE_VALIDATION_FAILED")
        elif alerts.get("status") == "COMPLETED_WITH_ERRORS":
            store.set_batch_status(batch_id, "ALERTS_PENDING_RETRY")
        elif detection.get("failedTransactions") or detection.get("heldAggregations"):
            store.set_batch_status(batch_id, "COMPLETED_WITH_ERRORS")
        else:
            store.set_batch_status(batch_id, "AWAITING_AUTHORIZATION")

        batch_ms = ctr_perf.ms_since(batch_started)
        performance = ctr_perf.run_metrics(
            batch_id=batch_id,
            input_transactions=int(detection.get("totalTransactions") or 0),
            startup_ms=startup_ms,
            batch_ms=batch_ms,
            stages=stages,
            resources=sampler.stop(),
        )
        with store.connect() as db:
            db.execute(
                """INSERT INTO performance_run(run_id,batch_id,configuration,metrics_json,created_at)
                   VALUES(?,?,?,?,?)""",
                (uuid.uuid4().hex, batch_id, "A2A_MULTI_AGENT", json.dumps(performance), datetime.now(timezone.utc).isoformat()),
            )
        snapshot = store.snapshot(batch_id)
        summary = {
            "performance": performance,
            "batchId": batch_id,
            "architecture": "6 independent A2A 1.0 JSON-RPC agents",
            "attemptVersion": args.attempt_version,
            "agents": {
                "detectionAggregation": detection,
                "exceptionAnalysis": exception_result,
                "alertCreation": alerts,
                "efileCreation": efile,
                "submissionAcknowledgment": submission,
                "mvpOperations": operations,
            },
            "monitoring": snapshot,
            "simulationFlags": {
                "approval": bool(args.simulate_approval),
                "sftp": use_sftp,
                "fincenSubmission": False,
                "llm": False,
                "rag": True,
            },
        }
        args.output.mkdir(parents=True, exist_ok=True)
        summary_path = args.output / f"{batch_id}_workflow.json"
        summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        summary["workflowResultPath"] = str(summary_path)
        return summary
    finally:
        if sftp_server is not None:
            sftp_server.stop()
        for process in services:
            if process.returncode is None:
                process.terminate()
        for process in services:
            try:
                await asyncio.wait_for(process.wait(), timeout=6)
            except TimeoutError:
                process.kill()
                await process.wait()


def _check_ports_free(base_port: int) -> None:
    for port in range(base_port, base_port + len(DEFAULT_PORTS)):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError as error:
                raise RuntimeError(f"Required local A2A port {port} is already in use") from error


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local six-agent CTR A2A POC")
    parser.add_argument("--batch-id")
    parser.add_argument("--attempt-version", default="v1", help="Use a new version only for an intentional reprocess after corrected source data")
    parser.add_argument("--data", type=Path, default=PROJECT_DIR / "data" / "phase1")
    parser.add_argument("--db", type=Path, default=PROJECT_DIR / "data" / "runtime" / "ctr_poc.sqlite")
    parser.add_argument("--output", type=Path, default=PROJECT_DIR / "data" / "runtime")
    parser.add_argument("--rules", type=Path, default=PROJECT_DIR / "rules" / "ctr_rules.json")
    parser.add_argument("--base-port", type=int, default=8081)
    parser.add_argument("--simulate-approval", action="store_true", help="Test-only synthetic approval; not a real filing authorization")
    parser.add_argument("--sftp", action="store_true", help="Submit to the loopback mock FinCEN SFTP server instead of a local file copy")
    parser.add_argument("--sftp-port", type=int, default=2222)
    parser.add_argument("--sdtm", action="store_true", help="Submit to real FinCEN over SDTM. Does nothing unless CTR_SDTM_ENABLED=true and all CTR_SDTM_* settings are present")
    parser.add_argument("--confirm-real-filing", action="store_true", help="Required together with --sdtm for each run")
    parser.add_argument("--ack-delay-ms", type=int, default=500, help="Synthetic mock acknowledgement delay")
    args = parser.parse_args()
    _check_ports_free(args.base_port)
    result = asyncio.run(run_batch(args))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
