"""Field catalog and extract mapping for teller cash activity.

Screenshot tables are a field checklist only. This project keeps its own
CSV extract format and its own Postgres table/column names. CTR filing
tables from the reference screens are not recreated.
"""

from __future__ import annotations

from typing import Any


CUSTOMER_COLUMNS = (
    "customer_id",
    "customer_kind",
    "notes",
    "industry_code",
    "occupation_text",
    "given_name",
    "family_name",
    "middle_name",
    "name_suffix",
    "government_id_number",
    "government_id_kind",
    "refreshed_on",
    "tax_id",
    "person_flag",
    "product_line",
    "birth_or_formed_on",
    "email_address",
    "gender_code",
    "government_id_country",
    "government_id_region",
    "government_id_other_text",
    "tax_id_kind",
    "phone_extension",
    "phone_number",
    "source_system_id",
    "source_system_id_kind",
    "display_name",
)
CUSTOMER_PLACE_COLUMNS = (
    "customer_id",
    "place_kind",
    "line_1",
    "line_2",
    "line_3",
    "suite_number",
    "building_number",
    "city_name",
    "country_code",
    "refreshed_on",
    "region_code",
    "street_text",
    "postal_code",
)
DEPOSIT_ACCOUNT_COLUMNS = (
    "deposit_account_id",
    "title_given_name",
    "title_family_name",
    "title_middle_name",
    "deposit_account_number",
    "primary_customer_id",
    "refreshed_on",
    "closed_on",
    "opened_on",
    "account_notes",
    "iolta_flag",
    "payroll_disbursement_flag",
    "currency_code",
    "account_status",
)
ACCOUNT_HOLDER_COLUMNS = (
    "deposit_account_id",
    "customer_id",
    "holder_role",
    "refreshed_on",
)
BRANCH_OFFICE_COLUMNS = (
    "branch_office_id",
    "notes",
    "suite_number",
    "branch_code",
    "branch_tax_id",
    "office_name",
    "building_number",
    "city_name",
    "institution_id",
    "regulator_code",
    "region_code",
    "street_text",
    "postal_code",
    "alternate_office_name",
    "institution_kind",
    "institution_kind_other",
    "institution_id_kind",
    "institution_identifier",
    "cash_vault_flag",
    "gaming_kind",
    "gaming_kind_other",
    "country_code",
)
ACTIVITY_CODE_COLUMNS = (
    "activity_code",
    "activity_label",
    "cash_reportable_flag",
    "monitor_flag",
    "activity_flag",
)
ACTIVITY_CODE_MAP_COLUMNS = (
    "source_activity_name",
    "cash_direction",
    "activity_code",
)
CASH_ACTIVITY_COLUMNS = (
    "activity_id",
    "scenario_id",
    "activity_date",
    "business_date",
    "activity_time",
    "deposit_account_id",
    "branch_office_id",
    "channel_name",
    "activity_code",
    "cash_direction",
    "activity_amount",
    "cash_amount",
    "currency_code",
    "cash_involved_flag",
    "conducting_customer_id",
    "beneficiary_customer_id",
    "posting_status",
    "exemption_status",
)

REFERENCE_COLUMNS = {
    "customer": CUSTOMER_COLUMNS,
    "customer_place": CUSTOMER_PLACE_COLUMNS,
    "deposit_account": DEPOSIT_ACCOUNT_COLUMNS,
    "account_holder": ACCOUNT_HOLDER_COLUMNS,
    "branch_office": BRANCH_OFFICE_COLUMNS,
    "activity_code": ACTIVITY_CODE_COLUMNS,
    "activity_code_map": ACTIVITY_CODE_MAP_COLUMNS,
    "cash_activity": CASH_ACTIVITY_COLUMNS,
}


def _text(row: dict[str, Any], *names: str) -> str:
    for name in names:
        value = str(row.get(name, "") or "").strip()
        if value:
            return value
    return ""


