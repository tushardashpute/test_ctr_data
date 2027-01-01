# Team guide: set up, run, and keep developing this together

Written for: engineers joining the CTR project, and whoever leads it.

All data in this repository is synthetic. Never put real customer data, real credentials or real FinCEN
endpoints into the repo, the logs, a ticket or a chat.

## 0. What runs where (read this first)

| Piece | Technology | Required? | Default address |
|---|---|---|---|
| Ledger (alerts, aggregations, audit, users) | **PostgreSQL 17** or **Oracle** (your choice, section 0b) | Yes | `127.0.0.1:5434`, db `ctr_poc`, user/password `postgres` |
| Vector store for regulatory retrieval (RAG) | **Oracle AI Database 26ai Free** (release 23.26.4.0.0) | Optional. Without it, retrieval uses the built-in keyword index | `localhost:1521/FREEPDB1` |
| Six A2A agents | Python processes started by the orchestrator | Yes | ports 8181-8186 |
| UI | Streamlit (alerts page) | Yes | `http://localhost:8501` |
| API + React UI (prototype) | FastAPI (`ctr_api/`) serving the built React app (`ctr_web/`) | Optional | `http://localhost:8000` |
| XML builder / validator in Java (optional engine) | JDK-only code in `java-xml/` | Optional. Default is Python | CLI, or HTTP on `127.0.0.1:8090` |

The ledger can run on PostgreSQL (default) or Oracle (section 0b); Oracle is also the optional vector store.
The SQL layer is `ctr_db.py` (switch), `ctr_postgres.py` and `ctr_oracle.py`.

Oracle version actually used and tested: `Oracle AI Database 26ai Free Release 23.26.4.0.0`, image
`container-registry.oracle.com/database/free:latest`, digest
`sha256:f5a1791bf5628fd1a97e07584ff5ac5537da5021c23e70f5083f48c8fcd6476e` (pulled 2026-12-29). `latest` moves,
so pin that digest (or a version tag) in anything shared:
`ORACLE_IMAGE=container-registry.oracle.com/database/free@sha256:f5a1791b...`.

> Pointing at an existing bank database/schema and using the DDL scripts: see [CONFIGURATION.md](CONFIGURATION.md). Bank source tables: [SOURCE_TABLES.md](SOURCE_TABLES.md). A from-zero walkthrough is at the top of the main README.

## 0b. Choose the ledger database: PostgreSQL or Oracle

The whole ledger (alerts, aggregations, audit, users, search index) runs on **either** database. The team picks one per
environment; the application code and tests are the same.

| | PostgreSQL (default) | Oracle |
|---|---|---|
| Select with | nothing (default) or `CTR_DB_BACKEND=postgres` | `CTR_DB_BACKEND=oracle` |
| Settings | `CTR_DATABASE_URL` (optional) | `CTR_ORACLE_DSN`, `CTR_ORACLE_USER`, `CTR_ORACLE_PASSWORD`, `CTR_ORACLE_CLIENT_LIB` (Instant Client thick mode) |
| Alert search | PostgreSQL full-text (GIN index) | `LIKE` on a normalised document (fine to a few hundred thousand alerts; use Oracle Text or a search service beyond that) |
| Tests | 146 passed, 1 skipped | Walked through by hand from a fresh clone on Oracle 26ai Free (batch, UI, source extract). The automated suite on Oracle is not yet a reliable check: some UI tests use the default PostgreSQL ledger |

Oracle **ledger** setup is the README section "B. Oracle on your machine": create `CTR` and `CTR_APP`, then run
`01_ledger.sql`, `02_search_index.sql` and `03_grants.sql`. Do not run the ledger as `SYSTEM` or as `ctr_rag`.
`ctr_rag` is only the optional vector-store user in step 8.

After the scripts succeed, run the batch and UI with the application login:

Windows:

```powershell
$env:CTR_DB_BACKEND = "oracle"
$env:CTR_ORACLE_DSN = "localhost:1521/FREEPDB1"
$env:CTR_ORACLE_USER = "ctr_app"
$env:CTR_ORACLE_PASSWORD = "<app-password>"
$env:CTR_ORACLE_CLIENT_LIB = "$env:LOCALAPPDATA\Oracle\instantclient_23_26"
$env:CTR_DB_SCHEMA = "CTR"
$env:CTR_DB_AUTO_DDL = "false"
$env:CTR_ORACLE_POOL_MAX = "2"
.venv\Scripts\python -m ctr_a2a.orchestrator --batch-id CTR-UI-MULTIDATE --data data/ui_multidate --simulate-approval
.venv\Scripts\streamlit run ctr_ui/app.py
```

