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


def run_multi_agent(data: Path, rules: Path, base_port: int) -> dict:
    """Config C: six independent A2A agents plus approval, e-file, validation and mock submission."""
    from ctr_a2a.orchestrator import run_batch

    BENCH_DIR.mkdir(parents=True, exist_ok=True)
    args = Namespace(
        batch_id=f"BENCH-{uuid.uuid4().hex[:10]}",
        attempt_version="v1",
        data=data,
        db=BENCH_DIR / "ledger.sqlite",
        output=BENCH_DIR,
        rules=rules,
        base_port=base_port,
        simulate_approval=True,
    )
    wall = ctr_perf.now_ns()
    summary = asyncio.run(run_batch(args))
    performance = dict(summary["performance"])
    performance["wallClockMs"] = ctr_perf.ms_since(wall)
    performance["candidates"] = summary["agents"]["detectionAggregation"].get("candidateCount")
    performance["acknowledged"] = summary["agents"]["submissionAcknowledgment"].get("status") == "ACKNOWLEDGED_SYNTHETIC"
    return performance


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
    args = parser.parse_args()

    sampler = ctr_perf.ResourceSampler().start()
    cold_a = run_single_application(args.data, args.rules)  # first run in this process = cold start
    for _ in range(args.warmups):
        run_single_application(args.data, args.rules)
    runs_a = [run_single_application(args.data, args.rules) for _ in range(args.runs)]

    configurations = {
        "A_single_application": {
            "description": "One Python process, same rules, no A2A, no RAG, no database.",
            "coldStartMs": cold_a["totalBatchMs"],
            "metrics": _metrics(runs_a, ("totalBatchMs", "transactionsPerSecond")),
            "candidates": runs_a[-1]["candidates"],
        }
    }
    if not args.skip_a2a:
        started = time.perf_counter()
        cold_c = run_multi_agent(args.data, args.rules, args.base_port)
        for _ in range(args.warmups):
            run_multi_agent(args.data, args.rules, args.base_port)
        runs_c = [run_multi_agent(args.data, args.rules, args.base_port) for _ in range(args.runs)]
        configurations["C_multi_agent_a2a"] = {
            "description": "Six independent A2A agents, approval, official XML validation, mock submission and acknowledgement.",
            "coldStartMs": cold_c["startupMs"] + cold_c["totalBatchMs"],
            "metrics": _metrics(
                runs_c,
                ("totalBatchMs", "startupMs", "a2aOverheadMs", "totalAgentProcessingMs", "transactionsPerSecond", "peakMemoryMb", "avgCpuPercent"),
            ),
            "candidates": runs_c[-1]["candidates"],
            "allAcknowledged": all(r["acknowledged"] for r in runs_c),
            "perStageMs": {
                stage: ctr_perf.summarize(
                    s["agentProcessingMs"] for r in runs_c for s in r["stages"] if s["stage"] == stage and s["agentProcessingMs"] is not None
                )
                for stage in ctr_perf.STAGE_ORDER
            },
            "benchmarkSeconds": round(time.perf_counter() - started, 1),
        }

    resources = sampler.stop()
    a = configurations["A_single_application"]["metrics"]["totalBatchMs"]["average"]
    comparison = {}
    if "C_multi_agent_a2a" in configurations:
        c = configurations["C_multi_agent_a2a"]["metrics"]["totalBatchMs"]["average"]
        detection_ms = configurations["C_multi_agent_a2a"]["perStageMs"]["detection"].get("average")
        tps = configurations["C_multi_agent_a2a"]["metrics"]["transactionsPerSecond"]["average"]
        comparison = {
            "singleApplicationAvgMs": a,
            "multiAgentAvgMs": c,
            "multiAgentEndToEndVsDetectionOnlyPercent": round((c - a) / a * 100, 1) if a else None,
            "likeForLike": {
                "singleApplicationDetectionMs": a,
                "multiAgentDetectionStageProcessingMs": detection_ms,
                "multiAgentDetectionStageOverheadPercent": round((detection_ms - a) / a * 100, 1) if a and detection_ms else None,
                "includes": "Detection stage processing in the agent adds ledger reads/writes, candidate persistence and MVP aggregation; config A does not.",
            },
            "throughput": {
                "measuredEndToEndTps": tps,
                "productionTargetTps": 138.89,
                "note": "Measured on 100 transactions with six process start-ups; not a prediction for 1,000,000 transactions.",
            },
            "candidateCountsMatch": configurations["A_single_application"]["candidates"]
            == configurations["C_multi_agent_a2a"]["candidates"],
            "note": "Config C includes e-file generation, official XSD validation and mock submission; config A is detection only.",
        }
    report = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "dataset": str(args.data),
        "protocol": {"warmups": args.warmups, "measuredRuns": args.runs, "fullProtocol": args.warmups >= 5 and args.runs >= 100},
        "configurations": configurations,
        "comparison": comparison,
        "benchmarkProcessResources": resources,
        "notConfigured": ["B (A2A without RAG)", "D (A2A with parallel processing)"],
    }
    json_path, csv_path = ctr_perf.write_report(report)
    print(f"Wrote {json_path} and {csv_path}")
    print(f"Single application avg {a} ms" + (f", multi-agent avg {comparison['multiAgentAvgMs']} ms" if comparison else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