def map_customer(row: dict[str, Any], as_of: str) -> dict[str, str]:
    customer_kind = _text(row, "party_type", "customer_kind")
    individual = customer_kind.lower() == "individual"
    customer_id = _text(row, "party_id", "customer_id")
    given_name = _text(row, "first_name", "given_name")
    family_name = _text(row, "last_name", "family_name")
    display_name = _text(row, "legal_name", "display_name")
    birth_or_formed_on = _text(row, "date_of_birth", "birth_or_formed_on")
    government_id_kind = _text(row, "identification_type", "government_id_kind")
    government_id_number = _text(row, "identification_number", "government_id_number", "party_id")
    government_id_region = _text(row, "identification_issuing_state", "government_id_region")
    tax_id = _text(row, "tin", "tax_id")
    tax_id_kind = _text(row, "tin_type", "tax_id_kind")
    occupation_text = _text(row, "occupation", "occupation_text")
    return {
        "customer_id": customer_id,
        "customer_kind": customer_kind,
        "notes": _text(row, "additional_info", "notes", "legal_name"),
        "industry_code": _text(row, "naics_cd", "industry_code") or ("NONE" if individual else "522110"),
        "occupation_text": occupation_text,
        "given_name": given_name,
        "family_name": family_name,
        "middle_name": _text(row, "middle_name"),
        "name_suffix": _text(row, "name_suffix"),
        "government_id_number": government_id_number,
        "government_id_kind": government_id_kind,
        "refreshed_on": _text(row, "row_update_date", "refreshed_on") or as_of,
        "tax_id": tax_id,
        "person_flag": "Y" if individual else "N",
        "product_line": _text(row, "product_type", "product_line") or "DEPOSIT",
        "birth_or_formed_on": birth_or_formed_on,
        "email_address": _text(row, "email_address") or f"{customer_id.lower()}@synthetic.test",
        "gender_code": _text(row, "gender_code") or ("U" if individual else ""),
        "government_id_country": _text(row, "country", "government_id_country") or "US",
        "government_id_region": government_id_region,
        "government_id_other_text": _text(row, "government_id_other_text"),
        "tax_id_kind": tax_id_kind,
        "phone_extension": _text(row, "phone_extension"),
        "phone_number": _text(row, "phone_number") or "5550100",
        "source_system_id": _text(row, "source_system_id") or "TELLER_CSV",
        "source_system_id_kind": _text(row, "source_system_id_kind") or "EXTRACT",
        "display_name": display_name,
        "party_id": customer_id,
        "party_type": customer_kind,
        "legal_name": display_name,
        "first_name": given_name,
        "last_name": family_name,
        "date_of_birth": birth_or_formed_on,
        "identification_type": government_id_kind,
        "identification_number": government_id_number,
        "identification_issuing_state": government_id_region,
        "tin": tax_id,
        "tin_type": tax_id_kind,
        "occupation": occupation_text,
    }


def map_customer_place(row: dict[str, Any], as_of: str) -> dict[str, str]:
    street = _text(row, "address", "street_text", "line_1")
    customer_kind = _text(row, "party_type", "customer_kind")
    customer_id = _text(row, "party_id", "customer_id")
    city_name = _text(row, "city", "city_name")
    region_code = _text(row, "state", "region_code")
    postal_code = _text(row, "zip", "postal_code")
    country_code = _text(row, "country", "country_code")
    return {
        "customer_id": customer_id,
        "place_kind": _text(row, "place_kind") or ("RESIDENCE" if customer_kind.lower() == "individual" else "BUSINESS"),
        "line_1": street,
        "line_2": _text(row, "line_2"),
        "line_3": _text(row, "line_3"),
        "suite_number": _text(row, "suite_number"),
        "building_number": _text(row, "building_number"),
        "city_name": city_name,
        "country_code": country_code,
        "refreshed_on": _text(row, "row_update_date", "refreshed_on") or as_of,
        "region_code": region_code,
        "street_text": street,
        "postal_code": postal_code,
        "party_id": customer_id,
        "address": street,
        "city": city_name,
        "state": region_code,
        "zip": postal_code,
        "country": country_code,
    }