macOS/Linux:

```bash
export CTR_DB_BACKEND=oracle CTR_ORACLE_DSN=localhost:1521/FREEPDB1 CTR_ORACLE_USER=ctr_app CTR_ORACLE_PASSWORD="$APP_PWD"
export CTR_ORACLE_CLIENT_LIB="$HOME/oracle/instantclient_23_26"
export CTR_DB_SCHEMA=CTR CTR_DB_AUTO_DDL=false CTR_ORACLE_POOL_MAX=2
.venv/bin/python -m ctr_a2a.orchestrator --batch-id CTR-UI-MULTIDATE --data data/ui_multidate --simulate-approval
.venv/bin/streamlit run ctr_ui/app.py
```

Things to know about the Oracle backend (details in `ctr_oracle.py`):
- **Empty string = NULL in Oracle.** Text columns are nullable on Oracle and a blank comes back as `None`. Write code that treats
  `None` and `""` the same (`if not value`), and never rely on `col = ''` in SQL.
- **Schemas.** PostgreSQL uses one schema per ledger file; Oracle uses a table-name prefix inside the connecting user's schema
  (the default ledger has no prefix). Tests and benchmarks create many such scratch tables; clean them with
  `python ctr_oracle.py --drop-scratch-ledgers` (it never touches the default ledger tables).
- **Connections** come from a small pool per process (`CTR_ORACLE_POOL_MAX`, default 6). Oracle Free limits sessions; the six agents each
  hold a pool.
- **SQL is written once**, in PostgreSQL style with `?` placeholders. `ctr_oracle.py` translates `ON CONFLICT` to `MERGE`,
  `LIMIT` to `FETCH FIRST`, types, defaults and identities. New SQL that uses other PostgreSQL-only features (`ILIKE`,
  `RETURNING`, `::` casts, JSON operators, window quirks) will not run on Oracle: either avoid them or extend the translator and add
  a case to `tests/test_oracle_translation.py`.
- **Both backends must stay green.** Run the suite on each backend before merging changes that touch SQL.

## 1. Prerequisites

- Git, Python 3.13 or 3.14, Docker (Docker Desktop, Colima or Podman-compatible; a bank may have its own policy).
- About 6 GB of free disk for the Oracle image, and 2 GB of RAM free for it.
- Network access to `container-registry.oracle.com` and PyPI. Downloading the MiniLM model also needs
  `huggingface.co` (see step 9 if it is blocked).

## 2. Get the code

```bash
git clone https://github.com/tushardashpute/test_ctr_data.git
cd test_ctr_data
git checkout -b feature/<short-description> origin/mvp-improvements   # until it is merged to main, then branch from main
```

## 3. Python environment

Windows:

```powershell
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

macOS/Linux:

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Python 3.13 also works (`py -3.13` / `python3.13`). Every command below uses `.venv/bin/python`. On Windows: `.venv\Scripts\python`.

## 4. Start the PostgreSQL ledger

```bash
docker compose -f deploy/docker-compose.postgres.yml up -d
docker compose -f deploy/docker-compose.postgres.yml ps        # wait until "healthy"
```

This matches the app defaults, so no environment variable is needed. To use another database or port, set
`CTR_DATABASE_URL=postgresql://user:pass@host:port/ctr_poc`; the app then will not create the database for you.
Port 5434 busy? `CTR_PG_PORT=5440 docker compose ... up -d` and set `CTR_DATABASE_URL` to the same port.

## 5. Prove the setup: run the tests

Windows: `.venv\Scripts\python -m pytest -q`

macOS/Linux:

```bash
.venv/bin/python -m pytest -q
```

Expected: about 190 tests pass in about 2 minutes, with 1 skipped (the live Oracle test, until step 8). Notes:
- Some UI tests need a processed batch in the ledger; do step 6 first if you see "no ledger" skips or errors.
- The Java tests (`tests/test_java_xml*.py`) compile the Java code themselves and are skipped when no JDK is installed.
- The UI edit tests and `tests/test_api.py` change and restore data in the shared ledger. If `test_saving_missing_tin_clears_p04a_validations` fails after you ran
  extra batches on `data/ui_multidate`, reprocess the standard batch with a new attempt version (see section 12).
- Run the tests only against a throwaway database, never a bank one.

