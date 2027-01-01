# Bank source tables (CORE / REFERENCE)

The bank's EDW tables feed the CTR engine. The column lists were transcribed from the data-dictionary screenshots the team
shared and live in one place, `ctr_source.py` (`SPEC`). The DDL scripts (`deploy/ddl/*/09-11`) and the extract are generated from it.

| Table | Columns |
|---|---|
| `CORE.PARTY` (24) | PARTY_KEY, ADDITIONAL_INFO, NAICS_CD, OCCUPATION, PARTY_FIRST_NAME, PARTY_LAST_NAME, PARTY_MIDDLE_NAME, PARTY_NAME_SUFFIX, PRIMARY_PARTY_ID, ID_TYPE, ROW_UPDATE_DATE, TIN, IS_INDIVIDUAL, PRODUCT_TYPE, BIRTH_INCORP_DATE, PARTY_EMAIL_ADDRESS, PARTY_GENDER, PARTY_ID_ISSUED_BY_COUNTRY, PARTY_ID_ISSUED_BY_STATE, ID_TYPE_OTHER_DESC, TIN_TYPE, PARTY_PHONE_EXTENSION, PARTY_PHONE_NUMBER, CUSTOMER_DATA_SOURCE_ID |
| `CORE.PARTY_ACCOUNT_RELATIONS` (4) | ACCOUNT_KEY, PARTY_KEY, RELATION_TYPE_CD, ROW_UPDATE_DATE |
| `CORE.PARTY_ADDRESS` (13) | PARTY_KEY, ADDRESS_TYPE_CD, ADDRESS_LINE_1..3, APARTMENT_SUITE_NUM, BUILDING_NUM, CITY, COUNTRY_CD, ROW_UPDATE_DATE, STATE_PROVINCE, STREET, ZIP_CODE |
| `CORE.ACCOUNT` (12) | ACCOUNT_KEY, ACCT_FIRST_NAME, ACCT_LAST_NAME, ACCT_MIDDLE_NAME, ACCT_NUM, PRIMARY_PARTY_KEY, ROW_UPDATE_DATE, ACCT_CLOSE_DATE, ACCT_OPEN_DATE, ACCT_ADDITIONAL_INFO, IS_IOLTA, IS_PAYROLL_DISBURSEMENT |
| `CORE.BRANCH` (22) | BRANCH_KEY, ADDITIONAL_INFO, APARTMENT_SUITE_NUM, BRANCH_CD, BRANCH_EIN_SSN, BRANCH_NAME, BUILDING_NUM, CITY, ORGANIZATION_KEY, REGULATOR_CD, STATE_PROVINCE, STREET, ZIP_POSTAL_CODE, BRANCH_ALTERNATE_NAME, TYPE_OF_FINANCIAL_INSTITUTION, TYPE_OF_FI_OTHER, FI_ID_NUMBER_TYPE, FI_ID_NUMBER, IS_MONEY_ROOM, GAMING_FI_TYPE_CD, GAMING_FI_TYPE_OTHER, COUNTRY_CD |
| `REFERENCE.TRANSACTION_TYPE` (4) | TRANS_TYPE_CD, IS_CTR_REPORTABLE, IS_MIL_REPORTABLE, TRANS_TYPE_DESC |
| `REFERENCE.TRANSACTION_TYPE_MAPPING` (2) | TRANS_TYPE_CD, FLAG_CD |
| `CORE.TRANSACTIONS` (39) | TRANSACTION_KEY, ACCOUNT_KEY, EXECUTER_PARTY_KEY, EXECUTION_BRANCH_KEY, IS_INGESTED_CTR, IS_ARMORED_CAR, IS_MAIL_DEPOSIT, IS_ATM_DEPOSIT, IS_NEGOTIABLE_INSTRUMENT_PURCHASE, IS_TRANS_TYPE_OTHER, IS_OTHER_NON_TELLER, INGEST_CTR_KEY, ROW_UPDATE_DATE, TRANS_TYPE_CD, OTHER_TRANS_TYPE_DESC, TRANSACTION_DATE_TIME, MIL_AGG_KEY, CTR_AGG_KEY, IS_LATE_CORRECTION, CASH_IN_AMOUNT, INSTRUMENT_TYPE, CASH_OUT_AMOUNT, INSTRUMENT_SERIAL_START, INSTRUMENT_AMOUNT, INSTRUMENT_SERIAL_END, TIN_FOR_DEPOSIT, MIL_CTR_INDICATION, IS_BOLD, FOREIGN_CASH_IN, FOREIGN_CASH_OUT, ACCOUNT_FOR_DEPOSIT, INGEST_SOURCE_REPORT_TYPE, FOREIGN_COUNTRY_CD, FOREIGN_COUNTRY_DESC, IS_NIGHT_DEPOSIT, IS_DELETED, ACCT_CURRENCY_AMOUNT, IS_SHARED_BRANCHING, IS_UNMATCHED |

ETL loads these tables. The daily CTR process reads them. In the bank these tables already exist: skip `09_source_schemas_dba.sql` and `10_source_tables.sql`, and grant `SELECT` with `11_source_grants.sql`. Vendor `CTR_%` work tables from other products are idea/reference only and are not created here.
Cash amounts use original names `CASH_IN_AMOUNT` and `CASH_OUT_AMOUNT`. Conductor is `EXECUTER_PARTY_KEY`. Branch is `EXECUTION_BRANCH_KEY`.

## How the data reaches the engine

`python -m ctr_daily --batch-id CTR-YYYYMMDD [--business-date YYYY-MM-DD]` reads the ETL tables, writes the engine CSV folder, then runs
detection, aggregation, alert creation, consolidation and alert distribution onto the investigator queue.

