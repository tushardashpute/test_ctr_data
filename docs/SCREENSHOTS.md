# CTR Filing Operations UI: screenshots

Captured from the local Streamlit app (`streamlit run ctr_ui/app.py`) against synthetic data only, on 2026-12-31. No customer data,
credentials or real FinCEN endpoints are involved. The FinCEN acknowledgements shown are local simulations.
Regenerate them with `python tools/capture_screenshots.py` while the UI is running (needs `playwright` and Google Chrome).

The UI currently exposes one page, **Alerts**. The Reconciliation, Performance, Missed CTRs, Work queue, Audit and Users screens were taken
out of the UI in the alert work-item redesign (`tests/test_ui_shell.py::test_alert_page_keeps_alerts_and_hides_other_sections`), so their
old screenshots were removed. Their code is still in `ctr_ui/mvp_views.py`.

## Sign in
The demo accounts are collapsed by default, so the login page shows no passwords.

![Login](screenshots/01-login.png)

## Alerts queue
Global search across CTR, MIL and DOEP, a view selector, business-date and filing-status filters, sortable columns, and paging
(100 to 50,000 per page) with Previous / Next above the table.

![Alert queue](screenshots/02-alert-queue.png)

## Search
The global search reads the alert search index that is filled when each alert is created.

![Search and paging](screenshots/09-search-and-paging.png)

## Alert work item
Click an Item ID to open the work item: notes, attachments and RFI at the top, then the filing step, validations and the person,
institution and transaction tabs.

![Work item](screenshots/03-work-item.png)

## Regulation references (advisory)
"Why this CTR?" shows the regulation passages, with citations, that explain the rules behind the alert. Retrieval only: the rules engine decided.

![Regulation references](screenshots/11-regulation-references.png)
