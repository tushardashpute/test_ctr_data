# Options: a React (or other) UI, and a Java XML agent

Written for: the engineering leads deciding the next architecture step. These are assessments from reading the code, not built prototypes.
Effort figures are rough estimates for planning, not commitments.

## 1. UI: Streamlit today, what else?

**What we have.** `ctr_ui/app.py` is about 1,900 lines of Streamlit. The business logic is already mostly outside it
(`data_access.py`, `alert_workflow.py`, `alert_edit.py`, `alert_print.py`, `auth.py`, `ctr_guidance.py`, `ctr_search.py`), so a new UI would reuse it.

**Where Streamlit hurts for a bank**
- The whole script reruns on each click; large tables (10k-50k rows per page) are slow and heavy.
- Login is our own (PBKDF2 table plus a session file under `data/runtime`); there is no SSO/OIDC, no CSRF/session-timeout controls from a standard stack.
- Fine-grained layout, accessibility and automated UI testing are limited (we test through Streamlit's headless runner).
- Custom behaviour (clickable Item ID, HTML queue table) needed workarounds.

**Options**

| Option | What it is | Good for | Cost |
|---|---|---|---|
| A. Stay on Streamlit | harden what exists | fastest to demo and change; Python-only team | the limits above stay |
| B. FastAPI + React (TypeScript) | Python JSON API over the existing logic, React front end | bank-style UI, SSO, big virtualised grids, separate UI team, Playwright tests | two codebases, Node toolchain and npm dependency review in the bank pipeline |
| C. FastAPI + server-rendered pages (Jinja + HTMX) | Python only, no Node | one language, light, easy to secure | fewer rich widgets than React |
| D. Other Python UI frameworks (NiceGUI, Dash, Reflex) | Python-only component UIs | quicker than React | smaller communities; bank security review is harder; still not a standard bank stack |

**Recommendation.** B if the bank has React skills and a front-end pipeline (it usually does), otherwise C. Do not rewrite Streamlit first:
build the API layer, because every option needs it, and it lets Streamlit and the new UI run side by side.

**Suggested path (each step is shippable)**
1. API layer (FastAPI): login/session with a pluggable OIDC provider; `GET /alerts` (paging, search, filter, sort, 50k page size), `GET /alerts/{id}`,
   notes/attachments/RFI, edit and save, change step, print PDF, regulation guidance. Reuses the current functions; adds API tests. (about 2-3 weeks)
2. React shell: login, queue (virtualised table), work item read-only. (about 3-4 weeks)
3. React write paths: edit with validation messages, step changes, notes/attachments/RFI, print, regulation references. (about 3-4 weeks)
4. Retire Streamlit, or keep it as an internal admin tool.

**What I can build next** if you agree: a vertical slice of step 1 and 2 (API plus a React page with login, queue and one work item) on synthetic data,
to judge the effort with real code. Not built yet.

## 2. XML in Java instead of Python

**What the XML code does today** (about 1,100 lines in Python): build the official CTRX batch (`ctr_fincen_xml.py`), validate it against the FinCEN XSD
and our business rules (`ctr_fincen_xml.py`, `ctr_efile.py`), parse and simulate acknowledgements (`ctr_fincen_ack.py`), and keep a verified local copy of the schemas
(`ctr_fincen_schema.py`). It uses `lxml`. It works and is tested, including XSD validation of every file.

**Why Java could be better.** Banks usually have Java build, scan and runtime standards; JAXB (Jakarta XML Binding) can generate typed classes from the FinCEN
XSD, so the compiler catches schema mismatches; the JDK validates against XSD without extra libraries; and the XML team may already know it.

**Why it is not free.** The XML agent today is called by the other agents through A2A over HTTP, which is language-neutral, so a Java agent is architecturally possible.
But the XML builder also reads our Python-side data (ledger rows, party and transaction records) and holds many FinCEN-specific mapping decisions (channel indicators,
conductor rules, synthetic ID masking, whole-dollar rounding). Those would be re-implemented and re-tested. A2A has a Java SDK from the A2A project; I could not check its
current version or API here (the documentation lookup service was unavailable), so that must be confirmed before committing.

**Options**

| Option | Notes |
|---|---|
| Keep Python | lowest risk; no new runtime; XSD validated today |
| Java XML agent behind A2A | same contract (batch id and decisions in, validated XML path and result out); the other five agents stay Python; needs JDK, Maven/Gradle, its own CI and image |
| Java library called by Python | worse: crosses the process boundary without the A2A contract |

**Recommendation.** If the bank requires Java for XML, build it as a separate A2A agent with a contract test: feed the same inputs (the 13-scenario and the
100-transaction fixtures) to the Python and Java builders and require the XML to be **byte-for-byte or canonically equal** and both to pass the XSD. That keeps the Python
version as the reference until the Java one matches. Estimate for CTR only: about 4-6 weeks including the contract tests and acknowledgement parsing; DOEP and MIL add more.

**Decision needed from the team:** is Java a bank requirement for the XML component, or a preference? If it is a preference, the cost is probably better spent on the API layer in section 1.

## 3. Vertical slice built (FastAPI + React), what it showed

Built and run on synthetic data: `ctr_api/` (FastAPI, signed expiring bearer token, role checks reusing `ctr_ui.auth`) and `ctr_web/` (React + TypeScript + Vite).
Screens: login, alerts queue, edit alert, (search, status filter, 100 to 50,000 per page, sortable columns, Previous/Next), alert work item (fields, validations,
"Why this CTR?" regulation references, transactions), Missed CTRs, Ask the regulations. These last two are the screens the Streamlit page no longer shows.

Run it: `cd ctr_web && npm install && npm run build`, then `python -m uvicorn ctr_api.main:app --port 8000` and open http://localhost:8000
(for front-end work: `npm run dev` on port 5173, which proxies `/api` to port 8000). Screenshots `docs/screenshots/20-22-*.png`; 6 API tests in `tests/test_api.py`;
`tools/e2e_react.py` drives the real browser flow (login, search, open item, regulations, missed).

**What the slice proved**
- The existing Python logic can be put behind a JSON API with no copied code: about 200 lines of API and about 250 lines of React cover the queue, detail, missed CTRs and regulation search.
- **The data layer was the bottleneck, not the UI.** `load_operations_view` took about 12 s for 102 alerts. Profiling showed why: every `StateStore` object re-ran the
  table-migration queries (434 times per queue load) and every connection opened a second probe connection. Fixed: the store initialises once per process and database, and
  `connect()` no longer probes first. A queue load is now about 2.3 s with the per-alert hold re-validation and about 0.06 s without it. The API re-validates holds at most every 5 minutes
  (`CTR_API_HOLD_REFRESH_SECONDS`) and caches the view for 30 s (`CTR_API_VIEW_TTL_SECONDS`). The whole test suite went from 273 s to 98 s. What is still linear: the hold re-validation is
  about 20 ms per alert, so at hundreds of thousands of alerts it must become incremental (re-check only changed alerts), and the queue should be a paged SQL query rather than an in-memory list.
- Some alerts return transaction rows with mostly empty columns (for example ALERT-cdeaef9d4da781c3 shows only the transaction id and amount): the detail loader's source for those alerts needs a look.

**Edit and save is now built** (analyst/admin only, server-side role and status checks, rejects over-long values, control characters and spreadsheet-formula prefixes; checked in a real browser: the P04A missing-TIN alert goes from 2 open validations to none and back, screenshot `23-react-edit.png`).

**Not in the slice (needed for a real replacement):** change step, notes/attachments/RFI, print PDF, SSO/OIDC login, CSRF/HTTPS settings, role-based screen hiding in the front end
(the API already enforces roles), virtualised table for 50,000 rows, accessibility review, front-end unit tests.

## 4. Java XML agent: first slice built (validation)

`java-xml/` validates CTRX and acknowledgement XML against the official, unmodified FinCEN XSDs using only the JDK (no Maven, no third-party libraries), as a command
and as a small HTTP service. A contract test (`tests/test_java_xml.py`, 8 tests) shows the Java and Python validators give the same verdict on the sample CTR file,
the acknowledgement and four deliberately broken files, and that external entities are not fetched.

**What this settles:** the JDK validates the FinCEN schema set (including the ISM includes) without rewriting any schema, so a Java XML component is technically viable.
**What it does not settle:** the builder (about 640 Python lines of FinCEN mapping), business-rule checks, acknowledgement handling and the A2A wrapper are still Python.
See `java-xml/README.md` for the steps and `docs/UI_AND_XML_OPTIONS.md` section 2 for the estimate. Also noted: `data/runtime/outbound/CTR-LOCAL-20261226.xml` is an old-format file that both validators reject.

## 5. Java XML builder: built and verified

`java-xml/src/ctr/xml/CtrxBuilder.java` renders the CTRX batch; It is the **default** engine (`CTR_XML_ENGINE=auto`: Java when a JDK is installed, Python fallback otherwise; decision of the team). Result: **byte-identical** to the Python builder on
the 24-, 25- and 35-case fixtures, an amendment, an empty batch and special characters; the XML also passes the Java and Python XSD validators, and a full orchestrator batch
(six agents, Python business-rule validation, acknowledgement) completed with the Java engine. It needed no libraries: JAXB is not in the JDK any more and Maven/Gradle are not
installed here, so the builder uses a small JSON reader and an element writer. About 450 lines of Java for about 640 lines of Python.

**Still Python:** case decisions, source data loading, business-rule checks, acknowledgement handling. **Not Java yet:** an A2A agent wrapper (needs the A2A Java SDK; not checked).
**Maintenance cost:** every change to `ctr_fincen_xml.py` must be repeated in `CtrxBuilder.java`; the byte-equality test makes a missed change fail. If the bank wants Java only, the
Python builder can be retired once the other pieces move too.

## 6. Decisions recorded

- **UI:** keep both Streamlit and the React/FastAPI front end as supported options.
- **XML:** Java is the default engine; Python remains the reference (byte-equality test) and the automatic fallback. The bank image needs a JDK 17+ or must set `CTR_XML_ENGINE=python`.
