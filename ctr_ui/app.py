"""Operations UI for CTR alerts, validation errors, and filing status."""

from __future__ import annotations

import html
import os
import sys
from pathlib import Path

# `streamlit run ctr_ui/app.py` puts only ctr_ui/ on sys.path; the packages
# (ctr_ui, ctr_a2a, ctr_mvp) and root modules live one level up.
_PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import pandas as pd
import streamlit as st

from ctr_ui.alert_edit import AlertEditError, can_edit_alert, load_alert_edit_model, save_alert_corrections
from ctr_ui.alert_workflow import (
    AlertWorkflowError,
    can_change_to,
    FILING_STEPS,
    change_alert_status,
    load_alert_detail,
    next_filing_status,
)
from ctr_ui.auth import DEMO_USERS, authenticate, can_access, ensure_auth_store, list_users
from ctr_ui.data_access import find_ledger, load_operations_view
from ctr_ui.mvp_views import (
    render_amendments,
    render_audit,
    render_coverage,
    render_doep,
    render_mil,
    render_qa,
    render_performance,
    render_queue,
    render_missed,
    render_reconciliation,
    render_reports,
    render_retention,
    render_traceability,
)


st.set_page_config(page_title="CTR Alert Work Item", page_icon="CTR", layout="wide")
st.markdown(
    """
    <style>
      .block-container {padding-top: 2.4rem; padding-bottom: 2rem;}
      .work-banner {
        background: linear-gradient(90deg, #0f3d5e, #1d6a8a);
        color: white; border-radius: 12px; padding: 0.95rem 1.15rem; margin-bottom: 0.8rem;
      }
      .work-banner .crumb {font-size: 0.82rem; opacity: 0.85;}
      .work-banner h1 {font-size: 1.35rem; margin: 0.15rem 0 0 0; color: white;}
      .status-pill {
        display:inline-block; padding: 0.18rem 0.6rem; border-radius: 999px;
        font-size: 0.78rem; font-weight: 700; letter-spacing: 0.03em;
      }
      .status-hold {background:#fee2e2; color:#991b1b;}
      .status-created {background:#dbeafe; color:#1e40af;}
      .status-ready {background:#ccfbf1; color:#115e59;}
      .status-submitted {background:#ffedd5; color:#9a3412;}
      .status-accepted {background:#dcfce7; color:#166534;}
      .header-card {
        border: 1px solid #d9e2ec; border-radius: 12px; padding: 0.85rem 1rem;
        background: #f8fafc; margin-bottom: 0.8rem;
      }
      .field-label {font-size: 0.74rem; color: #52606d; text-transform: uppercase; letter-spacing: 0.04em;}
      .field-value {font-size: 0.98rem; font-weight: 650; color: #102a43; margin-bottom: 0.45rem;}
      .pipeline {display:flex; gap:0.6rem; flex-wrap:wrap; margin: 0.4rem 0 1.1rem 0;}
      .step {flex:1; min-width:140px; border:1px solid #d9e2ec; border-radius:10px; padding:0.7rem 0.8rem; background:#f8fafc;}
      .step.done {border-color:#0f766e; background:#ecfdf5;}
      .step.current {border-color:#1d6a8a; box-shadow:0 0 0 2px #bfdbfe;}
      .kpi {border:1px solid #d9e2ec; border-top:4px solid #1d6a8a; border-radius:10px; padding:0.55rem 0.8rem; background:#fff; margin-bottom:0.3rem;}
      .kpi-label {font-size:0.74rem; color:#52606d; text-transform:uppercase; letter-spacing:0.04em;}
      .kpi-value {font-size:1.7rem; font-weight:700; line-height:1.2;}
      .field-missing {color:#b91c1c; font-weight:700;}
      .section-flag {color:#b91c1c; font-weight:700;}
      .step .label {font-size:0.78rem; color:#52606d; text-transform:uppercase; letter-spacing:0.04em;}
      .step .value {font-size:0.98rem; font-weight:650; color:#102a43; margin-top:0.2rem;}
    </style>
    """,
    unsafe_allow_html=True,
)

STATUS_ICON = {
    "Validation hold": "🔴",
    "CTR created": "🔵",
    "Ready to e-file": "🟢",
    "Submitted to FinCEN": "🟠",
    "FinCEN accepted": "✅",
}

STATUS_CLASS = {
    "Validation hold": "status-hold",
    "CTR created": "status-created",
    "Ready to e-file": "status-ready",
    "Submitted to FinCEN": "status-submitted",
    "FinCEN accepted": "status-accepted",
}


def _current_user() -> dict | None:
    user = st.session_state.get("auth_user")
    return user if isinstance(user, dict) else None


def _logout() -> None:
    st.session_state.pop("auth_user", None)


def _status_html(status: str) -> str:
    css = STATUS_CLASS.get(status, "status-created")
    return f'<span class="status-pill {css}">{status}</span>'


def _stepper_html(current: str) -> str:
    steps = list(FILING_STEPS)
    reached = steps.index(current) if current in steps else -1
    cells = []
    for index, step in enumerate(steps):
        done = index <= reached and current != "Validation hold"
        state = "Current" if index == reached else ("Done" if done else "Pending")
        css = "step done" if done else "step"
        if index == reached:
            css += " current"
        cells.append(
            f'<div class="{css}"><div class="label">Step {index + 1} · {state}</div>'
            f'<div class="value">{step}</div></div>'
        )
    return '<div class="pipeline">' + "".join(cells) + "</div>"