## 6. Process a batch (detect, alert, XML, mock acknowledgement)

Windows: `.venv\Scripts\python -m ctr_a2a.orchestrator --batch-id CTR-UI-MULTIDATE --data data/ui_multidate --simulate-approval`

macOS/Linux:

```bash
.venv/bin/python -m ctr_a2a.orchestrator --batch-id CTR-UI-MULTIDATE --data data/ui_multidate --simulate-approval
```

This starts the six agents, runs detection, alerts, e-file XML with official XSD validation, and a **simulated**
FinCEN acknowledgement. Outputs go to `data/runtime/` (generated; do not commit changes there).
For the 100-transaction, 35-CTR baseline:
`.venv/bin/python generate_mvp_spec_fixture.py` then
`... orchestrator --batch-id MVP-1 --data data/mvp_spec --simulate-approval --sftp`.

## 6b. Settings per environment: env files

Do not type `export` lines for each run. Keep one file per environment and pass it to the main job:

```bash
cp config/env/uat.env.example config/env/uat.env      # dev.env.example, uat.env.example, prod.env.example are the templates
chmod 600 config/env/uat.env                           # it holds a password; the loader refuses a file other users can read
# edit the <placeholders>, then:
.venv/bin/python -m ctr_a2a.orchestrator --env-file config/env/uat.env --batch-id MY-BATCH --data data/ui_multidate --simulate-approval
.venv/bin/streamlit run ctr_ui/app.py -- --env-file config/env/uat.env
```

`CTR_ENV_FILE=config/env/uat.env` works instead of `--env-file` (use that for uvicorn, pytest and other tools). Real `*.env` files are git-ignored, only the
`*.env.example` templates are committed. A variable already set in the real environment (secret manager, CI) wins over the file. The six agents inherit the values.
Every variable is listed in `docs/CONFIGURATION.md`. Code: `ctr_env.py`, test: `tests/test_env_file.py`.

## 7. Run the UI

Windows: `.venv\Scripts\streamlit run ctr_ui/app.py`

macOS/Linux:

```bash
.venv/bin/streamlit run ctr_ui/app.py
```

Open `http://localhost:8501`. Demo accounts (synthetic, local only) are under "Demo accounts" on the login page:
`admin`, `analyst`, `viewer`, `filer`. Screenshots of every screen: `docs/SCREENSHOTS.md`.

