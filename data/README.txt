Synthetic CTR screening fixture
===============================

All records are fabricated, use test-only identifiers, and are not filing data.
Regenerate all CSV tables from the parent directory with:

    python generate_fixture.py

The fixture has 100 transactions: four records for each of the 25 scenarios
described in the project README. Expected decisions use a strict $10,000
threshold, separate cash-in and cash-out totals, the supplied business date,
and the explicit on-behalf-of party or account primary owner as the applicable
party. The independent-business scenarios intentionally demonstrate that a
common owner alone does not combine legal entities.

`expected_results.csv` records the expected reportable decision and total
scenario currency amounts. `expected_party_transaction_roles.csv` is a compact
role expectation aid; role totals may overlap and must never be used as report
totals. The synthetic rows do not implement every conditional field or business
rule in the official CTR form, and are not suitable for submission.