def _display_time(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.replace("T", " ")[:19]


def _money(value: object) -> str:
    """Format a cash amount as $1,234.56; leave blanks and non-numbers alone."""
    if value is None or str(value).strip() == "":
        return ""
    try:
        return f"${float(str(value).replace(',', '').replace('$', '')):,.2f}"
    except ValueError:
        return str(value)


def _field(label: str, value: object, required: bool = False) -> None:
    """Read-only value with a label. A blank required value is shown as a red 'Missing'."""
    text = html.escape(str(value)) if value not in (None, "") else ""
    if text:
        shown = text
    elif required:
        shown = '<span class="field-missing">Missing</span>'
    else:
        shown = "—"
    st.markdown(
        f'<div class="field-label">{html.escape(label)}</div><div class="field-value">{shown}</div>',
        unsafe_allow_html=True,
    )


PAGE_SIZES = [100, 500, 1000, 10000, 50000]
DEFAULT_PAGE_SIZE = 100


def _negate_date(value: object) -> tuple:
    """Sort key that puts newer ISO dates first inside an ascending sort."""
    return tuple(-ord(ch) for ch in str(value or ""))


def _render_login() -> None:
    st.markdown(
        '<div class="work-banner"><div class="crumb">Work Items > Currency Transaction Report</div>'
        "<h1>CTR Alert Work Items</h1></div>",
        unsafe_allow_html=True,
    )
    st.caption("Sign in to open a CTR alert, review the filing packet, and change the filing step. Access depends on your role.")
    left, right = st.columns([1.2, 1])
    with left:
        with st.form("login_form"):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in")
        if submitted:
            user = authenticate(username, password)
            if user is None:
                st.error("Username or password is not valid.")
            else:
                st.session_state["auth_user"] = user
                st.rerun()
    with right:
        st.subheader("Roles")
        with st.expander("Show local demo accounts", expanded=False):
            st.caption("Synthetic accounts for this local POC only. Passwords are stored as hashes in PostgreSQL.")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Username": user["username"],
                            "Password": user["password"],
                            "Role": user["role"].title(),
                        }
                        for user in DEMO_USERS
                    ]
                ),
                width="stretch",
                hide_index=True,
            )
        st.markdown(
            """
            - **Viewer** sees the CTR alert view and filing status.
            - **Analyst** reviews validations, edits an alert to correct them, and can move an alert to Ready to e-file.
            - **Filer** generates the CTR e-file from the alert and records the acknowledgement.
            - **Admin** can change every filing step and open the user directory.
            """
        )


def _render_header(user: dict) -> None:
    st.markdown(
        '<div class="work-banner"><div class="crumb">Work Items > Currency Transaction Report > Alerts</div>'
        "<h1>CTR Alert Work Item</h1></div>",
        unsafe_allow_html=True,
    )
    user_col, logout_col = st.columns([5, 1])
    with user_col:
        st.caption(f"Signed in as **{user['display_name']}** · {user['role_label']} · `{user['username']}`")
    with logout_col:
        if st.button("Log out"):
            _logout()
            st.rerun()


try:
    ensure_auth_store()
except Exception:
    st.title("CTR Alert Work Item")
    st.warning("PostgreSQL is not available. Start the local PostgreSQL 19 service, then refresh this page.")
    st.stop()

user = _current_user()
if user is None:
    _render_login()
    st.stop()

_render_header(user)
role = user["role"]

db_override = os.environ.get("CTR_POC_DB")
ledger = find_ledger(db_override)
if ledger is None:
    st.warning("PostgreSQL is not available. Start the local PostgreSQL 19 service, then refresh this page.")
    st.code("py -3.13 -m ctr_a2a.orchestrator --batch-id CTR-PHASE1-UI --simulate-approval")
    st.stop()

view = load_operations_view(ledger)
if not view["alerts"] and not view["batches"]:
    st.info("The ledger exists, but no batches have been processed yet.")
    st.stop()

filter_left, filter_mid, filter_status, filter_right = st.columns([2, 2, 3, 2])
with filter_left:
    selected_date = st.selectbox("Business date", ["All dates", *view["dates"]])
with filter_mid:
    alert_query = st.text_input("Search CTRs (ID, party, date, amount, transaction)", placeholder="e.g. ALERT-, PARTY-001, 2025-01-15")
with filter_status:
    status_choices = sorted({row["Filing status"] for row in view["alerts"]})
    # Seeded before the widget so the KPI tiles below can set it from a callback.
    st.session_state["status_sel"] = [s for s in st.session_state.get("status_sel", status_choices) if s in status_choices] or status_choices
    selected_statuses = st.multiselect("Filing status", status_choices, key="status_sel")
with filter_right:
    st.caption("Ledger: Oracle (`" + os.environ.get("CTR_ORACLE_DSN", "") + "`)" if os.environ.get("CTR_DB_BACKEND", "").lower() == "oracle" else "Ledger: PostgreSQL (`CTR_DATABASE_URL` or the local default)")
    st.caption("Filter the queue, then open one CTR alert.")


@st.cache_data(show_spinner=False, ttl=30)
def _search_ids(ledger_path: str, query: str, alert_count: int) -> frozenset[str] | None:
    """Alert ids matching the full-text index; None if the index is unavailable (caller falls back)."""
    try:
        from ctr_a2a.state_store import StateStore
        from ctr_search import PostgresSearchIndex

        index = PostgresSearchIndex(StateStore(ledger_path))
        if index.count() < alert_count:  # alerts created before the index existed
            index.reindex_all()
        return frozenset(index.search(query))
    except Exception:  # noqa: BLE001 - search must never break the queue
        return None


_indexed_ids = _search_ids(str(ledger), alert_query.strip(), len(view["alerts"])) if alert_query.strip() else None


def _matches_alert(row: dict, date_value: str, query: str) -> bool:
    if date_value != "All dates" and row.get("Business date") != date_value:
        return False
    if query:
        if _indexed_ids is not None:
            return row.get("Alert ID") in _indexed_ids
        return query.lower() in str(row.get("Alert ID", "")).lower()
    return True


filtered_alerts = [
    row
    for row in view["alerts"]
    if _matches_alert(row, selected_date, alert_query.strip())
    and (not selected_statuses or row["Filing status"] in selected_statuses)
]
filtered_acks = [row for row in view["submissions"] if _matches_alert(row, selected_date, alert_query.strip())]
filtered_held = [
    row
    for row in view["aggregations"]
    if row["status"] == "HELD_INCOMPLETE_INPUT"
    and (selected_date == "All dates" or row.get("business_date") == selected_date)
]

def _set_status_filter(statuses: list[str]) -> None:
    st.session_state["status_sel"] = statuses