Before a bank start, set LDAP and, when RFI email is required, Graph. The checklist is in the README section
[What to set before you run](../README.md#what-to-set-before-you-run). On an open alert, Notes, Attachments, and RFI
are separate tabs. Create RFI: type a name or email in Sender or To, then select a match.

## 7b. API and React front end (prototype)

A second UI: `ctr_api/` (FastAPI over the same Python logic, signed login tokens, role checks) and `ctr_web/` (React + TypeScript). It has the alerts queue
(search, filters, paging, sorting), the alert work item with regulation references, edit and save (analyst/admin), Missed CTRs and Ask the regulations.

```bash
cd ctr_web && npm install && npm run build && cd ..          # Node 20 or later; the build output ctr_web/dist is git-ignored
export CTR_API_SECRET='choose-a-long-random-string'            # signs login tokens (or put it in your env file)
.venv/bin/python -m uvicorn ctr_api.main:app --port 8000       # open http://localhost:8000, API docs at /api/docs
```

Front-end work: `npm run dev` in `ctr_web/` (port 5173, proxies `/api` to port 8000). Tests: `tests/test_api.py` (API) and `python tools/e2e_react.py`,
`tools/e2e_react_edit.py` (real browser, need Playwright and Chrome, run from the repo root with the API up). The queue view is cached for
`CTR_API_VIEW_TTL_SECONDS` (30) and alert holds are re-validated at most every `CTR_API_HOLD_REFRESH_SECONDS` (300). What is still missing for a real replacement of
Streamlit is listed in `docs/UI_AND_XML_OPTIONS.md` section 3.

## 7c. Java XML engine (optional)

The CTRX XML can be rendered by Java instead of Python. Python still decides the cases and loads the data; Java renders the XML and the output must be
byte-identical to the Python builder (the reference). Needs a JDK 17 or later (no Maven or Gradle):

```bash
./java-xml/build.sh                                          # optional: compiles to java-xml/out (done automatically on first use if javac exists)
export CTR_XML_ENGINE=auto                                   # default: Java if available, else Python with a warning; python = force Python; java = strict
                                                             # CTR_XML_JAVA_CLASSES / CTR_JAVA / CTR_JAVAC to point elsewhere
.venv/bin/python -m ctr_a2a.orchestrator --batch-id MY-BATCH --data data/ui_multidate --simulate-approval
```

The e-file agent then calls `ctr_fincen_xml_java.py`, and the file is still validated by the Python XSD and business-rule checks. Java can also validate:
`java -cp java-xml/out ctr.xml.CtrxValidator schemas/fincen ctrx FILE.xml`. Tests: `tests/test_java_xml.py` and `tests/test_java_xml_builder.py` (byte-for-byte
equality on three fixtures, an amendment case, and special characters). If you change `ctr_fincen_xml.py`, change `java-xml/src/ctr/xml/CtrxBuilder.java` the same way, or the
builder test fails. Details and what is not ported yet: `java-xml/README.md`.

## 8. Oracle vector store (optional)

### 8.1 Start the database

```bash
export ORACLE_PWD='<choose a throwaway password; do not reuse a real one>'
docker compose -f deploy/docker-compose.oracle.yml up -d
docker compose -f deploy/docker-compose.oracle.yml ps          # first start takes several minutes; wait for "healthy"
```

The first start creates the container database `FREE` and the pluggable database `FREEPDB1`. `ORACLE_PWD` becomes
the password of `SYS`, `SYSTEM` and `PDBADMIN`. It is read only when the data volume is first created; to change
it later you must remove the volume (`docker compose ... down -v`, which deletes the data).

### 8.2 Create the application user (schema)

Do not run the app as `SYSTEM`: its tablespace cannot hold `VECTOR` columns (ORA-43853), and the app should have
minimal rights anyway. In Oracle a user *is* a schema, so creating the user creates the schema.

```bash
export ORACLE_APP_PWD='<choose another throwaway password>'
docker exec -i oracle-vector-db sqlplus -s "system/${ORACLE_PWD}@localhost:1521/FREEPDB1" <<EOF
CREATE USER ctr_rag IDENTIFIED BY "${ORACLE_APP_PWD}" DEFAULT TABLESPACE USERS QUOTA 200M ON USERS;
GRANT CREATE SESSION, CREATE TABLE, CREATE SEQUENCE TO ctr_rag;
EXIT;
EOF
```

Check it: `docker exec -i oracle-vector-db sqlplus -s ctr_rag/"${ORACLE_APP_PWD}"@localhost:1521/FREEPDB1 <<< "select user from dual;"`

`CREATE SESSION`, `CREATE TABLE` and `CREATE SEQUENCE` (the ledger uses identity columns) are all it needs; do not grant DBA.


### 8.3 Create the table, load the regulation chunks, search

The table DDL is the `DDL` string in `ctr_vector_oracle.py`. The live test creates it, loads all chunks and searches:

```bash
.venv/bin/pip install sentence-transformers
export CTR_ORACLE_DSN=localhost:1521/FREEPDB1 CTR_ORACLE_USER=ctr_rag CTR_ORACLE_PASSWORD="$ORACLE_APP_PWD"
.venv/bin/python -m pytest -q -s tests/test_vector_oracle_live.py
```

To load only (no test): from a Python shell, `from ctr_vector_oracle import OracleVectorStore, ingest_from_keyword_index`,
then `ingest_from_keyword_index(OracleVectorStore.from_env())`. To query: `OracleVectorStore.from_env().search("your question", 3)`.

Verify in SQL: `select count(*) from FINCEN_DOCUMENT_VECTORS;` (expect about 395) as `ctr_rag`.

### 8.4 If the embedding model cannot be downloaded

`huggingface.co` may be blocked. The live test then falls back to a stand-in embedder, which proves the Oracle path
but not retrieval quality. For real retrieval: download `sentence-transformers/all-MiniLM-L6-v2` on a machine that
can, copy the folder to the target, load from that path, and set `HF_HUB_OFFLINE=1`. This is how it must work in an
air-gapped bank.

## 9. Optional extras

| Task | Command |
|---|---|
| Rebuild the keyword retrieval index after adding documents | `.venv/bin/python -c "import ctr_rag; ctr_rag.build_index(force=True)"` |
| Rebuild the search index for alerts | `.venv/bin/python ctr_search.py` |
| Reconcile a batch | `.venv/bin/python ctr_reconciliation.py --batch-id MVP-1 --expected data/mvp_spec/expected_mvp_summary.json` |
| Traceability report | `.venv/bin/python ctr_registry.py` |
| Benchmark | `.venv/bin/python benchmark.py --runs 5 --warmups 1` (configs defined in README) |
| Run the daily CTR process from ETL tables | `.venv/bin/python -m ctr_daily --env-file config/env/uat.env --batch-id BANK-2026-12-21 --business-date 2026-12-21` |
| Extract the bank source tables to CSV | `.venv/bin/python ctr_source.py --env-file config/env/uat.env --extract data/extract --business-date 2026-12-21` |
| Regenerate the DDL scripts after a schema change | `.venv/bin/python deploy/generate_ddl.py` (a test fails if they drift) |
| Retake the UI screenshots | `.venv/bin/python tools/capture_screenshots.py` (UI running; needs Playwright and Chrome) |

## 10. Stop and clean up

```bash
docker compose -f deploy/docker-compose.oracle.yml down        # keep data
docker compose -f deploy/docker-compose.postgres.yml down
# add -v to delete the data volumes too
```

## 11. How the team should work on this code

### Branching and review
- `main` is protected: nobody pushes to it directly, nobody force-pushes. Everything goes through a pull request.
- One short-lived branch per change: `feature/...`, `fix/...`, `docs/...`. Keep pull requests small (one concern).
- Every pull request needs: green tests, one reviewer who did not write it, and a description saying what changed,
  why, and how it was tested. A template is in `.github/pull_request_template.md`.
- Squash-merge, so `main` reads as one commit per change. Delete the branch after merge.

### Who must sign off on what
| Change | Needs |
|---|---|
| Rules (`rules/ctr_rules.json`, anything in `ctr_agent.py`, `ctr_mvp/engine.py`) | A compliance reviewer, plus tests with the expected amounts worked out independently, not copied from the output |
| New or updated regulatory document (`rag-documents/`) | Record URL, version, retrieval date and SHA-256 in `rag-documents/MANIFEST.md`; never edit or fabricate a document |
| Official XSD files (`schemas/fincen/`) | Never modify. Replace only with a newer official file, with the hash recorded |
| Anything touching real filing (`ctr_sdtm.py`) | Security and compliance approval; it stays disabled in every repo config |
| UI changes | A screenshot in the pull request; update `docs/SCREENSHOTS.md` when screens change |

### Rules of the road
1. **Deterministic first.** Eligibility is decided by rules, never by an LLM or by retrieval. RAG explains and cites.
2. **Threshold is strictly greater than $10,000**; cash-in and cash-out are never netted.
3. **No PII anywhere.** Logs go through `ctr_logging.py` (field allowlist). Detection, aggregation, and alert agents write transaction keys plus total/processed/pending counts to `logs/`. Do not add fields to the allowlist casually.
4. **No secrets in the repo.** Passwords, tokens, keys and `CTR_SDTM_*` come from the environment or the bank vault. If one is
   committed, rotate it; deleting the commit is not enough.
5. **Tests with every change.** A new rule needs a test that fails without it. Keep the suite green on a clean database.
6. **Document honestly.** If something is partial or unverified, the README gap list and the traceability view must say so.

### How to add or change a rule (checklist)
1. Find the source: the regulation text or FinCEN guidance must be on file (`rag-documents/`, listed in `MANIFEST.md`).
2. Add the rule to `ctr_registry.RULES` with its source section and honest status (IMPLEMENTED or PARTIAL).
3. Implement it (config in `rules/ctr_rules.json` when it is a parameter; code when it is logic). Rule sets are versioned
   by effective date; add a new version rather than editing history.
4. Write the test first, with independently derived expectations.
5. If it produces counts, record them in `rule_execution_audit` (`ctr_audit.record_rule_execution`).
6. Run `.venv/bin/python ctr_registry.py` and commit the updated traceability report.
7. Update the README status table and open the pull request with the compliance reviewer tagged.

### Suggested ownership (adapt to the team)
| Area | Files | Owner role |
|---|---|---|
| Rules and aggregation | `ctr_agent.py`, `ctr_mvp/`, `rules/` | Detection engineer + compliance SME |
| FinCEN XML, schemas, acknowledgements | `ctr_fincen_*.py`, `ctr_efile.py`, `schemas/` | Filing engineer |
| Agents and orchestration | `ctr_a2a/` | Platform engineer |
| Ledger and search | `ctr_postgres.py`, `ctr_search.py`, `ctr_audit.py` | Data engineer |
| RAG and documents | `ctr_rag.py`, `ctr_vector_oracle.py`, `rag-documents/` | Data engineer + compliance SME |
| UI (Streamlit) | `ctr_ui/` | UI engineer |
| API and React UI | `ctr_api/`, `ctr_web/`, `tools/e2e_react*.py` | UI engineer |
| Java XML engine | `java-xml/`, `ctr_fincen_xml_java.py` | Filing engineer (keep in step with `ctr_fincen_xml.py`) |
| Settings and bank source tables | `ctr_env.py`, `config/env/`, `ctr_source.py`, `deploy/ddl/` | Data engineer + DevOps |
| Pipeline and deployment | `docs/ci/`, `docs/deploy/`, `deploy/` | DevOps |
Add a `CODEOWNERS` file with real team handles once owners are named, so reviews are requested automatically.

### Definition of done
Tests pass on a clean database; no PII or secrets; README and traceability updated; screenshot for UI changes;
reviewed by someone else; the pipeline (when enabled) is green.

### Environments
- **Local**: this guide.
- **CI**: the draft pipeline in `docs/ci/github-actions-ci.yml.draft` (copy to `.github/workflows/ci.yml`).
- **UAT / production in the bank**: deploy from the pipeline artifact on bank infrastructure with secrets from the bank
  vault. See `docs/BANK_DEPLOYMENT.md` for the open items (real login, encryption, restart handling, load test).

## 12. Common problems

| Symptom | Cause and fix |
|---|---|
| `connection refused` on 5434 | Postgres not running (step 4), or `CTR_DATABASE_URL` points elsewhere |
| `database "ctr_poc" does not exist` | You set `CTR_DATABASE_URL`, so the app does not create it. Create it, or use the compose file |
| `ModuleNotFoundError: ctr_ui` | Run commands from the repo root with `.venv/bin/python` |
| UI shows "no ledger / no batches" | Process a batch (step 6) |
| `ORA-01017 invalid credential` | Wrong password, or the Oracle volume was created with an earlier `ORACLE_PWD`. `down -v` and start again |
| `Oracle thick mode needs Instant Client` / `DPI-1047` | Install Instant Client Basic and set `CTR_ORACLE_CLIENT_LIB` |
| Oracle ledger tables missing after login as `ctr_app` | Set `CTR_DB_SCHEMA=CTR`. `CTR_APP` starts in its own empty schema |
| `ORA-43853 VECTOR type cannot be used in ... SYSTEM` | You connected as `SYSTEM`. Use the `ctr_rag` user (8.2) |
| `ORA-01031 insufficient privileges` on CREATE TABLE | Missing grant. Re-run 8.2 |
| Model download fails (`huggingface.co`) | Step 8.4 |
| `PermissionError ... readable by other users` loading an env file | `chmod 600 config/env/<env>.env` |
| `missing tables ... deploy/ddl` | `CTR_DB_AUTO_DDL=false` but the DDL scripts were not run (or `CTR_DB_SCHEMA` is wrong) |
| API returns 401 after a restart | `CTR_API_SECRET` was not set, so tokens were signed with a random secret. Set it |
| API returns 503 / queue is slow the first time | Database unreachable, or the first queue load is validating holds (about 2 s per 100 alerts) |
| `CTR_XML_ENGINE=java but 'java' was not found` / `Java classes not found` | Install a JDK and run `./java-xml/build.sh`, or set `CTR_XML_ENGINE=python` (the default `auto` falls back to Python by itself) |
| Java builder test fails after a change to `ctr_fincen_xml.py` | Port the same change to `CtrxBuilder.java` (output must be byte-identical) |
| `test_saving_missing_tin_clears_p04a_validations` fails | Extra batches on `data/ui_multidate` polluted the shared ledger. Reprocess: `... orchestrator --batch-id CTR-UI-MULTIDATE --attempt-version v4 --data data/ui_multidate --simulate-approval` (use a new version each time) |
| Port 8181 busy during a batch | Another run is active; pass `--base-port 9000` |
| `ORA-12516 listener refused connection` | Too many sessions (Oracle Free is small). Lower `CTR_ORACLE_POOL_MAX`, or run fewer processes |
| `ORA-01950 no privileges on tablespace` | `ALTER USER ctr_rag QUOTA UNLIMITED ON USERS;` |
| Oracle has thousands of `T_..__` tables | Scratch ledgers from tests/benchmarks: `python ctr_oracle.py --drop-scratch-ledgers` |
