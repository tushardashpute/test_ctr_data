"""Validate loaded party, account, relationship, branch, and person-involved data."""

from __future__ import annotations

import csv
import os
from datetime import date
from pathlib import Path
from typing import Any

from ctr_columns import REFERENCE_COLUMNS
from ctr_ingest import load_source_extract
from ctr_rules import DEFAULT_RULES_PATH, RuleRegistry


PROJECT_DIR = Path(__file__).resolve().parents[1]
DATA_CANDIDATES = [
    PROJECT_DIR / "data" / "ui_multidate",
    PROJECT_DIR / "data" / "phase1",
    PROJECT_DIR / "data",
]

FIELD_LABELS = {
    "party_id": "Party ID",
    "party_type": "Party type",
    "legal_name": "Legal name",
    "first_name": "First name",
    "last_name": "Last name",
    "tin_type": "TIN type",
    "tin": "TIN",
    "date_of_birth": "Date of birth",
    "address": "Street address",
    "city": "City",
    "state": "State",
    "zip": "ZIP code",
    "country": "Country",
    "occupation": "Occupation",
    "identification_type": "Identification type",
    "identification_number": "Identification number",
    "identification_issuing_state": "Identification issuing state",
    "account_id": "Account ID",
    "account_type": "Account type",
    "primary_owner_party_id": "Primary owner party",
    "account_number": "Account number",
    "currency": "Currency",
    "status": "Account status",
    "relationship_type": "Relationship type",
    "branch_id": "Branch ID",
    "institution_id": "Institution ID",
    "name": "Branch name",
    "transaction_id": "Transaction ID",
    "transaction_date": "Transaction date",
    "business_date": "Business date",
    "transaction_time": "Transaction time",
    "channel": "Channel",
    "transaction_type": "Transaction type",
    "direction": "Direction",
    "transaction_amount": "Transaction amount",
    "currency_amount": "Currency amount",
    "currency_involved": "Currency involved",
    "conductor_party_id": "Conductor party",
    "on_behalf_of_party_id": "On-behalf-of party",
    "transaction_status": "Transaction status",
    "exemption_status": "Exemption status",
    "person_flag": "Person flag",
    "source_system_id": "Source system ID",
    "phone_number": "Phone number",
    "given_name": "Given name",
    "family_name": "Family name",
    "birth_or_formed_on": "Birth or formation date",
    "opened_on": "Account open date",
    "deposit_account_number": "Deposit account number",
    "primary_customer_id": "Primary customer",
    "branch_tax_id": "Branch tax ID",
    "institution_identifier": "Institution identifier",
    "regulator_code": "Regulator code",
    "office_name": "Office name",
    "street_text": "Street",
}

ACCOUNT_REQUIRED_FIELDS = (
    "account_id",
    "account_type",
    "primary_owner_party_id",
    "account_number",
    "currency",
    "status",
    "opened_on",
    "deposit_account_number",
    "primary_customer_id",
)
BRANCH_REQUIRED_FIELDS = (
    "branch_id",
    "institution_id",
    "name",
    "address",
    "city",
    "state",
    "zip",
    "country",
    "branch_tax_id",
    "institution_identifier",
    "regulator_code",
    "office_name",
    "street_text",
)
RELATIONSHIP_REQUIRED_FIELDS = ("account_id", "party_id", "relationship_type")
KNOWN_RELATIONSHIP_TYPES = {
    "OWNER",
    "JOINT_OWNER",
    "EMPLOYEE",
    "AUTHORIZED_SIGNER",
    "POWER_OF_ATTORNEY",
    "COMMON_OWNER",
    "BENEFICIARY",
    "PRIMARY_BENEFICIARY",
    "SECONDARY_BENEFICIARY",
}
OWNER_RELATIONSHIP_TYPES = {"OWNER", "JOINT_OWNER"}
PERSON_INVOLVED_ROLES = {
    "2a": "Person conducting transaction on own behalf",
    "2b": "Person conducting transaction for another",
    "2c": "Person on whose behalf transaction is conducted",
    "2d": "Common carrier",
}
CARRIER_MARKERS = ("armored", "courier", "carrier", "common carrier")


def field_label(field_name: str) -> str:
    return FIELD_LABELS.get(field_name, field_name.replace("_", " ").title())


