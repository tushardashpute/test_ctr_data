"""Performance measurement helpers (MVP Steps 20-22).

Durations use ``time.perf_counter_ns`` and are never hardcoded. Resource usage
comes from ``psutil`` and covers the measuring process plus its child agent
processes. Nested timers are not summed: A2A overhead is derived as
``round trip - remote processing`` and the batch wall clock is measured
independently.
"""

from __future__ import annotations

import csv
import json
import math
import statistics
import threading
import time
from pathlib import Path
from typing import Any, Iterable

import psutil

PROJECT_DIR = Path(__file__).resolve().parent
REPORT_DIR = PROJECT_DIR / "reports"
REPORT_JSON = REPORT_DIR / "performance_report.json"
REPORT_CSV = REPORT_DIR / "performance_report.csv"


def now_ns() -> int:
    return time.perf_counter_ns()


def ms_since(start_ns: int) -> float:
    return round((time.perf_counter_ns() - start_ns) / 1_000_000, 3)


class ResourceSampler:
    """Samples CPU % and resident memory of this process tree in a background thread."""

    def __init__(self, interval_seconds: float = 0.1) -> None:
        self.interval = interval_seconds
        self._process = psutil.Process()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cpu: list[float] = []
        self._peak_rss = 0
        self._known: dict[int, psutil.Process] = {}

    def _tree(self) -> list[psutil.Process]:
        processes = [self._process]
        try:
            processes += self._process.children(recursive=True)
        except psutil.Error:
            pass
        return processes

    def _sample(self) -> None:
        total_rss = 0
        total_cpu = 0.0
        for proc in self._tree():
            try:
                cached = self._known.setdefault(proc.pid, proc)
                total_rss += cached.memory_info().rss
                total_cpu += cached.cpu_percent(interval=None)
            except psutil.Error:
                continue
        self._peak_rss = max(self._peak_rss, total_rss)
        self._cpu.append(total_cpu)

    def _run(self) -> None:
        self._sample()  # primes cpu_percent counters
        while not self._stop.wait(self.interval):
            self._sample()

    def start(self) -> "ResourceSampler":
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> dict[str, float]:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._sample()
        samples = self._cpu[1:] or self._cpu
        return {
            "peakMemoryMb": round(self._peak_rss / (1024 * 1024), 2),
            "avgCpuPercent": round(statistics.fmean(samples), 2) if samples else 0.0,
            "peakCpuPercent": round(max(samples), 2) if samples else 0.0,
            "samples": len(samples),
        }


def percentile(values: Iterable[float], pct: float) -> float:
    """Linear-interpolated percentile (the same definition as numpy's default)."""
    data = sorted(values)
    if not data:
        return 0.0
    if len(data) == 1:
        return round(data[0], 3)
    rank = (len(data) - 1) * pct / 100
    low, high = math.floor(rank), math.ceil(rank)
    return round(data[low] + (data[high] - data[low]) * (rank - low), 3)


def summarize(values: Iterable[float]) -> dict[str, float]:
    data = list(values)
    if not data:
        return {"count": 0}
    return {
        "count": len(data),
        "min": round(min(data), 3),
        "max": round(max(data), 3),
        "average": round(statistics.fmean(data), 3),
        "p50": percentile(data, 50),
        "p95": percentile(data, 95),
        "p99": percentile(data, 99),
        "stdDev": round(statistics.pstdev(data), 3) if len(data) > 1 else 0.0,
    }


STAGE_ORDER = ("detection", "alerts", "exceptions", "operations", "efile", "submission")


def stage_metrics(stage: str, round_trip_ms: float, result: dict[str, Any]) -> dict[str, Any]:
    """One A2A call. Overhead is the round trip minus the agent's own processing time."""
    processing = result.get("processingDurationMs")
    processing_ms = float(processing) if isinstance(processing, (int, float)) else None
    overhead = max(0.0, round(round_trip_ms - processing_ms, 3)) if processing_ms is not None else None
    return {
        "stage": stage,
        "roundTripMs": round(round_trip_ms, 3),
        "agentProcessingMs": processing_ms,
        "a2aOverheadMs": overhead,
        "status": result.get("status"),
    }


def run_metrics(
    *,
    batch_id: str,
    input_transactions: int,
    startup_ms: float,
    batch_ms: float,
    stages: list[dict[str, Any]],
    resources: dict[str, float],
    retry_count: int = 0,
) -> dict[str, Any]:
    processing = [s["agentProcessingMs"] for s in stages if s["agentProcessingMs"] is not None]
    overheads = [s["a2aOverheadMs"] for s in stages if s["a2aOverheadMs"] is not None]
    seconds = batch_ms / 1000 if batch_ms else 0
    return {
        "batchId": batch_id,
        "inputTransactions": input_transactions,
        "startupMs": round(startup_ms, 3),
        "totalBatchMs": round(batch_ms, 3),
        "totalAgentProcessingMs": round(sum(processing), 3),
        "a2aOverheadMs": round(sum(overheads), 3),
        "transactionsPerSecond": round(input_transactions / seconds, 2) if seconds else 0.0,
        "retryCount": retry_count,
        "stages": stages,
        **resources,
    }


def write_report(report: dict[str, Any], json_path: Path = REPORT_JSON, csv_path: Path = REPORT_CSV) -> tuple[Path, Path]:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    rows: list[dict[str, Any]] = []
    for config, block in (report.get("configurations") or {}).items():
        for metric, stats in (block.get("metrics") or {}).items():
            rows.append({"configuration": config, "metric": metric, **stats})
    fields = ["configuration", "metric", "count", "min", "max", "average", "p50", "p95", "p99", "stdDev"]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return json_path, csv_path


def load_report(path: Path = REPORT_JSON) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
