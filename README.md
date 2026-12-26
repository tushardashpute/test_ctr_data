# CTR eligibility screening prototype

This is a deterministic Python prototype for screening synthetic transaction
data. It uses no LLM to decide eligibility. It does **not** create an official
FinCEN Form 112 or submit filings/process acknowledgments. It can generate an
internal synthetic XML draft and validate it against the project's own POC XSD
and screening business rules; this is **not** validation against FinCEN's
official XML schema.

## Basic concepts

- **Currency transaction:** A transaction involving physical currency (cash).
  A check or wire transfer is not treated as physical currency by this POC.
- **Business date:** The date used to group activity for threshold screening.
  The rule set is selected using this date, not the time the batch happens to run.
- **Cash-in / cash-out:** Separate totals. Cash deposits and other cash received
  are cash-in; cash withdrawals and cash paid out are cash-out. One direction is
  never subtracted from the other.
- **Threshold:** The configured POC rule is strictly greater than $10,000 for
  either direction on a business date. Exactly $10,000 does not cross this
  configured threshold. This is screening logic, not a complete legal conclusion.
- **Conductor / on-behalf-of party:** The conductor is the person who physically
  conducts the transaction. An on-behalf-of party is the person/entity for whom
  the transaction is conducted. They may be different, and party-role amounts
  can overlap. Part II transaction totals count each physical transaction once.
- **Incomplete:** Required facts are absent, malformed, unresolved, or cannot be
  assigned an effective ruleset. An incomplete transaction is excluded from
  aggregation, recorded in `validationIssues`, and blocks POC XML generation.
- **Rule set:** A versioned configuration with an effective date range. The
  transaction's business date determines which single rule-set version applies.
- **POC e-file draft:** Internal XML shaped for this demonstration and checked
  against the repository's own test XSD. It is not a FinCEN submission file.

## Incomplete input and model use

The agent does **not** use an LLM or RAG. Required transaction and relevant
party fields are checked deterministically. Rows with missing or invalid required
information are marked `INCOMPLETE`, appear in `validationIssues`, and are
excluded from aggregation. The XML draft generator fails closed for the whole
input batch if any transaction is incomplete; it writes no XML in that case.
This batch-wide blocking policy is intentionally conservative for the POC.

For filing validation, use deterministic controls: required-field and
conditional-field rules, the official FinCEN XSD for the supported release,
cross-field/business rules, and reconciliation to source transactions. An LLM
or RAG may help explain a validation issue or suggest what a reviewer should
check, but must not decide that a missing value is acceptable, invent filing
data, or override validation. Any suggested correction should be verified from
authoritative source data and audited.

## Processing flow

1. **Load fixture data:** Read transactions, parties, accounts, account
   relationships, branches, and the configured rules.
2. **Select rules:** Parse each transaction's business date and select exactly
   one effective rule-set version. No matching rules means `INCOMPLETE`.
3. **Validate input:** Check required fields, formats, supported currency,
   referenced accounts/branches/parties, relevant party completeness, direction,
   and exemption status. Invalid rows are not aggregated.
4. **Classify:** Exclude unposted, validly exempt, and non-currency rows; classify
   eligible posted currency rows as cash-in or cash-out.
5. **Resolve applicable party:** Use the explicit on-behalf-of party when
   present; otherwise use the account's primary owner. This is a simplifying
   POC rule and must be approved/refined for a real bank's policy and facts.
6. **Aggregate:** Sum once per transaction by business date and applicable party.
   Cash-in/out remain separate. Accounts, channels, and branches do not form
   separate totals on their own. Joint owners are represented in deposit party
   roles by the prototype's relationship logic.
7. **Decide:** Compare each separate direction to the selected rule-set
   threshold. Create a candidate case when either is strictly greater.
8. **Create JSON/XML draft:** Candidate cases receive a synthetic case ID and
   contain Part I-style party-role data, Part II-style transaction totals and
   detail, branch context, and Part IV test placeholders.
9. **Validate draft:** Check the local POC XSD and additional cross-record and
   reconciliation rules. A passing result means `VALID_POC` only.
10. **Stop before filing:** There is no official FinCEN XSD validation,
    authorized approval, BSA E-Filing transport, acknowledgment handling, or
    BSA ID storage in this prototype.

