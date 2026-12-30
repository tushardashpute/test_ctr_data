"""Streamlit views for CTR MVP coverage beyond the alert work item."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from ctr_mvp.engine import (
    MvpError,
    assign_work_item,
    create_amendment,
    file_doep,
    file_ready_ctrs,
    get_next_work_item,
    internal_report,
    load_mvp_view,
    purge_expired_records,
    record_qa_result,
    refresh_mvp_coverage,
    review_work_item,
)
from ctr_ui.auth import can_access
from ctr_ui.source_validation import find_data_dir


def _data_dir(batch_id: str | None) -> Path:
    found = find_data_dir(batch_id=batch_id)
    return found or Path(__file__).resolve().parents[1] / "data" / "ui_multidate"


def render_coverage(ledger, batch_id: str | None, role: str, username: str) -> None:
    st.caption("Each CTR MVP requirement is tracked here. Refresh rebuilds MIL, DOEP, exemptions, workflow, and retention from the loaded teller feed.")
    if st.button("Refresh MVP coverage", type="primary"):
        snapshot = refresh_mvp_coverage(ledger, _data_dir(batch_id), actor=username, batch_id=batch_id)
        st.session_state["mvp_snapshot"] = snapshot
        st.rerun()
    view = load_mvp_view(ledger)
    coverage = view.get("coverage") or {}
    requirements = coverage.get("requirements") or []
    if not requirements:
        st.info("Coverage has not been refreshed yet. Use Refresh MVP coverage to build the requirement checklist.")
        return
    covered = sum(1 for row in requirements if row.get("covered"))
    st.metric("Requirements covered", f"{covered} of {len(requirements)}")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "ID": row["id"],
                    "Requirement": row["requirement"],
                    "Covered": "Yes" if row.get("covered") else "No",
                    "Used in this ledger": "Yes" if row.get("exercised", row.get("covered")) else "Not yet",
                    "Evidence": row.get("evidence", ""),
                }
                for row in requirements
            ]
        ),
        width="stretch",
        hide_index=True,
    )
    if coverage.get("multiTinGroups"):
        st.subheader("Multi-TIN aggregation")
        st.dataframe(pd.DataFrame(coverage["multiTinGroups"]), width="stretch", hide_index=True)
    if coverage.get("conductorGroups"):
        st.subheader("Conductor-level aggregation")
        st.dataframe(pd.DataFrame(coverage["conductorGroups"]), width="stretch", hide_index=True)
    guide_rows = coverage.get("guideRequirements") or []
    if guide_rows:
        st.subheader("Guide coverage")
        guide_covered = sum(1 for row in guide_rows if row.get("covered"))
        st.metric("Guide requirements covered", f"{guide_covered} of {len(guide_rows)}")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "ID": row["id"],
                        "Requirement": row["requirement"],
                        "Covered": "Yes" if row.get("covered") else "No",
                        "Evidence": row.get("evidence", ""),
                    }
                    for row in guide_rows
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    if coverage.get("relatedTinGroups"):
        st.subheader("Related-TIN aggregation")
        st.dataframe(pd.DataFrame(coverage["relatedTinGroups"]), width="stretch", hide_index=True)
    if coverage.get("commonBeneficiaryGroups"):
        st.subheader("Common-beneficiary aggregation")
        st.dataframe(pd.DataFrame(coverage["commonBeneficiaryGroups"]), width="stretch", hide_index=True)


def render_queue(ledger, role: str, username: str) -> None:
    view = load_mvp_view(ledger)
    if can_access(role, "queue"):
        if st.button("Get next"):
            item = get_next_work_item(ledger, username, username)
            if item is None:
                st.info("No open CTR, DOEP, or MIL work item is available.")
            else:
                st.success(f"Assigned {item['work_type']} {item['source_id']} to {username}.")
                st.session_state["mvp_get_next"] = item
        item = st.session_state.get("mvp_get_next")
        if item:
            st.write(item)
        work_ids = [row["work_id"] for row in view["workItems"]]
        if work_ids:
            selected = st.selectbox("Work item", work_ids)
            assignee = st.text_input("Assign to", value=username)
            cols = st.columns(3)
            if cols[0].button("Assign"):
                assign_work_item(ledger, selected, assignee, username)
                st.rerun()
            if cols[1].button("Approve"):
                review_work_item(ledger, selected, "APPROVED", username)
                st.rerun()
            if cols[2].button("Reject"):
                review_work_item(ledger, selected, "REJECTED", username)
                st.rerun()
    if view["workItems"]:
        st.dataframe(pd.DataFrame(view["workItems"]), width="stretch", hide_index=True)
    else:
        st.info("No CTR, DOEP, or MIL work items are loaded.")


def render_mil(ledger) -> None:
    view = load_mvp_view(ledger)
    st.caption("MIL records cover currency purchases of monetary instruments from $3,000 through $10,000 and keep a 5-year retention date.")
    if view["mil"]:
        st.dataframe(pd.DataFrame(view["mil"]), width="stretch", hide_index=True)
        totals = {}
        for row in view["mil"]:
            key = (row["business_date"], row["purchaser_party_id"])
            totals[key] = totals.get(key, 0) + float(row["cash_amount"])
        st.subheader("MIL aggregation")
        st.dataframe(
            pd.DataFrame(
                [
                    {"Business date": day, "Purchaser": party, "Cash amount": amount}
                    for (day, party), amount in sorted(totals.items())
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No MIL records have been created yet.")


def render_doep(ledger, role: str, username: str) -> None:
    view = load_mvp_view(ledger)
    st.caption("DOEP designations are validated locally, then filed with a simulated acknowledgement. This UI does not connect to BSA E-Filing.")
    if view["designations"]:
        st.subheader("DOEP validation")
        st.dataframe(pd.DataFrame(view["designations"]), width="stretch", hide_index=True)
    if view["exemptions"]:
        st.subheader("Exemption outcomes")
        st.dataframe(pd.DataFrame(view["exemptions"]), width="stretch", hide_index=True)
    if view["doep"]:
        st.subheader("DOEP filings")
        st.dataframe(pd.DataFrame(view["doep"]), width="stretch", hide_index=True)
        if can_access(role, "doep") and role in {"analyst", "filer", "admin"}:
            ready = [row["doep_id"] for row in view["doep"] if row["validation_status"] == "VALID"]
            if ready:
                selected = st.selectbox("DOEP to file", ready)
                if st.button("File DOEP"):
                    try:
                        file_doep(ledger, selected, username)
                        st.rerun()
                    except MvpError as error:
                        st.error(str(error))
    else:
        st.info("No DOEP filings are loaded.")


def render_qa(ledger, username: str) -> None:
    view = load_mvp_view(ledger)
    st.caption("A deterministic sample of CTR work items is selected for QA.")
    if not view["qa"]:
        st.info("No CTR work items are currently in the QA sample.")
        return
    st.dataframe(pd.DataFrame(view["qa"]), width="stretch", hide_index=True)
    selected = st.selectbox("QA work item", [row["work_id"] for row in view["qa"]])
    cols = st.columns(2)
    if cols[0].button("QA pass"):
        record_qa_result(ledger, selected, "PASS", username)
        st.rerun()
    if cols[1].button("QA fail"):
        record_qa_result(ledger, selected, "FAIL", username)
        st.rerun()


def render_amendments(ledger, batch_id: str | None, role: str, username: str, alerts: list[dict[str, Any]]) -> None:
    view = load_mvp_view(ledger)
    st.caption("Accepted CTRs can be amended. Earlier corrections stay on Edit alert.")
    accepted = [row["Alert ID"] for row in alerts if row.get("Filing status") == "FinCEN accepted"]
    if accepted and role in {"analyst", "filer", "admin"}:
        alert_id = st.selectbox("Accepted alert", accepted)
        reason = st.text_input("Amendment reason", value="Correct synthetic filing details")
        if st.button("Create amendment"):
            try:
                result = create_amendment(ledger, alert_id, reason, username, _data_dir(batch_id))
                st.success(f"Amendment {result['amendmentId']} accepted with BSA ID {result['bsaId']}.")
            except MvpError as error:
                st.error(str(error))
    elif not accepted:
        st.info("Move a CTR to FinCEN accepted before creating an amendment.")
    if view["amendments"]:
        st.dataframe(pd.DataFrame(view["amendments"]), width="stretch", hide_index=True)


_RECON_ICON = {"PASS": "✅", "WARN": "🟡", "FAIL": "🔴", "SKIPPED": "⚪"}
_EXPECTED_SUMMARIES = Path(__file__).resolve().parents[1] / "data" / "phase1" / "expected_phase1_summary.json"


def render_reconciliation(ledger, batches: list[dict], default_batch: str | None) -> None:
    """Pass/fail reconciliation of one batch (MVP Step 24)."""
    import json

    from ctr_reconciliation import reconcile_batch, write_report
    from ctr_a2a.state_store import StateStore

    batch_ids = [row["batch_id"] for row in batches]
    if not batch_ids:
        st.info("No batch has been processed yet.")
        return
    left, right = st.columns([3, 3])
    with left:
        index = batch_ids.index(default_batch) if default_batch in batch_ids else 0
        batch_id = st.selectbox("Batch", batch_ids, index=index, key="recon_batch")
    with right:
        use_expected = st.checkbox(
            "Compare with the Phase 1 expected results",
            value=batch_id.startswith("CTR-PHASE1") and _EXPECTED_SUMMARIES.exists(),
            help="Only meaningful for the 100-transaction Phase 1 batch.",
            key="recon_expected",
        )
    expected = json.loads(_EXPECTED_SUMMARIES.read_text(encoding="utf-8")) if use_expected else None
    report = reconcile_batch(StateStore(ledger), batch_id, expected)

    banner = {
        "PASS": st.success,
        "WARN": st.warning,
        "FAIL": st.error,
    }[report["result"]]
    banner(
        {
            "PASS": "Reconciled. Every check passed.",
            "WARN": "Reconciled with items for review. No inconsistency was found, but some work needs a person.",
            "FAIL": "Not reconciled. The ledger is inconsistent or work was lost. Do not treat this batch as complete.",
        }[report["result"]]
    )

    counts = report["counts"]
    cols = st.columns(5)
    cols[0].metric("Input transactions", counts.get("inputTransactions", 0))
    cols[1].metric("Active candidates", counts.get("activeCandidates", 0))
    cols[2].metric("Alerts", counts.get("alerts", 0))
    cols[3].metric("Submitted", counts.get("submissions", 0))
    cols[4].metric("Acknowledged", counts.get("acknowledged", 0))

    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Result": f"{_RECON_ICON[c['status']]} {c['status']}",
                    "Check": f"{c['id']} {c['name']}",
                    "Expected": json.dumps(c["expected"]) if isinstance(c["expected"], dict) else str(c["expected"]),
                    "Actual": json.dumps(c["actual"]) if isinstance(c["actual"], dict) else str(c["actual"]),
                }
                for c in report["checks"]
            ]
        ),
        width="stretch",
        hide_index=True,
    )
    for check in report["checks"]:
        if check["status"] in {"WARN", "FAIL"}:
            with st.expander(f"{_RECON_ICON[check['status']]} {check['id']} {check['name']}", expanded=check["status"] == "FAIL"):
                if check["detail"]:
                    st.caption(check["detail"])
                if check["items"]:
                    st.dataframe(pd.DataFrame({"Detail": check["items"]}), width="stretch", hide_index=True)
    action_cols = st.columns([1, 1, 4])
    with action_cols[0]:
        if st.button("Save report"):
            path = write_report(report)
            st.session_state["recon_saved"] = str(path)
    with action_cols[1]:
        st.download_button("Download JSON", json.dumps(report, indent=2, sort_keys=True), file_name=f"reconciliation_{batch_id}.json")
    if st.session_state.get("recon_saved"):
        st.caption(f"Saved to `{st.session_state['recon_saved']}`")
    st.caption(f"Reconciliation ran in {report['reconciliationTimeMs']} ms. Read-only: no ledger rows were changed.")


def render_performance(ledger) -> None:
    """Measured pipeline timings: recent runs from the ledger and the latest benchmark report."""
    import json

    import ctr_perf
    from ctr_a2a.state_store import StateStore

    with StateStore(ledger).connect() as db:
        rows = [dict(r) for r in db.execute(
            "SELECT batch_id,metrics_json,created_at FROM performance_run ORDER BY created_at DESC LIMIT 20"
        ).fetchall()]
    st.subheader("Recent pipeline runs")
    if not rows:
        st.info("No timed run has been recorded yet. Run the orchestrator to record one.")
    else:
        runs = [(r, json.loads(r["metrics_json"])) for r in rows]
        latest_row, latest = runs[0]
        cols = st.columns(5)
        cols[0].metric("Batch time", f"{latest['totalBatchMs'] / 1000:.2f} s")
        cols[1].metric("Throughput", f"{latest['transactionsPerSecond']} tx/s")
        cols[2].metric("A2A overhead", f"{latest['a2aOverheadMs']:.0f} ms")
        cols[3].metric("Peak memory", f"{latest['peakMemoryMb']:.0f} MB")
        cols[4].metric("Avg CPU", f"{latest['avgCpuPercent']:.0f} %")
        st.caption(f"Latest run: `{latest_row['batch_id']}` at {str(latest_row['created_at'])[:19]}. Startup of the six agents ({latest['startupMs']:.0f} ms) is not part of batch time.")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Stage": s["stage"],
                        "Round trip (ms)": s["roundTripMs"],
                        "Agent processing (ms)": s["agentProcessingMs"],
                        "A2A overhead (ms)": s["a2aOverheadMs"],
                        "Status": s["status"],
                    }
                    for s in latest["stages"]
                ]
            ),
            width="stretch",
            hide_index=True,
        )
        st.caption("Overhead = round trip minus the agent's own processing time. It also contains any wait before the agent started, which is not separated here.")
        if len(runs) > 1:
            st.line_chart(
                pd.DataFrame(
                    {"Batch time (ms)": [m["totalBatchMs"] for _, m in reversed(runs)]},
                    index=[str(r["created_at"])[11:19] for r, _ in reversed(runs)],
                )
            )

    st.subheader("Latest benchmark")
    report = ctr_perf.load_report()
    if not report:
        st.info("No benchmark report yet. Run `python benchmark.py` to create reports/performance_report.json.")
        return
    protocol = report["protocol"]
    st.caption(
        f"{report['generatedAt'][:19]} · {protocol['warmups']} warm-up and {protocol['measuredRuns']} measured runs per configuration"
        + ("" if protocol["fullProtocol"] else " · smaller than the full MVP protocol (5 warm-ups, 100 runs)")
    )
    table = []
    for config, block in report["configurations"].items():
        for metric, stats in block["metrics"].items():
            table.append({"Configuration": config, "Metric": metric, **{k: v for k, v in stats.items() if k != "count"}})
    st.dataframe(pd.DataFrame(table), width="stretch", hide_index=True)
    comparison = report.get("comparison") or {}
    if comparison:
        like = comparison["likeForLike"]
        st.markdown(
            f"**Like for like (detection only):** single application {like['singleApplicationDetectionMs']} ms, "
            f"A2A detection stage {like['a2aDetectionStageProcessingMs']} ms."
        )
        st.markdown(
            f"**Throughput:** {comparison['throughput']['measuredEndToEndTps']} tx/s end to end "
            f"against a {comparison['throughput']['productionTargetTps']} tx/s production target. "
            f"{comparison['throughput']['note']}"
        )
        st.caption(comparison["note"])
        extras = [
            f"{label}: {comparison[key]}"
            for label, key in (
                ("A2A transport cost (B minus in-process reference), ms", "a2aTransportCostMs"),
                ("RAG cost (C minus B), ms", "ragCostMs"),
                ("Parallel speed-up (B / D)", "parallelSpeedup"),
            )
            if key in comparison
        ]
        if extras:
            st.caption("  \n".join(extras))


def render_traceability(ledger, role: str) -> None:
    """Rule to source-document traceability with independently verified document hashes."""
    import ctr_registry as registry

    documents = registry.verify_documents()
    rows = registry.trace(documents)
    stats = registry.summary(rows)
    cols = st.columns(4)
    cols[0].metric("Rules", stats["rules"])
    cols[1].metric("Fully implemented", stats["implemented"], delta=f"{stats['partial']} partial", delta_color="off", delta_arrow="off")
    cols[2].metric("Source verified", stats["sourceVerified"])
    cols[3].metric("Source not on file", stats["sourceNotOnFile"], delta="cannot be verified" if stats["sourceNotOnFile"] else None, delta_color="inverse", delta_arrow="off")
    if stats["sourceHashMismatch"]:
        st.error(f"{stats['sourceHashMismatch']} document(s) differ from the hash recorded at intake. Do not rely on them.")
    if stats["sourceNotOnFile"]:
        st.warning(
            "Rules citing a source document that is not on file are implemented but their source cannot be verified here. "
            "Add the official document to rag-documents/ and record it in the manifest."
        )
    icon = {"VERIFIED": "✅", "NOT_ON_FILE": "🟡", "HASH_MISMATCH": "🔴", "NOT_APPLICABLE": "⚪"}
    st.subheader("Rules and their sources")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Rule": r["ruleId"],
                    "Name": r["ruleName"],
                    "Implementation": r["implementation"],
                    "Source": f"{icon[r['evidence']]} {r['sourceSection']}",
                    "Document": r["sourceDocument"],
                    "Evidence": r["detail"],
                }
                for r in rows
            ]
        ),
        width="stretch",
        hide_index=True,
    )
    st.caption("Rule IDs are internal application identifiers, not official FinCEN numbers. Approval in this POC is simulated.")
    st.subheader("Regulatory document registry")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Status": f"{icon.get(d['status'], '⚪')} {d['status']}",
                    "Type": d["documentType"],
                    "Document": d["path"],
                    "Version": d["version"],
                    "SHA-256 (actual)": d["actualSha256"][:16] + "…" if d["actualSha256"] else "",
                }
                for d in documents
            ]
        ),
        width="stretch",
        hide_index=True,
    )
    buttons = st.columns([1, 1, 4])
    with buttons[0]:
        csv_data = pd.DataFrame(rows).to_csv(index=False)
        st.download_button("Download CSV", csv_data, file_name="regulatory_traceability.csv", mime="text/csv")
    with buttons[1]:
        if role == "admin" and st.button("Save registry to ledger"):
            from ctr_a2a.state_store import StateStore

            count = registry.sync_ledger(StateStore(ledger), documents)
            registry.write_traceability_csv(rows)
            st.session_state["registry_saved"] = count
    if st.session_state.get("registry_saved"):
        st.caption(f"Saved {st.session_state['registry_saved']} document records and reports/regulatory_traceability.csv.")


def render_audit(ledger) -> None:
    view = load_mvp_view(ledger)
    if view["audit"]:
        st.dataframe(pd.DataFrame(view["audit"]), width="stretch", hide_index=True)
    else:
        st.info("No audit events have been recorded yet.")


def render_reports(ledger) -> None:
    report = internal_report(ledger)
    cols = st.columns(4)
    cols[0].metric("MIL records", report["milCount"])
    cols[1].metric("DOEP filings", report["doepCount"])
    cols[2].metric("Open work", report["openWork"])
    cols[3].metric("QA pending", report["qaPending"])
    st.subheader("CTR by filing status")
    st.dataframe(pd.DataFrame(report["ctrByStatus"]), width="stretch", hide_index=True)
    st.subheader("CTR by business date")
    st.dataframe(pd.DataFrame(report["ctrByDate"]), width="stretch", hide_index=True)
    st.caption(
        f"Amendments {report['amendments']} · retained records {report['retained']} · purged records {report['purged']}"
    )


def render_retention(ledger, role: str, username: str, batch_id: str | None) -> None:
    view = load_mvp_view(ledger)
    st.caption("Historical CTRs, MILs, DOEPs, and associated transactions stay until the 5-year retention date.")
    if view["retention"]:
        st.dataframe(pd.DataFrame(view["retention"]), width="stretch", hide_index=True)
    if can_access(role, "purge") and st.button("Purge expired records"):
        result = purge_expired_records(ledger, username)
        st.success(f"Purged {len(result['purged'])} expired records.")
        st.rerun()
    if can_access(role, "autofile") and st.button("File all Ready to e-file CTRs"):
        result = file_ready_ctrs(ledger, username, _data_dir(batch_id))
        st.success(f"Filed {len(result['filed'])} CTRs. Blocked {len(result['blocked'])}.")
        st.rerun()
    if can_access(role, "autofile"):
        from ctr_mvp.guide_ops import run_scheduled_jobs, schedule_filing_job

        job_kind = st.selectbox("E-file job type", ["CTR", "DOEP"], key="efile_job_kind")
        if st.button("Schedule e-file job"):
            job = schedule_filing_job(ledger, job_kind, username)
            st.success(f"Scheduled {job['formKind']} job {job['jobId']}.")
            st.rerun()
        if st.button("Run scheduled e-file jobs"):
            finished = run_scheduled_jobs(ledger, username)
            st.success(f"Completed {len(finished)} local e-file job(s).")
            st.rerun()
        from ctr_mvp.guide_ops import list_filing_jobs

        jobs = list_filing_jobs(ledger)
        st.subheader("Process monitor")
        if jobs:
            st.dataframe(pd.DataFrame(jobs), width="stretch", hide_index=True)
        else:
            st.info("No e-file jobs have been scheduled yet.")
    if role == "admin":
        from ctr_mvp.guide_ops import create_manual_alert, ensure_default_settings, save_setting
        from ctr_a2a.state_store import StateStore

        st.subheader("Solution settings")
        settings = ensure_default_settings(StateStore(ledger))
        ctr_threshold = st.text_input("CTR threshold", settings.get("ctr_threshold", "10000.00"))
        mil_min = st.text_input("MIL minimum", settings.get("mil_min", "3000.00"))
        mil_max = st.text_input("MIL maximum", settings.get("mil_max", "10000.00"))
        lookback = st.text_input("Adjustment lookback days", settings.get("adjustment_lookback_days", "30"))
        review_days = st.text_input("DOEP review frequency days", settings.get("doep_review_days", "365"))
        filter_mil = st.selectbox("Filter exempt MIL purchases", ["N", "Y"], index=0 if settings.get("filter_mil_exemptions", "N") != "Y" else 1)
        if st.button("Save thresholds"):
            save_setting(ledger, "ctr_threshold", ctr_threshold, username)
            save_setting(ledger, "mil_min", mil_min, username)
            save_setting(ledger, "mil_max", mil_max, username)
            save_setting(ledger, "adjustment_lookback_days", lookback, username)
            save_setting(ledger, "doep_review_days", review_days, username)
            save_setting(ledger, "filter_mil_exemptions", filter_mil, username)
            st.success("Thresholds saved.")
        st.subheader("Create a manual alert")
        manual_kind = st.selectbox("Manual alert type", ["CTR", "MIL", "DOEP"], key="manual_alert_kind")
        manual_party = st.text_input("Party ID", key="manual_party")
        manual_date = st.text_input("Business date", "2026-12-21", key="manual_date")
        if st.button("Create manual alert"):
            created = create_manual_alert(
                ledger,
                manual_kind,
                username,
                business_date=manual_date,
                party_id=manual_party,
            )
            st.success(f"Created {created.get('alert_kind')} alert {created.get('alert_id')}.")
            st.rerun()
    if view["queue"]:
        st.subheader("Automated filing queue")
        st.dataframe(pd.DataFrame(view["queue"]), width="stretch", hide_index=True)


def render_missed(ledger) -> None:
    """Business days where a party's cash exceeded the threshold but no CTR alert exists."""
    from ctr_a2a.state_store import StateStore
    from ctr_missed import by_day, find_missed

    rows = find_missed(StateStore(ledger))
    if not rows:
        st.success("No over-threshold totals are missing a CTR alert.")
        return
    days = by_day(rows)
    st.error(f"{len(rows):,} over-threshold total(s) across {len(days)} business day(s) have no CTR alert.")
    left, right = st.columns([2, 3])
    with left:
        st.markdown("**Missed per business day**")
        st.dataframe(
            pd.DataFrame(days), width="stretch", hide_index=True,
            column_config={"Largest": st.column_config.NumberColumn("Largest", format="dollar")},
        )
    with right:
        day = st.selectbox("Business day", ["All days", *[d["Business date"] for d in days]], key="missed_day")
        shown = [r for r in rows if day == "All days" or r["Business date"] == day]
        st.dataframe(
            pd.DataFrame(shown), width="stretch", hide_index=True,
            column_config={c: st.column_config.NumberColumn(c, format="dollar") for c in ("Cash in", "Cash out", "Over by")},
        )


