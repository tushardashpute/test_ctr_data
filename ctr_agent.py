"""Deterministic, synthetic-data CTR screening prototype.

This module identifies potentially reportable cash activity. It is not a
FinCEN filing system and does not produce submission-ready CTRs.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from ctr_rules import DEFAULT_RULES_PATH, RuleRegistry, RuleSet, RuleSetNotFoundError


@dataclass(frozen=True)
class ValidationIssue:
    transaction_id: str
    code: str
    message: str


@dataclass
class PartyRoleTotal:
    party_id: str
    role: str
    cash_in: Decimal = Decimal("0.00")
    cash_out: Decimal = Decimal("0.00")
    transaction_ids: set[str] = field(default_factory=set)


@dataclass
class GroupDecision:
    business_date: str
    applicable_party_id: str
    ctr_required: bool
    trigger_reasons: list[str]
    total_cash_in: Decimal
    total_cash_out: Decimal
    transaction_ids: list[str]
    parties: list[PartyRoleTotal]
    rule_set_version: str
    case_id: str | None = None
    amends_prior: bool = False
    prior_bsa_id: str | None = None


@dataclass
class AgentResult:
    decisions: list[GroupDecision]
    validation_issues: list[ValidationIssue]
    transaction_statuses: dict[str, str]

    @property
    def cases(self) -> list[GroupDecision]:
        return [decision for decision in self.decisions if decision.ctr_required]

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": {
                "transaction_groups": len(self.decisions),
                "ctr_cases": len(self.cases),
                "validation_issue_count": len(self.validation_issues),
                "incomplete_transaction_count": sum(
                    status == "INCOMPLETE" for status in self.transaction_statuses.values()
                ),
                "rule_set_versions": sorted({item.rule_set_version for item in self.decisions}),
            },
            "decisions": [_decision_to_dict(item) for item in self.decisions],
            "validationIssues": [asdict(issue) for issue in self.validation_issues],
            "transactionStatuses": self.transaction_statuses,
        }


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def _money(value: str, field_name: str, transaction_id: str) -> Decimal:
    try:
        amount = Decimal(value).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field_name} must be a valid decimal amount") from None
    if amount < 0:
        raise ValueError(f"{field_name} cannot be negative")
    return amount


def _decision_to_dict(decision: GroupDecision) -> dict[str, Any]:
    def amount(value: Decimal) -> int | float:
        return int(value) if value == value.to_integral_value() else float(value)

    return {
        "caseId": decision.case_id,
        "businessDate": decision.business_date,
        "ruleSetVersion": decision.rule_set_version,
        "applicablePartyId": decision.applicable_party_id,
        "ctrRequired": decision.ctr_required,
        "triggerReasons": decision.trigger_reasons,
        "totalCashIn": amount(decision.total_cash_in),
        "totalCashOut": amount(decision.total_cash_out),
        "transactionIds": decision.transaction_ids,
        "parties": [
            {
                "partyId": role.party_id,
                "role": role.role,
                "cashIn": amount(role.cash_in),
                "cashOut": amount(role.cash_out),
                "transactionIds": sorted(role.transaction_ids),
            }
            for role in decision.parties
        ],
        "validationStatus": "PENDING" if decision.ctr_required else "NOT_APPLICABLE",
        "filingStatus": "NOT_SUBMITTED",
    }


class CTRAgent:
    """Load synthetic CSV inputs and screen currency activity deterministically."""

    def __init__(self, data_dir: str | Path, rules_path: str | Path = DEFAULT_RULES_PATH):
        self.data_dir = Path(data_dir)
        self.rule_registry = RuleRegistry(rules_path)

    def run(self) -> AgentResult:
        transactions = _read_csv(self.data_dir / "transactions.csv")
        parties = {row["party_id"]: row for row in _read_csv(self.data_dir / "parties.csv")}
        accounts = {row["account_id"]: row for row in _read_csv(self.data_dir / "accounts.csv")}
        branches = {row["branch_id"] for row in _read_csv(self.data_dir / "branches.csv")}
        relationships = _read_csv(self.data_dir / "relationships.csv")
        return self.screen(transactions, parties, accounts, branches, relationships)

    def screen(
        self,
        transactions: list[dict[str, str]],
        parties: dict[str, dict[str, str]],
        accounts: dict[str, dict[str, str]],
        branches: set[str],
        relationships: list[dict[str, str]],
        progress: Callable[[str, int, int, int, str, str], None] | None = None,
    ) -> AgentResult:
        relationship_map: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for relationship in relationships:
            relationship_map[relationship["account_id"]].append(
                (relationship["party_id"], relationship["relationship_type"])
            )

        issues: list[ValidationIssue] = []
        transaction_statuses: dict[str, str] = {}
        groups: dict[tuple[str, str], dict[str, Any]] = {}
        total = len(transactions)
        for index, row in enumerate(transactions, start=1):
            transaction_id = row.get("transaction_id", "")
            business_date_value = row.get("business_date", "").strip()
            try:
                try:
                    parsed_business_date = date.fromisoformat(business_date_value)
                    ruleset = self.rule_registry.for_date(parsed_business_date)
                except ValueError:
                    issues.append(
                        ValidationIssue(
                            transaction_id,
                            "INVALID_BUSINESS_DATE",
                            business_date_value or "business_date is required",
                        )
                    )
                    transaction_statuses[transaction_id] = "INCOMPLETE"
                    continue
                except RuleSetNotFoundError as error:
                    issues.append(ValidationIssue(transaction_id, "RULE_SET_NOT_FOUND", str(error)))
                    transaction_statuses[transaction_id] = "INCOMPLETE"
                    continue

                row_issues = self._validate(row, parties, accounts, branches, relationship_map, ruleset)
                if row_issues:
                    issues.extend(row_issues)
                    transaction_statuses[transaction_id] = "INCOMPLETE"
                    continue

                if row["transaction_status"].upper() != "POSTED":
                    transaction_statuses[transaction_id] = "EXCLUDED"
                    continue
                if row["exemption_status"].upper() == "VALID":
                    transaction_statuses[transaction_id] = "EXEMPT"
                    continue
                if row["currency_involved"].strip().lower() not in {"true", "yes", "1"}:
                    transaction_statuses[transaction_id] = "NON_CURRENCY"
                    continue
                if row.get("is_ctr_reportable", "").strip().upper() == "N":
                    transaction_statuses[transaction_id] = "NON_CURRENCY"
                    continue

                direction = row["direction"].strip().lower()
                if direction not in ruleset.valid_directions:
                    issues.append(ValidationIssue(transaction_id, "INVALID_DIRECTION", "Expected a configured cash direction"))
                    transaction_statuses[transaction_id] = "INCOMPLETE"
                    continue
                transaction_statuses[transaction_id] = "CLASSIFIED"

                amount = _money(row["currency_amount"], "currency_amount", transaction_id)
                account_id = row["account_id"]
                owners = [
                    party_id
                    for party_id, relation_type in relationship_map.get(account_id, [])
                    if relation_type.upper() in {"OWNER", "JOINT_OWNER"}
                ]
                primary_owner = accounts[account_id]["primary_owner_party_id"]
                applicable_party = row["on_behalf_of_party_id"].strip() or primary_owner
                if not applicable_party:
                    issues.append(
                        ValidationIssue(
                            transaction_id,
                            "MISSING_APPLICABLE_PARTY",
                            "No owner or on-behalf-of party is resolvable",
                        )
                    )
                    transaction_statuses[transaction_id] = "INCOMPLETE"
                    continue

                key = (row["business_date"], applicable_party)
                group = groups.setdefault(
                    key,
                    {
                        "cash_in": Decimal("0.00"),
                        "cash_out": Decimal("0.00"),
                        "transaction_ids": set(),
                        "roles": {},
                        "rule_set_version": ruleset.version,
                    },
                )
                group["transaction_ids"].add(transaction_id)
                total_field = "cash_in" if direction == "cash-in" else "cash_out"
                group[total_field] += amount

                role_parties: set[tuple[str, str]] = set()
                conductor = row["conductor_party_id"].strip()
                if conductor:
                    if conductor == applicable_party or conductor in owners:
                        role_parties.add((conductor, "2a"))
                    else:
                        role_parties.add((conductor, "2b"))
                if row["on_behalf_of_party_id"].strip():
                    role_parties.add((applicable_party, "2c"))
                if direction == "cash-in" and not row["on_behalf_of_party_id"].strip():
                    # With no known conductor the owner is the person on whose behalf the deposit was made (2c),
                    # not someone known to have conducted it (2a).
                    owner_role = "2a" if conductor else "2c"
                    for owner in owners:
                        role_parties.add((owner, owner_role))

                unsupported_roles = {role for _, role in role_parties} - ruleset.valid_party_roles
                if unsupported_roles:
                    issues.append(
                        ValidationIssue(
                            transaction_id,
                            "UNSUPPORTED_PARTY_ROLE",
                            f"Roles not enabled by {ruleset.version}: {sorted(unsupported_roles)}",
                        )
                    )
                    transaction_statuses[transaction_id] = "INCOMPLETE"
                    continue

                for party_id, role in role_parties:
                    role_key = (party_id, role)
                    role_total = group["roles"].setdefault(
                        role_key,
                        PartyRoleTotal(party_id=party_id, role=role),
                    )
                    setattr(role_total, total_field, getattr(role_total, total_field) + amount)
                    role_total.transaction_ids.add(transaction_id)
            finally:
                if progress:
                    progress(
                        transaction_id,
                        index,
                        total,
                        total - index,
                        transaction_statuses.get(transaction_id, "INCOMPLETE"),
                        business_date_value,
                    )

        decisions: list[GroupDecision] = []
        for (business_date, applicable_party), group in sorted(groups.items()):
            ruleset = self.rule_registry.for_date(date.fromisoformat(business_date))
            trigger_reasons: list[str] = []
            if group["cash_in"] > ruleset.threshold:
                trigger_reasons.append("CASH_IN_THRESHOLD_EXCEEDED")
            if group["cash_out"] > ruleset.threshold:
                trigger_reasons.append("CASH_OUT_THRESHOLD_EXCEEDED")
            ctr_required = bool(trigger_reasons)
            decisions.append(
                GroupDecision(
                    business_date=business_date,
                    applicable_party_id=applicable_party,
                    ctr_required=ctr_required,
                    trigger_reasons=trigger_reasons,
                    total_cash_in=group["cash_in"],
                    total_cash_out=group["cash_out"],
                    transaction_ids=sorted(group["transaction_ids"]),
                    parties=sorted(group["roles"].values(), key=lambda item: (item.party_id, item.role)),
                    rule_set_version=ruleset.version,
                )
            )

        reportable_number = 0
        for decision in decisions:
            if decision.ctr_required:
                reportable_number += 1
                decision.case_id = f"CTR-{decision.business_date.replace('-', '')}-{reportable_number:04d}"
        return AgentResult(
            decisions=decisions,
            validation_issues=issues,
            transaction_statuses=transaction_statuses,
        )

    @staticmethod
    def _validate(
        row: dict[str, str],
        parties: dict[str, dict[str, str]],
        accounts: dict[str, dict[str, str]],
        branches: set[str],
        relationship_map: dict[str, list[tuple[str, str]]],
        ruleset: RuleSet,
    ) -> list[ValidationIssue]:
        transaction_id = row.get("transaction_id", "")
        issues: list[ValidationIssue] = []
        channel = "".join(ch for ch in row.get("channel", "").lower() if ch.isalnum())
        for name in ruleset.transaction_required_fields:
            if name == "conductor_party_id" and channel in ruleset.conductor_optional_channels:
                continue  # ATM / night deposit: the conductor is often unknown
            if not row.get(name, "").strip():
                issues.append(ValidationIssue(transaction_id, "MISSING_FIELD", f"{name} is required"))
        if issues:
            return issues

        try:
            date.fromisoformat(row["transaction_date"])
            date.fromisoformat(row["business_date"])
            time.fromisoformat(row["transaction_time"])
            _money(row["transaction_amount"], "transaction_amount", transaction_id)
            _money(row["currency_amount"], "currency_amount", transaction_id)
        except (ValueError, InvalidOperation) as error:
            return [ValidationIssue(transaction_id, "INVALID_VALUE", str(error))]
        if row["account_id"] not in accounts:
            issues.append(ValidationIssue(transaction_id, "UNKNOWN_ACCOUNT", row["account_id"]))
        if row["branch_id"] not in branches:
            issues.append(ValidationIssue(transaction_id, "UNKNOWN_BRANCH", row["branch_id"]))
        if row["currency"].upper() != ruleset.currency:
            issues.append(
                ValidationIssue(
                    transaction_id,
                    "UNSUPPORTED_CURRENCY",
                    f"Prototype only accepts {ruleset.currency}",
                )
            )
        if row["exemption_status"].upper() not in ruleset.valid_exemption_statuses:
            issues.append(
                ValidationIssue(
                    transaction_id,
                    "INVALID_EXEMPTION_STATUS",
                    row["exemption_status"],
                )
            )
        if row["exemption_status"].upper() == "INVALID":
            issues.append(
                ValidationIssue(
                    transaction_id,
                    "EXEMPTION_REVIEW",
                    "Claimed exemption is not validated",
                )
            )
        if row["direction"].strip().lower() not in ruleset.valid_directions:
            issues.append(
                ValidationIssue(
                    transaction_id,
                    "INVALID_DIRECTION",
                    "Expected a configured cash direction",
                )
            )

        for party_field in ("conductor_party_id", "on_behalf_of_party_id"):
            party_id = row[party_field].strip()
            if party_id and party_id not in parties:
                issues.append(
                    ValidationIssue(transaction_id, "UNKNOWN_PARTY", f"{party_field}: {party_id}")
                )
        if row["account_id"] in accounts:
            owner_id = accounts[row["account_id"]]["primary_owner_party_id"].strip()
            if not owner_id or owner_id not in parties:
                issues.append(
                    ValidationIssue(
                        transaction_id,
                        "UNKNOWN_ACCOUNT_OWNER",
                        owner_id or "primary owner is blank",
                    )
                )
            for related_party_id, relation_type in relationship_map.get(row["account_id"], []):
                if related_party_id not in parties:
                    issues.append(
                        ValidationIssue(
                            transaction_id,
                            "UNKNOWN_RELATIONSHIP_PARTY",
                            f"{relation_type} relationship references {related_party_id}",
                        )
                    )
        return issues

    @staticmethod
    def _validate_party(
        transaction_id: str,
        party_id: str,
        party: dict[str, str],
        ruleset: RuleSet,
    ) -> list[ValidationIssue]:
        required_fields = list(ruleset.party_required_fields)
        if party.get("party_type", "").strip().lower() == "individual":
            required_fields.extend(ruleset.individual_required_fields)
        return [
            ValidationIssue(
                transaction_id,
                "INCOMPLETE_PARTY",
                f"party {party_id} is missing required field {field_name}",
            )
            for field_name in required_fields
            if not party.get(field_name, "").strip()
        ]


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Screen synthetic transactions for potential CTR cases")
    parser.add_argument("--data", type=Path, default=Path(__file__).parent / "data")
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES_PATH)
    parser.add_argument("--output", type=Path, help="Optional path for JSON results")
    args = parser.parse_args()
    result = CTRAgent(args.data, args.rules).run()
    rendered = json.dumps(result.to_dict(), indent=2)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
