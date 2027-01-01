# CTR eligibility screening prototype

This is a deterministic Python prototype for screening synthetic transaction
data. It uses no LLM to decide eligibility. E-file generation now follows the
official FinCEN CTR XML Schema User Guide and `EFL_CTRXBatchSchema.xsd`.
Acknowledgement simulation follows the official CTR XML acknowledgement format
and `EFL_BatchAcknowledgementSchema.xsd`. Files are **not** submitted to BSA
E-Filing. RAG over the official FinCEN PDFs is advisory for review and citation
only.

> **Running in a bank or another locked-down environment?** Read [Step 8](#step-8---running-in-a-bank-with-the-fewest-permissions) first: it lists the exact permissions each person, account and network path needs.

## Start here: deploy and run it from zero

Follow the steps in order. Nothing is assumed. Everything here uses **synthetic data only**; nothing is sent to FinCEN.

**What you will end up with:** a database holding the results, six small agent programs that find the CTRs (cash over
$10,000 per person per day), official FinCEN XML files that pass the FinCEN schema check, a simulated acknowledgement,
and a web screen (the UI) to look at it all.

### What to set before you run

Set the values for the place you are running. Do this before the batch and before the UI. A laptop demo and a bank server do not use the same settings.

#### Laptop / local demo

Finish Step 2 first so the database is running. For PostgreSQL option A, no extra variables are required. For Oracle option B, set the Oracle variables in that step. LDAP and Graph can stay unset on a laptop.

| Setting | Local value | Why |
|---|---|---|
| Database | Step 2A PostgreSQL, or Step 2B Oracle | Where alerts, notes, attachments, and RFI are stored |
| `CTR_AUTH_MODE` | `local` (the default) | Sign in with the demo accounts |
| `CTR_UI_SEED_DEMO_USERS` | `true` | Creates `viewer`, `analyst`, `filer`, and `admin` |
| LDAP | leave unset | Create RFI still searches the demo users and the party emails on the alert |
| Microsoft Graph | leave unset | Create RFI stores the message on the alert and does not send email |

Open http://localhost:8501 and sign in as `admin` / `Admin123!`.

#### Bank / UAT / production

Set these **before** you start the UI or the daily process. Copy a template, fill in the placeholders, and pass the file to both commands:

```powershell
# Windows
Copy-Item config\env\uat.env.example config\env\uat.env
# edit config\env\uat.env
$env:CTR_ENV_FILE = "config\env\uat.env"
.venv\Scripts\python -m ctr_a2a.orchestrator --env-file config\env\uat.env --batch-id MY-BATCH --data data/ui_multidate --simulate-approval
.venv\Scripts\streamlit run ctr_ui/app.py -- --env-file config\env\uat.env
```

```bash
# macOS/Linux
cp config/env/uat.env.example config/env/uat.env
chmod 600 config/env/uat.env
# edit config/env/uat.env
.venv/bin/python -m ctr_a2a.orchestrator --env-file config/env/uat.env --batch-id MY-BATCH --data data/ui_multidate --simulate-approval
.venv/bin/streamlit run ctr_ui/app.py -- --env-file config/env/uat.env
```

Use `config/env/prod.env.example` for production. The full variable list is in [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

| What | Set this | What happens if it is missing |
|---|---|---|
| Database | `CTR_DB_BACKEND`, the connection values, `CTR_DB_SCHEMA`, `CTR_DB_AUTO_DDL=false` | The UI cannot open the ledger |
| Ledger tables | Schema owner re-runs `deploy/ddl/<postgres\|oracle>/01_ledger.sql` after this code change | Create RFI can fail because `ALERT_RFI_MESSAGE` is missing `rfi_name`, `cc_address`, `bcc_address`, `template_name`, or `attach_pdf` |
| Demo accounts | `CTR_UI_SEED_DEMO_USERS=false` | The bank UI would still create the synthetic demo logins |
| Login | `CTR_AUTH_MODE=ldap` | The UI keeps using local demo passwords |
| LDAP connection | `CTR_LDAP_URL` **or** `LDAP_HOST` + `LDAP_PORT` + `USE_SSL` | LDAP login and directory search cannot connect |
| LDAP search | `CTR_LDAP_BASE_DN` or `SEARCH_BASE`; bind account `CTR_LDAP_BIND_DN` / `CTR_LDAP_BIND_PASSWORD` or `BIND_USER` / `BIND_PASSWORD` | The app cannot find the user or search Sender / To |
| LDAP roles | `CTR_LDAP_ADMIN_GROUP`, `CTR_LDAP_ANALYST_GROUP`, `CTR_LDAP_FILER_GROUP`, `CTR_LDAP_VIEWER_GROUP` | A signed-in user with no mapped CTR group cannot enter |
| Optional LDAP | `USER_SUBTREE`, `ROLE_BASE`, `ROLE_SUBTREE`, `CA_FILE`, `TIMEOUT_SECONDS` | Defaults are subtree search, 10-second timeout, and the normal CA store |
| Graph send | `CTR_GRAPH_TENANT_ID`, `CTR_GRAPH_CLIENT_ID`, `CTR_GRAPH_CLIENT_SECRET` | Create RFI still saves the row, and no email is sent |
| Graph QA, if the bank uses it | `CTR_GRAPH_ENDPOINT=https://graph.microsoft.us/v1.0`, `CTR_GRAPH_AUTHORITY`, timeout `30`, proxy host/port or `none` | The app uses the commercial Graph defaults |
| Graph sender | Leave `CTR_GRAPH_SENDER_MODE=user` so Graph sends as the Sender chosen on Create RFI. Set `rfi_mailbox` and `CTR_GRAPH_RFI_MAILBOX` only if every RFI must come from one shared mailbox | Shared mailbox is missing while sender mode is `rfi_mailbox`, or Create RFI has no usable Sender mailbox |

The Graph app registration needs application permission `Mail.Send` for the sending mailbox. Fill the client id and client secret at application time. Never commit them.

Network needed in the bank: outbound to the database, the LDAP port, and Microsoft Graph. Nothing is sent to FinCEN.

### Step 0 - What to install

| You need | Check it with | Note |
|---|---|---|
| Git | `git --version` | |
| Python 3.13 or 3.14 | Windows: `py -3.14 --version` · macOS/Linux: `python3.14 --version` | Install 3.14 from python.org if that command fails. 3.13 still works. |
| Docker (only to run a database on your own machine) | `docker --version` | Not needed if the bank gives you a database |
| Oracle Instant Client (only if you use Oracle) | Windows: `Test-Path $env:CTR_ORACLE_CLIENT_LIB` | Thick mode. Point at the Instant Client directory; see Step 2B |

### Step 1 - Get the code and install Python packages

Windows (PowerShell):

```powershell
git clone https://github.com/tushardashpute/test_ctr_data.git
cd test_ctr_data
git checkout mvp-improvements          # until it is merged into main
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

macOS/Linux:

```bash
git clone https://github.com/tushardashpute/test_ctr_data.git
cd test_ctr_data
git checkout mvp-improvements          # until it is merged into main
python3.14 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

If only Python 3.13 is installed, use `py -3.13` or `python3.13` in the same commands. All later commands are run from the `test_ctr_data` folder.

### Step 2 - Choose your database (pick ONE: A, B or C)

The application stores its results in **PostgreSQL** (default) or **Oracle**. The database settings are environment variables.
**Recommended: one env file per environment** (dev, uat, prod) that you pass to the main job; the app (and the six agents it starts) read the settings from it:

```bash
cp config/env/uat.env.example config/env/uat.env     # real *.env files are git-ignored; only *.env.example is committed
chmod 600 config/env/uat.env                          # it holds a password; the app refuses a file other users can read
# edit config/env/uat.env and fill in the <placeholders>
.venv/bin/python -m ctr_a2a.orchestrator --env-file config/env/uat.env --batch-id MY-BATCH --data data/ui_multidate --simulate-approval
.venv/bin/streamlit run ctr_ui/app.py -- --env-file config/env/uat.env
.venv/bin/python ctr_source.py --env-file config/env/uat.env --extract data/extract
```

`CTR_ENV_FILE=config/env/uat.env` works instead of `--env-file`. A variable already set in the real environment (secret manager, CI, Kubernetes
secret) **wins** over the file. Values are never printed. Windows (PowerShell): `$env:CTR_ENV_FILE = "config\env\uat.env"` then run the same commands.
Use `config/env/dev.env.example` for a local PostgreSQL and `prod.env.example` as the bank template.

The `export NAME=value` blocks below do the same thing without a file (PowerShell: `$env:NAME = "value"`); do that in every new terminal, including the one that starts the UI.

#### A. PostgreSQL on your machine (easiest)

```bash
docker compose -f deploy/docker-compose.postgres.yml up -d
docker compose -f deploy/docker-compose.postgres.yml ps      # wait until it says "healthy"
```

No environment variable is needed. Go to Step 3.

#### B. Oracle on your machine (Oracle AI Database Free in Docker)

The scripts live in `deploy/ddl/oracle/`. Each file lists the users or tables it creates. Run them in this order:

| Order | File | Who runs it | What has to be created |
|---|---|---|---|
| 1 | `00_create_users_and_grants.sql` | SYSTEM (DBA) | users/schemas `CTR` (table owner) and `CTR_APP` (application login) |
| 2 | `01_ledger.sql` | `CTR` | ledger tables listed at the top of that file (`CTR_ALERT`, `UI_USER`, `ALERT_NOTE`, `ALERT_ATTACHMENT`, ...) |
| 3 | `02_search_index.sql` | `CTR` | `CTR_SEARCH_INDEX` |
| 4 | `03_grants.sql` | `CTR` | DML grants on those tables to `CTR_APP` |
| optional | `04_vector_store.sql` | `CTR` | `FINCEN_DOCUMENT_VECTORS` (Oracle 23ai or later) |
| optional | `09` / `10` / `11` | SYSTEM | `CORE` and `REFERENCE` source schemas and tables (Step 6) |

Skip `00` if `CTR` and `CTR_APP` already exist. Re-run `01`/`02` after code changes: tables use `CREATE TABLE IF NOT EXISTS`, and `CREATE OR REPLACE` refreshes the helper that adds any missing columns.

The Python app connects in **thick mode** and needs Oracle Instant Client on this PC. The `sqlplus` commands below still run **inside** the Docker container.

Install Instant Client Basic 23.26 (or later) from Oracle, unzip it, and point `CTR_ORACLE_CLIENT_LIB` at that Instant Client directory. Windows also needs the Visual C++ Redistributable.

Windows:

```powershell
# after unzipping Instant Client Basic, for example:
$env:CTR_ORACLE_CLIENT_LIB = "$env:LOCALAPPDATA\Oracle\instantclient_23_26"
Test-Path $env:CTR_ORACLE_CLIENT_LIB     # must be True
```

macOS/Linux:

```bash
export CTR_ORACLE_CLIENT_LIB="$HOME/oracle/instantclient_23_26"
test -d "$CTR_ORACLE_CLIENT_LIB"
```

1. Start the database (the first start takes several minutes). If `oracle-vector-db` is already `healthy`, skip to step 2.
   `ORACLE_PWD` is stored in the Docker volume on first start. If the container already exists, reuse that same password.

Windows:

```powershell
$env:ORACLE_PWD = "choose-a-throwaway-password"
docker compose -f deploy/docker-compose.oracle.yml up -d
docker compose -f deploy/docker-compose.oracle.yml ps        # wait until "healthy"
```

macOS/Linux:

```bash
export ORACLE_PWD='choose-a-throwaway-password'
docker compose -f deploy/docker-compose.oracle.yml up -d
docker compose -f deploy/docker-compose.oracle.yml ps        # wait until "healthy"
```

2. Create the users, tables, search index, and grants.

Windows:

```powershell
$env:OWNER_PWD = "choose-owner-password"
$env:APP_PWD = "choose-app-password"
# 2a. as SYSTEM: creates CTR and CTR_APP
$sql = (Get-Content deploy/ddl/oracle/00_create_users_and_grants.sql -Raw).Replace("<owner-password>", $env:OWNER_PWD).Replace("<app-password>", $env:APP_PWD)
$sql | docker exec -i oracle-vector-db sqlplus -s "system/$($env:ORACLE_PWD)@localhost:1521/FREEPDB1"
# 2b. as CTR: ledger tables, search index, grants to CTR_APP
Get-Content deploy/ddl/oracle/01_ledger.sql, deploy/ddl/oracle/02_search_index.sql, deploy/ddl/oracle/03_grants.sql |
  docker exec -i oracle-vector-db sqlplus -s "ctr/$($env:OWNER_PWD)@localhost:1521/FREEPDB1"
# optional: regulation vectors
Get-Content deploy/ddl/oracle/04_vector_store.sql |
  docker exec -i oracle-vector-db sqlplus -s "ctr/$($env:OWNER_PWD)@localhost:1521/FREEPDB1"
```

macOS/Linux:

```bash
export OWNER_PWD='choose-owner-password'; export APP_PWD='choose-app-password'
# 2a. as SYSTEM: creates CTR and CTR_APP
sed "s/<owner-password>/${OWNER_PWD}/; s/<app-password>/${APP_PWD}/" deploy/ddl/oracle/00_create_users_and_grants.sql \
  | docker exec -i oracle-vector-db sqlplus -s "system/${ORACLE_PWD}@localhost:1521/FREEPDB1"
# 2b. as CTR: ledger tables, search index, grants to CTR_APP
cat deploy/ddl/oracle/01_ledger.sql deploy/ddl/oracle/02_search_index.sql deploy/ddl/oracle/03_grants.sql \
  | docker exec -i oracle-vector-db sqlplus -s "ctr/${OWNER_PWD}@localhost:1521/FREEPDB1"
# optional: regulation vectors
docker exec -i oracle-vector-db sqlplus -s "ctr/${OWNER_PWD}@localhost:1521/FREEPDB1" < deploy/ddl/oracle/04_vector_store.sql
```

3. Confirm the objects exist (as SYSTEM). Connect to `FREEPDB1`, not the container root database.

Windows:

```powershell
@"
SELECT username FROM dba_users WHERE username IN ('CTR','CTR_APP');
SELECT table_name FROM all_tables WHERE owner = 'CTR' ORDER BY 1;
SELECT COUNT(*) AS grants_to_ctr_app FROM dba_tab_privs WHERE grantee = 'CTR_APP' AND owner = 'CTR';
"@ | docker exec -i oracle-vector-db sqlplus -s "system/$($env:ORACLE_PWD)@localhost:1521/FREEPDB1"
```

macOS/Linux:

```bash
docker exec -i oracle-vector-db sqlplus -s "system/${ORACLE_PWD}@localhost:1521/FREEPDB1" <<'SQL'
SELECT username FROM dba_users WHERE username IN ('CTR','CTR_APP');
SELECT table_name FROM all_tables WHERE owner = 'CTR' ORDER BY 1;
SELECT COUNT(*) AS grants_to_ctr_app FROM dba_tab_privs WHERE grantee = 'CTR_APP' AND owner = 'CTR';
SQL
```

You must see users `CTR` and `CTR_APP`, the 60 ledger tables named in `01_ledger.sql`, plus `CTR_SEARCH_INDEX` from `02_search_index.sql`. `grants_to_ctr_app` must be 244 (`SELECT`/`INSERT`/`UPDATE`/`DELETE` on those 61 tables). `CORE` / `REFERENCE` and `FINCEN_DOCUMENT_VECTORS` are optional and are not created by steps 00-03.

4. **Set the Oracle environment variables** (in every terminal that will run the batch or the UI). Use `CTR_APP`, not SYSTEM.
   After login, `CTR_APP` starts in its own empty schema. `CTR_DB_SCHEMA=CTR` is required so the app reads the ledger tables.

Windows:

```powershell
$env:CTR_DB_BACKEND = "oracle"
$env:CTR_ORACLE_DSN = "localhost:1521/FREEPDB1"
$env:CTR_ORACLE_USER = "ctr_app"
$env:CTR_ORACLE_PASSWORD = $env:APP_PWD
$env:CTR_ORACLE_CLIENT_LIB = "$env:LOCALAPPDATA\Oracle\instantclient_23_26"
$env:CTR_DB_SCHEMA = "CTR"
$env:CTR_DB_AUTO_DDL = "false"
$env:CTR_ORACLE_POOL_MAX = "2"
$env:CTR_UI_SEED_DEMO_USERS = "true"
```

macOS/Linux:

```bash
export CTR_DB_BACKEND=oracle
export CTR_ORACLE_DSN=localhost:1521/FREEPDB1        # host:port/service_name of your Oracle
export CTR_ORACLE_USER=ctr_app                       # the application user (not SYSTEM)
export CTR_ORACLE_PASSWORD="${APP_PWD}"
export CTR_ORACLE_CLIENT_LIB="$HOME/oracle/instantclient_23_26"   # Instant Client folder
export CTR_DB_SCHEMA=CTR                             # the schema that owns the tables
export CTR_DB_AUTO_DDL=false                         # the tables already exist; the app must not create them
export CTR_ORACLE_POOL_MAX=2                         # Oracle Free session limit
export CTR_UI_SEED_DEMO_USERS=true                   # local demo logins only
```

#### C. A bank database that already exists (PostgreSQL or Oracle)

1. Ask the DBA to run the scripts in `deploy/ddl/postgres/` or `deploy/ddl/oracle/` (the `README` in that folder says which file is for whom),
   or to point you at an existing schema that already holds the tables.
2. Set the variables of the database you use (full list in [docs/CONFIGURATION.md](docs/CONFIGURATION.md)):

| Variable | PostgreSQL | Oracle |
|---|---|---|
| `CTR_DB_BACKEND` | `postgres` | `oracle` |
| Connection | `CTR_DATABASE_URL=postgresql://user:password@host:5432/dbname` | `CTR_ORACLE_DSN=host:1521/service` + `CTR_ORACLE_USER` + `CTR_ORACLE_PASSWORD` + `CTR_ORACLE_CLIENT_LIB` (Instant Client, thick mode) |
| `CTR_DB_SCHEMA` | the existing schema | the existing schema (owner) |
| `CTR_DB_AUTO_DDL` | `false` (tables were created by the scripts) | `false` |
| `CTR_UI_SEED_DEMO_USERS` | `false` in the bank | `false` in the bank |
| `CTR_AUTH_MODE` | `ldap` in the bank | `ldap` in the bank |
| LDAP | `CTR_LDAP_URL` or `LDAP_HOST`/`LDAP_PORT`/`USE_SSL`, search base, bind account, CTR group DNs | same; Create RFI Sender and To search this directory. See [What to set before you run](#what-to-set-before-you-run) |
| Graph RFI | `CTR_GRAPH_TENANT_ID`, `CTR_GRAPH_CLIENT_ID`, `CTR_GRAPH_CLIENT_SECRET` | same, plus optional authority, endpoint, proxy, and RFI mailbox; default sender is the mailbox chosen on Create RFI |

### Step 3 - Check the setup

Windows:

```powershell
.venv\Scripts\python -m pytest -q
```

macOS/Linux:

```bash
.venv/bin/python -m pytest -q
```

Expected: everything passes (one test is skipped: it needs Oracle with vectors). The tests create temporary tables, so run them
only against a throwaway database: option A, or Oracle with a development user that may create tables. **Do not run them against a bank
database, and skip this step for option B/C** (the application user there deliberately cannot create tables). If something fails, see
"If something goes wrong" below.

### Step 4 - Run the CTR detection on the sample data

Keep the database variables from Step 2 set in this terminal. For Oracle that means `CTR_DB_BACKEND=oracle` and the other `CTR_ORACLE_*` values.

Windows:

```powershell
.venv\Scripts\python -m ctr_a2a.orchestrator --batch-id CTR-UI-MULTIDATE --data data/ui_multidate --simulate-approval
```

macOS/Linux:

```bash
.venv/bin/python -m ctr_a2a.orchestrator --batch-id CTR-UI-MULTIDATE --data data/ui_multidate --simulate-approval
```

This starts the six agents, finds the CTRs, creates the alerts, builds the FinCEN XML, checks it against the official XSD, and
simulates the FinCEN acknowledgement. It prints a JSON summary at the end. A batch status of `COMPLETED_WITH_ERRORS` is normal
for the sample data: it deliberately contains bad records so you can see the validation messages.

### Step 5 - Look at the result in the UI

Keep the same database variables set in the UI terminal. In the bank, also keep the LDAP and Graph values from [What to set before you run](#what-to-set-before-you-run). If you use an env file, start Streamlit with `-- --env-file`.

Windows:

```powershell
.venv\Scripts\streamlit run ctr_ui/app.py
```

macOS/Linux:

```bash
.venv/bin/streamlit run ctr_ui/app.py
```

Open http://localhost:8501.

- Local demo: sign in as `admin` / `Admin123!`. Other demo accounts are on the login page.
- Bank LDAP: sign in with the directory username and password. The role comes from the CTR LDAP groups.

#### UI flow after login

1. The queue lists CTR, MIL, and DOEP alerts for every loaded date. Filter by view, business date, and filing status, or search by alert id.
2. Click an Item ID. Notes, attachments, and RFI open at the top of that alert. There is no separate case id.
3. Use the inner tabs:
   - **Notes:** View Notes / Add Note
   - **Attachments:** View Attachments / Add Attachments. Save more than one file. Delete one or more selected files.
   - **RFI:** View RFI / Create RFI
4. Analyst and admin can edit the alert to correct validations, then change the filing step.

#### Create RFI flow

On **Create RFI**:

1. Choose a template, or leave **Blank Template**.
2. Enter the RFI name.
3. **Sender** starts as the signed-in user's mailbox. Type a name or email, wait for **Sender matches**, then select the person. The chosen mailbox becomes From.
4. **To** starts with a party email when the alert has one. Type a name or email, wait for **To matches**, then select the person. You can also type a full address, or use **Use party emails**.
5. Optional: Cc, Bcc, subject, message, attachments, and **Attach work item data as PDF**.
6. Click **Send**. Click **Cancel** to leave the form.

Local demo search uses the synthetic users (`analyst`, `filer`, `admin`, `viewer` at `synthetic.test`) and the party emails on that alert. Bank search uses LDAP with the same Sender and To boxes.

If Graph is not configured, Send stores the RFI on the alert and **View RFI** shows it. If the three Graph app settings are set, Send also emails the message. Graph is not a live BSA filing path.

#### View RFI flow

**View RFI** lists the stored messages newest first, including RFI name, From, To, Cc, subject, and status. Incoming replies stay in the incoming RFI table on the same tab.

### Step 6 - Use the bank's own source tables instead of the sample CSV files (optional)

The input can come from the bank's `CORE` / `REFERENCE` tables (`CORE.PARTY`, `CORE.ACCOUNT`, `CORE.BRANCH`, `CORE.PARTY_ADDRESS`,
`CORE.PARTY_ACCOUNT_RELATIONS`, `CORE.TRANSACTIONS`, `REFERENCE.TRANSACTION_TYPE`, ...). ETL loads those tables. The daily CTR
process then reads them, detects, aggregates, consolidates and distributes alerts. Their column lists and the scripts are in
[docs/SOURCE_TABLES.md](docs/SOURCE_TABLES.md). In short:

```bash
# bank: ETL tables already exist. Skip 09 and 10. Grant SELECT only:
#   deploy/ddl/<postgres|oracle>/11_source_grants.sql
# local lab only, if CORE/REFERENCE do not exist yet:
#   deploy/ddl/<postgres|oracle>/09_source_schemas_dba.sql, 10_source_tables.sql, 11_source_grants.sql
# every business day: read the ETL tables and run detection, aggregation, consolidation and alert distribution
# Windows: .venv\Scripts\python    macOS/Linux: .venv/bin/python
.venv/bin/python -m ctr_daily --batch-id BANK-2026-12-21 --business-date 2026-12-21
# extract only: python ctr_source.py --extract data/extract --business-date 2026-12-21
```

Windows daily process:

```powershell
.venv\Scripts\python -m ctr_daily --batch-id BANK-2026-12-21 --business-date 2026-12-21
```

These scripts create:

- `09_source_schemas_dba.sql`: Oracle users/schemas `CORE` and `REFERENCE`
- `10_source_tables.sql`: `CORE.PARTY`, `CORE.PARTY_ACCOUNT_RELATIONS`, `CORE.PARTY_ADDRESS`, `CORE.ACCOUNT`, `CORE.BRANCH`, `CORE.TRANSACTIONS`, `REFERENCE.TRANSACTION_TYPE`, `REFERENCE.TRANSACTION_TYPE_MAPPING`
- `11_source_grants.sql`: `SELECT` on those tables for `CTR_APP`

Creating the source tables on **Oracle** (as the DBA; replace the two schema passwords first):

Windows:

```powershell
foreach ($f in @("09_source_schemas_dba", "10_source_tables", "11_source_grants")) {
  $sql = (Get-Content "deploy/ddl/oracle/$f.sql" -Raw).Replace("<core-password>", "choose-core-password").Replace("<reference-password>", "choose-reference-password")
  $sql | docker exec -i oracle-vector-db sqlplus -s "system/$($env:ORACLE_PWD)@localhost:1521/FREEPDB1"
}
```

macOS/Linux:

```bash
for f in 09_source_schemas_dba 10_source_tables 11_source_grants; do
  sed "s/<core-password>/choose-core-password/; s/<reference-password>/choose-reference-password/" deploy/ddl/oracle/$f.sql \
    | docker exec -i oracle-vector-db sqlplus -s "system/${ORACLE_PWD}@localhost:1521/FREEPDB1"
done
```

On PostgreSQL run the same three files with `psql -f`. The application login only gets read access to them.

For a trial on your own machine only, you can fill the source tables with the synthetic data first (this needs a login that may write to them, for example `CTR_ORACLE_USER=system`; the normal application login cannot):
`.venv/bin/python ctr_source.py --load-demo data/ui_multidate`.

### Step 7 - Optional: the React front end and the Java XML engine

```bash
# React UI + API on http://localhost:8000 (Node 20+ needed for the build)
cd ctr_web && npm install && npm run build && cd ..
export CTR_API_SECRET='choose-a-long-random-string'
CTR_ENV_FILE=config/env/uat.env .venv/bin/python -m uvicorn ctr_api.main:app --port 8000   # uvicorn has its own --env-file option, so use CTR_ENV_FILE here

# Java renders the XML by default when a JDK 17+ is installed (compiled automatically on first use, or run ./java-xml/build.sh).
# Without a JDK the app falls back to Python with a warning. Force one with CTR_XML_ENGINE=python or =java (java fails if no JDK).
CTR_XML_ENGINE=java .venv/bin/python -m ctr_a2a.orchestrator --env-file config/env/uat.env --batch-id MY-BATCH --data data/ui_multidate --simulate-approval
```

Decisions: both UIs (Streamlit and React) stay as supported options, and Java is the default XML engine (Python is the automatic fallback). Details: [docs/TEAM_GUIDE.md](docs/TEAM_GUIDE.md) sections 7b and 7c.

### Step 8 - Running in a bank with the fewest permissions

Everything above works on a laptop. In a bank you normally cannot be admin, cannot run Docker, and cannot reach the internet. This is what the app really needs, and nothing more.

**Who does what (nobody needs more than their row):**

| Who | Needs | Does NOT need |
|---|---|---|
| Run user (a normal service account, never root/Administrator) | Read the code folder; write only `data/runtime`, `logs`, `reports`; read its own env file (`chmod 600`); for Oracle, read Instant Client and set `CTR_ORACLE_CLIENT_LIB` | sudo, Docker, admin rights, write access to the code |
| Database account used by the app (`ctr_app`) | `CREATE SESSION` (Oracle) / `LOGIN` + `USAGE` on the schema (PostgreSQL), and `SELECT, INSERT, UPDATE, DELETE` on the ledger tables | `CREATE TABLE`, `DROP`, `DBA`, any rights on other schemas. Tables are made once by a DBA with `deploy/ddl/` |
| Source tables (`CORE.*`, `REFERENCE.*`) | `SELECT` only, through `11_source_grants.sql` | INSERT/UPDATE/DELETE on bank data. The app only reads the day's data |
| Network | Outbound to the database port, the bank LDAP port, and Microsoft Graph when RFI email is enabled. The six agents listen on `127.0.0.1` (ports 8181-8186), nothing else | Internet access beyond Graph, inbound ports for the agents. No call goes to FinCEN (real filing is off) |

**Which steps need elevated rights, and which do not.** Typical bank case: the DBA creates one schema, gives you a login with rights **on that schema only**, and nothing else.
The work then splits into three levels:

| Level | What | Who | Elevated? |
|---|---|---|---|
| 1. Ask the DBA | Create the schema and the application login; (Oracle) a tablespace quota; allow `CREATE TABLE` + `CREATE SEQUENCE` inside that schema **only for the setup run**; `SELECT` on the bank source tables if you read them directly (the data owner grants it) | DBA / data owner | Yes. Scripts `00_*`, `09_*`, `11_*` (and `10_*` if the bank does not own the tables yet) |
| 2. Setup run | Create the ledger tables with `01_ledger.sql` and `02_search_index.sql` (and Oracle `04_vector_store.sql` if wanted); `03_grants.sql` only if the app login is a different user than the schema owner | The schema owner, which can be your own login, **or** the DBA | No. Only `CREATE TABLE` in your own schema. Afterwards the DBA can revoke it |
| 3. Normal running | Agents, UI, API, e-file, reports | The app login | No. `SELECT/INSERT/UPDATE/DELETE` on the ledger tables (and sequence use on PostgreSQL) |

The application itself never creates a schema, user, role, database or extension, and with `CTR_DB_SCHEMA` set it only points its session at your schema. Running with level 3 rights only
was tested end to end on PostgreSQL: a login with `DML` and no `CREATE` ran a full batch with `CTR_DB_AUTO_DDL=false`.

Make the scripts match the schema name the DBA gave you (the scripts default to `ctr` / `ctr_app`):

```bash
.venv/bin/python deploy/generate_ddl.py --schema <their_schema> --app-user <their_login> --out deploy/ddl_site
```

**Message you can send to the DBA** (replace the names; nothing here needs more than the one schema):

```text
Please create schema <SCHEMA> and a login <APP_LOGIN> for the CTR application (password through the secret manager, not by email).
1. <APP_LOGIN> can connect and uses only <SCHEMA>.
2. For the one-off setup, allow <APP_LOGIN> to create tables (and sequences) inside <SCHEMA> only
   (PostgreSQL: GRANT USAGE, CREATE ON SCHEMA <SCHEMA> TO <APP_LOGIN>;   Oracle: CREATE SESSION, CREATE TABLE, CREATE SEQUENCE, QUOTA on <TABLESPACE>).
   We will revoke the create right after the tables exist, or you can run deploy/ddl/<postgres|oracle>/01_ledger.sql and 02_search_index.sql yourself as the schema owner.
3. Day to day, <APP_LOGIN> needs SELECT, INSERT, UPDATE, DELETE on the tables in <SCHEMA> (PostgreSQL also USAGE on the sequences) and nothing else.
4. Read-only: SELECT on the existing ETL tables CORE.PARTY, CORE.PARTY_ACCOUNT_RELATIONS, CORE.PARTY_ADDRESS, CORE.ACCOUNT, CORE.BRANCH, CORE.TRANSACTIONS,
   REFERENCE.TRANSACTION_TYPE, REFERENCE.TRANSACTION_TYPE_MAPPING for <APP_LOGIN>. Do not recreate those tables.
No DBA role, no access to other schemas, no database links.
```

**Check what is missing, with no guessing:** log in as the application login and run

```bash
.venv/bin/python ctr_permcheck.py --env-file config/env/prod.env --source
```

It changes nothing. It prints `OK`, or the exact `GRANT` lines to send to the DBA, and it lists rights the login has that are more than it needs at run time (for example `CREATE` left over from setup).
The PostgreSQL checks were run against a login with partial rights; the Oracle checks are written the same way but have not been run against a real Oracle yet.

**Steps for a locked-down server:**

1. **Packages without internet.** On a machine that has internet run `pip download -r requirements.txt -d wheels/` (use the same Python version and OS), copy `wheels/` over, then install with
   `.venv/bin/pip install --no-index --find-links wheels -r requirements.txt`. Or point pip to the bank's proxy: `pip config set global.index-url <bank proxy URL>`.
   The React build (`npm run build`) is also done elsewhere; only the built `ctr_web/dist` folder is copied.
2. **Database objects are made by a DBA, once.** Hand the DBA `deploy/ddl/<postgres|oracle>/` and its README. The app never creates tables: set `CTR_DB_AUTO_DDL=false`
   and `CTR_UI_SEED_DEMO_USERS=false`. If a table is missing the app stops and names it.
3. **Secrets in one file per environment**, not in the shell history: copy `config/env/prod.env.example` to `config/env/prod.env`, fill it in, `chmod 600 config/env/prod.env`
   (the app refuses a file other users can read). Better still, let the bank's secret manager write that file at start-up. Passwords are never printed or logged.
   Run with `--env-file config/env/prod.env`. Before the first UI start, fill LDAP (`CTR_AUTH_MODE=ldap` and the directory values) and, when RFI email is required, the three Graph app settings. Re-run `01_ledger.sql` as the schema owner so the RFI columns exist. See [What to set before you run](#what-to-set-before-you-run).
4. **Writable folders only where needed.** Give the run user write access to `data/runtime`, `logs` and `reports` and read-only access to everything else
   (`chmod -R a-w` on the code, or mount it read-only). Set `PYTHONDONTWRITEBYTECODE=1` so Python does not try to write into the code folder.
5. **Expose only the UI, and only through the bank's gateway.** Start Streamlit with `--server.address 127.0.0.1` (and the API with `--host 127.0.0.1`) behind the bank's reverse proxy,
   which adds HTTPS and single sign-on. Do not publish the agent ports. Replace the demo logins with the bank's SSO before real data (see the checklist in
   [docs/BANK_DEPLOYMENT.md](docs/BANK_DEPLOYMENT.md)).
6. **Java is optional.** If the server has no JDK the app uses Python for the XML automatically (a warning is shown). If a JDK is installed but the run user cannot write into
   `java-xml/`, compile once as the installer (`./java-xml/build.sh`) and ship `java-xml/out`; or set `CTR_XML_ENGINE=python`.
7. **Real filing stays off.** `CTR_SDTM_ENABLED` is unset. Turning it on needs the SFTP key, the pinned host-key fingerprint, UAT against FinCEN's test service and dual approval; none of that is part of this setup.
8. **Check before you trust it:** run `.venv/bin/python -m ctr_a2a.orchestrator --env-file config/env/prod.env --batch-id SMOKE-1 --data data/ui_multidate --simulate-approval` on synthetic data only, confirm the batch
   finishes and the files appear in `data/runtime`, then confirm that the app account cannot create or drop a table (ask the DBA to try `CREATE TABLE` as `ctr_app`: it must fail).

Not covered here and still the bank's call: encryption at rest, retention periods, log shipping, monitoring and a supervised restart of the agents. They are tracked in the checklist in
[docs/BANK_DEPLOYMENT.md](docs/BANK_DEPLOYMENT.md).

### If something goes wrong

| What you see | What to do |
|---|---|
| `connection refused` / cannot connect | The database is not running or the variables are not set in this terminal. Windows: `Get-ChildItem Env:CTR_*` · macOS/Linux: `env \| grep CTR_` |
| `ORA-01017 invalid username/password` | Wrong `CTR_ORACLE_USER` / `CTR_ORACLE_PASSWORD` |
| `Oracle thick mode needs Instant Client` / `DPI-1047` | Install Instant Client Basic and set `CTR_ORACLE_CLIENT_LIB` to that Instant Client directory |
| `ORA-12516` | Too many connections for Oracle Free: set `CTR_ORACLE_POOL_MAX=2` |
| `ORA-01920 user name conflicts with another user` | `CTR` / `CTR_APP` already exist. Skip `00_create_users_and_grants.sql` |
| `ORA-00955 name is already used by an existing object` | Re-run `01_ledger.sql` / `02_search_index.sql`. Those scripts keep existing tables and add any missing columns. |
| `missing tables ... deploy/ddl` | `CTR_DB_AUTO_DDL=false` but the scripts were not run (or `CTR_DB_SCHEMA` is wrong) |
| Oracle UI starts but finds no ledger | The UI terminal is missing `CTR_DB_BACKEND=oracle` and the other `CTR_ORACLE_*` variables, or `CTR_DB_SCHEMA` is not `CTR` |
| `ORA-00942 table or view does not exist` after Oracle login | `CTR_APP` is looking in its own schema. Set `CTR_DB_SCHEMA=CTR` |
| LDAP login fails, or Sender / To search finds nobody in the bank | Set `CTR_AUTH_MODE=ldap`, the LDAP URL or host/port, search base, bind account, and the four CTR group DNs. Confirm the UI process can reach the LDAP port |
| Create RFI search shows only demo users | LDAP is not configured. That is expected on a laptop with `CTR_AUTH_MODE=local` |
| Create RFI saves, but no email is sent | Set `CTR_GRAPH_TENANT_ID`, `CTR_GRAPH_CLIENT_ID`, and `CTR_GRAPH_CLIENT_SECRET`, then restart the UI |
| Create RFI fails on `rfi_name` or another RFI column | `CTR_DB_AUTO_DDL=false`. Re-run `deploy/ddl/<postgres\|oracle>/01_ledger.sql` as the schema owner |
| Port 8501 or 5434 already in use | Another copy is running; stop it or choose another port (`--server.port 8502`, `CTR_PG_PORT`) |
| More help | [docs/TEAM_GUIDE.md](docs/TEAM_GUIDE.md) (day-to-day team guide), [docs/CONFIGURATION.md](docs/CONFIGURATION.md) (every variable) |

To stop everything: close the UI with Ctrl+C, then `docker compose -f deploy/docker-compose.<postgres|oracle>.yml down`
(add `-v` to delete the data as well).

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
  aggregation, recorded in `validationIssues`, and holds the aggregation it
  might affect. If the applicable party cannot be resolved, the affected
  business-date scope is held conservatively.
- **Rule set:** A versioned configuration with an effective date range. The
  transaction's business date determines which single rule-set version applies.
- **CTRX e-file batch:** XML generated in the official FinCEN CTR batch format
  (`fc2:EFilingBatchXML`, `FormTypeCode` `CTRX`) and validated against the
  official CTR schema plus selected user-guide business rules. It is a local
  test batch, not a production BSA E-Filing submission.

## Incomplete input and model use

Eligibility decisions do **not** use an LLM or RAG. Required transaction and relevant
party fields are checked deterministically. RAG over official FinCEN documents
may cite filing and acknowledgement rules for reviewers. Rows with missing or invalid required
information are marked `INCOMPLETE`, appear in `validationIssues`, and are
excluded from aggregation. The A2A workflow holds the attributable aggregation
and continues unrelated, validated scopes; if the bad row cannot be assigned a
safe scope, it holds all potentially affected aggregations for that business
date. A held aggregation must not become a candidate from partial totals.
The standalone CSV-to-XML helper remains batch fail-closed if input validation
finds any issue. The A2A path builds only from persisted, unheld candidate work.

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
  and exemption status. Invalid rows are not aggregated; the possible affected
  aggregation is held rather than calculated from a partial set.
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
8. **Create JSON/CTRX batch:** Candidate cases receive a synthetic case ID and
   are written as official FinCEN CTR XML activities, including transmitter,
   filing institution, transaction location, person-involved parties, and
   currency transaction activity details.
9. **Validate batch:** Check the official FinCEN CTR XSD and selected user-guide
   business rules. A passing result means `VALID_CTRX` for this local test file.
10. **Simulate acknowledgement:** A local mock returns an official-format
    acknowledgement XML with synthetic 14-digit BSA IDs. Nothing is sent to
    FinCEN.

## Five-agent A2A POC

The local workflow runs five independent Python processes and uses the
open-source A2A Python SDK (A2A 1.0 JSON-RPC) for batch-reference messages. The
shared PostgreSQL ledger is the durable work/result store; A2A messages carry a
batch ID and idempotency key rather than the 100 transaction payloads. Source
extracts stay in this project's CSV format. Customer, account, branch,
relationship, and cash deposit/withdrawal ideas from the reference screens are
stored in this project's own `loaded_*`, `teller_*`, and `filing_*` tables.
Screenshot `CTR_` filing tables are not recreated.

For this six-agent workflow, the default input is the dedicated Phase 1 target
fixture at `data/phase1/`. Generate it before running:

```powershell
py -3.14 generate_phase1_fixture.py
py -3.14 -m ctr_a2a.orchestrator --batch-id CTR-PHASE1-001 --simulate-approval
```

| Agent | Responsibility | Current POC behavior |
|---|---|---|
| 1. Detection & Aggregation | Validate, classify, aggregate and create candidate work | Deterministic rules, per-transaction statuses, held aggregation scopes, candidate persistence |
| 2. Alert Creation | Create candidate alerts idempotently | Unique candidate-to-alert constraint, retries failed candidates, blocks downstream work while alerts are pending |
| 3. E-File Creation | Create and validate CTR XML batch | Official FinCEN CTRX XML, validated against the official CTR schema |
| 4. Submission & Acknowledgment | Transport a validated file and record response | Copies to a local mock directory and writes official-format acknowledgement XML with synthetic BSA IDs |
| 5. Exception Analysis | Review complex or held items | Routes to manual review and cites official FinCEN documents through local RAG |

```mermaid
flowchart TD
    S[PostgreSQL ledger and synthetic CSVs] --> A1[Agent 1: Detection and Aggregation]
    A1 -->|known attributable scope| H[Hold affected aggregation]
    H --> A5[Agent 5: Exception routing]
    A1 -->|unaffected candidates| A2[Agent 2: Alert Creation]
    A2 -->|synthetic authorization only| A3[Agent 3: CTRX E-File and Official Schema Validation]
    A3 -->|valid CTRX XML only| A4[Agent 4: Local Mock Submission and Official ACK]
    A1 -. A2A batch reference .-> A2
    A2 -. A2A batch reference .-> A3
    A3 -. A2A batch reference .-> A4
```

Run the end-to-end local A2A workflow from this project directory:

```powershell
py -3.14 -m ctr_a2a.orchestrator --batch-id CTR-LOCAL-001
```

By default, the run stops awaiting authorization. To exercise the entire
synthetic path, including a **test-only simulated approval** and local mock
acknowledgment, run:

```powershell
py -3.14 -m ctr_a2a.orchestrator --batch-id CTR-LOCAL-001 --simulate-approval
```

This never uses the configured `OPENAI_API_KEY`, does not invoke an LLM, does
not connect to FinCEN, and does not use SFTP. The mock handoff is a local file
copy. Exception review may retrieve official FinCEN citations through local RAG.
Run the filing operations UI in another terminal:

```powershell
py -3.14 -m streamlit run ctr_ui/app.py
```

The UI requires login. Demo roles are `viewer`, `analyst`, `filer`, and `admin`.
Open one CTR alert work item to review the filing packet, validations,
persons involved, branch, transactions, and amounts, then change the filing
step. Analyst and admin can edit the alert to correct validations. Ready to
e-file stays blocked when validations remain. Notes, attachments, and RFI
are on the open alert. Create RFI searches Sender and To, then you select a
match. See [Step 5](#step-5---look-at-the-result-in-the-ui) and `ctr_ui/README.md`
for the local demo passwords and access rules.

The default ledger is the local PostgreSQL 19 database `ctr_poc` on
`127.0.0.1:5434`. Mock artifacts stay under `data/runtime/`. Override the
database with `CTR_DATABASE_URL` and artifacts with `--output`. The five services
listen only on loopback ports 8081-8085; provide `--base-port` to choose another
unused consecutive port range. Set `CTR_HEARTBEAT_SECONDS` to change heartbeat
frequency (default 5 seconds) and `CTR_HEARTBEAT_TIMEOUT_SECONDS` to change the
offline threshold (default 20 seconds).

### Failure isolation and recovery

- An invalid transaction is recorded as `INCOMPLETE`; other transactions
  continue. If its business date and likely applicable party can be resolved,
  that aggregation is held. If scope cannot be resolved, all aggregations on
  that potentially affected business date are held to avoid undercounting.
- Unaffected aggregation candidates can continue to alert creation. An
  aggregation marked held never becomes a candidate from partial totals.
- One failed alert is recorded and retried independently. E-file generation is
  blocked while any alert candidate remains failed or pending.
- The ledger stores batch status, transaction outcomes, aggregation outcomes,
  candidates, alerts, checkpoints, A2A task results/retry counts, heartbeats,
  processing errors, e-file status and synthetic submission/ack status.
- Stable IDs and PostgreSQL unique constraints prevent duplicate candidates,
  alerts, and official-format acknowledgment records. Repeating a completed A2A call
  with the same idempotency key returns its saved result.
- The orchestrator uses exponential backoff and reuses the same idempotency key
  after uncertain A2A responses. For intentionally corrected source data, use a
  new explicit attempt version, for example
  `--attempt-version v2`; this is a reprocess, not a blind network retry.
- If a database write fails, detection does not mark the batch complete. On
  agent process startup, orphaned persisted `RUNNING` tasks become retryable;
  caller replays the durable task with its idempotency key.
- An e-file validation failure blocks the mock submission stage. Incomplete
  aggregation scopes are not silently omitted as successful work; they remain
  held and visible for manual review.

These are local POC mechanisms, not a production scheduler or high-availability
system. SDK task state is in-memory; the business task ledger and results are
persisted separately in PostgreSQL. Recovery after a crash requires an orchestrator
or operator to replay pending work. There is no automatic process supervisor.

### Failure tests covered

The suite exercises one and five invalid transactions, held/unaffected
aggregation behavior, retry after correcting source data, alert-level failure
and retry, duplicate alert prevention, orphaned A2A task recovery, stale
heartbeat/offline reporting, a simulated database write outage, and a real
five-process A2A end-to-end run repeated with the same idempotency keys. The
complete local test command is `py -3.14 -m pytest`. A dedicated Phase 1 A2A test
also verifies the 75/25 transaction split, 35 alerts, 5 manual-review alerts,
30 XML reports, and 30 official-format acknowledgments.

### Phase 1 Target Dataset

`generate_phase1_fixture.py` creates a **separate** 100-row fixture in
`data/phase1/`. The earlier `data/` fixture remains unchanged for broad
25-scenario rule coverage and its sample output still has 19 candidates. The
six-agent orchestrator defaults to `data/phase1/` so the target flow below is
what a normal A2A POC run exercises.

| Phase 1 metric | Expected |
|---|---:|
| Total transactions | 100 |
| Transactions contributing to reportable CTR activity | 75 |
| Non-reportable transactions | 25 |
| Aggregated CTR candidate alerts | 35 |
| Alerts complete for POC-required fields | 30 |
| Alerts missing mandatory party information | 5 |
| CTR reports in the one generated XML | 30 |

The 75 contributing rows form 35 separate above-threshold cash aggregations.
The 25 non-reportable rows are below-threshold cash or non-currency checks/wires.
Five candidate parties intentionally have a missing TIN. Their cash activity
still contributes to detection and aggregation, so it is not lost or
under-counted; Agent 2 creates the alert and marks it `PENDING_REVIEW`, and
Agent 5 routes it for manual review. Only the 30 complete alerts are authorized
by the test-only switch and included in the XML. The missing information is
never filled by a model.

Expected target counts are in
[data/phase1/expected_phase1_summary.json](data/phase1/expected_phase1_summary.json);
expected group decisions are in [data/phase1/expected_results.csv](data/phase1/expected_results.csv).
These are synthetic test targets, not a measured production result or legal
reportability determination. The “mandatory” fields are the prototype's
configured completeness rules, not a complete official FinCEN field checklist.
The previously recorded local demo artifacts under `data/phase1/runtime/` were
produced by the earlier POC XML path. Re-run the Phase 1 orchestrator to emit a
current official CTRX batch and acknowledgement XML. Acknowledgement BSA IDs
remain synthetic test values; nothing is sent to FinCEN.

Official FinCEN CTR XML, batch-testing, and schema-validation PDFs are stored in
`rag-documents/fincen/ctr/` and indexed for local retrieval. Exception analysis
returns those citations for manual review. No LLM fills missing filing data.

## MVP status against the specification

| MVP requirement | Status | Where |
|---|---|---|
| Deterministic rules, strict `> $10,000`, no netting | Done | `ctr_agent.py`, `rules/ctr_rules.json` |
| Independent A2A agents, durable idempotency | Done (6 agents, not 4) | `ctr_a2a/` |
| Official CTRX XML and XSD validation | Done | `ctr_fincen_xml.py`, `schemas/fincen/` |
| 13-scenario, 100-transaction fixture, 35 CTRs | Done | `generate_mvp_spec_fixture.py`, `tests/test_mvp_spec_fixture.py` |
| Mock FinCEN SFTP (loopback, pinned host key) | Done | `mock_fincen/sftp_server.py`, `ctr_sftp.py`, `--sftp` |
| Acknowledgement: accepted, warnings, rejected | Done, see note below | `tests/test_sftp.py` |
| End-to-end reconciliation (Step 24) | Done | `ctr_reconciliation.py`, UI Reconciliation |
| Performance metrics and benchmark (Steps 20-22) | Done for configs A, B, C, D (see definitions below) | `ctr_perf.py`, `benchmark.py`, UI Performance |
| PII-safe structured logging (Step 19) | Done | `ctr_logging.py`, `logs/`. Detection, aggregation, and alert agents log transaction keys plus total/processed/pending counts |
| Document registry and rule traceability (Steps 3, 5) | Done; all rule sources on file except filing instructions and bank policies | `ctr_registry.py`, UI Traceability |
| Official document download | Done for CTR guides, XSDs, 31 CFR text and FAQ | `rag-documents/MANIFEST.md` |
| ChromaDB + MiniLM embeddings | Not done (keyword index with section citations) | see below |
| CTR paging, full-text search, missed-CTR view | Done | `ctr_search.py`, `ctr_missed.py`, UI |

Run the new pieces from the project root with `.venv/bin/python`:

```bash
python generate_mvp_spec_fixture.py                     # data/mvp_spec/
python -m ctr_a2a.orchestrator --batch-id MVP-1 --data data/mvp_spec --simulate-approval --sftp
python ctr_reconciliation.py --batch-id MVP-1 --expected data/mvp_spec/expected_mvp_summary.json
python benchmark.py --runs 5 --warmups 1                 # reports/performance_report.{json,csv}
python ctr_registry.py                                   # reports/regulatory_traceability.csv
```

### Deliberate deviations and known gaps

- **PostgreSQL instead of SQLite, and six agents instead of four.** The ledger is
  PostgreSQL and an Exception Analysis and an MVP Operations agent were added.
- **Rejection format.** The official CTR user guide only documents
  `StatusCode="A"` for acknowledgements, and the official submission-status
  schema is not in this repository. A rejected submission is therefore reported
  as a clearly labelled **synthetic** `status.json`, not FinCEN's format.
  Rejection is decided by validating the upload against the official XSD.
- **Source documents.** The official 31 CFR 1010.306, .311, .312, .313, .430 and
  1020.315 texts (eCFR as of 2026-12-22) and the CTR FAQ are on file and hashed
  in `rag-documents/MANIFEST.md`. The CTR filing instructions, the aggregation
  reference and the bank policy documents are still **not provided**, and
  nothing was generated or substituted. The spec's FAQ URL returns 404; the
  current FinCEN FAQ page was used instead.
- **RAG.** Retrieval is a local keyword index (`ctr_rag.py`) with section-level
  citations such as `§ 1010.313(b)`, not the sentence-transformer and ChromaDB
  design in the spec. It is advisory only.
- **Missed CTRs** only covers totals the system already aggregated; a
  transaction that never reached aggregation is not detected by that view.
- **ATM and night deposits (CTR011, CTR012).** They aggregate like any cash.
  `ATMIndicator` / `NightDepositIndicator` are now set to `Y` in the XML when any transaction in the report used
  that channel (they were previously always empty). The conductor may be unknown for these channels
  (`conductorOptionalChannels` in `rules/ctr_rules.json`); the account owner is then recorded as the person on
  whose behalf (2c). **Pending compliance sign-off:** the CTR filing instructions are not on file, so the 2c
  choice is not confirmed against them; emptying that list returns to holding such transactions. Not built: the
  § 1010.313(b) weekend/holiday next-business-day check, which needs the bank's business-day calendar.
- **Benchmark configurations** (definitions for the team to confirm; the labels come from the project spec):

  | Config | Definition | What it isolates |
  |---|---|---|
  | A | Single application, detection only (no database, no A2A, no RAG) | Raw rule-engine speed |
  | A2 (reference) | The agents' business handlers in one process, with ledger, XML, validation and mock submission | Cost of the work itself, without A2A transport |
  | B | A2A without RAG: six agent processes, approval, XSD validation, mock submission | Cost of the full pipeline over A2A |
  | C | B plus scenario-level regulatory retrieval for complex cases (multi-TIN, conductor), once per scenario type and reused, audited, **no LLM** | Cost of RAG |
  | D | B with the batch split **by scenario** into `--parts` independent batches (own agents, ports, ledger schema) run concurrently | Gain from parallelism |

  D's split is only valid when scenarios share no parties; the report states whether D's candidate total equals B's.
  Run `python benchmark.py --runs 5 --warmups 1` (all of A, B, C, D) or `--configs AC` for a subset; `--parts N` sets D's
  parts. The spec protocol is `--warmups 5 --runs 100`. Results are measured on small datasets and are not a prediction
  for 1,000,000 transactions; on 100 transactions the fixed costs (process start-up, ledger, XML, mock submission)
  dominate, so A2A transport shows up as small and parallelism shows no gain. Only a large-data run can answer the scale question.
- **Audit tables.** `rule_execution_audit` (per rule per batch: evaluated and matched counts) and
  `rag_retrieval_audit` (every scenario retrieval, with a reuse flag) are written by `ctr_audit.py`. Rules
  covered so far: CTR005, 006, 007, 010 and 014; the rest do not write audit rows yet.
- **Not implemented:** integer-cent money (Decimal is used), and a supervised restart of agents.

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
- The document must conform to the official FinCEN `EFL_CTRXBatchSchema.xsd`.

These are the validations present in code today—not a complete legal, FinCEN
form, or production control checklist. For example, official conditional field
requirements, identifier formats, valid business combinations, filing
institution configuration, uniqueness across real batches, and authorized
submission controls still need authoritative specification and implementation.

## Team setup (start here)

Step-by-step setup (PostgreSQL or Oracle ledger, optional Oracle vector store, tests, batch, UI) and the team working
agreement are in [docs/TEAM_GUIDE.md](docs/TEAM_GUIDE.md).

## Run

Use Python 3.13 or 3.14. Install the project dependencies, then run
these commands from the project directory:

```powershell
py -3.14 -m pip install -r requirements.txt
```

On macOS/Linux use a virtual environment and a local PostgreSQL (the ledger
connection settings are in `ctr_postgres.py`):

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/streamlit run ctr_ui/app.py        # http://localhost:8501
```

The UI needs a processed batch first, e.g.
`python -m ctr_a2a.orchestrator --batch-id CTR-UI-MULTIDATE --data data/ui_multidate`.
Demo logins are synthetic local accounts listed under "Demo accounts" on the
login page. Screenshots are in [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md).

1. `py -3.14 generate_fixture.py` regenerates the synthetic CSV files in `data/`.
2. `py -3.14 ctr_agent.py` screens the data with `rules/ctr_rules.json` and prints a JSON result.
3. `py -3.14 ctr_agent.py --rules rules/ctr_rules.json --output results.json` selects the rule configuration and writes the JSON result.
4. `py -3.14 ctr_efile.py --rules rules/ctr_rules.json` writes `data/sample_efile_draft.xml` and
  `data/sample_efile_validation.json`.
5. `py -3.14 -m pytest` runs the fixture, screening, CTRX, acknowledgement, and A2A tests.

The generated batch contains one official CTRX `Activity` for each of the 19
reportable scenarios in the fixture. The validation report should say
`VALID_CTRX`, with `officialFinCENSchemaValidated: true` and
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
records. The XML validation report reports `VALID_CTRX` against the official
FinCEN CTR schema, with `officialFinCENSchemaValidated: true` and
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
  draft generation. In the multi-agent workflow, incomplete rows hold their
  known aggregation while unrelated cases can continue. Unresolved scope holds
  the potentially affected date; incomplete work is never silently counted as
  successful.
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
| `data/phase1/` | Separate 100-transaction Phase 1 target fixture (75 contributing, 25 non-reportable, 35 alerts, 30 XML reports) |
| `generate_phase1_fixture.py` | Regenerates the dedicated Phase 1 target fixture |
| `data/phase1/runtime/CTR-PHASE1-20261227_workflow.json` | Actual local A2A demo run summary |
| `rules/ctr_rules.json` | Versioned POC rule values and effective dates |
| `data/sample_result.json` | Latest screening summary and per-group decisions |
| `data/sample_efile_draft.xml` | Official-format FinCEN CTRX test batch generated from synthetic data |
| `data/sample_efile_validation.json` | Official schema and business-validation report |
| `config/fincen_filer.json` | Synthetic User Test transmitter/institution values, including TCC `TBSATEST` |
| `schemas/fincen/` | Official FinCEN CTR, acknowledgement, base, and supporting schemas |

`rag-documents/` holds the official FinCEN CTR XML filing guide, batch testing
procedures, and schema-validation guidance used by the local RAG index. See its
README for provenance, versioning, approval, privacy, and retrieval boundaries.

## Not production-ready

The prototype accepts USD only and uses the supplied party/account relationships
as authoritative. Exemption handling covers transaction VALID/INVALID status and
local DOEP designations. Multi-TIN and conductor-level aggregation, MIL, DOEP,
workflow assignment, QA, amendments, audit, retention, purge, and internal
reporting are included as synthetic local operations. CTRX generation follows the official XML user guide and
schema for the fields this fixture can populate; filer/contact values are
synthetic User Test placeholders, including TCC `TBSATEST`. There is no
production authorization, PII protection, or BSA E-Filing connection. Do not
send real customer data to this fixture or use its output as a filing decision
without an approved control framework and compliance review.
## API and React front end (prototype)

A second UI is built as a vertical slice: `ctr_api/` (FastAPI over the same Python logic, token login with role checks) and `ctr_web/` (React + TypeScript).
It has the alerts queue, the alert work item with regulation references, edit and save of corrections (analyst/admin), Missed CTRs and Ask the regulations. Streamlit is unchanged.

```bash
cd ctr_web && npm install && npm run build && cd ..          # needs Node 20+ (tested with 25)
export CTR_API_SECRET='choose-a-long-random-string'            # signs login tokens; use your env file in real use
.venv/bin/python -m uvicorn ctr_api.main:app --port 8000       # then open http://localhost:8000 and sign in as admin
```

Front-end development: `npm run dev` (port 5173, proxies `/api` to port 8000). API docs: http://localhost:8000/api/docs.
What it proved and what is missing: [docs/UI_AND_XML_OPTIONS.md](docs/UI_AND_XML_OPTIONS.md) section 3.

## Java XML engine (validator and builder)

`java-xml/` holds JDK-only Java code (no Maven/Gradle, no libraries): a validator for CTRX and acknowledgement XML against the official FinCEN XSDs, and a CTRX builder that
produces **byte-identical** XML to the Python builder on the 24-, 25- and 35-case fixtures. It is the default engine (`CTR_XML_ENGINE=auto`): used when a JDK is installed (classes are compiled on first use, or run `./java-xml/build.sh`), otherwise Python is used with a warning. `CTR_XML_ENGINE=python` forces Python; `CTR_XML_ENGINE=java` fails if Java is missing.
Case decisions, data loading, business-rule checks and acknowledgements are still Python, and the A2A wrapper for Java is not built.
Steps, tests and what remains: [java-xml/README.md](java-xml/README.md); decision notes: [docs/UI_AND_XML_OPTIONS.md](docs/UI_AND_XML_OPTIONS.md).

## Regulation guidance (RAG in the UI)

Retrieval only, no model, nothing here decides eligibility. `ctr_guidance.py` picks topics from facts the rules engine already computed
(over $10,000, several transactions, several branches, cash-in and cash-out, several persons, missing details) and shows the matching
regulation passages with citations:
- **Alert detail:** "Why this CTR? Regulation references (advisory)".
- **Validation errors:** "Regulation help for these validations" (TIN, address, date of birth, identification, name, ...).
- **Ask the regulations:** free-text search over the documents on file (`ctr_guidance.ask`, screen in `ctr_ui/mvp_views.py`). It is not shown in the UI at the moment, because the alert-page redesign removed the other pages.

Repeated lookups of the same scenario reuse one search and every lookup is written to `rag_retrieval_audit`. Team write-up of what we
learned: [docs/LEARNINGS.md](docs/LEARNINGS.md).

## CTR, MIL, and DOEP alerts

- Alerts are created for three types: **CTR**, **MIL**, and **DOEP**.
- Every alert ID uses the same `ALERT-` pattern.
- The Alerts page has three views. Selecting CTR, MIL, or DOEP shows only that type.
- Guide coverage for detection, validation, adjustments, consolidation, DOEP review, legal hold, purge, scheduler, and typed work items is tracked on the MVP coverage page.

## Search, paging and missed CTRs

- **CTR = alert.** Each CTR is one alert; the UI labels both.
- **Paging:** the queue shows 100 / 500 / 1,000 / 10,000 / 50,000 CTRs per page with Previous / Next above the table; filters sit above the pager.
- **Search index:** every alert is written to `ctr_search_index` (PostgreSQL full-text, GIN) when it is created; the queue search reads that index. `python ctr_search.py` rebuilds it. `SearchBackend` in `ctr_search.py` is the seam for Elasticsearch/OpenSearch later.
- **Missed CTRs:** per business day, totals above $10,000 with no CTR alert, with the reason (`ctr_missed.py`; the screen in `ctr_ui/mvp_views.py` is not shown in the UI at the moment).
- **Validation errors** appear as a count column in the CTR queue next to the missing fields.
- Regulation text (31 CFR 1010.306/.311/.312/.313/.430, 1020.315) and the CTR FAQ are now on file and indexed; the gaps still open are the filing instructions and bank-policy documents.

## Real FinCEN filing (SDTM) - disabled by default

`ctr_sdtm.py` is the real submission path. It does nothing unless **all** of these hold:
`CTR_SDTM_ENABLED=true`; `CTR_SDTM_HOST`, `_PORT`, `_USERNAME`, `_PASSWORD` (or `_KEY_PATH`),
`_SUBMIT_DIR`, `_ACK_DIR` and a pinned `CTR_SDTM_HOST_KEY_FINGERPRINT` (`SHA256:...`) are set;
the run passes `--sdtm --confirm-real-filing`; and the XML already passed XSD validation.
Host-key verification cannot be turned off, credentials come only from the environment (never the repo,
logs or ledger), and a real upload is recorded as `SUBMITTED_AWAITING_FINCEN_ACK`, never "accepted":
acceptance requires FinCEN's own acknowledgement, fetched with `SdtmSubmitter.fetch_acknowledgements`.

Before enabling, confirm with FinCEN's SDTM documentation: the host and directories assigned to your
account, the acknowledgement file naming, and whether the service accepts the `.part` rename used for atomic
uploads. The code has been tested only against fakes and the loopback mock, never against FinCEN.
Use FinCEN's test environment first.

## RAG usage and the one-conductor, two-owner case

- **Where RAG is used.** Only to explain or cite rules for unusual scenarios; it never decides eligibility.
  `ctr_rag.retrieve_for_scenario(scenario_type, question)` retrieves once per scenario type and reuses the result
  (100 cases of one type = 1 search, 99 reused; see `scenario_cache_stats()`). Customer facts are not in the cache key.
- **No LLM in this POC.** The project spec forbids LLM inference, and the deterministic engine already produces the
  decision. If an LLM recommender is added later for complex cases, it should consume the cached retrieval and
  its output should stay advisory until compliance approves the scenario as a deterministic rule.
- **One conductor, accounts with different owners** (e.g. $7,000 into a company account plus $5,000 into the
  conductor's own account on one business day): conductor-level aggregation produces one $12,000 CTR group with the
  conductor as the applicable party and the company as a related party. `tests/test_conductor_and_rag_reuse.py`
  covers it, and that exactly $10,000 is not reportable.
- **Citation caveat.** FIN-2012-G001 is **not** in `rag-documents/` and is not cited by the system. Add the
  official document with its source URL and hash to `MANIFEST.md` before relying on it for this scenario, and
  confirm it actually addresses the personal-plus-business conductor case; do not take that from a summary.

- **"Fix this"**: in an alert's Validations tab, pick a validation and press *Fix this*; the edit form opens with that
  record expanded and the missing item shown at the top.
- **MVP coverage** now probes real capability (schema present, tables respond, report builds) and shows a separate
  "Used in this ledger" column from the audit trail, instead of hard-coded "covered" values.

First full A-D run (`--runs 2 --warmups 1`, `data/phase1`, 100 transactions, 35 candidates in every configuration):
A 1.2 ms (detection only); A2 3.9 s; B 3.8 s; C 3.9 s (+115 ms for RAG); D 4.8 s with 2 parts (speed-up 0.8, i.e. slower).
All four produced the same 35 candidates and B, C and D acknowledged all of them. The A2A transport cost is not visible
at this size (B is not slower than the in-process reference A2); the time is ledger, XML, validation and mock submission.
Parallelism cannot pay off on 100 transactions because each part still pays its own start-up. Running D also exposed a real
race in `ctr_fincen_schema.py` (agents deleting and re-creating the shared `schemas/fincen/_local` copy); the working copy is
now built once per schema fingerprint and moved into place atomically.

## Database: PostgreSQL or Oracle

The ledger runs on PostgreSQL (default) or Oracle; pick per environment with `CTR_DB_BACKEND=postgres|oracle`
(`ctr_db.py`). Application SQL is written once in PostgreSQL style and `ctr_oracle.py` translates it (`ON CONFLICT` to
`MERGE`, `LIMIT` to `FETCH FIRST`, types and identities). The test suite passes on PostgreSQL 17 (192 passed, 1 skipped; about 2 minutes).
On Oracle AI Database 26ai Free the ledger, agents, XML, acknowledgement, UI login and alert pages, source-table extract and DDL scripts were
run by hand from a fresh clone (see "Start here"); the automated suite on Oracle is not a reliable check yet, because a few UI tests still
use the default PostgreSQL ledger.
Oracle caveats, setup and the rules for keeping both green are in [docs/TEAM_GUIDE.md](docs/TEAM_GUIDE.md) section 0b.

**Bank deployment:** every connection setting is an environment variable and the tables can be created from reviewed scripts instead of by the app. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) and `deploy/ddl/` (generated by `deploy/generate_ddl.py`).
Not yet done on Oracle: the alert search uses `LIKE` (no Oracle Text index), and a full benchmark and load test.
