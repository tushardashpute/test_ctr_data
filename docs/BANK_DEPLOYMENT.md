# Running this in a bank environment

Status: design notes plus an optional Oracle vector backend (`ctr_vector_oracle.py`, tested with fakes only).
Nothing here has been run against Oracle, Docker or a pipeline.

## Oracle vector store
- Use Oracle Database 23ai or later. The free container image `container-registry.oracle.com/database/free`
  is for development only (resource limits, no support); a bank deployment should use the bank's licensed
  Oracle 23ai/26ai. **Pin an exact version tag or digest**, not `:latest`.
- Do not use `SYSTEM` or `SYS` from the application. Create a schema user with `CREATE SESSION`, `CREATE TABLE`
  and a tablespace quota only. Credentials come from the bank's secret store via `CTR_ORACLE_DSN`,
  `CTR_ORACLE_USER`, `CTR_ORACLE_PASSWORD` (the sample passwords in the original notes are for a throwaway laptop only).
  The Python driver uses thick mode: install Oracle Instant Client and set `CTR_ORACLE_CLIENT_LIB`.
- Local trial, run by you in your own terminal (this assistant is not permitted to run Docker):
  `docker pull container-registry.oracle.com/database/free:<pinned-tag>`, start it bound to `127.0.0.1:1521`,
  create the user, run the `DDL` string in `ctr_vector_oracle.py`, then
  `OracleVectorStore.from_env()` and `ingest_from_keyword_index(store)`.
- Chunks are the existing section-level chunks (`§ 1010.313(b)`), not fixed 160-token windows, so each hit keeps a
  precise citation, document hash and source URL. Model: `sentence-transformers/all-MiniLM-L6-v2` (384 dims).
  In an air-gapped bank, copy the model files in and set `HF_HUB_OFFLINE=1`; do not download at runtime.
- Add an Oracle vector index only when the corpus is large; at this size exact search is fine.

## Bank-readiness checklist (not done yet)
- Authentication: set `CTR_AUTH_MODE=ldap` and the `CTR_LDAP_*` values (or the host/port aliases in `docs/CONFIGURATION.md`); never ship demo passwords. Create RFI Sender and To search that directory.
- RFI email: set `CTR_GRAPH_TENANT_ID`, `CTR_GRAPH_CLIENT_ID`, and `CTR_GRAPH_CLIENT_SECRET` at application time. Until those three are set, Create RFI stores the row and does not send mail. Re-run `01_ledger.sql` so the RFI columns exist when `CTR_DB_AUTO_DDL=false`.
- PII: the POC uses synthetic data. Real CTR data needs encryption at rest and in transit, field-level access
  control, and log review (the PII-safe logger is an allowlist, keep it that way).
- Real filing: `ctr_sdtm.py` stays disabled; enable only in the bank's approved environment, after UAT against
  FinCEN's test service, with dual approval.
- Audit and retention: the ledger tables for audit and 5-year retention exist; confirm them with compliance.
- Availability: the six agents have no supervised restart yet.
- Scale: Oracle ETL load/extract was measured at 5 lakh (load 12.6 s, extract 14.8 s) and 10 lakh (load 103.8 s including clear, extract 31.4 s). Daily detection of 5 lakh transactions / 2,500 alerts previously finished in about 4.3 minutes. A full 10 lakh detection-plus-alert run is still the remaining end-to-end timing.

## CI/CD with GitHub Actions
A draft pipeline is in `docs/ci/github-actions-ci.yml.draft` (kept out of `.github/workflows` on purpose, because
this assistant may not edit workflow files; copy it in yourself after review). Stages:
1. **test**: PostgreSQL service, load the UI batch, run pytest.
2. **security**: `pip-audit` for dependencies and a secret scan.
3. **guard-real-filing**: fails the build if `CTR_SDTM_ENABLED=true` appears in repository config.
4. **package**: build an artifact from `main` only.
5. **deploy-uat**: runs on a self-hosted runner inside the bank network, behind a protected GitHub Environment
   with required reviewers. Secrets live in the bank vault, not in GitHub. Production is a separate environment
   with change-management approval.

Open questions for the bank: GitHub Enterprise or on-prem runners only, artifact repository (Artifactory/Nexus)
instead of GitHub artifacts, container policy (some banks forbid Docker Desktop), and the approved base images.

## Trying the Oracle image locally
```bash
export ORACLE_PWD='<choose a throwaway password>'
docker compose -f deploy/docker-compose.oracle.yml up -d        # default image: ...database/free:latest
docker compose -f deploy/docker-compose.oracle.yml ps            # wait for "healthy" (a few minutes on first start)
export CTR_ORACLE_DSN=localhost:1521/FREEPDB1 CTR_ORACLE_USER=system CTR_ORACLE_PASSWORD="$ORACLE_PWD"
pip install sentence-transformers   # oracledb is already in requirements.txt
.venv/bin/python -m pytest -q tests/test_vector_oracle_live.py   # creates the table, ingests, searches
```
The live test skips itself unless `CTR_ORACLE_DSN` is set. Set `ORACLE_IMAGE` to a pinned tag or digest for the bank.

### Verified against a real Oracle (2026-12-29)
`container-registry.oracle.com/database/free:latest` pulled and started with the compose file; the live test passed
(table created, 395 chunks ingested, `VECTOR_DISTANCE` cosine search, top hit § 1010.313(b)). Findings:
- `SYSTEM` cannot hold `VECTOR` columns (ORA-43853, its tablespace is not automatic segment space management).
  Use a dedicated user on `USERS`: `CREATE USER ctr_rag IDENTIFIED BY "<secret>" DEFAULT TABLESPACE USERS QUOTA 200M ON USERS;`
  then `GRANT CREATE SESSION, CREATE TABLE TO ctr_rag;`.
- Identity columns need extra privileges (ORA-01031), so the table uses `CHUNK_ID` as its primary key instead.
- That run used a hashed bag-of-words stand-in for embeddings, because this machine could not reach huggingface.co.
  It proves the Oracle path, not MiniLM retrieval quality. Run the live test where the model can be downloaded
  (or copied in and `HF_HUB_OFFLINE=1`) to verify semantic retrieval.

## Application image (draft, built and smoke-tested)
`docs/deploy/Dockerfile.draft` (plus `dockerignore.draft`) builds the UI image: non-root user, no secrets baked in,
health check, real filing off. It was built from `python:3.13-slim` and its Streamlit health endpoint returned 200
when run, as user `ctr`. Copy both to the repo root as `Dockerfile` and `.dockerignore` after review, and swap in
the bank's approved base image (pinned by digest). The image needs a reachable PostgreSQL (`CTR_DATABASE_URL`);
without a processed batch the UI shows its empty state. Building it caught a broken `requirements.txt` line, now fixed.