def map_deposit_account(row: dict[str, Any], customer: dict[str, str] | None, as_of: str) -> dict[str, str]:
    owner = customer or {}
    status = _text(row, "status", "account_status")
    account_id = _text(row, "account_id", "deposit_account_id")
    account_number = _text(row, "account_number", "deposit_account_number")
    owner_id = _text(row, "primary_owner_party_id", "primary_customer_id")
    account_notes = _text(row, "account_type", "account_notes")
    currency_code = _text(row, "currency", "currency_code") or "USD"
    return {
        "deposit_account_id": account_id,
        "title_given_name": owner.get("given_name", ""),
        "title_family_name": owner.get("family_name", "") or owner.get("display_name", ""),
        "title_middle_name": owner.get("middle_name", ""),
        "deposit_account_number": account_number,
        "primary_customer_id": owner_id,
        "refreshed_on": _text(row, "row_update_date", "refreshed_on") or as_of,
        "closed_on": _text(row, "closed_on") if status.lower() == "closed" else "",
        "opened_on": _text(row, "opened_on") or "2020-01-01",
        "account_notes": account_notes,
        "iolta_flag": _text(row, "iolta_flag") or "N",
        "payroll_disbursement_flag": _text(row, "payroll_disbursement_flag") or "N",
        "currency_code": currency_code,
        "account_status": status or "Open",
        "account_id": account_id,
        "account_type": account_notes,
        "primary_owner_party_id": owner_id,
        "account_number": account_number,
        "currency": currency_code,
        "status": status or "Open",
    }


def map_account_holder(row: dict[str, Any], as_of: str) -> dict[str, str]:
    account_id = _text(row, "account_id", "deposit_account_id")
    customer_id = _text(row, "party_id", "customer_id")
    holder_role = _text(row, "relationship_type", "holder_role")
    return {
        "deposit_account_id": account_id,
        "customer_id": customer_id,
        "holder_role": holder_role,
        "refreshed_on": _text(row, "row_update_date", "refreshed_on") or as_of,
        "account_id": account_id,
        "party_id": customer_id,
        "relationship_type": holder_role,
    }


def map_branch_office(row: dict[str, Any]) -> dict[str, str]:
    branch_id = _text(row, "branch_id", "branch_office_id", "branch_code")
    office_name = _text(row, "name", "office_name")
    street = _text(row, "address", "street_text")
    region_code = _text(row, "state", "region_code")
    postal_code = _text(row, "zip", "postal_code")
    institution_id = _text(row, "institution_id")
    country_code = _text(row, "country", "country_code") or "US"
    city_name = _text(row, "city", "city_name")
    return {
        "branch_office_id": branch_id,
        "notes": _text(row, "notes", "name"),
        "suite_number": _text(row, "suite_number"),
        "branch_code": _text(row, "branch_code") or branch_id,
        "branch_tax_id": _text(row, "branch_tax_id") or "000000001",
        "office_name": office_name,
        "building_number": _text(row, "building_number"),
        "city_name": city_name,
        "institution_id": institution_id,
        "regulator_code": _text(row, "regulator_code") or "1",
        "region_code": region_code,
        "street_text": street,
        "postal_code": postal_code,
        "alternate_office_name": _text(row, "alternate_office_name", "name"),
        "institution_kind": _text(row, "institution_kind") or "BANK",
        "institution_kind_other": _text(row, "institution_kind_other"),
        "institution_id_kind": _text(row, "institution_id_kind") or "INTERNAL",
        "institution_identifier": _text(row, "institution_id", "institution_identifier"),
        "cash_vault_flag": _text(row, "cash_vault_flag") or "N",
        "gaming_kind": _text(row, "gaming_kind"),
        "gaming_kind_other": _text(row, "gaming_kind_other"),
        "country_code": country_code,
        "branch_id": branch_id,
        "name": office_name,
        "address": street,
        "city": city_name,
        "state": region_code,
        "zip": postal_code,
        "country": country_code,
    }


