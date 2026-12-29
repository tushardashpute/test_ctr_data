"""Load immutable, date-effective POC CTR screening rules from JSON."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


DEFAULT_RULES_PATH = Path(__file__).parent / "rules" / "ctr_rules.json"


class RuleConfigurationError(ValueError):
    """Raised when the configured rule sets are malformed or ambiguous."""


class RuleSetNotFoundError(LookupError):
    """Raised when no rule set is effective on the requested business date."""


@dataclass(frozen=True)
class RuleSet:
    version: str
    effective_from: date
    effective_to: date | None
    threshold: Decimal
    currency: str
    transaction_required_fields: tuple[str, ...]
    party_required_fields: tuple[str, ...]
    individual_required_fields: tuple[str, ...]
    valid_directions: frozenset[str]
    valid_exemption_statuses: frozenset[str]
    valid_party_roles: frozenset[str]
    # Channels where the conductor may be unknown (e.g. ATM, night deposit). Empty = conductor always required.
    conductor_optional_channels: frozenset[str] = frozenset()

    def is_effective(self, business_date: date) -> bool:
        return self.effective_from <= business_date and (
            self.effective_to is None or business_date <= self.effective_to
        )


class RuleRegistry:
    """Validate rule configuration and choose exactly one set by business date."""

    def __init__(self, path: str | Path = DEFAULT_RULES_PATH):
        self.path = Path(path)
        self.rule_sets = self._load()

    def _load(self) -> tuple[RuleSet, ...]:
        try:
            raw: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuleConfigurationError(f"Cannot load rule configuration {self.path}: {error}") from error

        raw_rule_sets = raw.get("ruleSets")
        if not isinstance(raw_rule_sets, list) or not raw_rule_sets:
            raise RuleConfigurationError("ruleSets must be a non-empty array")

        parsed: list[RuleSet] = []
        seen_versions: set[str] = set()
        for raw_rules in raw_rule_sets:
            try:
                version = str(raw_rules["version"]).strip()
                effective_from = date.fromisoformat(raw_rules["effectiveFrom"])
                effective_to = (
                    date.fromisoformat(raw_rules["effectiveTo"])
                    if raw_rules.get("effectiveTo")
                    else None
                )
                threshold = Decimal(raw_rules["thresholdAmount"]).quantize(Decimal("0.01"))
            except (KeyError, TypeError, ValueError, InvalidOperation) as error:
                raise RuleConfigurationError(f"Malformed rule set: {error}") from error

            if not version or version in seen_versions:
                raise RuleConfigurationError(f"Rule-set version is blank or duplicated: {version!r}")
            seen_versions.add(version)
            if effective_to is not None and effective_to < effective_from:
                raise RuleConfigurationError(f"{version}: effectiveTo precedes effectiveFrom")
            if threshold <= 0:
                raise RuleConfigurationError(f"{version}: thresholdAmount must be positive")
            if raw_rules.get("thresholdOperator") != "GT":
                raise RuleConfigurationError(f"{version}: only the strict GT threshold is supported")
            if not str(raw_rules.get("currency", "")).strip():
                raise RuleConfigurationError(f"{version}: currency is required")
            for key in (
                "transactionRequiredFields",
                "partyRequiredFields",
                "validDirections",
                "validExemptionStatuses",
                "validPartyRoles",
            ):
                if not raw_rules.get(key):
                    raise RuleConfigurationError(f"{version}: {key} must be a non-empty array")

            parsed.append(
                RuleSet(
                    version=version,
                    effective_from=effective_from,
                    effective_to=effective_to,
                    threshold=threshold,
                    currency=str(raw_rules.get("currency", "")).upper(),
                    transaction_required_fields=tuple(raw_rules.get("transactionRequiredFields", [])),
                    party_required_fields=tuple(raw_rules.get("partyRequiredFields", [])),
                    individual_required_fields=tuple(raw_rules.get("individualRequiredFields", [])),
                    valid_directions=frozenset(value.lower() for value in raw_rules.get("validDirections", [])),
                    valid_exemption_statuses=frozenset(value.upper() for value in raw_rules.get("validExemptionStatuses", [])),
                    valid_party_roles=frozenset(raw_rules.get("validPartyRoles", [])),
                    conductor_optional_channels=frozenset(
                        "".join(ch for ch in str(v).lower() if ch.isalnum()) for v in raw_rules.get("conductorOptionalChannels", [])
                    ),
                )
            )

        parsed.sort(key=lambda rules: rules.effective_from)
        for previous, current in zip(parsed, parsed[1:]):
            if previous.effective_to is None or previous.effective_to >= current.effective_from:
                raise RuleConfigurationError(
                    f"Effective dates overlap: {previous.version} and {current.version}"
                )
        return tuple(parsed)

    def for_date(self, business_date: date) -> RuleSet:
        matches = [rules for rules in self.rule_sets if rules.is_effective(business_date)]
        if len(matches) != 1:
            raise RuleSetNotFoundError(
                f"Expected one rule set for {business_date.isoformat()}, found {len(matches)}"
            )
        return matches[0]

    @property
    def versions(self) -> list[str]:
        return [rules.version for rules in self.rule_sets]