# Tile counts ignore the status filter (so they stay stable while you click) but respect date and search.
_base_alerts = [row for row in view["alerts"] if _matches_alert(row, selected_date, alert_query.strip())]
KPI_TILES = (
    ("CTRs / alerts", None, "#1d6a8a"),
    ("CTR created", "CTR created", "#1e40af"),
    ("Ready to e-file", "Ready to e-file", "#115e59"),
    ("Submitted", "Submitted to FinCEN", "#9a3412"),
    ("FinCEN accepted", "FinCEN accepted", "#166534"),
    ("Validation holds", "Validation hold", "#991b1b"),
)
for column, (label, status, color) in zip(st.columns(6), KPI_TILES):
    count = len(_base_alerts) if status is None else sum(1 for row in _base_alerts if row["Filing status"] == status)
    if status == "Validation hold" and count == 0:
        color = "#94a3b8"  # nothing is blocked: do not draw attention
    active = set(selected_statuses) == set(status_choices) if status is None else selected_statuses == [status]
    with column:
        st.markdown(
            f'<div class="kpi" style="border-top-color:{color}"><div class="kpi-label">{label}</div>'
            f'<div class="kpi-value" style="color:{color}">{count}</div></div>',
            unsafe_allow_html=True,
        )
        st.button(
            "Showing" if active else "Show",
            key=f"kpi_{label}",
            on_click=_set_status_filter,
            args=(status_choices if status is None else [status],),
            disabled=active,
            width="stretch",
        )

NAV_GROUPS = (
    (
        "Operations",
        (
            ("Alerts", "alerts"),
            ("E-file", "efile"),
            ("FinCEN acknowledgement", "ack"),
            ("Held aggregations", "held"),
            ("Validation errors", "validation"),
            ("Reconciliation", "reconciliation"),
            ("Performance", "performance"),
            ("Work queue", "queue"),
        ),
    ),
    (
        "Compliance",
        (
            ("Missed CTRs", "missed"),
            ("MVP coverage", "coverage"),
            ("Traceability", "traceability"),
            ("MIL", "mil"),
            ("DOEP and exemptions", "doep"),
            ("QA sampling", "qa"),
            ("Amendments", "amendments"),
            ("Audit", "audit"),
            ("Internal reporting", "reports"),
        ),
    ),
    ("Admin", (("Users and roles", "users"), ("Retention and filing", "retention"))),
)


def _allowed(role: str, key: str) -> bool:
    if key == "retention":
        return can_access(role, "purge") or can_access(role, "autofile") or can_access(role, "reports")
    return can_access(role, key)


nav_groups = {
    group: [(label, key) for label, key in items if _allowed(role, key)] for group, items in NAV_GROUPS
}
nav_groups = {group: items for group, items in nav_groups.items() if items}
selected_group = st.segmented_control(
    "Area", list(nav_groups), default=next(iter(nav_groups)), key="nav_group", label_visibility="collapsed"
) or next(iter(nav_groups))
tab_specs = nav_groups[selected_group]

tabs = st.tabs([label for label, _ in tab_specs])
tab_map = {key: tab for tab, (_, key) in zip(tabs, tab_specs)}


def _packet_frame(rows: list[dict], columns: dict[str, str]) -> pd.DataFrame:
    return pd.DataFrame(
        [{label: row.get(source, "") for source, label in columns.items()} for row in rows]
    )


def _render_alert_actions(ledger, detail: dict, role: str) -> None:
    next_status = next_filing_status(detail["filingStatus"])
    blocked = bool(detail["blockingIssues"]) and next_status in {"CTR created", "Ready to e-file"}
    action_cols = st.columns([3, 2, 3])
    with action_cols[0]:
        if next_status and can_change_to(role, detail["filingStatus"], next_status):
            if st.button(f"Move to {next_status}", disabled=blocked, type="primary"):
                try:
                    change_alert_status(ledger, detail["alertId"], next_status, role)
                    st.rerun()
                except AlertWorkflowError as error:
                    st.error(str(error))
        elif next_status:
            st.caption(f"Your role cannot move this alert to {next_status}.")
        else:
            st.caption("This alert is at the final filing step.")
    with action_cols[1]:
        if detail["filingStatus"] == "CTR created" and can_change_to(role, "CTR created", "Validation hold"):
            if st.button("Place on Validation hold"):
                try:
                    change_alert_status(ledger, detail["alertId"], "Validation hold", role)
                    st.rerun()
                except AlertWorkflowError as error:
                    st.error(str(error))
    with action_cols[2]:
        if blocked:
            st.error("This alert cannot move forward while validations remain.")
        elif detail["blockingIssues"]:
            st.warning("Validations are present on this alert.")
        else:
            st.success("No validations are blocking this alert.")


PERSON_FIELDS = (
    ("partyType", "Party type"), ("legalName", "Legal name"), ("lastName", "Last name"), ("firstName", "First name"),
    ("middleName", "Middle name"), ("nameSuffix", "Name suffix"), ("tinType", "TIN type"), ("tin", "TIN"),
    ("dateOfBirth", "Birth or formation date"), ("occupation", "Occupation"),
    ("identificationType", "Identification type"), ("identificationNumber", "Identification number"),
    ("identificationIssuingState", "ID issuing state"), ("address", "Street"), ("city", "City"), ("state", "State"),
    ("zip", "ZIP"), ("country", "Country"), ("phone", "Phone"), ("email", "Email"),
)
PERSON_REQUIRED = {"partyType", "legalName", "tinType", "tin", "address", "city", "state", "zip", "country"}
INDIVIDUAL_REQUIRED = {"firstName", "lastName", "dateOfBirth", "identificationType", "identificationNumber", "identificationIssuingState"}
ACCOUNT_FIELDS = (
    ("accountType", "Account type"), ("ownerPartyId", "Primary owner"), ("accountNumber", "Account number"),
    ("openedOn", "Opened on"), ("currency", "Currency"), ("status", "Account status"),
)
ACCOUNT_REQUIRED = {"accountType", "ownerPartyId", "accountNumber", "currency"}
BRANCH_FIELDS = (
    ("name", "Office name"), ("institutionId", "Institution ID"), ("branchTaxId", "Branch tax ID"),
    ("regulatorCode", "Regulator"), ("address", "Street"), ("city", "City"), ("state", "State"), ("zip", "ZIP"),
    ("country", "Country"), ("institutionIdentifier", "Institution identifier"),
)
BRANCH_REQUIRED = {"name", "institutionId", "address", "city", "state", "zip", "country"}
TX_FIELDS = (
    ("conductor", "Conductor"), ("onBehalfOf", "On behalf of"), ("status", "Transaction status"),
    ("exemptionStatus", "Exemption status"), ("channel", "Channel"), ("transactionType", "Transaction type"),
    ("direction", "Direction"), ("amount", "Currency amount"),
)
TX_REQUIRED = {"conductor", "status", "exemptionStatus", "direction", "amount"}


