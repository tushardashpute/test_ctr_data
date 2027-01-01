# Configuration (environment variables) and database scripts

Nothing about the database is hard-coded. Every connection setting comes from an environment variable, so a bank
can point the application at an existing database and schema. **Never commit values; inject them from your secret manager.**
**One env file per environment**: copy `config/env/<dev|uat|prod>.env.example` to `<env>.env` (git-ignored, `chmod 600`) and pass it to the main job with
`--env-file PATH` or `CTR_ENV_FILE=PATH`, e.g. `python -m ctr_a2a.orchestrator --env-file config/env/uat.env ...` or
`streamlit run ctr_ui/app.py -- --env-file config/env/uat.env`. The agents the orchestrator starts inherit the values. A variable already
set in the real environment overrides the file, so a secret manager or CI can supply the password. The loader is `ctr_env.py`; the examples hold placeholders only.

## Database

| Variable | Default | Meaning |
|---|---|---|
| `CTR_DB_BACKEND` | `postgres` | `postgres` or `oracle` |
| `CTR_DATABASE_URL` | local dev URL | PostgreSQL connection URL, `postgresql://user:***@host:port/db` |
| `CTR_DB_REQUIRE_ENV` | `false` | `true` = refuse to start if `CTR_DATABASE_URL` is not set (use in the bank so the dev default is never used) |
| `CTR_ORACLE_DSN` | – | Oracle `host:port/service` (or TNS alias) |
| `CTR_ORACLE_USER`, `CTR_ORACLE_PASSWORD` | – | Oracle login (the application user) |
| `CTR_ORACLE_CLIENT_LIB` | auto-detect | Instant Client directory for python-oracledb **thick** mode. Required if Instant Client is not in a standard location |
| `CTR_ORACLE_POOL_MAX` | `6` | connections per process |
| `CTR_DB_SCHEMA` | login's own schema | existing schema/owner holding the tables. PostgreSQL: `search_path` is set to it. Oracle: `ALTER SESSION SET CURRENT_SCHEMA`. Required for Oracle when the login is `CTR_APP` and the tables are owned by `CTR` |
| `CTR_DB_AUTO_DDL` | `true` | `false` = the application never runs DDL; it only checks that the tables exist and tells you which are missing. Use with the scripts in `deploy/ddl/` |
| `CTR_UI_SEED_DEMO_USERS` | `true` | `false` = do not create the demo UI accounts |
| `CTR_POC_DB` | `data/runtime/ctr_poc.sqlite` | name of the ledger. The default maps to the main schema; any other value creates a separate scratch ledger (needs CREATE TABLE, so test use only) |
| `CTR_POC_DATA` | `data/` | input data folder |

## Bank source tables (optional)

| Variable | Default | Meaning |
|---|---|---|
| `CTR_SOURCE_CORE_SCHEMA` | `CORE` | schema holding PARTY, ACCOUNT, BRANCH, PARTY_ADDRESS, PARTY_ACCOUNT_RELATIONS, TRANSACTIONS |
| `CTR_SOURCE_LOAD_USER` | – | login that may write CORE/REFERENCE for `--load-demo`; the application login is read-only |
| `CTR_SOURCE_LOAD_PASSWORD` | – | password for `CTR_SOURCE_LOAD_USER` |
| `CTR_SOURCE_REFERENCE_SCHEMA` | `REFERENCE` | schema holding TRANSACTION_TYPE, TRANSACTION_TYPE_MAPPING |

They are read with the same database login (`python ctr_source.py --extract ...`). See [SOURCE_TABLES.md](SOURCE_TABLES.md).
The bank already owns these ETL tables. Do not recreate them. Grant `SELECT` to the application login.

## LDAP login and RFI directory search

Create RFI Sender and To search the directory as the user types a name or email, then let the user select a match. On a laptop with `CTR_AUTH_MODE=local`, the same search uses the demo users and the party emails on the alert.

