"""Advisory regulation guidance: retrieval with citations for alerts, validation problems and free questions.

Retrieval only. Nothing here decides eligibility, changes an alert or calls a model: the CTR rules engine decides.
The "why" sentences are fixed templates written from the rules the engine applies; the citations come from the
local regulation index (ctr_rag) and are only shown when the document is on file. Every lookup can be written to
rag_retrieval_audit, and repeated questions of the same scenario type are served from the per-scenario cache.
"""
from __future__ import annotations

from typing import Any

from ctr_rag import retrieve_for_scenario

THRESHOLD = 10_000

TOPICS = {
    "threshold": ("Cash over $10,000 in one business day",
                  "31 CFR 1010.311 currency transaction reports more than $10,000 in currency"),
    "aggregation": ("Several transactions count as one",
                    "31 CFR 1010.313 aggregation multiple currency transactions same person one business day"),
    "multi_branch": ("Activity at more than one branch is added together",
                     "31 CFR 1010.313 aggregation multiple branches offices of the same financial institution"),
    "conductor": ("Conductor and the person on whose behalf",
                  "CTR person conducting the transaction on own behalf and on behalf of another person"),
    "cash_direction": ("Cash in and cash out are not netted",
                       "31 CFR 1010.313 cash in cash out totals reported separately not netted"),
    "missing_field": ("Required person details are missing",
                      "CTR person involved in the transaction TIN name address identification required information"),
    "exemption": ("Exempt persons",
                  "31 CFR 1020.315 exemptions from the requirement to report transactions in currency"),
    "filing": ("Filing the report",
               "31 CFR 1010.306 filing of reports 15 days currency transaction report electronic filing"),
}

VALIDATION_KEYWORDS = (
    (("tin", "ssn", "ein", "tax id"), "TIN", "CTR person TIN taxpayer identification number required"),
    (("address", "city", "state", "zip", "country"), "Address", "CTR person address city state ZIP country required"),
    (("birth", "dob", "formation"), "Date of birth", "CTR individual date of birth required"),
    (("identification", "id type", "id number", "issuing"), "Identification", "CTR form of identification used to verify identity"),
    (("occupation",), "Occupation", "CTR occupation, profession or business of the person"),
    (("name", "legal"), "Name", "CTR person name individual last name first name entity legal name"),
    (("conductor",), "Conductor", "CTR person conducting the transaction"),
    (("branch", "institution", "regulator"), "Branch", "CTR financial institution where transaction takes place"),
)


PREFERRED_DOCUMENT = {
    "threshold": "1010_311", "aggregation": "1010_313", "multi_branch": "1010_313", "cash_direction": "1010_313",
    "exemption": "1020_315", "filing": "1010_306",
}
FETCH = 12  # fixed so the per-scenario cache key stays valid


def _cited(topic: str, scenario: str, query: str, store: Any, limit: int) -> list[dict[str, Any]]:
    hits = retrieve_for_scenario(scenario, query, FETCH, audit_store=store)
    prefer = PREFERRED_DOCUMENT.get(topic)
    if prefer:  # the section that defines the rule first, then the best of the rest
        hits = sorted(hits, key=lambda h: prefer not in h.get("documentId", ""))
    return [{"citation": h.get("citation", ""), "text": (h.get("excerpt") or "")[:350], "document": h.get("documentId", "")}
            for h in hits[:limit]]


def topics_for_alert(detail: dict[str, Any]) -> list[tuple[str, str]]:
    """Pick topics from facts the engine already computed. Returns [(topic key, one-line reason)]."""
    out = []
    cash_in, cash_out = float(detail.get("cashIn") or 0), float(detail.get("cashOut") or 0)
    if max(cash_in, cash_out) > THRESHOLD:
        side = "cash-in" if cash_in > THRESHOLD else "cash-out"
        out.append(("threshold", f"{side} total ${max(cash_in, cash_out):,.2f} is above ${THRESHOLD:,}."))
    if len(detail.get("transactionIds") or []) > 1:
        out.append(("aggregation", f"{len(detail['transactionIds'])} transactions were added into one total."))
    if len(detail.get("branches") or []) > 1:
        out.append(("multi_branch", f"{len(detail['branches'])} branches are involved."))
    if cash_in and cash_out:
        out.append(("cash_direction", "This party has both cash-in and cash-out; each side is tested alone."))
    if len(detail.get("involvedCustomers") or []) > 1:
        out.append(("conductor", f"{len(detail['involvedCustomers'])} persons are involved (conductor / on behalf of)."))
    if detail.get("missingFields") or detail.get("blockingIssues"):
        out.append(("missing_field", "Required details are missing or invalid."))
    out.append(("filing", "Filing rules for a CTR."))
    return out


def explain_alert(detail: dict[str, Any], store: Any = None, limit: int = 2) -> list[dict[str, Any]]:
    result = []
    for key, reason in topics_for_alert(detail):
        title, query = TOPICS[key]
        result.append({"topic": title, "why": reason, "sources": _cited(key, key, query, store, limit)})
    return result


def explain_validation(message: str, store: Any = None, limit: int = 2) -> dict[str, Any]:
    low = (message or "").lower()
    for words, label, query in VALIDATION_KEYWORDS:
        if any(w in low for w in words):
            return {"topic": label, "sources": _cited(label, f"validation:{label}", query, store, limit)}
    title, query = TOPICS["missing_field"]
    return {"topic": "Required information", "sources": _cited("missing_field", "validation:general", query, store, limit)}


def ask(question: str, store: Any = None, limit: int = 5) -> list[dict[str, Any]]:
    question = (question or "").strip()
    if len(question) < 3:
        return []
    return _cited("ask", "ask", question, store, limit)