def _show_sources(sources: list[dict[str, Any]]) -> None:
    if not sources:
        st.caption("No matching passage in the regulation documents on file.")
    for item in sources:
        st.markdown(f"- **{item['citation']}**")
        if item.get("text"):
            st.caption(item["text"])


def render_alert_guidance(ledger, detail: dict[str, Any]) -> None:
    """Advisory regulation references for one alert. The rules engine decided; these only explain."""
    from ctr_a2a.state_store import StateStore
    from ctr_guidance import explain_alert

    with st.expander("Why this CTR? Regulation references (advisory)"):
        st.caption("Retrieved from the regulation documents on file. They explain the rules; they did not decide this alert.")
        for item in explain_alert(detail, StateStore(ledger)):
            st.markdown(f"**{item['topic']}** - {item['why']}")
            _show_sources(item["sources"])


def render_issue_guidance(ledger, issues: list[dict[str, Any]], alert_id: str) -> None:
    from ctr_a2a.state_store import StateStore
    from ctr_guidance import explain_validation

    chosen = st.selectbox("Regulation help for", range(len(issues)), key=f"help_pick_{alert_id}",
                          format_func=lambda i: str(issues[i].get("What is missing", "")))
    result = explain_validation(str(issues[chosen].get("What is missing", "")), StateStore(ledger))
    st.markdown(f"**{result['topic']}**")
    _show_sources(result["sources"])


def render_regulations(ledger) -> None:
    """Free-text search over the regulation documents on file, with citations."""
    from ctr_a2a.state_store import StateStore
    from ctr_guidance import ask

    st.caption("Search the FinCEN guides, eCFR sections and FAQ on file. Results are passages with citations, not decisions.")
    question = st.text_input("Question", placeholder="e.g. multiple branches aggregation, exempt person, filing deadline", key="reg_question")
    if question:
        _show_sources(ask(question, StateStore(ledger)))