| Variable | Default | Meaning |
|---|---|---|
| `CTR_AUTH_MODE` | `local` | `local` = ledger/demo accounts. `ldap` = bank directory only. `ldap_then_local` = LDAP first, then ledger accounts |
| `CTR_LDAP_URL` | – | `ldaps://host:636` or `ldap://host:389`. Alias: `LDAP_HOST` + `LDAP_PORT` + `USE_SSL` |
| `CTR_LDAP_HOST`, `CTR_LDAP_PORT`, `CTR_LDAP_USE_SSL` | `636` / `true` when SSL | used when `CTR_LDAP_URL` is empty. Aliases: `LDAP_HOST`, `LDAP_PORT`, `USE_SSL` |
| `CTR_LDAP_BASE_DN` | – | search base, for example `DC=bank,DC=example`. Alias: `SEARCH_BASE` |
| `CTR_LDAP_BIND_DN`, `CTR_LDAP_BIND_PASSWORD` | – | service account used to find the user and to search people. Prefer the secret manager for the password. Aliases: `BIND_USER`, `BIND_PASSWORD` |
| `CTR_LDAP_USER_SUBTREE` | `true` | search the user base and its children. Alias: `USER_SUBTREE` |
| `CTR_LDAP_ROLE_BASE`, `CTR_LDAP_ROLE_SUBTREE` | search base / `true` | nested group search. Aliases: `ROLE_BASE`, `ROLE_SUBTREE` |
| `CTR_LDAP_USER_DN_TEMPLATE` | – | optional direct bind, for example `{username}@bank.example`, when no service account is used |
| `CTR_LDAP_USER_FILTER` | AD user filter | `{username}` is replaced with the typed login after LDAP escaping |
| `CTR_LDAP_MAIL_ATTR` | `mail` | mailbox used as the RFI From address |
| `CTR_LDAP_UPN_ATTR` | `userPrincipalName` | used when `mail` is empty |
| `CTR_LDAP_NAME_ATTR` | `displayName` | name shown in the UI |
| `CTR_LDAP_GROUP_ATTR` | `memberOf` | groups used to choose the CTR role |
| `CTR_LDAP_ADMIN_GROUP`, `CTR_LDAP_ANALYST_GROUP`, `CTR_LDAP_FILER_GROUP`, `CTR_LDAP_VIEWER_GROUP` | – | group DN or CN. Highest matching role wins |
| `CTR_LDAP_DEFAULT_ROLE` | empty | leave empty so a user with no CTR group cannot sign in |
| `CTR_LDAP_TIMEOUT_SECONDS` | `10` | directory timeout. Alias: `TIMEOUT_SECONDS` |
| `CTR_LDAP_NESTED_GROUPS` | `false` | `true` = also read nested Active Directory groups |
| `CTR_LDAP_START_TLS` | `false` | `true` = StartTLS on `ldap://` |
| `CTR_LDAP_TLS_VERIFY` | `true` | `false` only for a lab directory |
| `CTR_LDAP_CA_CERT` | – | bank CA file when the directory certificate is private. Alias: `CA_FILE` |

The same names can be set in `config/env/<env>.env` or exported in the shell. A value already in the environment wins over the file.

## Microsoft Graph RFI email

| Variable | Meaning |
|---|---|
| `CTR_GRAPH_TENANT_ID` | Microsoft Entra tenant |
| `CTR_GRAPH_CLIENT_ID` | app registration client id (supplied at application time) |
| `CTR_GRAPH_CLIENT_SECRET` | app registration client secret (supplied at application time; never commit) |
| `CTR_GRAPH_AUTHORITY` | login host. Default `https://login.microsoftonline.com`. Alias: `GRAPH_AUTHORITY` |
| `CTR_GRAPH_ENDPOINT` | Graph API root. Default `https://graph.microsoft.com/v1.0`. Bank QA uses `https://graph.microsoft.us/v1.0`. Alias: `GRAPH_ENDPOINT` |
| `CTR_GRAPH_TIMEOUT` | token and send timeout in seconds. Default `30` |
| `CTR_GRAPH_SENDER_MODE` | `user` (default) sends as the Sender chosen on Create RFI. That mailbox starts as the signed-in user and can be changed from directory search. `rfi_mailbox` sends as `CTR_GRAPH_RFI_MAILBOX` |
| `CTR_GRAPH_RFI_MAILBOX` | shared RFI mailbox. Used when sender mode is `rfi_mailbox`, or when Create RFI has no usable Sender mailbox. Alias: `GRAPH_RFI_MAILBOX` |
| `CTR_GRAPH_ADMIN_EMAIL` | optional reply-to address on the Graph message. Alias: `GRAPH_ADMIN_EMAIL` |
| `CTR_GRAPH_PROXY_TYPE` | `none` (default) or `http`. Alias: `GRAPH_PROXY_TYPE` |
| `CTR_GRAPH_PROXY_HOST` | proxy host when the proxy type is `http`. Alias: `GRAPH_PROXY_HOST` |
| `CTR_GRAPH_PROXY_PORT` | proxy port. Default `8080`. Alias: `GRAPH_PROXY_PORT` |

The app uses client credentials against Microsoft Graph `sendMail`. With `CTR_GRAPH_SENDER_MODE=user`, Graph sends as the Sender mailbox chosen on Create RFI. That mailbox starts as the signed-in user's mail or userPrincipalName. The app registration needs application permission `Mail.Send` for that mailbox. Until the three Graph app settings are set, Create RFI stores the row locally and does not send mail.

