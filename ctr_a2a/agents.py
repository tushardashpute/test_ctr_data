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

from ctr_agent import CTRAgent, GroupDecision, PartyRoleTotal, _decision_to_dict, _read_csv
from ctr_efile import _build_xml, validate_efile
from ctr_rules import DEFAULT_RULES_PATH, RuleRegistry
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
        result = CTRAgent(self.config.data_dir, self.config.rules_path).run()
        transactions = _read_csv(self.config.data_dir / "transactions.csv")
        accounts = {row["account_id"]: row for row in _read_csv(self.config.data_dir / "accounts.csv")}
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
        for decision in result.decisions:
            agg_key = self._aggregation_key(decision.business_date, decision.applicable_party_id, decision.rule_set_version)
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

        superseded_count = self.store.supersede_candidates_not_in(batch_id, active_candidate_keys)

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

    def create_alerts(self, request: dict[str, Any]) -> dict[str, Any]:
        batch_id = self._required(request, "batchId")
        candidates = self.store.list_candidates(batch_id)
        created = 0
        complete_count = 0
        existing = 0
        failed = 0
        pending_review = 0
        fail_candidate_ids = set(request.get("failCandidateIds", []))
        party_records = {row["party_id"]: row for row in _read_csv(self.config.data_dir / "parties.csv")}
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
        document = _build_xml(self.config.data_dir, decisions)
        document.write(str(xml_path), encoding="UTF-8", xml_declaration=True, pretty_print=True)
        validation = validate_efile(xml_path, self.config.data_dir, rules_path=self.config.rules_path)
        status = "XML_VALIDATED" if validation["validationStatus"] == "VALID_POC" else "VALIDATION_FAILED"
        with self.store.connect() as db:
            db.execute(
                """INSERT INTO efile_batch(batch_id,status,xml_path,validation_json,updated_at)
                   VALUES(?,?,?,?,?) ON CONFLICT(batch_id) DO UPDATE SET
                   status=excluded.status,xml_path=excluded.xml_path,
                   validation_json=excluded.validation_json,updated_at=excluded.updated_at""",
                (batch_id, status, str(xml_path), json.dumps(validation), utc_now()),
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
        remote_copy = submissions_dir / source.name
        if not remote_copy.exists():
            shutil.copy2(source, remote_copy)
        from lxml import etree
        xml_root = etree.parse(str(remote_copy)).getroot()
        ack_records = []
        now = utc_now()
        for ctr in xml_root.findall("CTR"):
            case_id = ctr.get("caseId", "")
            bsa_id = self._stable_id("SYNTH-BSA", batch_id, case_id)
            with self.store.connect() as db:
                db.execute(
                    """INSERT INTO fincen_submission(batch_id,case_id,status,bsa_id,file_hash,updated_at)
                       VALUES(?,?,?,?,?,?) ON CONFLICT(batch_id,case_id) DO UPDATE SET
                       status=excluded.status,bsa_id=excluded.bsa_id,file_hash=excluded.file_hash,
                       updated_at=excluded.updated_at""",
                    (batch_id, case_id, "ACKNOWLEDGED", bsa_id, file_hash, now),
                )
            ack_records.append({"caseId": case_id, "status": "ACCEPTED_SYNTHETIC", "bsaId": bsa_id})
        ack_path = acknowledgments_dir / f"{batch_id}.json"
        if not ack_path.exists():
            ack_path.write_text(json.dumps({"batchId": batch_id, "mock": True, "reports": ack_records}, indent=2) + "\n", encoding="utf-8")
        self.store.set_checkpoint(batch_id, "SUBMISSION", file_hash, "ACKNOWLEDGED_SYNTHETIC")
        self.store.set_batch_status(batch_id, "ACKNOWLEDGED_SYNTHETIC")
        return {"batchId": batch_id, "agent": "SUBMISSION_ACK", "status": "ACKNOWLEDGED_SYNTHETIC", "submittedPath": str(remote_copy), "ackPath": str(ack_path), "accepted": len(ack_records), "fileSha256": file_hash}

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
        items = [
            {"aggregationKey": row["aggregation_key"], "businessDate": row["business_date"], "partyId": row["applicable_party_id"], "status": "MANUAL_REVIEW_REQUIRED", "reason": row["error_reason"], "sources": []}
            for row in held_rows
        ]
        for row in incomplete_alerts:
            payload = json.loads(row["payload_json"])
            items.append({
                "alertId": row["alert_id"],
                "candidateId": row["candidate_id"],
                "aggregationKey": row["aggregation_key"],
                "businessDate": payload["businessDate"],
                "partyId": payload["applicablePartyId"],
                "status": "MANUAL_REVIEW_REQUIRED",
                "missingFields": json.loads(row["missing_fields_json"]),
                "sources": [],
            })
        return {
            "batchId": batch_id,
            "agent": "EXCEPTION_ANALYSIS",
            "status": "MANUAL_REVIEW_REQUIRED" if items else "NO_EXCEPTIONS",
            "llmUsed": False,
            "ragUsed": False,
            "items": items,
            "note": "POC exception handler only routes and reports; no RAG corpus or model is configured.",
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
