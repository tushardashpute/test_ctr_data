"""Generate and validate FinCEN CTR XML batch files from official CTRX rules.

Element names, party type codes, amount rules, and acknowledgement-related
business checks follow the FinCEN CTR XML Schema User Guide and the official
EFL_CTRXBatchSchema.xsd. Synthetic fixture identifiers are mapped to
schema-valid test values; this module does not submit files to FinCEN.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_CEILING
from pathlib import Path
from typing import Any

from lxml import etree

from ctr_agent import GroupDecision
from ctr_fincen_schema import CTR_SCHEMA_NAME, FC2_NS, validate_against_schema
from ctr_ingest import load_source_extract
from ctr_rag import cite
from ctr_rules import DEFAULT_RULES_PATH, RuleRegistry


PROJECT_DIR = Path(__file__).parent
FILER_CONFIG_PATH = PROJECT_DIR / "config" / "fincen_filer.json"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
SCHEMA_LOCATION = (
    "www.fincen.gov/base "
    "https://www.fincen.gov/system/files/schema/base/EFL_CTRXBatchSchema.xsd"
)
ROLE_TO_PARTY_TYPE = {"2a": "50", "2b": "17", "2c": "23", "2d": "58"}
CASH_IN_TYPE_CODES = {
    "Deposit": "55",
    "LoanPayment": "46",
    "CashierCheckPurchase": "12",
}
CASH_OUT_TYPE_CODES = {
    "Withdrawal": "56",
    "CheckCashing": "13",
}
PERSON_PARTY_TYPES = {"50", "17", "23", "58"}
TIN_TYPE_CODES = {"SSN": "1", "ITIN": "1", "EIN": "2", "TIN": "9", "FOREIGN": "9"}


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def load_filer_config(path: str | Path = FILER_CONFIG_PATH) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def whole_dollars(amount: Decimal | str | int) -> str:
    value = Decimal(str(amount))
    if value <= 0:
        return ""
    return str(int(value.to_integral_value(rounding=ROUND_CEILING)))


def yyyymmdd(value: str | date) -> str:
    if isinstance(value, date):
        return value.strftime("%Y%m%d")
    return date.fromisoformat(value).strftime("%Y%m%d")


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def synthetic_numeric_id(seed: str, length: int) -> str:
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    digits = "".join(str(int(char, 16) % 10) for char in digest)
    padded = (digits + "0" * length)[:length]
    if padded[0] == "0":
        padded = "9" + padded[1:]
    return padded


def filing_tin(raw_tin: str, party_id: str) -> str:
    digits = _digits(raw_tin)
    if len(digits) == 9:
        return digits
    return synthetic_numeric_id(f"tin:{party_id}:{raw_tin}", 9)


def filing_id_number(raw_value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]", "", raw_value or "")
    return cleaned[:25]


def filing_account_number(raw_value: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", raw_value or "")[:40]


def filing_phone(raw_value: str) -> str:
    return re.sub(r"\D", "", raw_value or "")[:16]


def filing_zip(raw_value: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", raw_value or "")[:9]


def write_ctrx_file(document: etree._ElementTree, xml_path: str | Path) -> Path:
    """Write CTRX with the FinCEN-required XML declaration on the first line."""
    xml_path = Path(xml_path)
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    body = etree.tostring(document, encoding="UTF-8", xml_declaration=False, pretty_print=True)
    xml_path.write_bytes(b'<?xml version="1.0" encoding="UTF-8"?>\n' + body)
    return xml_path


class SeqCounter:
    def __init__(self) -> None:
        self.value = 0

    def next(self) -> int:
        self.value += 1
        return self.value


CHANNEL_INDICATORS = {
    "atm": "ATMIndicator",
    "nightdeposit": "NightDepositIndicator",
    "armoredcar": "ArmoredCarServiceIndicator",
    "maildeposit": "MailDepositShipmentIndicator",
    "sharedbranching": "SharedBranchingIndicator",
}


def _normalise_channel(value: str) -> str:
    return "".join(ch for ch in str(value).lower() if ch.isalnum())


def _el(parent: etree._Element, name: str, text: str | None = None, seq: int | None = None) -> etree._Element:
    element = etree.SubElement(parent, f"{{{FC2_NS}}}{name}")
    if seq is not None:
        element.set("SeqNum", str(seq))
    if text is not None and text != "":
        element.text = text
    return element


def _party_name_org(parent: etree._Element, seq: SeqCounter, full_name: str) -> None:
    name = _el(parent, "PartyName", seq=seq.next())
    _el(name, "PartyNameTypeCode", "L")
    _el(name, "RawPartyFullName", full_name)


def _address(parent: etree._Element, seq: SeqCounter, record: dict[str, str]) -> None:
    address = _el(parent, "Address", seq=seq.next())
    city = (record.get("city") or record.get("city_name") or "").strip()
    country = (record.get("country") or record.get("country_code") or "").strip()
    state = (record.get("state") or record.get("region_code") or "").strip()
    street = (record.get("address") or record.get("street") or record.get("street_text") or "").strip()
    zip_code = filing_zip(record.get("zip") or record.get("postal_code") or "")
    if not city:
        _el(address, "CityUnknownIndicator", "Y")
    if not country:
        _el(address, "CountryCodeUnknownIndicator", "Y")
    if city:
        _el(address, "RawCityText", city)
    if country:
        _el(address, "RawCountryCodeText", country)
    if state:
        _el(address, "RawStateCodeText", state)
    if street:
        _el(address, "RawStreetAddress1Text", street)
    if zip_code:
        _el(address, "RawZIPCode", zip_code)
    if country in {"US", "CA", "MX"} and not state:
        _el(address, "StateCodeUnknownIndicator", "Y")
    if not street:
        _el(address, "StreetAddressUnknownIndicator", "Y")
    if not zip_code:
        _el(address, "ZIPCodeUnknownIndicator", "Y")


def _phone(parent: etree._Element, seq: SeqCounter, phone: str, extension: str = "") -> None:
    node = _el(parent, "PhoneNumber", seq=seq.next())
    if extension:
        _el(node, "PhoneNumberExtensionText", extension)
    _el(node, "PhoneNumberText", phone)


def _identification(
    parent: etree._Element,
    seq: SeqCounter,
    number: str,
    type_code: str,
    *,
    tin_unknown: bool = False,
    issuer_country: str = "",
    issuer_state: str = "",
    other_text: str = "",
) -> None:
    node = _el(parent, "PartyIdentification", seq=seq.next())
    if issuer_country:
        _el(node, "OtherIssuerCountryText", issuer_country)
    if issuer_state:
        _el(node, "OtherIssuerStateText", issuer_state)
    if other_text:
        _el(node, "OtherPartyIdentificationTypeText", other_text)
    if number:
        _el(node, "PartyIdentificationNumberText", number)
    if type_code:
        _el(node, "PartyIdentificationTypeCode", type_code)
    if tin_unknown:
        _el(node, "TINUnknownIndicator", "Y")


def _id_type_code(raw_type: str) -> tuple[str, str]:
    value = (raw_type or "").lower()
    if "driver" in value or "state id" in value:
        return "5", ""
    if "passport" in value:
        return "6", ""
    if "alien" in value:
        return "7", ""
    return "999", (raw_type or "Other identification")[:50]


def _tx_type_code(transaction: dict[str, str]) -> tuple[str, str]:
    tx_type = transaction.get("transaction_type", "")
    direction = transaction.get("direction", "")
    if direction == "cash-in":
        code = CASH_IN_TYPE_CODES.get(tx_type, "997")
        other = "" if code != "997" else tx_type or "Other cash in"
        return code, other
    code = CASH_OUT_TYPE_CODES.get(tx_type, "998")
    other = "" if code != "998" else tx_type or "Other cash out"
    return code, other


def build_ctrx_xml(
    data_dir: Path,
    decisions: list[GroupDecision],
    filer_config: dict[str, Any] | None = None,
) -> tuple[etree._ElementTree, dict[str, Any]]:
    filer = filer_config or load_filer_config()
    extract = load_source_extract(data_dir)
    parties = {row["party_id"]: row for row in extract["parties"]}
    transactions = {row["transaction_id"]: row for row in extract["transactions"]}
    accounts = {row["account_id"]: row for row in extract["accounts"]}
    branches = {row["branch_id"]: row for row in extract["branches"]}
    reportable = [decision for decision in decisions if decision.ctr_required]
    coverage_dates = [decision.business_date for decision in reportable] or [date.today().isoformat()]
    coverage_begin = yyyymmdd(min(coverage_dates))
    coverage_end = yyyymmdd(max(coverage_dates))
    filing_date = yyyymmdd(date.today())
    seq = SeqCounter()
    nsmap = {"fc2": FC2_NS, "xsi": XSI_NS}
    root = etree.Element(f"{{{FC2_NS}}}EFilingBatchXML", nsmap=nsmap)
    root.set(f"{{{XSI_NS}}}schemaLocation", SCHEMA_LOCATION)
    _el(root, "FormTypeCode", "CTRX")

    activity_map: list[dict[str, Any]] = []
    total_detail_amount = 0
    party_count = 0

    for decision in reportable:
        activity_seq = seq.next()
        activity = _el(root, "Activity", seq=activity_seq)
        if getattr(decision, "amends_prior", False) and decision.prior_bsa_id:
            _el(activity, "EFilingPriorDocumentNumber", str(decision.prior_bsa_id))
        _el(activity, "FilingDateText", filing_date)
        association = _el(activity, "ActivityAssociation", seq=seq.next())
        if getattr(decision, "amends_prior", False):
            _el(association, "CorrectsAmendsPriorReportIndicator", "Y")
            _el(association, "FinCENDirectBackFileIndicator")
            _el(association, "InitialReportIndicator")
        else:
            _el(association, "CorrectsAmendsPriorReportIndicator")
            _el(association, "FinCENDirectBackFileIndicator")
            _el(association, "InitialReportIndicator", "Y")

        transmitter = filer["transmitter"]
        party = _el(activity, "Party", seq=seq.next())
        party_count += 1
        _el(party, "ActivityPartyTypeCode", "35")
        _el(party, "EFilingCoverageBeginningDateText", coverage_begin)
        _el(party, "EFilingCoverageEndDateText", coverage_end)
        _party_name_org(party, seq, transmitter["legalName"])
        _address(party, seq, transmitter)
        _phone(party, seq, transmitter["phone"])
        _identification(party, seq, transmitter["tin"], "4")
        _identification(party, seq, filer["transmitterControlCode"], "28")

        contact = _el(activity, "Party", seq=seq.next())
        party_count += 1
        _el(contact, "ActivityPartyTypeCode", "37")
        _el(contact, "EFilingCoverageBeginningDateText", coverage_begin)
        _el(contact, "EFilingCoverageEndDateText", coverage_end)
        _party_name_org(contact, seq, filer["transmitterContactName"])

        institution = filer["reportingInstitution"]
        reporting = _el(activity, "Party", seq=seq.next())
        party_count += 1
        _el(reporting, "ActivityPartyTypeCode", "30")
        _el(reporting, "PrimaryRegulatorTypeCode", institution["primaryRegulatorTypeCode"])
        _party_name_org(reporting, seq, institution["legalName"])
        _address(reporting, seq, institution)
        _identification(reporting, seq, institution["ein"], "2")
        _identification(reporting, seq, institution["rssd"], "14")
        org = _el(reporting, "OrganizationClassificationTypeSubtype", seq=seq.next())
        _el(org, "OrganizationTypeID", institution["organizationTypeId"])

        assistance = filer["contactForAssistance"]
        contact_office = _el(activity, "Party", seq=seq.next())
        party_count += 1
        _el(contact_office, "ActivityPartyTypeCode", "8")
        _party_name_org(contact_office, seq, assistance["legalName"])
        _phone(contact_office, seq, assistance["phone"], assistance.get("phoneExtension", ""))

        case_transactions = [transactions[item] for item in decision.transaction_ids]
        location_totals: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"cash_in": Decimal("0"), "cash_out": Decimal("0")})
        for transaction in case_transactions:
            amount = Decimal(transaction["currency_amount"])
            if transaction["direction"] == "cash-in":
                location_totals[transaction["branch_id"]]["cash_in"] += amount
            else:
                location_totals[transaction["branch_id"]]["cash_out"] += amount

        cash_in_total = Decimal(decision.total_cash_in)
        cash_out_total = Decimal(decision.total_cash_out)
        record_cash_in = cash_in_total > Decimal("10000")
        record_cash_out = cash_out_total > Decimal("10000")

        for branch_id in sorted(location_totals):
            branch = branches[branch_id]
            location = _el(activity, "Party", seq=seq.next())
            party_count += 1
            _el(location, "ActivityPartyTypeCode", "34")
            if record_cash_in and location_totals[branch_id]["cash_in"] > 0:
                _el(location, "IndividualEntityCashInAmountText", whole_dollars(location_totals[branch_id]["cash_in"]))
            else:
                _el(location, "IndividualEntityCashInAmountText")
            if record_cash_out and location_totals[branch_id]["cash_out"] > 0:
                _el(location, "IndividualEntityCashOutAmountText", whole_dollars(location_totals[branch_id]["cash_out"]))
            else:
                _el(location, "IndividualEntityCashOutAmountText")
            _el(location, "PrimaryRegulatorTypeCode", institution["primaryRegulatorTypeCode"])
            _party_name_org(location, seq, branch["name"])
            _address(location, seq, branch)
            _identification(location, seq, institution["ein"], "2")
            _identification(location, seq, institution["rssd"], "14")
            location_org = _el(location, "OrganizationClassificationTypeSubtype", seq=seq.next())
            _el(location_org, "OrganizationTypeID", institution["organizationTypeId"])

        for role_total in decision.parties:
            party_record = parties[role_total.party_id]
            person = _el(activity, "Party", seq=seq.next())
            party_count += 1
            party_type = ROLE_TO_PARTY_TYPE[role_total.role]
            is_entity = party_record.get("party_type", "").lower() == "entity"
            gender = (party_record.get("gender_code") or "").strip().upper()
            birth = (party_record.get("date_of_birth") or party_record.get("birth_or_formed_on") or "").strip()
            last_name = (party_record.get("legal_name") if is_entity else party_record.get("last_name") or party_record.get("family_name") or "").strip()
            first_name = (party_record.get("first_name") or party_record.get("given_name") or "").strip()
            middle_name = (party_record.get("middle_name") or "").strip()
            name_suffix = (party_record.get("name_suffix") or "").strip()
            _el(person, "ActivityPartyTypeCode", party_type)
            if not is_entity and not birth:
                _el(person, "BirthDateUnknownIndicator", "Y")
            if not is_entity and gender in {"F", "FEMALE"}:
                _el(person, "FemaleGenderIndicator", "Y")
            if not is_entity and birth:
                _el(person, "IndividualBirthDateText", yyyymmdd(birth))
            if record_cash_in and role_total.cash_in > 0:
                _el(person, "IndividualEntityCashInAmountText", whole_dollars(role_total.cash_in))
            if record_cash_out and role_total.cash_out > 0:
                _el(person, "IndividualEntityCashOutAmountText", whole_dollars(role_total.cash_out))
            if not is_entity and gender in {"M", "MALE"}:
                _el(person, "MaleGenderIndicator", "Y")
            if len(role_total.transaction_ids) > 1:
                _el(person, "MultipleTransactionsPersonsIndividualsIndicator", "Y")
            if is_entity:
                _el(person, "PartyAsEntityOrganizationIndicator", "Y")
            if not is_entity and gender not in {"F", "FEMALE", "M", "MALE"}:
                _el(person, "UnknownGenderIndicator", "Y")
            name = _el(person, "PartyName", seq=seq.next())
            if not last_name:
                _el(name, "EntityLastNameUnknownIndicator", "Y")
            if not is_entity and not first_name:
                _el(name, "FirstNameUnknownIndicator", "Y")
            _el(name, "PartyNameTypeCode", "L")
            if last_name:
                _el(name, "RawEntityIndividualLastName", last_name)
            if not is_entity and first_name:
                _el(name, "RawIndividualFirstName", first_name)
            if not is_entity and middle_name:
                _el(name, "RawIndividualMiddleName", middle_name[:35])
            if not is_entity and name_suffix:
                _el(name, "RawIndividualNameSuffixText", name_suffix[:35])
            _address(person, seq, party_record)
            phone = filing_phone(party_record.get("phone_number") or "")
            if phone:
                _phone(person, seq, phone, filing_phone(party_record.get("phone_extension") or "")[:6])
            tin_value = party_record.get("tin", "").strip()
            tin_code = TIN_TYPE_CODES.get(party_record.get("tin_type", "").upper(), "1" if not is_entity else "2")
            if tin_value:
                _identification(person, seq, filing_tin(tin_value, role_total.party_id), tin_code)
            else:
                _identification(person, seq, "", "", tin_unknown=True)
            if not is_entity:
                id_number = filing_id_number(party_record.get("identification_number", ""))
                if id_number:
                    id_code, other_text = _id_type_code(party_record.get("identification_type", ""))
                    _identification(
                        person,
                        seq,
                        id_number,
                        id_code,
                        issuer_country=party_record.get("country", "US"),
                        issuer_state=party_record.get("identification_issuing_state", ""),
                        other_text=other_text,
                    )
                else:
                    unknown_id = _el(person, "PartyIdentification", seq=seq.next())
                    _el(unknown_id, "IdentificationPresentUnknownIndicator", "Y")
            if party_record.get("occupation"):
                occupation = _el(person, "PartyOccupationBusiness", seq=seq.next())
                naics = (party_record.get("industry_code") or "").strip()
                if re.fullmatch(r"\d{6}", naics or ""):
                    _el(occupation, "NAICSCode", naics)
                _el(occupation, "OccupationBusinessText", party_record["occupation"][:50])
            email = (party_record.get("email_address") or "").strip()
            if email and "@" in email:
                electronic = _el(person, "ElectronicAddress", seq=seq.next())
                _el(electronic, "ElectronicAddressText", email[:517])
            seen_accounts: set[tuple[str, str]] = set()
            for transaction_id in sorted(role_total.transaction_ids):
                transaction = transactions[transaction_id]
                account = accounts.get(transaction["account_id"], {})
                account_number = filing_account_number(
                    account.get("account_number") or account.get("deposit_account_number") or transaction["account_id"]
                )
                association_code = "8" if transaction["direction"] == "cash-in" else "9"
                key = (account_number, association_code)
                if key in seen_accounts:
                    continue
                seen_accounts.add(key)
                account_node = _el(person, "Account", seq=seq.next())
                _el(account_node, "AccountNumberText", account_number[:40])
                association_node = _el(account_node, "PartyAccountAssociation", seq=seq.next())
                _el(association_node, "PartyAccountAssociationTypeCode", association_code)

        activity_detail = _el(activity, "CurrencyTransactionActivity", seq=seq.next())
        used_indicators = {CHANNEL_INDICATORS.get(_normalise_channel(tx.get("channel", ""))) for tx in case_transactions}
        for indicator in (
            "AggregateTransactionIndicator",
            "ArmoredCarServiceIndicator",
            "ATMIndicator",
            "MailDepositShipmentIndicator",
            "NightDepositIndicator",
            "SharedBranchingIndicator",
        ):
            # Item 24: "Y" when any part of the reported transactions used that method. "Aggregated
            # transactions" (24e) applies only to unidentified-conductor, all-below-threshold cases, which
            # this engine never reports, so it stays empty.
            _el(activity_detail, indicator, "Y" if indicator in used_indicators else None)
        _el(activity_detail, "TotalCashInReceiveAmountText", whole_dollars(cash_in_total) if record_cash_in else "")
        _el(activity_detail, "TotalCashOutAmountText", whole_dollars(cash_out_total) if record_cash_out else "")
        _el(activity_detail, "TransactionDateText", yyyymmdd(decision.business_date))

        detail_totals: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
        for transaction in case_transactions:
            code, other = _tx_type_code(transaction)
            if transaction["direction"] == "cash-in" and not record_cash_in:
                continue
            if transaction["direction"] == "cash-out" and not record_cash_out:
                continue
            detail_totals[(code, other)] += Decimal(transaction["currency_amount"])
        if not detail_totals:
            # Schema requires at least one detail row; keep a cash-in/out code even if totals were suppressed.
            fallback = case_transactions[0]
            code, other = _tx_type_code(fallback)
            detail_totals[(code, other)] = Decimal(fallback["currency_amount"])
        for (code, other), amount in sorted(detail_totals.items()):
            detail = _el(activity_detail, "CurrencyTransactionActivityDetail", seq=seq.next())
            amount_text = whole_dollars(amount)
            _el(detail, "CurrencyTransactionActivityDetailTypeCode", code)
            _el(detail, "DetailTransactionAmountText", amount_text)
            _el(detail, "OtherCurrencyTransactionActivityDetailText", other)
            _el(detail, "OtherForeignCurrencyCountryText")
            total_detail_amount += int(amount_text or "0")

        activity_map.append({
            "activitySeqNum": activity_seq,
            "caseId": decision.case_id,
            "businessDate": decision.business_date,
            "applicablePartyId": decision.applicable_party_id,
            "ruleSetVersion": decision.rule_set_version,
        })

    root.set("ActivityCount", str(len(reportable)))
    root.set("PartyCount", str(party_count))
    root.set("TotalAmount", str(total_detail_amount))
    metadata = {
        "activityMap": activity_map,
        "activityCount": len(reportable),
        "partyCount": party_count,
        "totalAmount": total_detail_amount,
        "formTypeCode": "CTRX",
        "transmitterControlCode": filer["transmitterControlCode"],
        "ragCitations": cite("EFilingBatchXML FormTypeCode CTRX Activity Party CurrencyTransactionActivity"),
    }
    return etree.ElementTree(root), metadata


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def validate_ctrx_business_rules(
    document: etree._ElementTree,
    data_dir: Path,
    rules_path: str | Path = DEFAULT_RULES_PATH,
) -> list[str]:
    errors: list[str] = []
    root = document.getroot()
    if _local(root.tag) != "EFilingBatchXML":
        return ["Root element must be EFilingBatchXML"]
    activities = [child for child in root if _local(child.tag) == "Activity"]
    parties = root.findall(f".//{{{FC2_NS}}}Party")
    if root.get("ActivityCount") != str(len(activities)):
        errors.append("A8: ActivityCount does not match the number of Activity elements")
    if root.get("PartyCount") != str(len(parties)):
        errors.append("A10: PartyCount does not match the number of Party elements")
    detail_sum = 0
    seq_values: list[str] = []
    for element in root.iter():
        seq = element.get("SeqNum")
        if seq:
            seq_values.append(seq)
        if _local(element.tag) == "DetailTransactionAmountText" and (element.text or "").isdigit():
            detail_sum += int(element.text)
    if len(seq_values) != len(set(seq_values)):
        errors.append("A6: Duplicate SeqNum values are present")
    if root.get("TotalAmount") != str(detail_sum):
        errors.append("A9: TotalAmount does not equal the sum of DetailTransactionAmountText values")

    registry = RuleRegistry(rules_path)
    source_transactions = {row["transaction_id"]: row for row in _read_csv(data_dir / "transactions.csv")}
    for activity in activities:
        party_types = [
            party.findtext(f"{{{FC2_NS}}}ActivityPartyTypeCode", "")
            for party in activity.findall(f"{{{FC2_NS}}}Party")
        ]
        for required in ("35", "37", "30", "8", "34"):
            if required not in party_types:
                errors.append(f"Activity {activity.get('SeqNum')}: missing required party type {required}")
        if not PERSON_PARTY_TYPES.intersection(party_types):
            errors.append(f"C1: Activity {activity.get('SeqNum')} is missing a person involved in the transaction(s)")
        cash_in = activity.findtext(f"{{{FC2_NS}}}CurrencyTransactionActivity/{{{FC2_NS}}}TotalCashInReceiveAmountText", "") or "0"
        cash_out = activity.findtext(f"{{{FC2_NS}}}CurrencyTransactionActivity/{{{FC2_NS}}}TotalCashOutAmountText", "") or "0"
        tx_date = activity.findtext(f"{{{FC2_NS}}}CurrencyTransactionActivity/{{{FC2_NS}}}TransactionDateText", "")
        if tx_date:
            iso = f"{tx_date[0:4]}-{tx_date[4:6]}-{tx_date[6:8]}"
            ruleset = registry.for_date(date.fromisoformat(iso))
            if Decimal(cash_in or "0") <= ruleset.threshold and Decimal(cash_out or "0") <= ruleset.threshold:
                errors.append(
                    f"Activity {activity.get('SeqNum')}: neither cash direction exceeds configured threshold {ruleset.threshold}"
                )
        for party in activity.findall(f"{{{FC2_NS}}}Party"):
            party_type = party.findtext(f"{{{FC2_NS}}}ActivityPartyTypeCode", "")
            if party_type in PERSON_PARTY_TYPES:
                tin_nodes = party.findall(f"{{{FC2_NS}}}PartyIdentification")
                has_tin = False
                tin_unknown = False
                for node in tin_nodes:
                    type_code = node.findtext(f"{{{FC2_NS}}}PartyIdentificationTypeCode", "")
                    number = node.findtext(f"{{{FC2_NS}}}PartyIdentificationNumberText", "")
                    if node.findtext(f"{{{FC2_NS}}}TINUnknownIndicator", "") == "Y":
                        tin_unknown = True
                    if type_code in {"1", "2", "9"} and number:
                        has_tin = True
                if not has_tin and not tin_unknown:
                    errors.append(f"Activity {activity.get('SeqNum')}: person party is missing TIN")
                is_entity = party.findtext(f"{{{FC2_NS}}}PartyAsEntityOrganizationIndicator", "") == "Y"
                if not is_entity:
                    genders = [
                        party.findtext(f"{{{FC2_NS}}}FemaleGenderIndicator", ""),
                        party.findtext(f"{{{FC2_NS}}}MaleGenderIndicator", ""),
                        party.findtext(f"{{{FC2_NS}}}UnknownGenderIndicator", ""),
                    ]
                    if "Y" not in genders:
                        errors.append(f"Activity {activity.get('SeqNum')}: individual person is missing a gender indicator")
                    if not party.findtext(f"{{{FC2_NS}}}IndividualBirthDateText", "") and party.findtext(f"{{{FC2_NS}}}BirthDateUnknownIndicator", "") != "Y":
                        errors.append(f"Activity {activity.get('SeqNum')}: individual person is missing birth date or unknown indicator")
                    if party.find(f"{{{FC2_NS}}}PhoneNumber/{{{FC2_NS}}}PhoneNumberText") is None:
                        errors.append(f"Activity {activity.get('SeqNum')}: individual person is missing a known phone number")
                    email = party.findtext(f"{{{FC2_NS}}}ElectronicAddress/{{{FC2_NS}}}ElectronicAddressText", "")
                    if not email or "@" not in email:
                        errors.append(f"Activity {activity.get('SeqNum')}: individual person is missing a known email address")
                for account in party.findall(f"{{{FC2_NS}}}Account"):
                    number = account.findtext(f"{{{FC2_NS}}}AccountNumberText", "")
                    if number and not number.isalnum():
                        errors.append(f"Activity {activity.get('SeqNum')}: account number contains characters FinCEN does not allow")
    if not source_transactions:
        errors.append("Source transactions are missing")
    return errors


def validate_ctrx_file(
    xml_path: str | Path,
    data_dir: str | Path,
    rules_path: str | Path = DEFAULT_RULES_PATH,
) -> dict[str, Any]:
    xml_path = Path(xml_path)
    data_dir = Path(data_dir)
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    document = etree.parse(str(xml_path), parser)
    schema_valid, schema_errors = validate_against_schema(xml_path, CTR_SCHEMA_NAME)
    business_errors = validate_ctrx_business_rules(document, data_dir, rules_path)
    first_line = xml_path.read_text(encoding="utf-8").splitlines()[0].strip() if xml_path.exists() else ""
    if first_line != '<?xml version="1.0" encoding="UTF-8"?>':
        business_errors.append('XML declaration must be <?xml version="1.0" encoding="UTF-8"?>')
    warnings = [
        "Synthetic fixture identifiers were mapped to schema-valid test values where required by the FinCEN CTR XML user guide.",
        "This file is a local CTRX batch for testing and was not submitted to BSA E-Filing.",
        *cite("XML schema validation CTR batch file must pass schema validation"),
    ]
    valid = schema_valid and not business_errors
    return {
        "validationStatus": "VALID_CTRX" if valid else "INVALID_CTRX",
        "pocSchemaValid": False,
        "businessRulesValid": not business_errors,
        "officialFinCENSchemaValidated": schema_valid,
        "submissionReady": False,
        "errors": schema_errors + business_errors,
        "warnings": warnings,
        "formTypeCode": "CTRX",
        "ragCitations": cite("FinCEN CTR XML batch acknowledgement schema validation"),
    }
