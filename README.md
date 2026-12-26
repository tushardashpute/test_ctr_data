# CTR eligibility screening prototype

This is a deterministic Python prototype for screening synthetic transaction
data. It uses no LLM to decide eligibility. It does **not** create an official
FinCEN Form 112 or submit filings/process acknowledgments. It can generate an
internal synthetic XML draft and validate it against the project's own POC XSD
and screening business rules; this is **not** validation against FinCEN's
official XML schema.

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

## Run

From this directory:

1. `python generate_fixture.py` regenerates the synthetic CSV files in `data/`.
2. `python ctr_agent.py` screens the data and prints a JSON result.
3. `python ctr_agent.py --output results.json` also writes the JSON result.
4. `python ctr_efile.py` writes `data/sample_efile_draft.xml` and
  `data/sample_efile_validation.json`.
5. `python -m pytest` runs the fixture, screening, and XML-draft tests.

The generated draft contains one synthetic CTR record for each of the 19
reportable scenarios in the fixture. The validation report should say
`VALID_POC`, with `officialFinCENSchemaValidated: false` and
`submissionReady: false`. See [sample_efile_draft.xml](data/sample_efile_draft.xml)
and [sample_efile_validation.json](data/sample_efile_validation.json).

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