def map_activity_code(transaction_type: str, direction: str, cash_involved: bool) -> dict[str, str]:
    cash_direction = direction if cash_involved and direction in {"cash-in", "cash-out"} else "non-currency"
    reportable = cash_involved and cash_direction in {"cash-in", "cash-out"}
    activity_code = transaction_type or "UNKNOWN"
    return {
        "activity_code": activity_code,
        "activity_label": f"{activity_code} {cash_direction}",
        "cash_reportable_flag": "Y" if reportable else "N",
        "monitor_flag": "N",
        "activity_flag": "CASH" if reportable else "NONCASH",
        "transaction_type": activity_code,
        "cash_direction": cash_direction,
    }


def map_activity_code_map(transaction_type: str, direction: str, cash_involved: bool) -> dict[str, str]:
    mapped = map_activity_code(transaction_type, direction, cash_involved)
    return {
        "source_activity_name": transaction_type or "UNKNOWN",
        "cash_direction": mapped["cash_direction"],
        "activity_code": mapped["activity_code"],
    }


def map_cash_activity(row: dict[str, Any]) -> dict[str, str]:
    activity_id = _text(row, "transaction_id", "activity_id")
    activity_date = _text(row, "transaction_date", "activity_date")
    activity_time = _text(row, "transaction_time", "activity_time")
    account_id = _text(row, "account_id", "deposit_account_id")
    branch_id = _text(row, "branch_id", "branch_office_id")
    channel_name = _text(row, "channel", "channel_name")
    activity_code = _text(row, "transaction_type", "activity_code")
    cash_direction = _text(row, "direction", "cash_direction")
    activity_amount = _text(row, "transaction_amount", "activity_amount")
    cash_amount = _text(row, "currency_amount", "cash_amount")
    currency_code = _text(row, "currency", "currency_code")
    cash_involved_flag = _text(row, "currency_involved", "cash_involved_flag")
    conducting_customer_id = _text(row, "conductor_party_id", "conducting_customer_id")
    beneficiary_customer_id = _text(row, "on_behalf_of_party_id", "beneficiary_customer_id")
    posting_status = _text(row, "transaction_status", "posting_status")
    exemption_status = _text(row, "exemption_status")
    return {
        "activity_id": activity_id,
        "scenario_id": _text(row, "scenario_id"),
        "activity_date": activity_date,
        "business_date": _text(row, "business_date"),
        "activity_time": activity_time,
        "deposit_account_id": account_id,
        "branch_office_id": branch_id,
        "channel_name": channel_name,
        "activity_code": activity_code,
        "cash_direction": cash_direction,
        "activity_amount": activity_amount,
        "cash_amount": cash_amount,
        "currency_code": currency_code,
        "cash_involved_flag": cash_involved_flag,
        "conducting_customer_id": conducting_customer_id,
        "beneficiary_customer_id": beneficiary_customer_id,
        "posting_status": posting_status,
        "exemption_status": exemption_status,
        "transaction_id": activity_id,
        "transaction_date": activity_date,
        "transaction_time": activity_time,
        "account_id": account_id,
        "branch_id": branch_id,
        "channel": channel_name,
        "transaction_type": activity_code,
        "direction": cash_direction,
        "transaction_amount": activity_amount,
        "currency_amount": cash_amount,
        "currency": currency_code,
        "currency_involved": cash_involved_flag,
        "conductor_party_id": conducting_customer_id,
        "on_behalf_of_party_id": beneficiary_customer_id,
        "transaction_status": posting_status,
    }