def describe_missing_party_field(raw: str) -> str:
    if "." not in raw:
        return raw
    party_id, field_name = raw.split(".", 1)
    return f"Party {party_id} is missing {field_label(field_name)}"


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def _blank(row: dict[str, str], field_name: str) -> bool:
    return not str(row.get(field_name, "")).strip()


def find_data_dir(
    batch_id: str | None = None,
    input_count: int | None = None,
    explicit: str | Path | None = None,
) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_dir = os.environ.get("CTR_POC_DATA")
    if env_dir:
        candidates.append(Path(env_dir))
    if batch_id and "PHASE1" in batch_id.upper():
        candidates.append(PROJECT_DIR / "data" / "phase1")
    elif batch_id and "MULTIDATE" in batch_id.upper():
        candidates.append(PROJECT_DIR / "data" / "ui_multidate")
    elif batch_id:
        candidates.append(PROJECT_DIR / "data")
    candidates.extend(DATA_CANDIDATES)

    seen: set[Path] = set()
    existing: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if (resolved / "transactions.csv").exists():
            existing.append(resolved)

    if input_count:
        matched = [
            path
            for path in existing
            if len(_read_csv(path / "transactions.csv")) == input_count
        ]
        if matched:
            return matched[0]
    return existing[0] if existing else None


def _issue(
    category: str,
    record_id: str,
    record_name: str,
    field_name: str,
    message: str,
    related: str = "",
    fincen_item: str = "",
) -> dict[str, str]:
    role_label = PERSON_INVOLVED_ROLES.get(fincen_item, "")
    return {
        "Category": category,
        "Record ID": record_id,
        "Record name": record_name,
        "FinCEN item": f"{fincen_item} {role_label}".strip(),
        "Missing field": field_label(field_name) if field_name else "",
        "What is missing": message,
        "Related records": related,
    }


def _party_name(party: dict[str, str]) -> str:
    return party.get("legal_name", "").strip() or " ".join(
        part for part in (party.get("first_name", ""), party.get("last_name", "")) if part
    ).strip()


def _is_entity(party: dict[str, str]) -> bool:
    return party.get("party_type", "").strip().lower() == "entity"


def _required_party_fields(party: dict[str, str], ruleset: Any) -> list[str]:
    required = list(ruleset.party_required_fields)
    required.extend(["person_flag", "source_system_id", "phone_number"])
    if not _is_entity(party):
        required.extend(ruleset.individual_required_fields)
        required.extend(["given_name", "family_name", "birth_or_formed_on"])
    return required


def _looks_like_common_carrier(transaction: dict[str, str]) -> bool:
    haystack = " ".join(
        transaction.get(name, "") for name in ("channel", "transaction_type", "conductor_party_id")
    ).lower()
    return any(marker in haystack for marker in CARRIER_MARKERS)


_VALIDATION_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}


def _source_stamp(data_dir: Path, rules_path: str | Path) -> tuple[Any, ...]:
    names = (
        "parties.csv", "accounts.csv", "branches.csv", "transactions.csv",
        "relationships.csv", "exemptions.csv", "adjustments.csv",
    )
    stamps = []
    for name in names:
        path = data_dir / name
        stamps.append((name, path.stat().st_mtime_ns if path.exists() else 0, path.stat().st_size if path.exists() else 0))
    rules = Path(rules_path)
    stamps.append(("rules", str(rules), rules.stat().st_mtime_ns if rules.exists() else 0))
    return (str(data_dir.resolve()), tuple(stamps))


