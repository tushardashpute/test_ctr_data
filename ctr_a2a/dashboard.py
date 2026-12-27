"""Local synthetic POC monitoring dashboard (no customer data)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st

from ctr_a2a.state_store import StateStore


PROJECT_DIR = Path(__file__).parents[1]
DEFAULT_DB = PROJECT_DIR / "data" / "runtime" / "ctr_poc.sqlite"


def load_batches(store: StateStore) -> list[dict[str, object]]:
    with store.connect() as db:
        rows = db.execute(
            "SELECT * FROM batch_execution ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
    return [dict(row) for row in rows]


st.set_page_config(page_title="CTR Agent Monitor", page_icon="🧾", layout="wide")
st.title("CTR Agent Workflow Monitor")
st.caption("Local synthetic POC · No FinCEN connection · No real customer records")

db_path = Path(os.environ.get("CTR_POC_DB", str(DEFAULT_DB)))
if not db_path.exists():
    st.info("No runtime ledger exists yet. Run the local A2A workflow to populate this dashboard.")
    st.stop()

store = StateStore(db_path)
batches = load_batches(store)
if not batches:
    st.info("No batches have been processed yet.")
    st.stop()

batch_ids = [str(row["batch_id"]) for row in batches]
selected = st.selectbox("Batch", batch_ids)
snapshot = store.snapshot(selected)
batch = snapshot["batch"] or {}

col1, col2, col3, col4 = st.columns(4)
col1.metric("Agent/batch status", str(batch.get("status", "UNKNOWN")))
col2.metric("Total transactions", int(batch.get("input_count", 0)))
col3.metric("Evaluated", int(batch.get("successful_count", 0)))
col4.metric("Failed", int(batch.get("failed_count", 0)))
st.metric("Pending / held", int(batch.get("pending_count", 0)))

status_counts = snapshot["transactionCounts"]
st.subheader("Transaction outcomes")
st.json(status_counts)

st.subheader("Agent availability")
agent_rows = []
for agent in snapshot["agents"]:
    details = json.loads(agent["details_json"] or "{}")
    agent_rows.append({
        "Agent": agent["agent_name"],
        "Status": agent["status"],
        "Last heartbeat UTC": agent["last_heartbeat"],
        "Heartbeat age (seconds)": agent.get("heartbeatAgeSeconds"),
        "Details": json.dumps(details),
    })
st.dataframe(agent_rows, use_container_width=True, hide_index=True)

st.subheader("Aggregation and work-item counts")
st.json({
    "aggregationStatuses": snapshot["aggregationCounts"],
    "candidates": snapshot["candidateCount"],
    "alerts": snapshot["alertCount"],
    "alertStatuses": snapshot["alertCounts"],
    "efile": snapshot["efile"],
    "submissionCounts": snapshot["submissionCounts"],
    "checkpoints": snapshot["checkpoints"],
})

st.subheader("A2A task retry and timing")
task_rows = []
for task in snapshot["a2aTasks"]:
    result = json.loads(task["result_json"]) if task.get("result_json") else {}
    task_rows.append({
        "Agent": task["agent_name"],
        "Task ID": task["task_id"],
        "Status": task["status"],
        "Retries": task["retry_count"],
        "Processing ms": result.get("processingDurationMs"),
        "Updated UTC": task["updated_at"],
    })
if task_rows:
    st.dataframe(task_rows, use_container_width=True, hide_index=True)
else:
    st.info("No A2A tasks recorded for this batch.")

st.subheader("Processing errors / manual review")
if snapshot["errors"]:
    st.dataframe(snapshot["errors"], use_container_width=True, hide_index=True)
else:
    st.success("No persisted errors for this batch.")

st.caption(f"Refreshed at {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