## Validations currently implemented

### Transaction input validation

- Configured required transaction columns are present and nonblank.
- Transaction date and business date parse as ISO dates; transaction time parses
  as a time; transaction and currency amounts parse as nonnegative decimals.
- Account and branch IDs resolve to the loaded tables.
- Account primary owner, conductor, on-behalf-of party, and owner/joint-owner
  relationships resolve to party records where applicable.
- Relevant party records have configured common fields; individual records also
  require the configured individual fields.
- Currency matches the configured rule-set currency (USD in the POC).
- Direction is in the rule set's allowed cash directions.
- Exemption value is one of the configured values; an `INVALID` claim creates a
  review issue, while a `VALID` exemption is excluded from aggregation.
- A business date must match exactly one effective ruleset. Configuration
  startup checks reject duplicate versions, invalid/overlapping effective
  periods, nonpositive thresholds, unsupported threshold operators, and empty
  required configuration arrays.

### CTR screening and draft business validation

- Threshold comparison is strict `>` and cash-in/cash-out are independent.
- Non-currency, unposted, and validly exempt transactions are not included.
- Part II cash totals reconcile to the included transaction detail; transaction
  IDs are known and cannot be counted twice in the generated draft.
- A generated case must exceed the configured threshold in at least one
  direction and carry the ruleset version effective for its business date.
- Part I parties must exist, use an allowed prototype role, and have the POC's
  configured required identity/address values.
- Part III branch IDs must match the branches on included transactions; Part IV
  must be present.
- The document must conform to `schemas/ctr_poc.xsd`.

These are the validations present in code today—not a complete legal, FinCEN
form, or production control checklist. For example, official conditional field
requirements, identifier formats, valid business combinations, filing
institution configuration, uniqueness across real batches, and authorized
submission controls still need authoritative specification and implementation.

## Run

Use Python 3.10 or later. Install the project dependencies, then run these
commands from the `CTR_Agent` directory:

```powershell
python -m pip install -r requirements.txt
```

1. `python generate_fixture.py` regenerates the synthetic CSV files in `data/`.
2. `python ctr_agent.py` screens the data with `rules/ctr_rules.json` and prints a JSON result.
3. `python ctr_agent.py --rules rules/ctr_rules.json --output results.json` selects the rule configuration and writes the JSON result.
4. `python ctr_efile.py --rules rules/ctr_rules.json` writes `data/sample_efile_draft.xml` and
  `data/sample_efile_validation.json`.
5. `python -m pytest` runs the fixture, screening, and XML-draft tests.

The generated draft contains one synthetic CTR record for each of the 19
reportable scenarios in the fixture. The validation report should say
`VALID_POC`, with `officialFinCENSchemaValidated: false` and
`submissionReady: false`. See [sample_efile_draft.xml](data/sample_efile_draft.xml)
and [sample_efile_validation.json](data/sample_efile_validation.json).

## Sample screening result

Scenario 14 demonstrates multiple employees depositing cash for one company.
The generated [sample JSON](data/sample_result.json) has a case for applicable
party `P14C` on `2026-12-21`:

| Field | Sample value |
|---|---:|
| Rule-set version | `CTR-POC-1.0.0` |
| Cash-in total | $11,000 |
| Cash-out total | $0 |
| Included transactions | `T053`, `T054`, `T055`, `T056` |
| Conductor P14A role total | $6,000 |
| Conductor P14B role total | $5,000 |
| Company P14C on-behalf-of role total | $11,000 |
| Validation status | `PENDING` |
| Filing status | `NOT_SUBMITTED` |

The role totals describe overlapping roles. Do not add them to calculate the
cash transaction total: the report total remains $11,000, not $22,000. `PENDING`
means this prototype flagged a case; it does not mean official validation or
approval is complete.

Abbreviated JSON shape for that case:

```json
{
  "caseId": "CTR-20261221-0011",
  "businessDate": "2026-12-21",
  "ruleSetVersion": "CTR-POC-1.0.0",
  "applicablePartyId": "P14C",
  "ctrRequired": true,
  "triggerReasons": ["CASH_IN_THRESHOLD_EXCEEDED"],
  "totalCashIn": 11000,
  "totalCashOut": 0,
  "transactionIds": ["T053", "T054", "T055", "T056"],
  "validationStatus": "PENDING",
  "filingStatus": "NOT_SUBMITTED"
}
```

