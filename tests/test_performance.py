import json

import ctr_perf


def test_percentiles_use_linear_interpolation():
    data = [10, 20, 30, 40, 50]
    assert ctr_perf.percentile(data, 50) == 30
    assert ctr_perf.percentile(data, 95) == 48.0
    assert ctr_perf.percentile(data, 99) == 49.6
    assert ctr_perf.percentile([7], 99) == 7
    assert ctr_perf.percentile([], 50) == 0.0


def test_summarize_reports_all_required_statistics():
    stats = ctr_perf.summarize([100, 200, 300])
    assert {"min", "max", "average", "p50", "p95", "p99", "stdDev", "count"} <= set(stats)
    assert (stats["min"], stats["max"], stats["average"], stats["p50"]) == (100, 300, 200, 200)
    assert ctr_perf.summarize([]) == {"count": 0}


def test_a2a_overhead_is_round_trip_minus_remote_processing_not_double_counted():
    stage = ctr_perf.stage_metrics("detection", 120.0, {"processingDurationMs": 100.0, "status": "OK"})
    assert stage["a2aOverheadMs"] == 20.0
    # Clock skew can make remote time exceed the round trip: never report negative overhead.
    assert ctr_perf.stage_metrics("alerts", 10.0, {"processingDurationMs": 12.0})["a2aOverheadMs"] == 0.0
    assert ctr_perf.stage_metrics("alerts", 10.0, {})["a2aOverheadMs"] is None


def test_run_metrics_throughput_uses_batch_wall_clock_not_summed_timers():
    stages = [
        ctr_perf.stage_metrics("detection", 600.0, {"processingDurationMs": 500.0}),
        ctr_perf.stage_metrics("alerts", 300.0, {"processingDurationMs": 250.0}),
    ]
    run = ctr_perf.run_metrics(
        batch_id="B", input_transactions=100, startup_ms=700.0, batch_ms=1000.0,
        stages=stages, resources={"peakMemoryMb": 1.0},
    )
    assert run["transactionsPerSecond"] == 100.0
    assert run["a2aOverheadMs"] == 150.0
    assert run["totalAgentProcessingMs"] == 750.0
    assert run["totalBatchMs"] == 1000.0  # independent wall clock, not 750 + 150


def test_resource_sampler_measures_real_memory_and_cpu():
    sampler = ctr_perf.ResourceSampler(interval_seconds=0.02).start()
    ballast = bytearray(20 * 1024 * 1024)  # noqa: F841 - keeps memory resident while sampled
    sum(i * i for i in range(300_000))
    result = sampler.stop()
    assert result["peakMemoryMb"] > 20
    assert result["samples"] >= 1


def test_report_writes_json_and_csv(tmp_path):
    report = {"configurations": {"A": {"metrics": {"totalBatchMs": ctr_perf.summarize([1, 2, 3])}}}}
    json_path, csv_path = ctr_perf.write_report(report, tmp_path / "r.json", tmp_path / "r.csv")
    assert json.loads(json_path.read_text())["configurations"]["A"]["metrics"]["totalBatchMs"]["p50"] == 2
    lines = csv_path.read_text().splitlines()
    assert lines[0].startswith("configuration,metric,count") and lines[1].startswith("A,totalBatchMs,3")


def test_partitioning_keeps_every_transaction_exactly_once_and_scenarios_together(tmp_path):
    import csv
    import shutil
    from pathlib import Path

    import benchmark

    source = Path(__file__).resolve().parents[1] / "data" / "phase1"
    folders = benchmark.partition_data(source, 3, tmp_path)
    seen, scenario_part = [], {}
    for index, folder in enumerate(folders):
        for row in csv.DictReader((folder / "transactions.csv").open(encoding="utf-8", newline="")):
            seen.append(row["transaction_id"])
            assert scenario_part.setdefault(row["scenario_id"], index) == index, "a scenario was split across parts"
    original = [r["transaction_id"] for r in csv.DictReader((source / "transactions.csv").open(encoding="utf-8", newline=""))]
    assert sorted(seen) == sorted(original)
    shutil.rmtree(tmp_path, ignore_errors=True)
