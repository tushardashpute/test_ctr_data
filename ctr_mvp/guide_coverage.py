"""Original coverage checklist derived from the CTR solution, user, and implementer guides.

The checklist records functional areas in this prototype's own terms. It does not
copy vendor table names, screen layouts, or proprietary configuration keys.
"""

from __future__ import annotations

GUIDE_REQUIREMENTS = (
    ("G01", "Daily load of settings, ingested CTR/MIL/DOEP forms, and transactions"),
    ("G02", "Filter exempt transactions by account and by TIN, with optional TIN type"),
    ("G03", "CTR detection by related-TIN group, aggregator key, common beneficiary, and primary conductor"),
    ("G04", "CTR created only when cash-in or cash-out exceeds the configured threshold"),
    ("G05", "MIL detection aggregated by purchaser and primary beneficiary within the MIL range"),
    ("G06", "Validate CTR, MIL, and DOEP work items and hold incomplete forms"),
    ("G07", "Amount adjustments, lookback, orphan adjustments, and recalculated totals"),
    ("G08", "CTR/MIL consolidation by aggregator key, conductor TIN, common beneficiary, and alternate ID"),
    ("G09", "DOEP is never auto-detected; ingested or manual DOEPs become reviewable alerts"),
    ("G10", "DOEP review frequency and next certification tracking"),
    ("G11", "CTR and DOEP e-file build plus acknowledgement with errors or warnings"),
    ("G12", "Legal hold, candidate-for-purge, retention, and purge of CTR/MIL/DOEP plus e-file metadata"),
    ("G13", "Separate CTR, MIL, and DOEP alert views with type-specific headers and tabs"),
    ("G14", "Manual create and modify for CTR, MIL, and DOEP alerts"),
    ("G15", "Notes, history, assignment, GetNext, and approval step changes"),
    ("G16", "Configurable thresholds, related-TIN groups, and filter/validate policies"),
    ("G17", "E-file scheduler and process monitor"),
    ("G18", "Operations dashboard and internal reporting"),
    ("G19", "Armored-car and teller cash activity remain in the cash-in/cash-out flow"),
    ("G20", "Multiple person roles are retained on the CTR filing packet"),
)


def guide_requirement_rows(evidence: dict[str, bool], details: dict[str, str] | None = None) -> list[dict[str, object]]:
    details = details or {}
    return [
        {
            "id": req_id,
            "requirement": label,
            "covered": bool(evidence.get(req_id)),
            "evidence": details.get(req_id, "Covered by the local CTR/MIL/DOEP operations flow"),
        }
        for req_id, label in GUIDE_REQUIREMENTS
    ]
