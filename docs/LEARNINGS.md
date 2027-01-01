# What we learned building the CTR POC

Written for: the engineering and compliance team that will continue the project.

**Use case.** A bank must file a Currency Transaction Report (CTR) with FinCEN when a person's cash in a business day is **more than $10,000**.
Cash-in and cash-out are counted separately and never netted. The rule is exact, so the same input must always give the same answer.

## 1. Rules engine: exact decisions belong in code
- **Definition:** a deterministic engine returns the same output for the same input.
- **Here:** `ctr_rules.py` / `ctr_agent.py` test `> $10,000` per business date and person, with conductor-level and multi-TIN aggregation. No LLM decides eligibility (the spec forbids it).
- **Measured:** about 1.2 ms for 100 transactions in-process.

## 2. A2A (Agent-to-Agent): isolation has a price
- **Definition:** separate agent programs each expose a service and call each other over HTTP with structured messages.
- **Here:** six agents (ports 8181-8186): detection, alerts, XML, validation, submission, acknowledgement, started by the orchestrator.
- **Gain:** failure isolation, checkpoints and recovery, idempotency keys (no duplicate alerts/filings on retry), heartbeats.
- **Cost:** the same 100 transactions take about 3.8 s through A2A (B), about 3.9 s with scenario RAG (C), 4.8 s with parallel partitions (D, speed-up 0.8). Parallelism only pays on much larger data (scale test still to do).

## 3. RAG: retrieval supports people, it does not decide
- **Definition:** Retrieval-Augmented Generation retrieves relevant passages from a document store and presents them, with citations, to a model or a person.
- **Here:** `ctr_rag.py` indexes FinCEN guides, eCFR sections and the FAQ (395 chunks, 10 sources); every hit has a section citation such as § 1010.313(b). No model is called.
- **Where it is used:** held/incomplete explanations and the acknowledgement format (agents); **new:** "Why this CTR?" references on each alert, regulation help on validation errors, and an "Ask the regulations" search (`ctr_guidance.py`).
- **Per-scenario reuse:** the same question for the same scenario type is retrieved once (about +115 ms overall in config C) and every lookup is audited in `rag_retrieval_audit`.
- **Honesty rule:** a document that is not on file (for example FIN-2012-G001) is never cited.
- **Oracle vector store:** embeddings (MiniLM, 384 dims) and `VECTOR_DISTANCE` search work on Oracle 26ai; retrieval quality was not measured because the model download was blocked (a stand-in embedder was used).

## 4. Ledger database: one SQL, two databases
- **Here:** PostgreSQL (default) or Oracle via `CTR_DB_BACKEND`; `ctr_oracle.py` translates the SQL (`ON CONFLICT` to `MERGE`, `LIMIT` to `FETCH FIRST`, types, identities).
- **Oracle lessons:** empty string is NULL; identity columns need `CREATE SEQUENCE`; Free needs connection pooling; `SYSTEM` cannot hold `VECTOR` columns.
- **Bank lessons:** all settings are environment variables; tables come from generated, reviewed DDL (`deploy/ddl`, drift-tested); the application login has DML rights only (`CTR_DB_AUTO_DDL=false`, `CTR_DB_SCHEMA`).
- **Input:** ETL loads CORE/REFERENCE, including `CORE.TRANSACTIONS`. The daily process (`ctr_daily.py`) extracts those tables and runs detection, aggregation, consolidation and alert distribution in Python. Java stays on CTRX XML. Oracle bulk load/extract of 5 lakh and 10 lakh CORE transactions finished in well under a minute each, with the daily extract reading only the requested business date.

## 5. Official XML, XSD and acknowledgements
- XSD validation proves the file is well formed, not that FinCEN accepts it. The acknowledgement is simulated.
- Real filing (`ctr_sdtm.py`) is off by default: it needs credentials, a pinned host key and explicit confirmation, and a real upload is recorded as "awaiting FinCEN ack", never "accepted".

## 6. Traceability and audit
- A rule registry links each requirement to its source; audit tables record rule executions and retrievals; capability probes confirm a feature was actually used instead of a hard-coded "covered"; logs avoid PII.

## 7. Process lessons
- Concurrency bugs only showed with six agents running together (shared schema folder race, Oracle session limits).
- Generated artefacts (DDL, schema copies) need a drift test.
- Bulk `sed` edits failed silently several times: verify every edit.

## Still open
Scale test (about 1 million transactions/day); real semantic retrieval quality; SSO/LDAP login; weekend/holiday next-business-day rule; compliance sign-off on the role chosen for an unknown conductor; the bank's real transaction table and exact source column lengths.