def _is_blank(value: object) -> bool:
    return not str(value if value is not None else "").strip()


def _missing_required(record: dict, required: set[str]) -> list[str]:
    return [key for key in required if _is_blank(record.get(key))]


def _edit_grid(prefix: str, record: dict, fields: tuple, required: set[str], per_row: int = 4) -> dict:
    """Render one record as a grid of inputs. Required fields get `*`; blank required ones get a warning."""
    values: dict[str, str] = {}
    for start in range(0, len(fields), per_row):
        for column, (key, label) in zip(st.columns(per_row), fields[start:start + per_row]):
            current = record.get(key)
            if key in required and _is_blank(current):
                shown = f"⚠ {label} (missing)"
            else:
                shown = f"{label} *" if key in required else label
            with column:
                values[key] = st.text_input(shown, value="" if current is None else str(current), key=f"{prefix}_{key}")
    return values


def _entity_expander(title: str, problems: int, record_id: str = ""):
    flag = f" · ⚠ {problems} to fix" if problems else " · OK"
    focused = bool(record_id) and st.session_state.get("fix_focus") == record_id
    return st.expander(f"{title}{flag}{' · ← fix this' if focused else ''}", expanded=problems > 0 or focused)


def _render_alert_edit(ledger, detail: dict, role: str) -> None:
    model = load_alert_edit_model(ledger, detail["alertId"])
    alert_id = detail["alertId"]
    issue_ids = {str(issue.get("Record ID", "")) for issue in model["blockingIssues"]}

    def person_required(person: dict) -> set[str]:
        individual = str(person.get("partyType") or "").strip().lower().startswith("ind")
        return PERSON_REQUIRED | (INDIVIDUAL_REQUIRED if individual else set())

    person_problems = {p["partyId"]: len(_missing_required(p, person_required(p))) + (p["partyId"] in issue_ids) for p in model["persons"]}
    account_problems = {a["accountId"]: len(_missing_required(a, ACCOUNT_REQUIRED)) + (a["accountId"] in issue_ids) for a in model["accounts"]}
    branch_problems = {b["branchId"]: len(_missing_required(b, BRANCH_REQUIRED)) + (b["branchId"] in issue_ids) for b in model["branches"]}
    tx_problems = {t["transactionId"]: len(_missing_required(t, TX_REQUIRED)) + (t["transactionId"] in issue_ids) for t in model["transactions"]}
    totals = {
        "People": sum(person_problems.values()), "Accounts": sum(account_problems.values()),
        "Branches": sum(branch_problems.values()), "Transactions": sum(tx_problems.values()),
    }

    focus = st.session_state.get("fix_focus", "")
    if focus:
        focus_issue = next((i for i in model["blockingIssues"] if str(i.get("Record ID", "")) == focus), None)
        if focus_issue:
            st.info(f"Fixing {focus}: {focus_issue.get('What is missing', '')}. The record is expanded below.")
        else:
            st.session_state["fix_focus"] = ""
    st.markdown("**Edit alert to correct validations**")
    st.caption("Fields marked * are required. A ⚠ field is blank and is blocking this alert. Save rechecks the whole alert.")
    if model["blockingIssues"]:
        st.warning(f"{len(model['blockingIssues'])} open validation(s). Sections that need work are expanded below.")
        with st.expander("Open validations", expanded=False):
            st.dataframe(pd.DataFrame(model["blockingIssues"]), width="stretch", hide_index=True)
    else:
        st.success("No open validations. You can still edit values and save.")

    def tab_title(name: str) -> str:
        return f"{name} ⚠ {totals[name]}" if totals.get(name) else name

    with st.form(f"edit_alert_{alert_id}"):
        tabs = st.tabs([tab_title("People"), tab_title("Accounts"), tab_title("Branches"), tab_title("Transactions"), "Relationships"])
        edited_persons, edited_accounts, edited_branches, edited_transactions, edited_relationships = [], [], [], [], []
        with tabs[0]:
            for person in model["persons"]:
                pid = person["partyId"]
                with _entity_expander(f"Person {pid} · {person.get('legalName') or person.get('lastName') or 'Unnamed'}", person_problems[pid], pid):
                    values = _edit_grid(f"edit_p_{alert_id}_{pid}", person, PERSON_FIELDS, person_required(person))
                edited_persons.append({"partyId": pid, **values})
        with tabs[1]:
            for account in model["accounts"]:
                aid = account["accountId"]
                with _entity_expander(f"Account {aid}", account_problems[aid], aid):
                    values = _edit_grid(f"edit_a_{alert_id}_{aid}", account, ACCOUNT_FIELDS, ACCOUNT_REQUIRED)
                edited_accounts.append({"accountId": aid, **values})
        with tabs[2]:
            for branch in model["branches"]:
                bid = branch["branchId"]
                with _entity_expander(f"Branch {bid}", branch_problems[bid], bid):
                    values = _edit_grid(f"edit_b_{alert_id}_{bid}", branch, BRANCH_FIELDS, BRANCH_REQUIRED)
                edited_branches.append({"branchId": bid, **values})
        with tabs[3]:
            for transaction in model["transactions"]:
                tid = transaction["transactionId"]
                with _entity_expander(f"Transaction {tid} · {transaction.get('transactionType') or ''}", tx_problems[tid], tid):
                    values = _edit_grid(f"edit_t_{alert_id}_{tid}", transaction, TX_FIELDS, TX_REQUIRED)
                edited_transactions.append({**transaction, **values})
        with tabs[4]:
            if not model["relationships"]:
                st.caption("No account-party relationships on this alert.")
            for index, relationship in enumerate(model["relationships"]):
                cols = st.columns(3)
                cols[0].text_input("Account", value=relationship["accountId"], disabled=True, key=f"edit_rel_a_{alert_id}_{index}")
                cols[1].text_input("Party", value=relationship["partyId"], disabled=True, key=f"edit_rel_p_{alert_id}_{index}")
                with cols[2]:
                    rel_type = st.text_input("Relationship type *", value=relationship["relationshipType"] or "", key=f"edit_rel_t_{alert_id}_{index}")
                edited_relationships.append({"accountId": relationship["accountId"], "partyId": relationship["partyId"], "relationshipType": rel_type})
        saved = st.form_submit_button("Save corrections", type="primary")
    if saved:
        try:
            updated = save_alert_corrections(
                ledger,
                alert_id,
                role,
                {
                    "persons": edited_persons,
                    "accounts": edited_accounts,
                    "branches": edited_branches,
                    "relationships": edited_relationships,
                    "transactions": edited_transactions,
                },
            )
            st.session_state["editing_alert_id"] = ""
            if updated["blockingIssues"]:
                st.session_state["edit_notice"] = "Corrections were saved, but validations still remain on this alert."
            else:
                st.session_state["edit_notice"] = "Corrections were saved and this alert no longer has blocking validations."
            st.rerun()
        except AlertEditError as error:
            st.error(str(error))


