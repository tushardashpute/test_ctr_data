# CTR Filing Operations UI: screenshots

Captured from the local Streamlit app (`streamlit run ctr_ui/app.py`) against
synthetic data only. No customer data, credentials or real FinCEN endpoints are
involved. The FinCEN acknowledgements shown are local simulations.

## Sign in
The demo accounts are collapsed by default, so the login page shows no passwords.

![Login](screenshots/01-login.png)

## Alert queue
Colored, clickable status tiles (counts ignore the status filter so they stay
stable while you click), a selectable queue sorted with validation holds first,
and grouped navigation: Operations, Compliance and Admin.

![Alert queue](screenshots/02-alert-queue.png)

## Alert detail and filing steps
The five-step filing progress with the current step outlined, and the actions
the signed-in role is allowed to take.

![Alert detail with filing stepper](screenshots/03-alert-stepper.png)

## Person card
Values used to build the e-file. A blank required value shows as a red
**Missing** instead of an empty box.

![Person card](screenshots/04-person-card.png)

## Edit alert
Grouped into People, Accounts, Branches, Transactions and Relationships.
Required fields are marked `*`, blank required fields read
`⚠ … (missing)`, and only the records that need work are expanded.

![Edit form](screenshots/05-edit-form.png)

## Reconciliation
Read-only pass/fail checks for one batch: every transaction has an outcome,
aggregations and candidates match, totals agree, the threshold decision is
re-tested, and acknowledgements are consistent.

![Reconciliation](screenshots/06-reconciliation.png)

## Performance
Measured stage timings, A2A overhead derived as round trip minus agent
processing, and the latest benchmark.

![Performance](screenshots/07-performance.png)

## Traceability
Each rule linked to its source document, with SHA-256 verified document hashes.
Rules whose source document has not been provided are shown as unverifiable.

![Traceability](screenshots/08-traceability.png)

## Paging and search
Page size up to 50,000 CTRs, Previous / Next and the page number above the
table, and a full-text search box (ID, party, date, amount, transaction) backed
by the search index that is written when each alert is created. The queue also
has a **Validation errors** count next to the missing fields.

![Search and paging](screenshots/09-search-and-paging.png)

## Missed CTRs
Compliance tab. Lists business days where a party's cash was over $10,000 but
no CTR alert exists, with the reason. The current synthetic ledger has none, so
this is the empty state.

![Missed CTRs](screenshots/10-missed-ctrs.png)
