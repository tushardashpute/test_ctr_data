# RAG document library scaffold

This folder holds official FinCEN CTR XML filing documents used by the local RAG index. Bank policies and approved cases are still absent. Do not treat filenames or folder presence as evidence of a current rule beyond the recorded source, version, and hash.

## Planned layout

- `fincen/ctr/`: Official CTR filing instructions, CTR FAQs, CDD/business aggregation guidance, and the XML filing guide.
- `fincen/sar/`, `fincen/doep/`, `fincen/mil/`: Separate FinCEN reference collections; keep these out of CTR retrieval unless a reviewed use case requires them.
- `regulations/`: Current eCFR text/PDFs for applicable regulations, with source URL, retrieval date, effective date, and version recorded in metadata.
- `bank-policies/`: Bank-approved internal policies. These are institution-specific and must not be presented as FinCEN requirements.
- `approved-cases/`: Sanitized, access-controlled examples approved for retrieval. Never place production customer PII or unredacted filings here.

## Ingestion controls before enabling retrieval

1. Obtain documents from authoritative official sources or the bank's controlled policy repository.
2. Record source, retrieval date, effective dates, version, owner, approval status, and document hash in a manifest.
3. Keep official regulatory content, internal policy, and approved case examples as distinct source classes.
4. Review updates and withdraw superseded material so retrieval cannot silently cite stale rules.
5. Require retrieved answers to cite document and page/section. Retrieval may explain rules; deterministic, versioned rules remain authoritative for eligibility and filing validation.
6. Treat approved-case examples as illustrative, not as governing policy. Restrict access and sanitize identifiers before ingesting.

The CTR prototype indexes the ingested official FinCEN CTR XML documents for advisory retrieval with citations. RAG must not change eligibility or filing decisions, invent missing values, or override schema and business-rule validation.
