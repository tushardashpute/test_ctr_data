# CTR eligibility screening prototype

This is a deterministic Python prototype for screening synthetic transaction
data. It uses no LLM to decide eligibility. It does **not** create an official
FinCEN Form 112, generate or validate FinCEN XML, submit filings, process
acknowledgments, or persist a production workflow state.

## Run

From this directory:

1. `python generate_fixture.py` regenerates the synthetic CSV files in `data/`.
2. `python ctr_agent.py` screens the data and prints a JSON result.
3. `python ctr_agent.py --output results.json` also writes the JSON result.
4. `python -m pytest` runs the fixture and rule tests (requires pytest).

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
exemption program, implement the full CTR form/data dictionary, use the current
official XSD, provide durable checkpointing or idempotency, authorize users,
secure PII, or communicate with BSA E-Filing. Do not send real customer data to
this fixture or use its output as a filing decision without an approved control
framework and compliance review.