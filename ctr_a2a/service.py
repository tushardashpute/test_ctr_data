"""Run one independent A2A 1.0 JSON-RPC agent process."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from a2a.helpers import get_message_text, new_task_from_user_message, new_text_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill, TaskState
from starlette.applications import Starlette

from ctr_logging import get_logger, log_event, safe_exception
from ctr_rules import DEFAULT_RULES_PATH
from .agents import AgentConfig, BusinessHandlers
from .state_store import StateStore

AGENT_SKILLS = {
    "detection": ("detection_aggregation", "Detection & Aggregation", "Validate, classify and aggregate synthetic currency transactions."),
    "alerts": ("alert_creation", "Alert Creation", "Create idempotent CTR alerts from persisted candidates."),
    "efile": ("efile_creation", "E-File Creation", "Create and validate official FinCEN CTRX XML for authorized alerts."),
    "submission": ("submission_acknowledgment", "Submission & Acknowledgment", "Use local mock transport and produce official-format FinCEN acknowledgement XML."),
    "exceptions": ("exception_analysis", "Exception Analysis", "Route held work to manual review with official FinCEN RAG citations."),
    "operations": ("mvp_operations", "MVP Operations", "Cover MIL, DOEP, workflow, audit, retention, reporting, and automated local filing."),
}


class CTRAgentExecutor(AgentExecutor):
    def __init__(self, agent_name: str, store: StateStore, handlers: BusinessHandlers):
        self.agent_name = agent_name
        self.store = store
        self.handlers = handlers
        self.log = get_logger(agent_name)
        self.operation = {
            "detection": handlers.detect_batch,
            "alerts": handlers.create_alerts,
            "efile": handlers.create_efile,
            "submission": handlers.mock_submit,
            "exceptions": handlers.exception_review,
            "operations": handlers.run_mvp_operations,
        }[agent_name]

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        if context.current_task is None:
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        await updater.update_status(TaskState.TASK_STATE_WORKING, new_text_message("Working"))
        batch_id = "UNKNOWN"
        idem_key = ""
        started = False
        started_at = time.perf_counter()
        try:
            raw_text = get_message_text(context.message)
            request = json.loads(raw_text)
            if not isinstance(request, dict):
                raise ValueError("A2A request content must be a JSON object")
            batch_id = str(request.get("batchId", "")).strip()
            idem_key = str(request.get("idempotencyKey", "")).strip()
            if not batch_id or not idem_key:
                raise ValueError("batchId and idempotencyKey are required")
            owns_task, cached = self.store.start_a2a_task(
                self.agent_name,
                batch_id,
                idem_key,
                task.id or str(uuid.uuid4()),
            )
            log_event(self.log, "task_received", batch_id=batch_id, a2a_task_id=task.id, status="OWNED" if owns_task else "DUPLICATE")
            if not owns_task:
                if cached is None:
                    response = {"status": "ALREADY_RUNNING", "batchId": batch_id}
                else:
                    response = cached
            else:
                started = True
                self.store.heartbeat(self.agent_name, "RUNNING", {"activeBatch": batch_id})
                response = await asyncio.to_thread(self.operation, request)
                response["processingDurationMs"] = round((time.perf_counter() - started_at) * 1000, 3)
                result_status = str(response.get("status", "COMPLETED"))
                task_status = (
                    "RETRY_PENDING"
                    if result_status in {
                        "COMPLETED_WITH_ERRORS",
                        "BLOCKED_PENDING_ALERTS",
                        "BLOCKED_NOT_VALIDATED",
                        "WAITING_FOR_AUTHORIZATION",
                    }
                    else "COMPLETED"
                )
                self.store.finish_a2a_task(self.agent_name, idem_key, response, task_status)
                log_event(
                    self.log, "task_finished", batch_id=batch_id, a2a_task_id=task.id,
                    status=result_status, processing_time_ms=response["processingDurationMs"],
                )
            artifact = json.dumps(response, sort_keys=True)
            await updater.add_artifact(parts=[new_text_part(artifact, media_type="application/json")])
            await updater.update_status(TaskState.TASK_STATE_COMPLETED, new_text_message("Completed"))
        except Exception as error:
            safe_reason = safe_exception(error)
            log_event(
                self.log, "task_failed", level=40, batch_id=batch_id, a2a_task_id=task.id,
                error_code=type(error).__name__, status="FAILED",
            )
            if started and idem_key:
                error_response = {"status": "FAILED_RETRYABLE", "batchId": batch_id, "error": safe_reason}
                self.store.finish_a2a_task(self.agent_name, idem_key, error_response, "FAILED")
            self.store.record_error(batch_id, self.agent_name.upper(), idem_key or task.id, "AGENT_TASK_FAILED", safe_reason)
            await updater.add_artifact(parts=[new_text_part(json.dumps({"status": "FAILED", "error": safe_reason}), media_type="application/json")])
            await updater.update_status(TaskState.TASK_STATE_FAILED, new_text_message("Task failed; inspect persisted error and retry with the same idempotency key."))
        finally:
            self.store.heartbeat(self.agent_name, "RUNNING", {"activeBatch": None})

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError("Cancellation is not supported in this local POC.")


def _build_app(agent_name: str, port: int, config: AgentConfig) -> Starlette:
    store = StateStore(config.db_path)
    # This local POC runs one process per agent. A previous RUNNING task is
    # treated as orphaned on process startup and can be retried idempotently.
    store.recover_agent_tasks(agent_name)
    store.heartbeat(agent_name, "RUNNING", {"port": port})
    skill_id, skill_name, skill_description = AGENT_SKILLS[agent_name]
    agent_card = AgentCard(
        name=skill_name,
        description=skill_description,
        version="0.1.0-poc",
        default_input_modes=["application/json"],
        default_output_modes=["application/json"],
        capabilities=AgentCapabilities(streaming=True),
        supported_interfaces=[
            AgentInterface(
                protocol_binding="JSONRPC",
                url=f"http://127.0.0.1:{port}/",
                protocol_version="1.0",
            )
        ],
        skills=[
            AgentSkill(
                id=skill_id,
                name=skill_name,
                description=skill_description,
                tags=["ctr", "synthetic-poc", agent_name],
                examples=["Process a referenced batch"],
                input_modes=["application/json"],
                output_modes=["application/json"],
            )
        ],
    )
    handler = DefaultRequestHandler(
        agent_executor=CTRAgentExecutor(agent_name, store, BusinessHandlers(store, config)),
        task_store=InMemoryTaskStore(),
        agent_card=agent_card,
    )
    routes = create_agent_card_routes(agent_card)
    routes.extend(create_jsonrpc_routes(handler, "/"))
    async def heartbeat_loop() -> None:
        interval = max(1.0, float(os.environ.get("CTR_HEARTBEAT_SECONDS", "5")))
        while True:
            store.heartbeat(agent_name, "RUNNING", {"port": port})
            await asyncio.sleep(interval)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        heartbeat_task = asyncio.create_task(heartbeat_loop())
        try:
            yield
        finally:
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass
            store.mark_agent_offline(agent_name)

    return Starlette(routes=routes, lifespan=lifespan)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one independent local CTR A2A agent")
    parser.add_argument("--agent", choices=sorted(AGENT_SKILLS), required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data", type=Path, default=Path(__file__).parents[1] / "data")
    parser.add_argument("--db", type=Path, default=Path(__file__).parents[1] / "data" / "runtime" / "ctr_poc.sqlite")
    parser.add_argument("--output", type=Path, default=Path(__file__).parents[1] / "data" / "runtime")
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES_PATH)
    args = parser.parse_args()
    config = AgentConfig(data_dir=args.data, db_path=args.db, output_dir=args.output, rules_path=args.rules)
    uvicorn.run(_build_app(args.agent, args.port, config), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
