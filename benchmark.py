"""Benchmark: single application (config A) vs. six-agent A2A pipeline (config C).

    .venv/bin/python benchmark.py --runs 5 --warmups 1

The MVP asks for 1 cold start, 5 warm-ups and 100 measured runs. The defaults
here are smaller because every A2A run starts six processes; pass
``--warmups 5 --runs 100`` for the full protocol. Each A2A run uses a new batch
ID in a dedicated benchmark ledger, so duplicate-skip behaviour is never
measured. Source data is only read. Results are measured, never hardcoded.
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
import uuid
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path

import ctr_perf
from ctr_agent import CTRAgent

PROJECT_DIR = Path(__file__).resolve().parent
BENCH_DIR = PROJECT_DIR / "reports" / "bench"


def run_single_application(data: Path, rules: Path) -> dict:
    """Config A: same rule logic in one process, no A2A, no RAG, no database."""
    started = ctr_perf.now_ns()
    result = CTRAgent(data, rules).run()
    elapsed = ctr_perf.ms_since(started)
    transactions = len(result.transaction_statuses)
    return {
        "totalBatchMs": elapsed,
        "inputTransactions": transactions,
        "candidates": len(result.cases),
        "transactionsPerSecond": round(transactions / (elapsed / 1000), 2) if elapsed else 0.0,
    }


def run_multi_agent(data: Path, rules: Path, base_port: int, ledger_name: str = "ledger.sqlite", output: Path | None = None) -> dict:
    """Config B: six independent A2A agents plus approval, e-file, validation and mock submission (no RAG)."""
    from ctr_a2a.orchestrator import run_batch

    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    args = Namespace(
        batch_id=f"BENCH-{uuid.uuid4().hex[:10]}",
        attempt_version="v1",
        data=data,
        db=BENCH_DIR / ledger_name,
        output=output or BENCH_DIR,
        rules=rules,
        base_port=base_port,
        simulate_approval=True,
    )
    wall = ctr_perf.now_ns()
    summary = asyncio.run(run_batch(args))
    performance = dict(summary["performance"])
    performance["wallClockMs"] = ctr_perf.ms_since(wall)
    performance["candidates"] = summary["agents"]["detectionAggregation"].get("candidateCount")
    performance["batchId"] = args.batch_id
    performance["acknowledged"] = summary["agents"]["submissionAcknowledgment"].get("status") == "ACKNOWLEDGED_SYNTHETIC"
    return performance




def run_single_with_ledger(data: Path, rules: Path) -> dict:
    """Config B: the same business handlers as the agents, called in one process (no A2A, no HTTP, no subprocesses).

    Same PostgreSQL ledger writes, alerts, XML generation and schema validation, approval and mock submission as
    config C. Only the transport and process boundaries are removed, so C minus B is the cost of A2A.
    """
    from ctr_a2a.agents import AgentConfig, BusinessHandlers
    from ctr_a2a.state_store import StateStore

    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    batch_id = f"BENCH-B-{uuid.uuid4().hex[:10]}"
    store = StateStore(BENCH_DIR / "ledger.sqlite")
    handlers = BusinessHandlers(store, AgentConfig(data_dir=data, db_path=BENCH_DIR / "ledger.sqlite", output_dir=BENCH_DIR, rules_path=rules))
    started = ctr_perf.now_ns()
    req = {"batchId": batch_id}
    detection = handlers.detect_batch(req)
    handlers.create_alerts(req)
    handlers.exception_review(req)
    handlers.run_mvp_operations({**req, "action": "REFRESH_MVP_COVERAGE"})
    with store.connect() as db:
        db.execute("UPDATE ctr_alert SET status='AUTHORIZED' WHERE batch_id=? AND status='CREATED'", (batch_id,))
    handlers.create_efile(req)
    submission = handlers.mock_submit(req)
    elapsed = ctr_perf.ms_since(started)
    transactions = detection.get("totalTransactions") or 0
    return {
        "totalBatchMs": elapsed,
        "candidates": detection.get("candidateCount"),
        "acknowledged": submission.get("status") == "ACKNOWLEDGED_SYNTHETIC",
        "transactionsPerSecond": round(transactions / (elapsed / 1000), 2) if elapsed and transactions else 0.0,
    }


def run_multi_agent_with_rag(data: Path, rules: Path, base_port: int) -> dict:
    """Config D: config C plus scenario-level regulatory retrieval for the complex cases (no LLM).

    After detection, every candidate that is not an ordinary single-party aggregation (multi-TIN, conductor, ...)
    is a "complex" case. Retrieval runs once per scenario type and is reused for the rest (``ctr_rag.retrieve_for_scenario``),
    and every lookup is written to ``rag_retrieval_audit``.
    """
    import json

    import ctr_rag
    from ctr_a2a.state_store import StateStore

    result = run_multi_agent(data, rules, base_port)
    store = StateStore(BENCH_DIR / "ledger.sqlite")
    ctr_rag.clear_scenario_cache()
    questions = {
        "MULTI_TIN": "multiple currency transactions by or on behalf of one person aggregated on one business day",
        "CONDUCTOR": "person conducting transactions for another person roles on the currency transaction report",
    }
    started = ctr_perf.now_ns()
    with store.connect() as db:
        payloads = [json.loads(r["payload_json"]) for r in db.execute(
            "SELECT payload_json FROM ctr_candidate WHERE batch_id=?", (result["batchId"],)).fetchall()]
    complex_cases = 0
    for payload in payloads:
        kind = payload.get("aggregationKind")
        if kind in questions:
            complex_cases += 1
            ctr_rag.retrieve_for_scenario(kind, questions[kind], audit_store=store)
    rag_ms = ctr_perf.ms_since(started)
    stats = ctr_rag.scenario_cache_stats()
    result.update({
        "ragMs": rag_ms, "complexCases": complex_cases, "ragSearches": stats["searches"], "ragReused": stats["reused"],
        "totalBatchMs": result["totalBatchMs"] + rag_ms,
    })
    return result




def partition_data(data: Path, parts: int, target: Path) -> list[Path]:
    """Split transactions into ``parts`` data folders by scenario so independent scenarios never straddle two parts."""
    import csv
    import shutil

    with (data / "transactions.csv").open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        fields = reader.fieldnames
    scenarios = sorted({r.get("scenario_id", "") for r in rows})
    owner = {scenario: index % parts for index, scenario in enumerate(scenarios)}
    folders = []
    for index in range(parts):
        folder = target / f"part{index}"
        if folder.exists():
            shutil.rmtree(folder)
        shutil.copytree(data, folder)
        with (folder / "transactions.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(r for r in rows if owner[r.get("scenario_id", "")] == index)
        folders.append(folder)
    return folders


def run_multi_agent_parallel(data: Path, rules: Path, base_port: int, parts: int) -> dict:
    """Config D: config B with the batch split into independent parts processed concurrently.

    Each part is its own batch with its own six agents, ports and ledger schema, so parts never share state.
    Splitting is by scenario, which is only valid when scenarios share no parties; the result reports whether the
    candidate total equals the unsplit run.
    """
    from concurrent.futures import ThreadPoolExecutor

    folders = partition_data(data, parts, BENCH_DIR / "parts")
    started = ctr_perf.now_ns()
    with ThreadPoolExecutor(max_workers=parts) as pool:
        futures = [
            pool.submit(run_multi_agent, folder, rules, base_port + 20 * (index + 1), f"ledger_part{index}.sqlite",
                        BENCH_DIR / f"out_part{index}")
            for index, folder in enumerate(folders)
        ]
        results = [f.result() for f in futures]
    wall = ctr_perf.ms_since(started)
    transactions = sum(r.get("inputTransactions") or 0 for r in results)
    return {
        "totalBatchMs": wall,
        "inputTransactions": transactions,
        "transactionsPerSecond": round(transactions / (wall / 1000), 2) if wall else 0.0,
        "parts": parts,
        "candidates": sum(r["candidates"] or 0 for r in results),
        "acknowledged": all(r["acknowledged"] for r in results),
        "slowestPartMs": max(r["totalBatchMs"] for r in results),
        "peakMemoryMb": sum(r.get("peakMemoryMb") or 0 for r in results),
    }


def _metrics(runs: list[dict], keys: tuple[str, ...]) -> dict:
    return {key: ctr_perf.summarize(r[key] for r in runs if key in r) for key in keys}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=PROJECT_DIR / "data" / "phase1")
    parser.add_argument("--rules", type=Path, default=PROJECT_DIR / "rules" / "ctr_rules.json")
    parser.add_argument("--runs", type=int, default=5, help="measured runs per configuration")
    parser.add_argument("--warmups", type=int, default=1, help="warm-up runs per configuration (not reported)")
    parser.add_argument("--base-port", type=int, default=8181)
    parser.add_argument("--skip-a2a", action="store_true", help="measure the single application only")
    parser.add_argument("--parts", type=int, default=2, help="parallel parts for configuration D")
    parser.add_argument("--configs", default="ABCD", help="which of A, B, C, D to run (A2 = single process with ledger is added with B)")
    args = parser.parse_args()
    wanted = set(args.configs.upper())
    if args.skip_a2a:
        wanted &= {"A"}

    def measure(run, *call_args) -> tuple[dict, list[dict]]:
        cold = run(*call_args)  # first run in this process = cold start
        for _ in range(args.warmups):
            run(*call_args)
        return cold, [run(*call_args) for _ in range(args.runs)]

    sampler = ctr_perf.ResourceSampler().start()
    configurations: dict[str, dict] = {}
    cold_a, runs_a = measure(run_single_application, args.data, args.rules)
    configurations["A_single_application"] = {
        "description": "One Python process, same rules, no A2A, no RAG, no database.",
        "coldStartMs": cold_a["totalBatchMs"],
        "metrics": _metrics(runs_a, ("totalBatchMs", "transactionsPerSecond")),
        "candidates": runs_a[-1]["candidates"],
    }

    a2a_keys = ("totalBatchMs", "startupMs", "a2aOverheadMs", "totalAgentProcessingMs", "transactionsPerSecond", "peakMemoryMb", "avgCpuPercent")
    if "B" in wanted:
        cold, runs = measure(run_single_with_ledger, args.data, args.rules)
        configurations["A2_single_process_with_ledger"] = {
            "description": "Reference: the agents' business handlers called in one process (ledger, alerts, XML, validation, mock submission) with no A2A transport.",
            "coldStartMs": cold["totalBatchMs"],
            "metrics": _metrics(runs, ("totalBatchMs", "transactionsPerSecond")),
            "candidates": runs[-1]["candidates"],
        }
        started = time.perf_counter()
        cold_b, runs_b = measure(run_multi_agent, args.data, args.rules, args.base_port)
        configurations["B_a2a_without_rag"] = {
            "description": "Six independent A2A agents, approval, official XML validation, mock submission and acknowledgement; no RAG.",
            "coldStartMs": cold_b["startupMs"] + cold_b["totalBatchMs"],
            "metrics": _metrics(runs_b, a2a_keys),
            "candidates": runs_b[-1]["candidates"],
            "allAcknowledged": all(r["acknowledged"] for r in runs_b),
            "perStageMs": {
                stage: ctr_perf.summarize(
                    s["agentProcessingMs"] for r in runs_b for s in r["stages"] if s["stage"] == stage and s["agentProcessingMs"] is not None
                )
                for stage in ctr_perf.STAGE_ORDER
            },
            "benchmarkSeconds": round(time.perf_counter() - started, 1),
        }
    if "C" in wanted:
        cold_c, runs_c = measure(run_multi_agent_with_rag, args.data, args.rules, args.base_port)
        configurations["C_a2a_with_rag"] = {
            "description": "Config B plus scenario-level regulatory retrieval (once per scenario type, reused) for complex cases; no LLM.",
            "coldStartMs": cold_c["startupMs"] + cold_c["totalBatchMs"],
            "metrics": _metrics(runs_c, a2a_keys + ("ragMs", "ragSearches", "ragReused", "complexCases")),
            "candidates": runs_c[-1]["candidates"],
            "allAcknowledged": all(r["acknowledged"] for r in runs_c),
        }
    if "D" in wanted:
        cold_d, runs_d = measure(run_multi_agent_parallel, args.data, args.rules, args.base_port, args.parts)
        configurations["D_a2a_parallel"] = {
            "description": f"Config B with the batch split by scenario into {args.parts} parts, each with its own agents, run concurrently.",
            "coldStartMs": cold_d["totalBatchMs"],
            "parts": args.parts,
            "metrics": _metrics(runs_d, ("totalBatchMs", "slowestPartMs", "transactionsPerSecond", "peakMemoryMb")),
            "candidates": runs_d[-1]["candidates"],
            "allAcknowledged": all(r["acknowledged"] for r in runs_d),
        }

    resources = sampler.stop()
    a = configurations["A_single_application"]["metrics"]["totalBatchMs"]["average"]
    comparison: dict = {}
    b = configurations.get("B_a2a_without_rag")
    if b:
        b_ms = b["metrics"]["totalBatchMs"]["average"]
        detection_ms = b["perStageMs"]["detection"].get("average")
        tps = b["metrics"]["transactionsPerSecond"]["average"]
        comparison = {
            "singleApplicationAvgMs": a,
            "a2aWithoutRagAvgMs": b_ms,
            "a2aEndToEndVsDetectionOnlyPercent": round((b_ms - a) / a * 100, 1) if a else None,
            "likeForLike": {
                "singleApplicationDetectionMs": a,
                "a2aDetectionStageProcessingMs": detection_ms,
                "a2aDetectionStageOverheadPercent": round((detection_ms - a) / a * 100, 1) if a and detection_ms else None,
                "includes": "Detection stage processing in the agent adds ledger reads/writes, candidate persistence and MVP aggregation; config A does not.",
            },
            "throughput": {
                "measuredEndToEndTps": tps,
                "productionTargetTps": 138.89,
                "note": "Measured on a small dataset with process start-ups; not a prediction for 1,000,000 transactions.",
            },
            "candidateCountsMatch": configurations["A_single_application"]["candidates"] == b["candidates"],
            "note": "Configs B, C and D include e-file generation, official XSD validation and mock submission; config A is detection only.",
        }
        ref = configurations.get("A2_single_process_with_ledger")
        if ref:
            comparison["a2aTransportCostMs"] = round(b_ms - ref["metrics"]["totalBatchMs"]["average"], 1)
        c = configurations.get("C_a2a_with_rag")
        if c:
            comparison["ragCostMs"] = round(c["metrics"]["totalBatchMs"]["average"] - b_ms, 1)
        d = configurations.get("D_a2a_parallel")
        if d:
            comparison["parallelSpeedup"] = round(b_ms / d["metrics"]["totalBatchMs"]["average"], 2)
            comparison["parallelCandidateCountsMatch"] = d["candidates"] == b["candidates"]
    report = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "dataset": str(args.data),
        "protocol": {"warmups": args.warmups, "measuredRuns": args.runs, "fullProtocol": args.warmups >= 5 and args.runs >= 100},
        "configurations": configurations,
        "comparison": comparison,
        "benchmarkProcessResources": resources,
        "configurationDefinitions": {
            "A": "Single application, detection only",
            "B": "A2A without RAG",
            "C": "A2A with RAG (scenario-level retrieval, no LLM)",
            "D": "A2A with parallel processing (batch split by scenario)",
        },
    }
    json_path, csv_path = ctr_perf.write_report(report)
    print(f"Wrote {json_path} and {csv_path}")
    print(f"Single application avg {a} ms" + (f", A2A without RAG avg {comparison['a2aWithoutRagAvgMs']} ms" if comparison else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