For the full fixture, the checked-in JSON summary reports 29 grouped decisions,
19 candidate cases, zero input validation issues, and zero incomplete input
records. The XML draft validation report reports `VALID_POC` against the
prototype-only XSD, with `officialFinCENSchemaValidated: false` and
`submissionReady: false`.

## Implemented screening rules

- Strict threshold: a cash-in total or cash-out total must independently be
  greater than $10,000 for the same business date and applicable party.
- Cash-in and cash-out are kept separately; they are never netted.
- Currency activity is counted once in report totals even when several party
  roles are associated with it.
- The applicable-party key is the explicit on-behalf-of party when provided;
  otherwise it is the account's primary owner. This allows aggregation across
  accounts, branches, and channels without grouping independent businesses
  merely because they share an owner.
- Cash deposits to joint accounts include joint owners in the party-role list.
- Non-currency activity is excluded. Rows with invalid required data or
  unresolved account/branch/party references are reported as validation issues
  and excluded from decisions. A valid exemption is excluded from aggregation.
- Required transaction and relevant party data must be complete before XML
  draft generation; any incomplete row blocks draft generation for the batch.
- Rule parameters are loaded from `rules/ctr_rules.json`. Each rule set has a
  unique version and non-overlapping effective-date range. Selection uses the
  transaction business date, and each decision/output carries the applied
  version. Missing effective rules fail closed as `INCOMPLETE`.

Rule updates must be reviewed, tested, assigned a new version, and given a
non-overlapping effective period. Do not edit a historical version after it has
been used; add a new set instead. The checked-in `CTR-POC` rules are test
configuration only and are not represented as compliance-approved production
rules. This prototype does not enforce production change approvals or provide
tamper-evident audit storage.

Party role values `2a`, `2b`, and `2c` in this prototype follow the provided
scenario mapping and are not a complete implementation of FinCEN form fields.
Operational interpretation and current reporting requirements must be verified
by qualified BSA/AML personnel against current official materials.

## Synthetic fixture

`data/` contains the transaction, party, account, relationship, branch,
expected-decision, and expected-party-role CSV files. All identities,
identifiers, accounts, and institution values are fabricated and marked as
test-only. The fixture is for software testing, not filing or production use.
Scenario details and assumptions are in `data/README.txt`.

| File | Purpose |
|---|---|
| `data/transactions.csv` | Synthetic transaction events and cash classification inputs |
| `data/parties.csv` | Synthetic individual/entity attributes used by input checks and XML draft |
| `data/accounts.csv`, `data/relationships.csv` | Account primary owner and party relationship fixtures |
| `data/branches.csv` | Synthetic branch and institution lookup |
| `data/expected_results.csv` | Expected reportability and scenario totals |
| `data/expected_party_transaction_roles.csv` | Expected party-role amount aid; role amounts may overlap |
| `rules/ctr_rules.json` | Versioned POC rule values and effective dates |
| `data/sample_result.json` | Latest screening summary and per-group decisions |
| `data/sample_efile_draft.xml` | Synthetic XML draft, explicitly not an official filing |
| `data/sample_efile_validation.json` | Local POC schema/business-validation report |

`rag-documents/` is an intake scaffold for official FinCEN references,
regulations, bank policies, and sanitized approved cases. It currently has no
documents and is not connected to a RAG index. See its README for provenance,
versioning, approval, privacy, and retrieval boundaries.

## Not production-ready

The prototype accepts USD only and uses the supplied party/account relationships
as authoritative. It does not resolve identity ambiguity, apply a complete
exemption program, implement the full official CTR form/data dictionary, or
validate against FinCEN's official XSD. The local schema is deliberately
project-specific and exists only to test serialization and our own draft
invariants. Filer/contact fields are synthetic placeholders. There is no durable
checkpointing or idempotency, user authorization, PII protection, or BSA
E-Filing connection. Do not send real customer data to this fixture or use its
output as a filing decision without an approved control framework and
compliance review. Before any official e-filing work, obtain the current official
FinCEN schema and specification and validate against the exact supported release.