def _render_person_tab(detail: dict) -> None:
    persons = detail.get("persons") or []
    if not persons:
        st.info("No persons involved are stored on this alert.")
        return
    labels = [
        f"{person['partyId']} · Item {person['role']} · {person['displayName'] or person['lastOrEntityName'] or 'Unnamed'}"
        for person in persons
    ]
    selected = st.selectbox("Select Person Information", labels, key=f"person_{detail['alertId']}")
    person = persons[labels.index(selected)]
    missing_tin = not str(person.get("taxId") or "").strip()
    if missing_tin:
        st.error(f"Party {person['partyId']} is missing TIN. This alert cannot move to Ready to e-file.")
    individual = str(person.get("lastOrEntityName") or "") != "" and bool(str(person.get("firstName") or "").strip())
    with st.container(border=True):
        st.markdown(f"**{person['displayName'] or person['lastOrEntityName'] or person['partyId']}** · FinCEN Item {person['role']} · Party {person['partyId']}")
        name_col, tax_col, id_col = st.columns(3)
        with name_col:
            st.caption("NAME")
            _field("Last or entity name", person["lastOrEntityName"], required=True)
            _field("First name", person["firstName"], required=individual)
            _field("Middle name / suffix", f"{person['middleName'] or ''} {person['nameSuffix'] or ''}".strip())
        with tax_col:
            st.caption("TAX ID")
            _field("TIN", person["taxId"], required=True)
            _field("TIN type", person["taxIdKind"], required=True)
            _field("Birth or formation date", person["birthOrFormedOn"], required=individual)
        with id_col:
            st.caption("IDENTIFICATION")
            _field("Identification type", person["identificationKind"], required=individual)
            _field("Identification number", person["identificationNumber"], required=individual)
            _field("Occupation", person["occupation"])
        addr_col, contact_col, cash_col = st.columns(3)
        with addr_col:
            st.caption("ADDRESS")
            _field("Street", person["street"], required=True)
            _field("City, state, ZIP", ", ".join(x for x in (person["city"], person["region"], person["postalCode"]) if x), required=True)
            _field("Country", person["country"], required=True)
        with contact_col:
            st.caption("CONTACT")
            _field("Phone", person["phone"])
            _field("Email", person["email"])
        with cash_col:
            st.caption("CASH ACTIVITY")
            _field("Cash in", _money(person["cashIn"]))
            _field("Cash out", _money(person["cashOut"]))
    st.caption("These person fields are the CTR packet values used when the e-file is generated.")
    st.dataframe(
        _packet_frame(
            persons,
            {
                "partyId": "Party",
                "role": "FinCEN item",
                "lastOrEntityName": "Last or entity name",
                "firstName": "First name",
                "taxId": "TIN",
                "cashIn": "Cash in",
                "cashOut": "Cash out",
            },
        ),
        width="stretch",
        hide_index=True,
    )


def _render_institution_tab(detail: dict) -> None:
    institution = detail.get("institution") or {}
    if not institution.get("branchId"):
        st.info("No financial institution or branch is stored on this alert.")
        return
    with st.container(border=True):
        st.markdown(f"**{institution.get('officeName') or institution.get('branchId')}** · Branch {institution.get('branchId')}")
        office_col, address_col, fi_col = st.columns(3)
        with office_col:
            st.caption("OFFICE")
            _field("Branch code", institution.get("branchCode"))
            _field("Office name", institution.get("officeName"), required=True)
            _field("Branch tax ID", institution.get("branchTaxId"))
        with address_col:
            st.caption("ADDRESS")
            _field("Street", institution.get("street"), required=True)
            _field("City, state, ZIP", ", ".join(x for x in (institution.get("city"), institution.get("region"), institution.get("postalCode")) if x), required=True)
            _field("Country", institution.get("country"), required=True)
        with fi_col:
            st.caption("FINANCIAL INSTITUTION")
            _field("Institution ID", institution.get("institutionId"), required=True)
            _field("Institution identifier", institution.get("institutionIdentifier"))
            _field("Regulator / type", " · ".join(x for x in (institution.get("regulatorCode"), institution.get("institutionKind")) if x))
    if detail.get("accounts"):
        st.markdown("**Accounts on this CTR**")
        st.dataframe(
            _packet_frame(
                detail["accounts"],
                {
                    "deposit_account_id": "Account",
                    "deposit_account_number": "Account number",
                    "opened_on": "Opened",
                    "iolta_flag": "IOLTA",
                },
            ),
            width="stretch",
            hide_index=True,
        )