## API, front end and XML engine

| Variable | Default | Meaning |
|---|---|---|
| `CTR_ENV_FILE` | – | env file to load (same as `--env-file PATH`) |
| `CTR_API_SECRET` | random per start | signs API login tokens; set it so tokens survive a restart |
| `CTR_API_VIEW_TTL_SECONDS` | `30` | how long the API reuses the queue data |
| `CTR_API_HOLD_REFRESH_SECONDS` | `300` | minimum time between full re-validations of alert holds |
| `CTR_XML_ENGINE` | `auto` | `auto` = Java if a JDK is present (else Python, with a warning); `java` = strict; `python` = force Python |
| `CTR_XML_JAVA_CLASSES` | `java-xml/out` | compiled Java classes (`java-xml/build.sh`) |
| `CTR_JAVA` | `java` | Java executable |
| `CTR_XML_BIND` | `127.0.0.1` | address of the Java validator HTTP service |

## Agents and filing

| Variable | Meaning |
|---|---|
| `CTR_HEARTBEAT_SECONDS`, `CTR_HEARTBEAT_TIMEOUT_SECONDS` | agent health-check timing |
| `CTR_SDTM_ENABLED` | `true` to allow a real FinCEN upload (default off; also needs `--sdtm --confirm-real-filing`) |
| `CTR_SDTM_HOST`, `_PORT`, `_USERNAME`, `_KEY_PATH`, `_KEY_PASSPHRASE`, `_PASSWORD`, `_HOST_KEY_FINGERPRINT`, `_SUBMIT_DIR`, `_ACK_DIR` | SDTM connection; host-key fingerprint is mandatory |

## Pointing at an existing bank database

1. DBA runs `deploy/ddl/<backend>/00_*` (skip the schema/owner part if the bank already has one) and creates the application login.
   Oracle `00` creates users `CTR` and `CTR_APP`.
2. Schema owner runs `01_ledger`, `02_search_index`, `03_grants` (Oracle 23ai+ only: `04_vector_store`).
   The top of each script lists the tables or grants it creates. Re-run `01_ledger` after code changes so notes, attachments, and RFI/Graph columns stay current. Optional source tables are `09`, `10`, `11`.
3. Set, for the application only (the app login has DML rights but cannot change tables):

```
CTR_DB_BACKEND=oracle            # or postgres
CTR_ORACLE_DSN=...  CTR_ORACLE_USER=...  CTR_ORACLE_PASSWORD=...     # or CTR_DATABASE_URL=...
CTR_ORACLE_CLIENT_LIB=...            # Instant Client folder; Oracle uses thick mode
CTR_DB_SCHEMA=<owner schema>
CTR_DB_AUTO_DDL=false
CTR_UI_SEED_DEMO_USERS=false
CTR_DB_REQUIRE_ENV=true          # PostgreSQL
CTR_AUTH_MODE=ldap
CTR_LDAP_URL=ldaps://ldap.bank.example:636
# or LDAP_HOST=ldap.bank.example LDAP_PORT=636 USE_SSL=true
CTR_LDAP_BASE_DN=DC=bank,DC=example
CTR_LDAP_BIND_DN=CN=ctr-ldap,OU=Service,DC=bank,DC=example
CTR_LDAP_BIND_PASSWORD=...
CTR_LDAP_ADMIN_GROUP=CN=CTR-Admin,OU=Groups,DC=bank,DC=example
CTR_LDAP_ANALYST_GROUP=CN=CTR-Analyst,OU=Groups,DC=bank,DC=example
CTR_LDAP_FILER_GROUP=CN=CTR-Filer,OU=Groups,DC=bank,DC=example
CTR_LDAP_VIEWER_GROUP=CN=CTR-Viewer,OU=Groups,DC=bank,DC=example
```

The scripts are generated from the code (`python deploy/generate_ddl.py --schema <name> --app-user <login>`), and a test
fails if the committed scripts drift from the code. Scripts are re-runnable: `CREATE OR REPLACE` for helpers, `CREATE TABLE IF NOT EXISTS` for tables, then missing columns are added. Oracle scripts need 23ai or later.
The default names are schema `ctr` and application user `ctr_app`; use the generator flags to change them.

Verified: the scripts were applied on Oracle AI Database 26ai Free and on PostgreSQL 17, and a full batch was run with the
application login, `CTR_DB_AUTO_DDL=false` and `CTR_DB_SCHEMA` set.

Known limits: use of a non-default `CTR_POC_DB` needs CREATE TABLE. LDAP login is available through `CTR_AUTH_MODE=ldap`. Create RFI Sender and To search LDAP when the directory is configured, and search the local demo users and party emails when it is not. Set the bank values in the README section "What to set before you run" before starting the UI.
