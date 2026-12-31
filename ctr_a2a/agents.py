"""Deterministic business handlers behind the independent A2A agents."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from ctr_agent import CTRAgent, GroupDecision, PartyRoleTotal, _decision_to_dict
from ctr_efile import validate_efile
from ctr_fincen_xml import build_ctrx_xml, write_ctrx_file
from ctr_ingest import ingest_teller_feed, load_teller_feed, persist_ctr_filing
from ctr_mvp.engine import (
    apply_doep_exemptions,
    identify_conductor_groups,
    identify_multi_tin_groups,
    load_designations,
    run_operations,
)
from ctr_mvp.guide_ops import apply_amount_adjustments, ensure_default_settings
from ctr_rules import DEFAULT_RULES_PATH, RuleRegistry
from ctr_search import PostgresSearchIndex
from .state_store import StateStore, utc_now


@dataclass(frozen=True)
class AgentConfig:
    data_dir: Path
    db_path: Path
    output_dir: Path
    rules_path: Path = DEFAULT_RULES_PATH


class BusinessHandlers:
    def __init__(self, store: StateStore, config: AgentConfig):
        self.store = store
        self.config = config

    def detect_batch(self, request: dict[str, Any]) -> dict[str, Any]:
        batch_id = self._required(request, "batchId")
        ingest_teller_feed(self.store, self.config.data_dir)
        feed = load_teller_feed(self.store, self.config.data_dir)
        accounts = {row["account_id"]: row for row in feed["accounts"]}
        designations = load_designations(self.config.data_dir)
        settings = ensure_default_settings(self.store)
        apply_amount_adjustments(
            self.store,
            self.config.data_dir,
            feed["transactions"],
            lookback_days=int(settings.get("adjustment_lookback_days") or 30),
        )
        transactions = apply_doep_exemptions(feed["transactions"], accounts, designations)
        result = CTRAgent(self.config.data_dir, self.config.rules_path).screen(
            transactions,
            {row["party_id"]: row for row in feed["parties"]},
            accounts,
            {row["branch_id"] for row in feed["branches"]},
            feed["relationships"],
        )
        by_id = {row["transaction_id"]: row for row in transactions}
        self.store.begin_batch(batch_id, len(transactions))
        self.store.set_checkpoint(batch_id, "DETECTION", "START", "COMMITTED")

        issues_by_tx: dict[str, list[Any]] = {}
        for issue in result.validation_issues:
            issues_by_tx.setdefault(issue.transaction_id, []).append(issue)
        for transaction in transactions:
            tx_id = transaction.get("transaction_id", "")
            status = result.transaction_statuses.get(tx_id, "INCOMPLETE")
            tx_issues = issues_by_tx.get(tx_id, [])
            error_code = tx_issues[0].code if tx_issues else None
            reason = "; ".join(issue.message for issue in tx_issues) if tx_issues else None
            self.store.upsert_transaction_status(batch_id, tx_id, status, error_code, reason)
            if status == "INCOMPLETE":
                self.store.record_error(batch_id, "TRANSACTION", tx_id, error_code or "INCOMPLETE", reason or "Input validation failed")

        held_keys: set[tuple[str, str]] = set()
        held_dates: set[str] = set()
        for tx_id, status in result.transaction_statuses.items():
            if status != "INCOMPLETE":
                continue
            source = by_id.get(tx_id)
            if not source:
                held_dates.update(row.get("business_date", "") for row in transactions)
                continue
            day = source.get("business_date", "")
            account = accounts.get(source.get("account_id", ""))
            party_id = source.get("on_behalf_of_party_id", "").strip()
            if not party_id and account:
                party_id = account.get("primary_owner_party_id", "").strip()
            if day and party_id:
                held_keys.add((day, party_id))
            elif day:
                held_dates.add(day)

        cases: list[dict[str, Any]] = []
        reportable_transaction_ids: set[str] = set()
        held_count = 0
        active_candidate_keys: set[str] = set()
        current_aggregation_keys: set[str] = set()
        for decision in result.decisions:
            agg_key = self._aggregation_key(decision.business_date, decision.applicable_party_id, decision.rule_set_version)
            current_aggregation_keys.add(agg_key)
            is_held = (decision.business_date, decision.applicable_party_id) in held_keys or decision.business_date in held_dates
            state = "HELD_INCOMPLETE_INPUT" if is_held else ("CANDIDATE" if decision.ctr_required else "NOT_REPORTABLE")
            self.store.upsert_aggregation({
                "batch_id": batch_id,
                "aggregation_key": agg_key,
                "business_date": decision.business_date,
                "applicable_party_id": decision.applicable_party_id,
                "status": state,
                "cash_in": decision.total_cash_in,
                "cash_out": decision.total_cash_out,
                "transaction_ids": decision.transaction_ids,
                "rule_set_version": decision.rule_set_version,
                "error_reason": "At least one transaction in this aggregation is incomplete" if is_held else None,
            })
            self.store.set_checkpoint(batch_id, "AGGREGATION", agg_key, "COMMITTED")
            if is_held:
                held_count += 1
                self.store.record_error(batch_id, "AGGREGATION", agg_key, "AGGREGATION_HELD", "Incomplete related transaction; aggregation held to avoid undercount")
                continue
            if not decision.ctr_required:
                continue
            payload = _decision_to_dict(decision)
            candidate_id = self._stable_id("CAND", batch_id, agg_key)
            self.store.upsert_candidate(candidate_id, batch_id, agg_key, payload)
            active_candidate_keys.add(agg_key)
            cases.append({"candidateId": candidate_id, **payload})
            reportable_transaction_ids.update(decision.transaction_ids)

        threshold = RuleRegistry(self.config.rules_path).for_date(
            date.fromisoformat(transactions[0]["business_date"])
        ).threshold if transactions else None
        self._audit_rule_execution(batch_id, result, threshold)
        if threshold is not None:
            parties = feed["parties"]
            incomplete_ids = {
                tx_id
                for tx_id, status in result.transaction_statuses.items()
                if status == "INCOMPLETE"
            }
            multi_tin = identify_multi_tin_groups(
                transactions, accounts, parties, threshold, incomplete_ids
            )
            conductor = identify_conductor_groups(
                transactions, accounts, threshold, reportable_transaction_ids, incomplete_ids
            )
            for group in multi_tin + conductor:
                if not group.get("ctrRequired"):
                    continue
                rule_version = result.decisions[0].rule_set_version if result.decisions else "CTR-POC-1.0.0"
                agg_key = (
                    f"{group['businessDate']}|{group['aggregationKind']}|"
                    f"{group.get('tin') or group['applicablePartyId']}|{rule_version}"
                )
                reasons = []
                if group["cashIn"] > threshold:
                    reasons.append(f"{group['aggregationKind']}_CASH_IN_THRESHOLD_EXCEEDED")
                if group["cashOut"] > threshold:
                    reasons.append(f"{group['aggregationKind']}_CASH_OUT_THRESHOLD_EXCEEDED")
                payload = {
                    "caseId": None,
                    "businessDate": group["businessDate"],
                    "ruleSetVersion": rule_version,
                    "applicablePartyId": group["applicablePartyId"],
                    "ctrRequired": True,
                    "triggerReasons": reasons,
                    "totalCashIn": float(group["cashIn"]),
                    "totalCashOut": float(group["cashOut"]),
                    "transactionIds": group["transactionIds"],
                    "parties": [
                        {
                            "partyId": party_id,
                            "role": (
                                ("2b" if group["aggregationKind"] == "CONDUCTOR" and any(
                                    other != group["applicablePartyId"] for other in group.get("partyIds") or []
                                ) else "2a")
                                if party_id == group["applicablePartyId"]
                                else "2c"
                            ),
                            "cashIn": float(group["cashIn"]),
                            "cashOut": float(group["cashOut"]),
                            "transactionIds": group["transactionIds"],
                        }
                        for party_id in group.get("partyIds") or [group["applicablePartyId"]]
                    ],
                    "validationStatus": "PENDING",
                    "filingStatus": "NOT_SUBMITTED",
                    "aggregationKind": group["aggregationKind"],
                    "partyIds": group.get("partyIds") or [group["applicablePartyId"]],
                }
                current_aggregation_keys.add(agg_key)
                self.store.upsert_aggregation({
                    "batch_id": batch_id,
                    "aggregation_key": agg_key,
                    "business_date": group["businessDate"],
                    "applicable_party_id": group["applicablePartyId"],
                    "status": "CANDIDATE",
                    "cash_in": group["cashIn"],
                    "cash_out": group["cashOut"],
                    "transaction_ids": group["transactionIds"],
                    "rule_set_version": rule_version,
                    "error_reason": None,
                })
                candidate_id = self._stable_id("CAND", batch_id, agg_key)
                self.store.upsert_candidate(candidate_id, batch_id, agg_key, payload)
                active_candidate_keys.add(agg_key)
                cases.append({"candidateId": candidate_id, **payload})
                reportable_transaction_ids.update(group["transactionIds"])

        superseded_count = self.store.supersede_candidates_not_in(batch_id, active_candidate_keys)
        self.store.supersede_aggregations_not_in(batch_id, current_aggregation_keys)

        incomplete_count = sum(status == "INCOMPLETE" for status in result.transaction_statuses.values())
        evaluated_count = len(transactions) - incomplete_count
        self.store.set_batch_progress(
            batch_id,
            successful_count=evaluated_count,
            failed_count=incomplete_count,
            pending_count=held_count,
        )
        batch_status = "COMPLETED_WITH_ERRORS" if incomplete_count or held_count else "DETECTION_COMPLETED"
        self.store.set_batch_status(batch_id, batch_status)
        self.store.set_checkpoint(batch_id, "DETECTION", "COMPLETE", "COMMITTED")
        return {
            "batchId": batch_id,
            "agent": "DETECTION_AGGREGATION",
            "status": batch_status,
            "totalTransactions": len(transactions),
            "evaluatedTransactions": evaluated_count,
            "failedTransactions": incomplete_count,
            "heldAggregations": held_count,
            "candidateCount": len(cases),
            "reportableTransactionCount": len(reportable_transaction_ids),
            "nonReportableTransactionCount": len(transactions) - len(reportable_transaction_ids),
            "supersededCandidates": superseded_count,
            "ruleSetVersions": sorted({case["ruleSetVersion"] for case in cases}),
            "candidateIds": [case["candidateId"] for case in cases],
        }

    def _audit_rule_execution(self, batch_id: str, result: Any, threshold: Any) -> None:
        """One audit row per rule evaluated by the detection step, with real counts from this run."""
        from ctr_audit import record_rule_execution

        decisions = result.decisions
        statuses = list(result.transaction_statuses.values())
        version = decisions[0].rule_set_version if decisions else "n/a"
        limit = threshold
        rows = (
            ("CTR014", "Mandatory filing information", len(statuses), sum(s == "INCOMPLETE" for s in statuses),
             {"matchedMeans": "transactions held as incomplete"}),
            ("CTR010", "Exemption validation", len(statuses), sum(s == "EXEMPT" for s in statuses),
             {"matchedMeans": "transactions excluded as validly exempt"}),
            ("CTR005", "Cash-in aggregation", len(decisions), sum(d.total_cash_in > 0 for d in decisions),
             {"matchedMeans": "aggregations with cash in"}),
            ("CTR006", "Cash-out aggregation", len(decisions), sum(d.total_cash_out > 0 for d in decisions),
             {"matchedMeans": "aggregations with cash out"}),
            ("CTR007", "Reporting threshold (strictly greater than $10,000)", len(decisions),
             sum(d.ctr_required for d in decisions), {"threshold": str(limit), "operator": "GT"}),
        )
        for rule_id, name, evaluated, matched, detail in rows:
            record_rule_execution(self.store, batch_id, rule_id, name, version, evaluated, matched, detail)

    def create_alerts(self, request: dict[str, Any]) -> dict[str, Any]:
        batch_id = self._required(request, "batchId")
        candidates = self.store.list_candidates(batch_id)
        created = 0
        complete_count = 0
        existing = 0
        failed = 0
        pending_review = 0
        fail_candidate_ids = set(request.get("failCandidateIds", []))
        feed = load_teller_feed(self.store, self.config.data_dir)
        if not feed["parties"]:
            ingest_teller_feed(self.store, self.config.data_dir)
            feed = load_teller_feed(self.store, self.config.data_dir)
        party_records = {row["party_id"]: row for row in feed["parties"]}
        rule_registry = RuleRegistry(self.config.rules_path)
        for candidate in candidates:
            candidate_id = candidate["candidate_id"]
            alert_id = self._stable_id("ALERT", candidate_id)
            try:
                if candidate_id in fail_candidate_ids:
                    raise RuntimeError("Injected synthetic alert creation failure")
                payload = json.loads(candidate["payload_json"])
                ruleset = rule_registry.for_date(date.fromisoformat(payload["businessDate"]))
                missing_fields = sorted({
                    f"{item['partyId']}.{issue.message.rsplit('field ', 1)[-1]}"
                    for item in payload["parties"]
                    for issue in CTRAgent._validate_party(
                        payload["transactionIds"][0],
                        item["partyId"],
                        party_records.get(item["partyId"], {}),
                        ruleset,
                    )
                })
                completeness_status = "INCOMPLETE" if missing_fields else "COMPLETE"
                alert_status = "PENDING_REVIEW" if missing_fields else "CREATED"
                if self.store.create_alert_once(
                    batch_id,
                    candidate_id,
                    alert_id,
                    alert_status,
                    completeness_status,
                    missing_fields,
                ):
                    PostgresSearchIndex(self.store).index_alert({
                        "alertId": alert_id, "batchId": batch_id, "status": alert_status,
                        "missingFields": missing_fields, "payload": payload,
                    })
                    if missing_fields:
                        pending_review += 1
                    else:
                        created += 1
                        complete_count += 1
                else:
                    existing += 1
                    if missing_fields:
                        pending_review += 1
                    else:
                        complete_count += 1
                    self.store.set_alert_status(
                        candidate_id,
                        alert_status,
                        completeness_status,
                        missing_fields,
                    )
                persist_ctr_filing(
                    self.store,
                    batch_id,
                    alert_id,
                    payload,
                    "Validation hold" if missing_fields else "In Process",
                    completeness_status,
                    self.config.data_dir,
                )
                self.store.update_candidate_status(
                    candidate_id,
                    "MANUAL_REVIEW" if missing_fields else "ALERT_CREATED",
                )
                self.store.set_checkpoint(
                    batch_id,
                    "ALERT",
                    candidate_id,
                    "MANUAL_REVIEW" if missing_fields else "COMMITTED",
                )
            except Exception as error:
                failed += 1
                self.store.update_candidate_status(candidate_id, "ALERT_FAILED")
                self.store.set_checkpoint(batch_id, "ALERT", candidate_id, "RETRY_PENDING")
                self.store.record_error(batch_id, "ALERT", candidate_id, "ALERT_CREATION_FAILED", str(error))
        batch_status = "COMPLETED_WITH_ERRORS" if failed else "COMPLETED"
        self.store.set_checkpoint(batch_id, "ALERT", "BATCH", batch_status)
        return {
            "batchId": batch_id,
            "agent": "ALERT_CREATION",
            "status": batch_status,
            "candidateCount": len(candidates),
            "createdAlerts": created,
            "completeAlerts": complete_count,
            "pendingReviewAlerts": pending_review,
            "alreadyCreated": existing,
            "failedAlerts": failed,
        }


    def _write_ctrx(self, decisions: list[GroupDecision], xml_path: Path) -> dict[str, Any]:
        """Write the CTRX batch with the configured engine: the Java builder (default when a JDK is available) or Python (CTR_XML_ENGINE=python)."""
        from ctr_fincen_xml_java import build_request, build_with_java, resolve_engine

        if resolve_engine() == "java":
            metadata = build_with_java(build_request(self.config.data_dir, decisions), xml_path)
            from ctr_rag import cite

            metadata["ragCitations"] = cite("EFilingBatchXML FormTypeCode CTRX Activity Party CurrencyTransactionActivity")
            metadata["engine"] = "java"
            return metadata
        document, metadata = build_ctrx_xml(self.config.data_dir, decisions)
        write_ctrx_file(document, xml_path)
        metadata["engine"] = "python"
        return metadata

    def create_efile(self, request: dict[str, Any]) -> dict[str, Any]:
        batch_id = self._required(request, "batchId")
        alerts = self._alert_rows(batch_id)
        if not alerts:
            return {"batchId": batch_id, "agent": "EFILE_CREATION", "status": "NO_AUTHORIZED_ALERTS", "efilePath": None}
        candidate_statuses = {row["status"] for row in self.store.list_candidates(batch_id)}
        if "ALERT_FAILED" in candidate_statuses or "READY" in candidate_statuses:
            return {
                "batchId": batch_id,
                "agent": "EFILE_CREATION",
                "status": "BLOCKED_PENDING_ALERTS",
                "efilePath": None,
            }
        # Authorization is explicit in the workflow database. The POC orchestrator
        # sets alerts to AUTHORIZED only in its synthetic test mode.
        authorized = [row for row in alerts if row["status"] == "AUTHORIZED"]
        if not authorized:
            return {"batchId": batch_id, "agent": "EFILE_CREATION", "status": "WAITING_FOR_AUTHORIZATION", "efilePath": None}
        decisions = [self._decision_from_payload(json.loads(row["payload_json"])) for row in authorized]
        xml_path = self.config.output_dir / "outbound" / f"{batch_id}.xml"
        xml_path.parent.mkdir(parents=True, exist_ok=True)
        metadata = self._write_ctrx(decisions, xml_path)
        xml_path.with_suffix(".activity_map.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        validation = validate_efile(xml_path, self.config.data_dir, rules_path=self.config.rules_path)
        status = "XML_VALIDATED" if validation["validationStatus"] == "VALID_CTRX" else "VALIDATION_FAILED"
        with self.store.connect() as db:
            db.execute(
                """INSERT INTO efile_batch(batch_id,status,xml_path,validation_json,updated_at)
                   VALUES(?,?,?,?,?) ON CONFLICT(batch_id) DO UPDATE SET
                   status=excluded.status,xml_path=excluded.xml_path,
                   validation_json=excluded.validation_json,updated_at=excluded.updated_at""",
                (batch_id, status, str(xml_path), json.dumps(validation), utc_now()),
            )
            if status == "XML_VALIDATED":
                db.execute(
                    "UPDATE filing_packet SET filing_status=?, updated_at=? WHERE batch_id=?",
                    ("Ready for E-File", utc_now(), batch_id),
                )
        self.store.set_checkpoint(batch_id, "EFILE", "BATCH", status)
        if status != "XML_VALIDATED":
            self.store.record_error(batch_id, "EFILE", batch_id, "EFILE_VALIDATION_FAILED", "; ".join(validation.get("errors", [])))
        return {"batchId": batch_id, "agent": "EFILE_CREATION", "status": status, "efilePath": str(xml_path), "reportCount": len(decisions), "validation": validation}

    def mock_submit(self, request: dict[str, Any]) -> dict[str, Any]:
        batch_id = self._required(request, "batchId")
        with self.store.connect() as db:
            efile = db.execute("SELECT * FROM efile_batch WHERE batch_id=?", (batch_id,)).fetchone()
        if not efile or efile["status"] != "XML_VALIDATED":
            return {"batchId": batch_id, "agent": "SUBMISSION_ACK", "status": "BLOCKED_NOT_VALIDATED", "accepted": 0}
        source = Path(efile["xml_path"])
        file_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        mock_root = self.config.output_dir / "mock_fincen"
        submissions_dir = mock_root / "submissions"
        acknowledgments_dir = mock_root / "acknowledgments"
        submissions_dir.mkdir(parents=True, exist_ok=True)
        acknowledgments_dir.mkdir(parents=True, exist_ok=True)
        transport_detail: dict[str, Any] = {"transport": "LOCAL_COPY"}
        if request.get("sdtm"):
            # Real FinCEN filing. Off unless CTR_SDTM_ENABLED=true; never marks anything accepted, because
            # acceptance only exists once FinCEN's own acknowledgement has been downloaded and reviewed.
            from ctr_sdtm import SdtmConfigError, SdtmDisabled, SdtmSubmitter

            try:
                delivery = SdtmSubmitter.from_env().submit(source, confirm_real_filing=bool(request.get("confirmRealFiling")))
            except (SdtmDisabled, SdtmConfigError) as error:
                return {"batchId": batch_id, "agent": "SUBMISSION_ACK", "status": "SDTM_NOT_SENT", "accepted": 0, "reason": str(error)}
            self.store.set_checkpoint(batch_id, "SUBMISSION_UPLOAD", file_hash, "UPLOADED_TO_FINCEN")
            self.store.set_batch_status(batch_id, "SUBMITTED_AWAITING_FINCEN_ACK")
            return {"batchId": batch_id, "agent": "SUBMISSION_ACK", "status": "SUBMITTED_AWAITING_FINCEN_ACK", "accepted": 0,
                    "fileSha256": file_hash, "transport": "SDTM", "remotePath": delivery["remotePath"], "attempts": delivery["attempts"]}
        sftp_config = request.get("sftpConfig")
        if sftp_config:
            # SFTP to the loopback mock: host key pinned, uncertain uploads reconciled, never blindly resent.
            from ctr_sftp import SftpSubmitter

            client = SftpSubmitter.from_file(sftp_config)
            upload = client.upload(source)
            fetched = client.fetch_status(source.name, acknowledgments_dir / "sftp")
            submission_status = fetched["status"]
            transport_detail = {
                "transport": "SFTP_MOCK",
                "sftpUploadMs": upload["uploadMs"],
                "sftpAttempts": upload["attempts"],
                "uploadAlreadyPresent": upload["alreadyPresent"],
                "ackWaitMs": fetched["ackWaitMs"],
                "submissionStatus": submission_status["status"],
            }
            self.store.set_checkpoint(batch_id, "SUBMISSION_UPLOAD", file_hash, "UPLOADED")
            if submission_status["status"] == "REJECTED":
                reason = "; ".join(submission_status.get("errors", []))[:500] or "Rejected by mock FinCEN"
                self.store.record_error(batch_id, "SUBMISSION", file_hash, "SUBMISSION_REJECTED", reason)
                self.store.set_batch_status(batch_id, "SUBMISSION_REJECTED", reason)
                return {
                    "batchId": batch_id,
                    "agent": "SUBMISSION_ACK",
                    "status": "REJECTED_BY_MOCK_FINCEN",
                    "accepted": 0,
                    "rejectionErrors": submission_status.get("errors", [])[:10],
                    "fileSha256": file_hash,
                    **transport_detail,
                }
            ack_review = json.loads(Path(fetched["files"]["ack.json"]).read_text(encoding="utf-8"))
            ack_path = Path(fetched["files"]["ack.xml"])
            remote_copy = upload["remotePath"]
        else:
            remote_copy = submissions_dir / source.name
            if not remote_copy.exists():
                shutil.copy2(source, remote_copy)
            from ctr_fincen_ack import write_acknowledgement
            ack_path = acknowledgments_dir / f"{batch_id}.xml"
            ack_review = write_acknowledgement(remote_copy, ack_path, batch_id)
        now = utc_now()
        activity_map_path = source.with_suffix(".activity_map.json")
        activity_map = {}
        if activity_map_path.exists():
            activity_map = {
                str(item["activitySeqNum"]): item
                for item in json.loads(activity_map_path.read_text(encoding="utf-8")).get("activityMap", [])
            }
        for record in ack_review["reports"]:
            mapped = activity_map.get(str(record["activitySeqNum"]), {})
            case_id = mapped.get("caseId") or f"ACTIVITY-{record['activitySeqNum']}"
            with self.store.connect() as db:
                db.execute(
                    """INSERT INTO fincen_submission(batch_id,case_id,status,bsa_id,file_hash,updated_at)
                       VALUES(?,?,?,?,?,?) ON CONFLICT(batch_id,case_id) DO UPDATE SET
                       status=excluded.status,bsa_id=excluded.bsa_id,file_hash=excluded.file_hash,
                       updated_at=excluded.updated_at""",
                    (batch_id, case_id, "ACKNOWLEDGED", record["bsaId"], file_hash, now),
                )
                db.execute(
                    """UPDATE filing_packet SET filing_status=?, bsa_id=?, updated_at=?
                       WHERE batch_id=? AND subject_customer_id=? AND business_date=?""",
                    (
                        "ACK",
                        record["bsaId"],
                        now,
                        batch_id,
                        mapped.get("applicablePartyId") or mapped.get("partyId") or "",
                        mapped.get("businessDate") or "",
                    ),
                )
        self.store.set_checkpoint(batch_id, "SUBMISSION", file_hash, "ACKNOWLEDGED_SYNTHETIC")
        self.store.set_batch_status(batch_id, "ACKNOWLEDGED_SYNTHETIC")
        return {
            "batchId": batch_id,
            "agent": "SUBMISSION_ACK",
            "status": "ACKNOWLEDGED_SYNTHETIC",
            "submittedPath": str(remote_copy),
            "ackPath": str(ack_path),
            "ackReviewPath": ack_review.get("ackReviewPath"),
            "accepted": ack_review["accepted"],
            "warningCount": ack_review["warningCount"],
            "officialAckSchemaValidated": ack_review["officialAckSchemaValidated"],
            "fileSha256": file_hash,
            **transport_detail,
        }

    def exception_review(self, request: dict[str, Any]) -> dict[str, Any]:
        batch_id = self._required(request, "batchId")
        with self.store.connect() as db:
            held_rows = db.execute(
                "SELECT * FROM ctr_aggregation WHERE batch_id=? AND status='HELD_INCOMPLETE_INPUT' ORDER BY aggregation_key",
                (batch_id,),
            ).fetchall()
            incomplete_alerts = db.execute(
                """SELECT a.alert_id,a.missing_fields_json,c.candidate_id,c.aggregation_key,c.payload_json
                   FROM ctr_alert a JOIN ctr_candidate c ON c.candidate_id=a.candidate_id
                   WHERE a.batch_id=? AND a.completeness_status='INCOMPLETE' ORDER BY a.alert_id""",
                (batch_id,),
            ).fetchall()
        from ctr_rag import retrieve
        items = [
            {
                "aggregationKey": row["aggregation_key"],
                "businessDate": row["business_date"],
                "partyId": row["applicable_party_id"],
                "status": "MANUAL_REVIEW_REQUIRED",
                "reason": row["error_reason"],
                "sources": retrieve("incomplete transaction aggregation CTR reporting FinCEN"),
            }
            for row in held_rows
        ]
        for row in incomplete_alerts:
            payload = json.loads(row["payload_json"])
            missing_fields = json.loads(row["missing_fields_json"])
            query = " ".join(missing_fields) + " TIN PartyIdentification Person involved in the transaction FinCEN CTR"
            items.append({
                "alertId": row["alert_id"],
                "candidateId": row["candidate_id"],
                "aggregationKey": row["aggregation_key"],
                "businessDate": payload["businessDate"],
                "partyId": payload["applicablePartyId"],
                "status": "MANUAL_REVIEW_REQUIRED",
                "missingFields": missing_fields,
                "sources": retrieve(query),
            })
        return {
            "batchId": batch_id,
            "agent": "EXCEPTION_ANALYSIS",
            "status": "MANUAL_REVIEW_REQUIRED" if items else "NO_EXCEPTIONS",
            "llmUsed": False,
            "ragUsed": True,
            "items": items,
            "note": "RAG citations from official FinCEN CTR XML documents are advisory for manual review and do not fill missing filing data.",
        }

    def _alert_rows(self, batch_id: str) -> list[dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute(
                """SELECT a.alert_id,a.status,a.completeness_status,a.missing_fields_json,
                          c.payload_json,c.candidate_id
                   FROM ctr_alert a JOIN ctr_candidate c ON c.candidate_id=a.candidate_id
                   WHERE a.batch_id=? ORDER BY a.alert_id""",
                (batch_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _decision_from_payload(payload: dict[str, Any]) -> GroupDecision:
        parties = [
            PartyRoleTotal(
                party_id=item["partyId"],
                role=item["role"],
                cash_in=Decimal(str(item["cashIn"])),
                cash_out=Decimal(str(item["cashOut"])),
                transaction_ids=set(item["transactionIds"]),
            )
            for item in payload["parties"]
        ]
        return GroupDecision(
            business_date=payload["businessDate"],
            applicable_party_id=payload["applicablePartyId"],
            ctr_required=bool(payload["ctrRequired"]),
            trigger_reasons=payload["triggerReasons"],
            total_cash_in=Decimal(str(payload["totalCashIn"])),
            total_cash_out=Decimal(str(payload["totalCashOut"])),
            transaction_ids=payload["transactionIds"],
            parties=parties,
            rule_set_version=payload["ruleSetVersion"],
            case_id=payload.get("caseId"),
        )

    def run_mvp_operations(self, request: dict[str, Any]) -> dict[str, Any]:
        return run_operations(request, self.store, self.config.data_dir)

    @staticmethod
    def _aggregation_key(business_date: str, party_id: str, rule_version: str) -> str:
        return f"{business_date}|{party_id}|{rule_version}"

    @staticmethod
    def _stable_id(prefix: str, *parts: str) -> str:
        digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
        return f"{prefix}-{digest}"

    @staticmethod
    def _required(request: dict[str, Any], key: str) -> str:
        value = str(request.get(key, "")).strip()
        if not value:
            raise ValueError(f"{key} is required")
        return value
