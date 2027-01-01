# CTR Filing Operations UI

This is a separate Streamlit UI for the CTR workflow ledger. Alerts appear in a table first, across all business dates, with a global search and date filter. The table starts in Alert ID order. Every displayed column can be sorted ascending or descending from the table column headers. Click a row to open that alert on the same page and see the filing packet used for e-file generation: header identifiers, validations and acknowledgements, persons involved, financial institution and branch, transactions, and amount and type of transactions. Then change the filing step from the UI. The UI tracks filing work on the alert ID.

Filing steps for a CTR are Validation hold, In Process, Ready for QA, QA In Process, Ready for E-File, IRS, and ACK (older ledgers may still hold "CTR created", "Ready to e-file" or "FinCEN accepted"; the UI maps them). Moving to Ready for E-File stops if that alert still has party, account, relationship, branch, transaction, or FinCEN Item 2a/2b/2c/2d validations. Analyst and admin can use **Edit alert** to correct those fields, save, and recheck the alert.

The Validation errors tab checks the loaded party, account, relationship, branch, and transaction files. It also checks FinCEN CTR Item 2 persons involved in the transaction: 2a own behalf, 2b for another, 2c on whose behalf, and 2d common carrier. Each issue is listed in plain language, for example `Party P033 is missing TIN` or `FinCEN Item 2a party P033 is missing TIN`.

The ACK state is a local simulated acknowledgement. The UI does not connect to BSA E-Filing.

MVP coverage tabs show multi-TIN and conductor aggregation, exemptions, MIL, DOEP validation and filing, assignment, GetNext, QA sampling, amendments, audit, retention, purge, internal reporting, and a local automated filing queue.

The page requires login. Local demo accounts are stored in the ledger database (PostgreSQL or Oracle) with hashed passwords. In the bank, set `CTR_AUTH_MODE=ldap` and the LDAP values before starting Streamlit. Create RFI then searches the directory for Sender and To; on a laptop with LDAP off, the same boxes search the demo users and the party emails on the alert.

| Username | Password | Role | Access |
|---|---|---|---|
| `viewer` | `Viewer123!` | Viewer | View the CTR alert and filing status |
| `analyst` | `Analyst123!` | Analyst | Review validations, edit an alert to correct them, and move an alert to Ready for E-File |
| `filer` | `Filer123!` | Filer | Generate the alert e-file and record the acknowledgement |
| `admin` | `Admin123!` | Admin | Edit alerts, change every filing step, and open the user directory |

Use **Log out** to end the session.

## Run

To load alerts for 2026-12-21 through 2026-12-24:

```powershell
py -3.14 -m ctr_a2a.orchestrator --batch-id CTR-UI-MULTIDATE --data data/ui_multidate
```

From the project root, after a workflow has written the ledger. Set the same database variables in the UI terminal.

PostgreSQL (default):

```powershell
py -3.14 -m streamlit run ctr_ui/app.py
```

Oracle:

```powershell
$env:CTR_DB_BACKEND = "oracle"
$env:CTR_ORACLE_DSN = "localhost:1521/FREEPDB1"
$env:CTR_ORACLE_USER = "ctr_app"
$env:CTR_ORACLE_PASSWORD = "<app-password>"
$env:CTR_ORACLE_CLIENT_LIB = "$env:LOCALAPPDATA\Oracle\instantclient_23_26"
$env:CTR_DB_SCHEMA = "CTR"
$env:CTR_DB_AUTO_DDL = "false"
$env:CTR_ORACLE_POOL_MAX = "2"
py -3.14 -m streamlit run ctr_ui/app.py
```

Python 3.13 also works: use `py -3.13` in the same commands.

## Operations views added for the MVP

Operations: Reconciliation (pass/fail checks per batch) and Performance (measured stage timings and the latest benchmark). Compliance: Traceability (rule to source document, with verified SHA-256). Analyst, filer and admin can open Reconciliation and Performance; every role can open Traceability.
