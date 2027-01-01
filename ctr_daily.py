"""Daily CTR process: ETL source tables -> detection, aggregation, consolidation, alert distribution.

ETL lands PARTY, ACCOUNT, BRANCH, PARTY_ADDRESS, PARTY_ACCOUNT_RELATIONS and TRANSACTIONS.
This job reads those tables, then runs the existing Python detection/aggregation/alert path.
Java stays on CTRX XML generation, where a JDK already helps. Detection, aggregation,
consolidation and alert distribution stay in Python: the Oracle SLA bottleneck was database
writes, not CPU, and the bulk Python path already finished 500,000 transactions on Oracle.

    python -m ctr_daily --batch-id CTR-20261221 --business-date 2026-12-21
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from pathlib import Path
from typing import Any

from ctr_a2a.agents import AgentConfig, BusinessHandlers
from ctr_a2a.state_store import StateStore
from ctr_db import connect
from ctr_mvp.engine import refresh_mvp_coverage
from ctr_source import extract
from ctr_ui.data_access import DEFAULT_LEDGER

PROJECT_DIR = Path(__file__).resolve().parent
AUX_FILES = ("exemptions.csv", "adjustments.csv", "related_tin_groups.csv", "ingested_forms.csv")


def _copy_aux(aux_dir: Path | None, out_dir: Path) -> None:
    if aux_dir is None or not aux_dir.exists():
        return
    for name in AUX_FILES:
        source = aux_dir / name
        if source.exists():
            shutil.copy2(source, out_dir / name)


def _snapshot_table(db: Any, table: str) -> list[dict[str, Any]]:
    return [dict(row) for row in db.execute(f"SELECT * FROM {table}").fetchall()]


def _restore_adjustments(store: StateStore, adjustments: list[dict[str, Any]], orphans: list[dict[str, Any]]) -> None:
    with store.connect() as db:
        db.execute("DELETE FROM amount_adjustment")
        db.execute("DELETE FROM orphan_adjustment")
        for row in adjustments:
            columns = list(row)
            db.execute(
                f"INSERT INTO amount_adjustment({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                [row[column] for column in columns],
            )
        for row in orphans:
            columns = list(row)
            db.execute(
                f"INSERT INTO orphan_adjustment({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                [row[column] for column in columns],
            )
        db.commit()


def run_daily(
    batch_id: str,
    business_date: str | None = None,
    data_dir: Path | None = None,
    aux_dir: Path | None = None,
    db_path: Path | None = None,
    restore_adjustments: bool = True,
) -> dict[str, Any]:
    started = time.perf_counter()
    out_dir = data_dir or (PROJECT_DIR / "data" / "runtime" / f"daily_{batch_id}")
    ledger = db_path or DEFAULT_LEDGER
    store = StateStore(ledger)
    with connect() as db:
        extracted = extract(db, out_dir, business_date)
        adjustments = _snapshot_table(db, "amount_adjustment") if restore_adjustments else []
        orphans = _snapshot_table(db, "orphan_adjustment") if restore_adjustments else []
    _copy_aux(aux_dir, out_dir)

    handlers = BusinessHandlers(
        store,
        AgentConfig(data_dir=out_dir, db_path=ledger, output_dir=PROJECT_DIR / "data" / "runtime"),
    )
    detection = handlers.detect_batch({"batchId": batch_id})
    alerts = handlers.create_alerts({"batchId": batch_id})
    coverage = refresh_mvp_coverage(ledger, out_dir, actor="daily-process", batch_id=batch_id)
    if restore_adjustments:
        _restore_adjustments(store, adjustments, orphans)

    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    return {
        "batchId": batch_id,
        "businessDate": business_date,
        "engine": "python",
        "xmlEngine": "java-if-jdk-present",
        "source": extracted,
        "dataDir": str(out_dir),
        "detection": detection,
        "alerts": alerts,
        "consolidation": {
            "typedAlerts": coverage.get("typedAlerts"),
            "consolidatedAlerts": coverage.get("consolidatedAlerts"),
        },
        "elapsedMs": elapsed_ms,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--business-date", help="only transactions of this day (YYYY-MM-DD)")
    parser.add_argument("--data", type=Path, help="extract folder; default data/runtime/daily_<batch-id>")
    parser.add_argument("--aux-data", type=Path, default=PROJECT_DIR / "data" / "ui_multidate",
                        help="optional folder for exemptions/adjustments copied beside the extract")
    parser.add_argument("--db", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--keep-adjustments-from-run", action="store_true",
                        help="leave amount_adjustment as rewritten by this run")
    args = parser.parse_args()
    result = run_daily(
        args.batch_id,
        business_date=args.business_date,
        data_dir=args.data,
        aux_dir=args.aux_data,
        db_path=args.db,
        restore_adjustments=not args.keep_adjustments_from_run,
    )
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