`python ctr_source.py --extract <folder> [--business-date YYYY-MM-DD]` is the extract-only step. It writes the CSV files the engine already
understands (`parties.csv`, `accounts.csv`, `branches.csv`, `relationships.csv`, `transactions.csv`, and an empty `exemptions.csv`,
because no exemption table was shown). When a business date is given, `CORE.TRANSACTIONS` is read with a date window on
`TRANSACTION_DATE_TIME` (`CORE.TRANSACTIONS_TXN_DT_IX`) and streamed in chunks. The rules, XML, UI and audit stay unchanged.

ETL load of a 5–10 lakh day is a bulk insert into these same CORE tables. The local stand-in is
`python ctr_source.py --load-scale 500000 --business-date YYYY-MM-DD` (DEV ONLY).

Detection, aggregation, consolidation and alert distribution stay in Python. Java remains the CTRX XML engine when a JDK is present.

| Engine field | Source |
|---|---|
| party_id, party_type | PARTY_KEY; Individual when IS_INDIVIDUAL = 1, else Entity |
| legal_name | first + last name for individuals; PARTY_LAST_NAME (else first) for entities |
| address, city, state, zip, country | first PARTY_ADDRESS row of the party (ordered by ADDRESS_TYPE_CD): ADDRESS_LINE_1 (else BUILDING_NUM + STREET), CITY, STATE_PROVINCE, ZIP_CODE, COUNTRY_CD |
| tin / tin_type / date_of_birth | TIN / TIN_TYPE / BIRTH_INCORP_DATE |
| identification_* | ID_TYPE, PRIMARY_PARTY_ID, PARTY_ID_ISSUED_BY_STATE |
| account | ACCOUNT_KEY, ACCT_NUM, PRIMARY_PARTY_KEY, ACCT_OPEN_DATE; status Closed when ACCT_CLOSE_DATE is set |
| branch | BRANCH_KEY, BRANCH_NAME, STREET, CITY, STATE_PROVINCE, ZIP_POSTAL_CODE, COUNTRY_CD, BRANCH_EIN_SSN, ORGANIZATION_KEY, FI_ID_NUMBER, REGULATOR_CD |
| relationship_type | RELATION_TYPE_CD (the engine expects OWNER, JOINT_OWNER, AUTHORIZED_SIGNER, POWER_OF_ATTORNEY, EMPLOYEE, COMMON_OWNER; map the bank's codes in the table or in `extract()`) |
| transaction_id, business_date, time | TRANSACTION_KEY; date and time from TRANSACTION_DATE_TIME |
| account, branch, conductor | ACCOUNT_KEY, EXECUTION_BRANCH_KEY, EXECUTER_PARTY_KEY |
| cash-in / cash-out | CASH_IN_AMOUNT / CASH_OUT_AMOUNT; both sides on one row become two engine rows so they are never netted |
| channel | ATM, Night Deposit, Mail, Armored Car, Other or Teller from the matching IS_* flag |
| skipped rows | IS_DELETED = 1 or IS_UNMATCHED = 1 |

Not used yet: `REFERENCE.TRANSACTION_TYPE.IS_CTR_REPORTABLE` and `TRANSACTION_TYPE_MAPPING.FLAG_CD` are read but do not change the rules. The
rules stay deterministic and configured in `rules/ctr_rules.json`; wiring those flags in needs a compliance decision. `account_type` is
not a column in `CORE.ACCOUNT`, so it is left blank. Environment: `CTR_SOURCE_CORE_SCHEMA` (default `CORE`), `CTR_SOURCE_REFERENCE_SCHEMA`
(default `REFERENCE`).

Verified: on PostgreSQL 17 the synthetic fixture was loaded into these tables and extracted again; the row counts matched and the engine
produced the same group decisions (31+2+2+2) and validation count as from the original CSV files. The Oracle scripts in
`deploy/ddl/oracle/09_source_schemas_dba.sql`, `10_source_tables.sql` and `11_source_grants.sql` create the same `CORE` /
`REFERENCE` tables. Run them as SYSTEM after the ledger scripts if you want the extract path. The sample CSV workflow does not need them.

Oracle thick-mode ETL scale on this machine (`localhost:1521/FREEPDB1`): 500,000 `CORE.TRANSACTIONS` loaded in 12.6 s and extracted
for that business date in 14.8 s; 1,000,000 rows loaded in 103.8 s (including clearing the prior 1,000,000) and extracted in 31.4 s.
With 1,000,000 rows in the table, a one-day extract still returned only that day's 500,000 rows.

# Transcription review (SOURCE_TABLES_REVIEW)

The photos were angled and blurry. **Column names and order are read reliably; lengths and NOT NULL flags are not.** What was assumed:

- Key columns (`*_KEY`, `TRANS_TYPE_CD`) are NOT NULL; everything else nullable.
- VARCHAR2 lengths: keys 50; names 150 (35 for PARTY_NAME_SUFFIX); address lines 255; TIN 25; state/country 50; zip 50; phone 50; free text 255.
  Several of these were clearly different in the photo (values such as 35, 24, 20, 10, 9, 8, 6, 3, 2, 1 were visible but their column could not be matched).
- `BIRTH_INCORP_DATE` is read as VARCHAR2(50); the other `*_DATE` columns as DATE; `IS_*` flags as NUMBER.
- Primary keys were added by us (PARTY_KEY, ACCOUNT_KEY, BRANCH_KEY, the three relation columns, TRANS_TYPE_CD); the bank's real constraints may differ.

**Action for the team:** compare `ctr_source.py` `SPEC` with the real data dictionary (paste it as text if possible), correct any length, then run
`python deploy/generate_ddl.py` to regenerate the scripts.