def validate_loaded_data(
    data_dir: Path,
    rules_path: str | Path = DEFAULT_RULES_PATH,
) -> dict[str, Any]:
    stamp = _source_stamp(Path(data_dir), rules_path)
    cached = _VALIDATION_CACHE.get(stamp)
    if cached is not None:
        return cached
    extract = load_source_extract(data_dir)
    parties = extract["parties"]
    accounts = extract["accounts"]
    branches = extract["branches"]
    transactions = extract["transactions"]
    relationships = extract["relationships"]

    party_by_id = {row.get("party_id", ""): row for row in parties if row.get("party_id")}
    account_by_id = {row.get("account_id", ""): row for row in accounts if row.get("account_id")}
    branch_by_id = {row.get("branch_id", ""): row for row in branches if row.get("branch_id")}

    business_date = next(
        (row.get("business_date", "").strip() for row in transactions if row.get("business_date", "").strip()),
        "2026-12-21",
    )
    ruleset = RuleRegistry(rules_path).for_date(date.fromisoformat(business_date))

    party_issues: list[dict[str, str]] = []
    for party in parties:
        party_id = party.get("party_id", "").strip() or "(blank party_id)"
        name = _party_name(party) or "Unnamed party"
        if _blank(party, "party_id"):
            party_issues.append(
                _issue("Party", party_id, name, "party_id", "A party row is missing Party ID")
            )
        for field_name in _required_party_fields(party, ruleset):
            if _blank(party, field_name):
                party_issues.append(
                    _issue(
                        "Party",
                        party_id,
                        name,
                        field_name,
                        f"Party {party_id} is missing {field_label(field_name)}",
                    )
                )

    account_issues: list[dict[str, str]] = []
    for account in accounts:
        account_id = account.get("account_id", "").strip() or "(blank account_id)"
        owner_id = account.get("primary_owner_party_id", "").strip()
        owner_name = _party_name(party_by_id.get(owner_id, {})) if owner_id else ""
        record_name = account.get("account_number", "").strip() or account_id
        related = f"Owner {owner_id}" + (f" ({owner_name})" if owner_name else "") if owner_id else ""
        for field_name in ACCOUNT_REQUIRED_FIELDS:
            if _blank(account, field_name):
                account_issues.append(
                    _issue(
                        "Account",
                        account_id,
                        record_name,
                        field_name,
                        f"Account {account_id} is missing {field_label(field_name)}",
                        related,
                    )
                )
        if owner_id and owner_id not in party_by_id:
            account_issues.append(
                _issue(
                    "Account",
                    account_id,
                    record_name,
                    "primary_owner_party_id",
                    f"Account {account_id} owner party {owner_id} was not found in loaded party data",
                    related,
                )
            )

    relationship_issues: list[dict[str, str]] = []
    if not (data_dir / "relationships.csv").exists():
        relationship_issues.append(
            _issue(
                "Relationship",
                "relationships.csv",
                "relationships.csv",
                "",
                "Loaded relationship data is missing: relationships.csv was not found",
            )
        )
    owners_by_account: dict[str, set[str]] = {}
    related_parties_by_account: dict[str, set[str]] = {}
    seen_relationships: set[tuple[str, str, str]] = set()
    for index, relationship in enumerate(relationships, start=1):
        account_id = relationship.get("account_id", "").strip()
        party_id = relationship.get("party_id", "").strip()
        relationship_type = relationship.get("relationship_type", "").strip().upper()
        record_id = f"{account_id or '(blank account)'}|{party_id or '(blank party)'}"
        record_name = relationship_type or f"Relationship row {index}"
        related = f"Account {account_id}; Party {party_id}".strip("; ")
        for field_name in RELATIONSHIP_REQUIRED_FIELDS:
            if _blank(relationship, field_name):
                relationship_issues.append(
                    _issue(
                        "Relationship",
                        record_id,
                        record_name,
                        field_name,
                        f"Relationship row {index} is missing {field_label(field_name)}",
                        related,
                    )
                )
        if relationship_type and relationship_type not in KNOWN_RELATIONSHIP_TYPES:
            relationship_issues.append(
                _issue(
                    "Relationship",
                    record_id,
                    record_name,
                    "relationship_type",
                    f"Relationship {record_id} has unsupported relationship type {relationship_type}",
                    related,
                )
            )
        if account_id and account_id not in account_by_id:
            relationship_issues.append(
                _issue(
                    "Relationship",
                    record_id,
                    record_name,
                    "account_id",
                    f"Relationship references account {account_id}, which was not found in loaded account data",
                    party_id,
                )
            )
        if party_id and party_id not in party_by_id:
            relationship_issues.append(
                _issue(
                    "Relationship",
                    record_id,
                    record_name,
                    "party_id",
                    f"Relationship references party {party_id}, which was not found in loaded party data",
                    account_id,
                )
            )
        key = (account_id, party_id, relationship_type)
        if account_id and party_id and relationship_type:
            if key in seen_relationships:
                relationship_issues.append(
                    _issue(
                        "Relationship",
                        record_id,
                        record_name,
                        "relationship_type",
                        f"Duplicate relationship {relationship_type} for party {party_id} on account {account_id}",
                        related,
                    )
                )
            seen_relationships.add(key)
        if account_id and party_id:
            related_parties_by_account.setdefault(account_id, set()).add(party_id)
            if relationship_type in OWNER_RELATIONSHIP_TYPES:
                owners_by_account.setdefault(account_id, set()).add(party_id)

    for account in accounts:
        account_id = account.get("account_id", "").strip()
        if not account_id:
            continue
        owner_id = account.get("primary_owner_party_id", "").strip()
        record_name = account.get("account_number", "").strip() or account_id
        if account_id not in owners_by_account:
            relationship_issues.append(
                _issue(
                    "Relationship",
                    account_id,
                    record_name,
                    "relationship_type",
                    f"Account {account_id} has no OWNER or JOINT_OWNER relationship in loaded relationship data",
                    f"Primary owner {owner_id}" if owner_id else "",
                )
            )
        elif owner_id and owner_id not in owners_by_account.get(account_id, set()):
            relationship_issues.append(
                _issue(
                    "Relationship",
                    account_id,
                    record_name,
                    "primary_owner_party_id",
                    f"Account {account_id} primary owner {owner_id} is not linked as OWNER or JOINT_OWNER",
                    f"Related parties: {', '.join(sorted(related_parties_by_account.get(account_id, set())))}",
                )
            )

    branch_issues: list[dict[str, str]] = []
    for branch in branches:
        branch_id = branch.get("branch_id", "").strip() or "(blank branch_id)"
        record_name = branch.get("name", "").strip() or branch_id
        for field_name in BRANCH_REQUIRED_FIELDS:
            if _blank(branch, field_name):
                branch_issues.append(
                    _issue(
                        "Branch",
                        branch_id,
                        record_name,
                        field_name,
                        f"Branch {branch_id} is missing {field_label(field_name)}",
                    )
                )

    transaction_issues: list[dict[str, str]] = []
    person_issues: list[dict[str, str]] = []
    related_accounts: dict[str, set[str]] = {}
    related_branches: dict[str, set[str]] = {}
    related_parties: dict[str, set[str]] = {}
    involved_people: dict[tuple[str, str], set[str]] = {}
    role_counts = {"2a": 0, "2b": 0, "2c": 0, "2d": 0}

    for transaction in transactions:
        tx_id = transaction.get("transaction_id", "").strip() or "(blank transaction_id)"
        account_id = transaction.get("account_id", "").strip()
        branch_id = transaction.get("branch_id", "").strip()
        conductor = transaction.get("conductor_party_id", "").strip()
        on_behalf = transaction.get("on_behalf_of_party_id", "").strip()
        direction = transaction.get("direction", "").strip().lower()
        posted_currency = (
            transaction.get("transaction_status", "").strip().upper() == "POSTED"
            and transaction.get("currency_involved", "").strip().lower() in {"true", "yes", "1"}
        )
        if account_id:
            related_accounts.setdefault(account_id, set()).add(tx_id)
        if branch_id:
            related_branches.setdefault(branch_id, set()).add(tx_id)
        for party_id in (conductor, on_behalf):
            if party_id:
                related_parties.setdefault(party_id, set()).add(tx_id)

        channel_key = "".join(ch for ch in transaction.get("channel", "").lower() if ch.isalnum())
        for field_name in ruleset.transaction_required_fields:
            if field_name == "conductor_party_id" and channel_key in ruleset.conductor_optional_channels:
                continue  # ATM / night deposit: conductor may be unknown
            if _blank(transaction, field_name):
                category = "Transaction"
                if field_name == "account_id":
                    category = "Account"
                    message = f"Transaction {tx_id} is missing Account ID"
                elif field_name == "branch_id":
                    category = "Branch"
                    message = f"Transaction {tx_id} is missing Branch ID"
                elif field_name == "conductor_party_id":
                    category = "Person involved"
                    message = f"Transaction {tx_id} is missing the person who conducted the transaction"
                else:
                    message = f"Transaction {tx_id} is missing {field_label(field_name)}"
                target = person_issues if category == "Person involved" else transaction_issues
                target.append(
                    _issue(
                        category,
                        tx_id,
                        tx_id,
                        field_name,
                        message,
                        f"Account {account_id}; Branch {branch_id}".strip("; "),
                        "2a" if field_name == "conductor_party_id" else "",
                    )
                )

        if account_id and account_id not in account_by_id:
            transaction_issues.append(
                _issue(
                    "Account",
                    tx_id,
                    tx_id,
                    "account_id",
                    f"Transaction {tx_id} references account {account_id}, which was not found in loaded account data",
                    account_id,
                )
            )
        if branch_id and branch_id not in branch_by_id:
            transaction_issues.append(
                _issue(
                    "Branch",
                    tx_id,
                    tx_id,
                    "branch_id",
                    f"Transaction {tx_id} references branch {branch_id}, which was not found in loaded branch data",
                    branch_id,
                )
            )
        for party_field, party_id in (("conductor_party_id", conductor), ("on_behalf_of_party_id", on_behalf)):
            if party_id and party_id not in party_by_id:
                person_issues.append(
                    _issue(
                        "Person involved",
                        tx_id,
                        tx_id,
                        party_field,
                        f"Transaction {tx_id} references party {party_id}, which was not found in loaded party data",
                        party_id,
                    )
                )

        if not posted_currency:
            continue

        account = account_by_id.get(account_id, {})
        owners = owners_by_account.get(account_id, set())
        primary_owner = account.get("primary_owner_party_id", "").strip()
        applicable_party = on_behalf or primary_owner
        roles: set[tuple[str, str]] = set()

        if _looks_like_common_carrier(transaction):
            if not conductor:
                person_issues.append(
                    _issue(
                        "Person involved",
                        tx_id,
                        tx_id,
                        "conductor_party_id",
                        f"Transaction {tx_id} is a common carrier transaction but the 2d common carrier party is missing",
                        account_id,
                        "2d",
                    )
                )
            else:
                roles.add((conductor, "2d"))
        elif conductor:
            if conductor == applicable_party or conductor in owners:
                roles.add((conductor, "2a"))
            else:
                roles.add((conductor, "2b"))
                if not on_behalf and applicable_party:
                    roles.add((applicable_party, "2c"))
                elif not applicable_party:
                    person_issues.append(
                        _issue(
                            "Person involved",
                            tx_id,
                            tx_id,
                            "on_behalf_of_party_id",
                            f"Transaction {tx_id} has a 2b conductor but no 2c person on whose behalf the transaction was conducted",
                            f"Conductor {conductor}; Account {account_id}",
                            "2c",
                        )
                    )

        if on_behalf:
            roles.add((on_behalf, "2c"))
        elif direction == "cash-in":
            for owner in owners:
                if conductor and conductor not in owners:
                    roles.add((owner, "2c"))
                else:
                    roles.add((owner, "2a"))

        if posted_currency and not roles:
            person_issues.append(
                _issue(
                    "Person involved",
                    tx_id,
                    tx_id,
                    "",
                    f"Transaction {tx_id} has no identifiable person involved in the transaction (FinCEN Item 2a, 2b, 2c, or 2d)",
                    f"Account {account_id}; Conductor {conductor or '(blank)'}",
                )
            )
        elif posted_currency and not any(role in {"2a", "2c", "2d"} for _, role in roles):
            person_issues.append(
                _issue(
                    "Person involved",
                    tx_id,
                    tx_id,
                    "",
                    f"Transaction {tx_id} has no 2a or 2c person involved, which FinCEN CTR Part I requires",
                    f"Roles found: {', '.join(sorted({role for _, role in roles}))}",
                )
            )

        if account_id and account_id in account_by_id and not owners and not on_behalf:
            person_issues.append(
                _issue(
                    "Person involved",
                    tx_id,
                    tx_id,
                    "relationship_type",
                    f"Transaction {tx_id} cannot identify the 2a/2c account person because account {account_id} has no owner relationship",
                    account_id,
                    "2a",
                )
            )

        for party_id, role in sorted(roles):
            involved_people.setdefault((party_id, role), set()).add(tx_id)

    for role in role_counts:
        role_counts[role] = len({party_id for party_id, item_role in involved_people if item_role == role})

    for (party_id, role), tx_ids in sorted(involved_people.items()):
        party = party_by_id.get(party_id, {})
        name = _party_name(party) or party_id
        related = "Transactions " + ", ".join(sorted(tx_ids))
        if not party:
            person_issues.append(
                _issue(
                    "Person involved",
                    party_id,
                    party_id,
                    "party_id",
                    f"FinCEN Item {role} party {party_id} was not found in loaded party data",
                    related,
                    role,
                )
            )
            continue
        if role in {"2a", "2b"} and _is_entity(party):
            person_issues.append(
                _issue(
                    "Person involved",
                    party_id,
                    name,
                    "party_type",
                    f"Party {party_id} is an entity and cannot be reported as FinCEN Item {role}",
                    related,
                    role,
                )
            )
        for field_name in _required_party_fields(party, ruleset):
            if _blank(party, field_name):
                person_issues.append(
                    _issue(
                        "Person involved",
                        party_id,
                        name,
                        field_name,
                        f"FinCEN Item {role} ({PERSON_INVOLVED_ROLES[role]}) party {party_id} is missing {field_label(field_name)}",
                        related,
                        role,
                    )
                )

    for issue in party_issues:
        txs = sorted(related_parties.get(issue["Record ID"], set()))
        if txs and not issue["Related records"]:
            issue["Related records"] = "Transactions " + ", ".join(txs)
    for issue in account_issues:
        txs = sorted(related_accounts.get(issue["Record ID"], set()))
        if txs:
            extra = "Transactions " + ", ".join(txs)
            issue["Related records"] = "; ".join(part for part in (issue["Related records"], extra) if part)
    for issue in branch_issues:
        txs = sorted(related_branches.get(issue["Record ID"], set()))
        if txs:
            issue["Related records"] = "Transactions " + ", ".join(txs)

    grouped = {
        "Party": party_issues,
        "Account": account_issues + [row for row in transaction_issues if row["Category"] == "Account"],
        "Relationship": relationship_issues,
        "Person involved": person_issues,
        "Branch": branch_issues + [row for row in transaction_issues if row["Category"] == "Branch"],
        "Transaction": [row for row in transaction_issues if row["Category"] == "Transaction"],
    }
    all_issues = (
        grouped["Party"]
        + grouped["Account"]
        + grouped["Relationship"]
        + grouped["Person involved"]
        + grouped["Branch"]
        + grouped["Transaction"]
    )
    result = {
        "dataDir": str(data_dir),
        "loadedCounts": {
            "parties": len(parties),
            "accounts": len(accounts),
            "relationships": len(relationships),
            "branches": len(branches),
            "transactions": len(transactions),
            "personsInvolved": len(involved_people),
        },
        "roleCounts": role_counts,
        "incompleteCounts": {
            "Party": len({row["Record ID"] for row in grouped["Party"]}),
            "Account": len({row["Record ID"] for row in grouped["Account"]}),
            "Relationship": len({row["Record ID"] for row in grouped["Relationship"]}),
            "Person involved": len({row["Record ID"] for row in grouped["Person involved"]}),
            "Branch": len({row["Record ID"] for row in grouped["Branch"]}),
            "Transaction": len({row["Record ID"] for row in grouped["Transaction"]}),
        },
        "issuesByCategory": grouped,
        "issues": all_issues,
        "filesPresent": {
            "parties.csv": (data_dir / "parties.csv").exists(),
            "accounts.csv": (data_dir / "accounts.csv").exists(),
            "relationships.csv": (data_dir / "relationships.csv").exists(),
            "branches.csv": (data_dir / "branches.csv").exists(),
            "transactions.csv": (data_dir / "transactions.csv").exists(),
        },
        "fincenCitation": "FinCEN CTR XML Schema User Guide (1.8 / August 2021), page 108: Item 2a/2b/2c/2d person involved in transaction(s)",
        "consideredColumns": REFERENCE_COLUMNS,
    }
    _VALIDATION_CACHE[stamp] = result
    return result


def load_source_validation(
    batch_id: str | None = None,
    input_count: int | None = None,
) -> dict[str, Any] | None:
    data_dir = find_data_dir(batch_id=batch_id, input_count=input_count)
    if data_dir is None:
        return None
    return validate_loaded_data(data_dir)