def _render_alert_view(ledger, rows: list[dict], role: str) -> None:
    if not rows:
        st.info("No CTRs match the selected date, ID, or filing status.")
        return

    queue_columns = [
        column
        for column in ("Alert ID", "Business date", "Party", "Filing status", "Validation errors", "Missing fields", "Cash in", "Cash out", "BSA ID")
        if column in rows[0]
    ]
    # Work that needs attention first: holds, then each later filing step, newest business date first within a step.
    attention = {status: rank for rank, status in enumerate(("Validation hold", "CTR created", "Ready to e-file", "Submitted to FinCEN", "FinCEN accepted"))}
    rows = sorted(rows, key=lambda r: (attention.get(r.get("Filing status"), 99), _negate_date(r.get("Business date")), str(r.get("Alert ID"))))
    # Pager sits on top of the table: Previous / Next, page size, and the range being shown.
    all_rows = rows
    total = len(all_rows)
    size_col, prev_col, page_col, next_col, range_col = st.columns([2, 1, 2, 1, 3])
    with size_col:
        page_size = st.selectbox("CTRs per page", PAGE_SIZES, index=PAGE_SIZES.index(DEFAULT_PAGE_SIZE), key="queue_page_size")
    page_count = max(1, -(-total // page_size))
    signature = (page_size, total, all_rows[0]["Alert ID"], all_rows[-1]["Alert ID"])
    if st.session_state.get("queue_signature") != signature:
        st.session_state["queue_signature"] = signature
        st.session_state["queue_page"] = 1
    page = min(max(1, st.session_state.get("queue_page", 1)), page_count)
    with prev_col:
        st.write("")
        if st.button("◀ Previous", key="queue_prev", disabled=page <= 1, width="stretch"):
            st.session_state["queue_page"] = page - 1
            st.rerun()
    with page_col:
        page = st.number_input("Page", min_value=1, max_value=page_count, value=page, step=1, key="queue_page")
    with next_col:
        st.write("")
        if st.button("Next ▶", key="queue_next", disabled=page >= page_count, width="stretch"):
            st.session_state["queue_page"] = page + 1
            st.rerun()
    start = (page - 1) * page_size
    rows = all_rows[start:start + page_size]
    with range_col:
        st.write("")
        st.caption(f"Showing {start + 1:,}–{start + len(rows):,} of {total:,} CTRs · page {page} of {page_count}")

    queue_frame = pd.DataFrame(rows)[queue_columns]
    for money_column in ("Cash in", "Cash out"):
        if money_column in queue_frame:
            queue_frame[money_column] = pd.to_numeric(queue_frame[money_column], errors="coerce")
    if "Filing status" in queue_frame:
        queue_frame["Filing status"] = queue_frame["Filing status"].map(
            lambda status: f"{STATUS_ICON.get(status, '⚪')} {status}"
        )
    st.caption("Select a row to open that CTR (each CTR is one alert).")
    picked = st.dataframe(
        queue_frame,
        width="stretch",
        hide_index=True,
        height=min(300, 38 + 35 * len(queue_frame)),
        on_select="rerun",
        selection_mode="single-row",
        key="alert_queue_table",
        column_config={
            "Cash in": st.column_config.NumberColumn("Cash in", format="dollar"),
            "Cash out": st.column_config.NumberColumn("Cash out", format="dollar"),
        },
    )
    picked_rows = picked.selection.rows if picked is not None else []
    if picked_rows:
        chosen = rows[picked_rows[0]]["Alert ID"]
        if st.session_state.get("queue_pick") != chosen:
            st.session_state["queue_pick"] = chosen
            st.session_state["selected_alert_id"] = chosen
            st.session_state.pop("alert_select_box", None)

    alert_ids = [row["Alert ID"] for row in rows]
    default_alert = st.session_state.get("selected_alert_id")
    if default_alert not in alert_ids:
        default_alert = alert_ids[0]
    current_index = alert_ids.index(default_alert)
    nav_prev, nav_select, nav_next, nav_count = st.columns([1, 4, 1, 2])
    with nav_prev:
        if st.button("Previous", disabled=current_index == 0):
            st.session_state["selected_alert_id"] = alert_ids[current_index - 1]
            st.rerun()
    with nav_select:
        selected_alert_id = st.selectbox("Open CTR (alert)", alert_ids, index=current_index, key="alert_select_box")
        st.session_state["selected_alert_id"] = selected_alert_id
    with nav_next:
        if st.button("Next", disabled=current_index >= len(alert_ids) - 1):
            st.session_state["selected_alert_id"] = alert_ids[current_index + 1]
            st.rerun()
    with nav_count:
        st.caption(f"Item {alert_ids.index(selected_alert_id) + 1} of {len(alert_ids)}")

    detail = load_alert_detail(ledger, selected_alert_id)
    if detail is None:
        st.warning("The selected alert could not be loaded.")
        return

    st.markdown(
        f"### Alert: {detail['alertId']} &nbsp; {_status_html(detail['filingStatus'])}",
        unsafe_allow_html=True,
    )
    with st.container(border=True):
        h1, h2, h3 = st.columns(3)
        with h1:
            _field("CTR Identifier", detail["alertId"])
            _field("CTR Transaction Date", detail["businessDate"])
            _field("Subject party", detail["party"])
        with h2:
            _field("Creation Date", _display_time(detail.get("createdAt")))
            _field("Branch Code", detail.get("branchCode"))
            _field("BSA ID", detail.get("bsaId"))
        with h3:
            _field("Last Update Date", _display_time(detail.get("updatedAt")))
            _field("Status", detail["filingStatus"])
            _field("Acknowledgement Date", _display_time(detail.get("acknowledgementDate")))

    st.markdown(_stepper_html(detail["filingStatus"]), unsafe_allow_html=True)
    _render_alert_actions(ledger, detail, role)
    notice = st.session_state.pop("edit_notice", "")
    if notice:
        if "still remain" in notice:
            st.warning(notice)
        else:
            st.success(notice)
    editing = st.session_state.get("editing_alert_id") == detail["alertId"]
    if can_edit_alert(role, detail["filingStatus"]):
        edit_cols = st.columns([2, 6])
        with edit_cols[0]:
            if editing:
                if st.button("Cancel edit"):
                    st.session_state["editing_alert_id"] = ""
                    st.rerun()
            elif st.button("Edit alert"):
                st.session_state["editing_alert_id"] = detail["alertId"]
                st.rerun()
        with edit_cols[1]:
            st.caption("Analyst and admin can correct missing or invalid alert fields, then save to recheck validations.")
    elif detail["blockingIssues"]:
        st.caption("This role can view validations. An analyst or admin must edit the alert to correct them.")
    if editing and can_edit_alert(role, detail["filingStatus"]):
        _render_alert_edit(ledger, detail, role)
        return

    validation_label = "Validation(s) & Acknowledgement(s)"
    if detail["blockingIssues"]:
        validation_label += f" ({len(detail['blockingIssues'])})"
    section_tabs = st.tabs(
        [
            validation_label,
            "Person(s) Involved in Transaction(s)",
            "Financial Institution Where Transaction(s) Take(s) Place",
            "Transaction(s)",
            "Amount and Type of Transaction(s)",
        ]
    )
    with section_tabs[0]:
        if detail["blockingIssues"]:
            st.error("Validations are open on this alert. Ready to e-file stays blocked until they are cleared.")
            st.dataframe(pd.DataFrame(detail["blockingIssues"]), width="stretch", hide_index=True)
            if can_edit_alert(role, detail["filingStatus"]):
                issues = detail["blockingIssues"]
                fix_col, go_col = st.columns([5, 1])
                with fix_col:
                    chosen = st.selectbox(
                        "Fix this validation",
                        range(len(issues)),
                        format_func=lambda i: f"{issues[i].get('Record ID', '')} · {issues[i].get('What is missing', '')}",
                        key=f"fix_pick_{detail['alertId']}",
                    )
                with go_col:
                    st.write("")
                    if st.button("Fix this", key=f"fix_go_{detail['alertId']}", type="primary"):
                        st.session_state["fix_focus"] = str(issues[chosen].get("Record ID", ""))
                        st.session_state["editing_alert_id"] = detail["alertId"]
                        st.rerun()
        else:
            st.success("No validations are open on this alert.")
        st.markdown("**Acknowledgement**")
        if detail["filingStatus"] == "FinCEN accepted":
            st.write(f"**BSA ID:** `{detail['bsaId']}`")
            st.write(f"**Acknowledgement path:** `{detail['ackPath']}`")
            st.caption("This is a local simulated acknowledgement, not a live BSA E-Filing response.")
        elif detail["filingStatus"] == "Submitted to FinCEN":
            st.info("The CTR e-file was generated from this alert and is waiting for acknowledgement.")
            st.write(f"**XML path:** `{detail['xmlPath']}`")
        else:
            st.caption("Acknowledgement appears here after the alert e-file is submitted.")
        if detail.get("xmlPath") and detail["filingStatus"] in {"Submitted to FinCEN", "FinCEN accepted"}:
            st.write(f"**E-file status:** {detail['efileStatus'] or 'XML created'}")
            st.write(f"**XML path:** `{detail['xmlPath']}`")
    with section_tabs[1]:
        _render_person_tab(detail)
    with section_tabs[2]:
        _render_institution_tab(detail)
    with section_tabs[3]:
        if detail.get("transactions"):
            st.dataframe(
                _packet_frame(
                    detail["transactions"],
                    {
                        "transactionId": "Transaction",
                        "transactionDate": "Date",
                        "transactionTime": "Time",
                        "accountNumber": "Account number",
                        "branchId": "Branch",
                        "transactionType": "Type",
                        "direction": "Direction",
                        "amount": "Amount",
                        "conductor": "Conductor",
                        "onBehalfOf": "On behalf of",
                    },
                ),
                width="stretch",
                hide_index=True,
            )
        else:
            st.info("No transactions are stored on this alert.")
        if detail.get("activityRoles"):
            st.markdown("**FinCEN Item 2 roles on these transactions**")
            st.dataframe(
                _packet_frame(
                    detail["activityRoles"],
                    {
                        "activity_id": "Transaction",
                        "customer_id": "Party",
                        "involvement_role": "FinCEN item",
                    },
                ),
                width="stretch",
                hide_index=True,
            )
    with section_tabs[4]:
        cash_cols = st.columns(3)
        cash_cols[0].metric("Total cash in", _money(detail["cashIn"]) or "$0.00")
        cash_cols[1].metric("Total cash out", _money(detail["cashOut"]) or "$0.00")
        cash_cols[2].metric("Transactions", len(detail.get("transactions") or []))
        if detail.get("amountTypes"):
            st.dataframe(pd.DataFrame(detail["amountTypes"]), width="stretch", hide_index=True)
        if detail.get("cashTotals"):
            st.dataframe(
                _packet_frame(
                    detail["cashTotals"],
                    {
                        "instrument_kind": "Instrument",
                        "cash_in_total": "Cash in",
                        "cash_out_total": "Cash out",
                    },
                ),
                width="stretch",
                hide_index=True,
            )


if "alerts" in tab_map:
    with tab_map["alerts"]:
        _render_alert_view(ledger, filtered_alerts, role)

if "validation" in tab_map:
    with tab_map["validation"]:
        sources = view.get("sourceValidations") or []
        if sources:
            for source in sources:
                st.caption(f"Loaded source data: `{source['dataDir']}`")
                st.caption(source.get("fincenCitation", ""))
                counts = source["loadedCounts"]
                incomplete = source["incompleteCounts"]
                roles = source.get("roleCounts") or {}
                row1 = st.columns(3)
                row2 = st.columns(3)
                row1[0].metric("Parties loaded", counts["parties"], delta=f"{incomplete['Party']} with missing info", delta_color="inverse")
                row1[1].metric("Accounts loaded", counts["accounts"], delta=f"{incomplete['Account']} with missing info", delta_color="inverse")
                row1[2].metric("Relationships loaded", counts.get("relationships", 0), delta=f"{incomplete.get('Relationship', 0)} with missing info", delta_color="inverse")
                row2[0].metric("Persons involved", counts.get("personsInvolved", 0), delta=f"{incomplete.get('Person involved', 0)} with missing info", delta_color="inverse")
                row2[1].metric("Branches loaded", counts["branches"], delta=f"{incomplete['Branch']} with missing info", delta_color="inverse")
                row2[2].metric("Transactions loaded", counts["transactions"], delta=f"{incomplete['Transaction']} incomplete", delta_color="inverse")
                considered = source.get("consideredColumns") or {}
                if considered:
                    st.caption(
                        "Columns considered in this flow: "
                        + "; ".join(
                            f"{group.replace('_', ' ')} ({len(columns)})"
                            for group, columns in considered.items()
                        )
                    )
                st.caption(
                    "FinCEN Item 2 persons involved: "
                    f"2a own behalf {roles.get('2a', 0)} · "
                    f"2b for another {roles.get('2b', 0)} · "
                    f"2c on whose behalf {roles.get('2c', 0)} · "
                    f"2d common carrier {roles.get('2d', 0)}"
                    + ("" if roles.get("2d", 0) else " · no 2d common carrier persons in the loaded transactions")
                )

                for category, empty_message in (
                    ("Party", "No party information is missing in the loaded party data."),
                    ("Account", "No account information is missing in the loaded account data."),
                    ("Relationship", "No account-party relationship information is missing in the loaded relationship data."),
                    ("Person involved", "No FinCEN Item 2a/2b/2c/2d person-involved information is missing in the loaded data."),
                    ("Branch", "No branch information is missing in the loaded branch data."),
                    ("Transaction", "No transaction fields are missing in the loaded transaction data."),
                ):
                    st.subheader(f"{category} validation")
                    issue_rows = source["issuesByCategory"].get(category) or []
                    if issue_rows:
                        display_columns = [
                            column
                            for column in ("Record ID", "Missing field", "What is missing", "Related records")
                            if column in issue_rows[0]
                        ]
                        st.dataframe(
                            pd.DataFrame(issue_rows)[display_columns],
                            width="stretch",
                            hide_index=True,
                            column_config={
                                "What is missing": st.column_config.TextColumn("What is missing", width="large"),
                                "Related records": st.column_config.TextColumn("Related records", width="medium"),
                            },
                        )
                    else:
                        st.success(empty_message)
        else:
            st.warning("Loaded source files were not found, so party, account, relationship, and person-involved checks could not be run.")

if "efile" in tab_map:
    with tab_map["efile"]:
        alert_efiles = [row for row in filtered_alerts if row.get("XML path")]
        if not view["efiles"] and not alert_efiles:
            st.info("No CTR XML has been created yet.")
        else:
            efile_rows = [
                {
                    "Alert ID": row.get("Alert ID", ""),
                    "Filing status": row.get("Filing status", ""),
                    "XML path": row.get("XML path", ""),
                    "Batch": row.get("Batch", ""),
                }
                for row in filtered_alerts
                if row.get("XML path")
            ]
            if efile_rows:
                st.dataframe(pd.DataFrame(efile_rows), width="stretch", hide_index=True)
            else:
                batch_rows = [
                    {
                        "Batch": row.get("batch_id", ""),
                        "E-file status": row.get("status", ""),
                        "XML path": row.get("xml_path", ""),
                    }
                    for row in view["efiles"]
                ]
                st.dataframe(pd.DataFrame(batch_rows), width="stretch", hide_index=True)

if "ack" in tab_map:
    with tab_map["ack"]:
        if filtered_acks:
            st.dataframe(pd.DataFrame(filtered_acks), width="stretch", hide_index=True)
        else:
            st.info("No FinCEN acknowledgement matches the selected date or alert ID.")

if "held" in tab_map:
    with tab_map["held"]:
        if filtered_held:
            held_rows = [
                {
                    "Business date": row.get("business_date", ""),
                    "Party": row.get("applicable_party_id", ""),
                    "Status": row.get("status", ""),
                    "Reason": row.get("error_reason", ""),
                    "Batch": row.get("batch_id", ""),
                }
                for row in filtered_held
            ]
            st.dataframe(pd.DataFrame(held_rows), width="stretch", hide_index=True)
        else:
            st.success("No aggregations are currently held for the selected date.")

if "users" in tab_map:
    with tab_map["users"]:
        st.caption("Role-based access for this local operations UI.")
        st.dataframe(pd.DataFrame(list_users()), width="stretch", hide_index=True)

latest_batch = view["batches"][0]["batch_id"] if view.get("batches") else None
username = user["username"]

if "reconciliation" in tab_map:
    with tab_map["reconciliation"]:
        render_reconciliation(ledger, view.get("batches") or [], latest_batch)
if "traceability" in tab_map:
    with tab_map["traceability"]:
        render_traceability(ledger, role)
if "performance" in tab_map:
    with tab_map["performance"]:
        render_performance(ledger)
if "coverage" in tab_map:
    with tab_map["coverage"]:
        render_coverage(ledger, latest_batch, role, username)
if "queue" in tab_map:
    with tab_map["queue"]:
        render_queue(ledger, role, username)
if "mil" in tab_map:
    with tab_map["mil"]:
        render_mil(ledger)
if "doep" in tab_map:
    with tab_map["doep"]:
        render_doep(ledger, role, username)
if "qa" in tab_map:
    with tab_map["qa"]:
        render_qa(ledger, username)
if "amendments" in tab_map:
    with tab_map["amendments"]:
        render_amendments(ledger, latest_batch, role, username, view["alerts"])
if "audit" in tab_map:
    with tab_map["audit"]:
        render_audit(ledger)
if "reports" in tab_map:
    with tab_map["reports"]:
        render_reports(ledger)
if "retention" in tab_map:
    with tab_map["retention"]:
        render_retention(ledger, role, username, latest_batch)

if "missed" in tab_map:
    with tab_map["missed"]:
        render_missed(ledger)
