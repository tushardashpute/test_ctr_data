"""Operations UI for CTR alerts, validation errors, and filing status."""

from __future__ import annotations

import html
import os
import secrets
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
from ctr_ui.auth import (
    DEMO_USERS,
    authenticate,
    can_access,
    ensure_auth_store,
    forget_ui_session,
    list_users,
    load_ui_session,
    remember_ui_session,
)
from ctr_ui.data_access import find_ledger, load_operations_view, resolve_alert_id, ui_alert_id
from ctr_ui.mvp_views import (
    render_alert_guidance,
    render_issue_guidance,
    render_regulations,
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
      .block-container {padding-top: 1.4rem; padding-bottom: 1.4rem;}
      .work-banner {
        background: #0b3a5b;
        color: white; border-radius: 0; padding: 0.7rem 1rem; margin-bottom: 0.55rem;
      }
      .work-banner .crumb {font-size: 0.78rem; opacity: 0.85;}
      .work-banner h1 {font-size: 1.15rem; margin: 0.1rem 0 0 0; color: white;}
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
        border: 1px solid #c5d0da; border-radius: 2px; padding: 0.7rem 0.85rem;
        background: #ffffff; margin-bottom: 0.55rem;
      }
      .field-label {font-size: 0.72rem; color: #334e68; font-weight: 650; margin-bottom: 0.12rem;}
      .field-value {
        font-size: 0.92rem; font-weight: 600; color: #102a43; margin-bottom: 0.55rem;
        border: 1px solid #c5d0da; background: #f4f7fa; padding: 0.28rem 0.45rem; min-height: 1.7rem;
      }
      .read-only-flag {color:#b91c1c; font-weight:700; text-align:center; margin: 0.15rem 0 0.45rem 0;}
      .queue-title {font-size: 1.05rem; font-weight: 700; color: #0b3a5b; margin: 0.2rem 0 0.35rem 0;}
      .pipeline {display:flex; gap:0.6rem; flex-wrap:wrap; margin: 0.4rem 0 1.1rem 0;}
      .step {flex:1; min-width:140px; border:1px solid #d9e2ec; border-radius:10px; padding:0.7rem 0.8rem; background:#f8fafc;}
      .step.done {border-color:#0f766e; background:#ecfdf5;}
      .step.current {border-color:#1d6a8a; box-shadow:0 0 0 2px #bfdbfe;}
      .search-panel {
        border: 1px solid #d9e2ec; border-radius: 12px; padding: 0.85rem 1rem 0.35rem 1rem;
        background: #f8fafc; margin: 0.4rem 0 0.9rem 0;
      }
      .field-missing {color:#b91c1c; font-weight:700;}
      a.item-id-link {color:#0b57d0; font-weight:650; text-decoration:underline;}
      .queue-table-wrap {overflow-x:auto; border:1px solid #c5d0da; margin: 0.35rem 0 0.8rem 0;}
      table.queue-table {border-collapse:collapse; width:100%; min-width:1100px; background:#fff;}
      table.queue-table th, table.queue-table td {border:1px solid #d9e2ec; padding:0.38rem 0.5rem; font-size:0.82rem; white-space:nowrap; text-align:left;}
      table.queue-table th {background:#eef3f7; color:#0b3a5b; font-weight:700;}
      table.queue-table tr:nth-child(even) td {background:#f8fafc;}
      .workpaper-table-wrap {overflow-x:auto; border:1px solid #c5d0da; margin: 0.35rem 0 0.7rem 0;}
      table.workpaper-table {border-collapse:collapse; width:100%; background:#fff;}
      table.workpaper-table th, table.workpaper-table td {border:1px solid #d9e2ec; padding:0.38rem 0.5rem; font-size:0.82rem; text-align:left; vertical-align:top;}
      table.workpaper-table th {background:#eef3f7; color:#0b3a5b; font-weight:700; white-space:nowrap;}
      table.workpaper-table td {white-space:normal;}
      table.workpaper-table tr:nth-child(even) td {background:#f8fafc;}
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
    "MIL created": "🔵",
    "Ready to e-file": "🟢",
    "Ready to file": "🟢",
    "Reviewed": "✅",
    "Manual Review": "🟠",
    "Submitted to FinCEN": "🟠",
    "FinCEN accepted": "✅",
    "Obsolete": "⚪",
}

STATUS_CLASS = {
    "Validation hold": "status-hold",
    "CTR created": "status-created",
    "MIL created": "status-created",
    "Ready to e-file": "status-ready",
    "Ready to file": "status-ready",
    "Reviewed": "status-accepted",
    "Manual Review": "status-submitted",
    "Submitted to FinCEN": "status-submitted",
    "FinCEN accepted": "status-accepted",
}

def _clear_alert_query() -> None:
    if "alert" in st.query_params:
        del st.query_params["alert"]


def _set_alert_query(alert_id: str, rows: list[dict] | None = None) -> None:
    display = ui_alert_id(alert_id)
    for row in rows or []:
        stored = str(row.get("Internal alert ID") or row.get("Alert ID") or "")
        item_id = str(row.get("Item ID") or row.get("Display ID") or ui_alert_id(stored))
        if alert_id in {stored, item_id, ui_alert_id(stored)}:
            display = item_id
            break
    if str(st.query_params.get("alert") or "") != display:
        st.query_params["alert"] = display


def _ui_sid() -> str:
    sid = str(st.session_state.get("ui_sid") or st.query_params.get("sid") or "").strip()
    if not sid:
        sid = secrets.token_urlsafe(12)
    st.session_state["ui_sid"] = sid
    return sid


def _remember_user(user: dict) -> str:
    sid = _ui_sid()
    remember_ui_session(sid, user)
    if str(st.query_params.get("sid") or "") != sid:
        st.query_params["sid"] = sid
    return sid


def _current_user() -> dict | None:
    user = st.session_state.get("auth_user")
    if isinstance(user, dict):
        _remember_user(user)
        return user
    sid = str(st.query_params.get("sid") or "").strip()
    restored = load_ui_session(sid)
    if isinstance(restored, dict):
        st.session_state["auth_user"] = restored
        st.session_state["ui_sid"] = sid
        return restored
    return None


def _logout() -> None:
    sid = str(st.session_state.get("ui_sid") or st.query_params.get("sid") or "")
    forget_ui_session(sid)
    st.session_state.pop("auth_user", None)
    st.session_state.pop("ui_sid", None)
    if "sid" in st.query_params:
        del st.query_params["sid"]
    _clear_alert_query()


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
NUMERIC_SORT_COLUMNS = {"Validation errors", "Cash in", "Cash out", "Amount"}
DATE_SORT_COLUMNS = {"Business date", "Last update date", "Adjustment date", "Creation date", "Last adjustment date"}
QUEUE_COLUMN_LABELS = {
    "Alert ID": "Item ID",
    "Business date": "Item Date",
    "Report aggregator key": "Report Aggregator Key",
    "Person TIN": "Person TIN",
    "Person name": "Person Name",
    "Filing status": "Step",
    "Cash in": "Cash-in Amount",
    "Cash out": "Cash-out Amount",
    "Last update date": "Last Update Date",
    "Source channel": "Source Channel",
    "Account number": "Account Number",
    "Has notes": "Has notes",
    "Stand alone": "Stand Alone",
    "BSA ID": "BSA ID",
    "Last adjustment date": "Last Adjustment Date",
    "Item type": "Item Type",
    "Alert type": "Item Type",
}


def _sort_blank(value: object) -> bool:
    return value is None or str(value).strip() == ""


def _sort_number(value: object) -> float:
    try:
        return float(str(value).replace(",", "").replace("$", "").strip() or 0)
    except ValueError:
        return 0.0


def _alert_sort_key(column: str, row: dict) -> tuple:
    value = row.get(column)
    if column in NUMERIC_SORT_COLUMNS:
        return (1 if _sort_blank(value) else 0, _sort_number(value), str(row.get("Alert ID") or ""))
    if column in DATE_SORT_COLUMNS:
        return (1 if _sort_blank(value) else 0, str(value or ""), str(row.get("Alert ID") or ""))
    text = str(value or "").strip()
    return (1 if not text else 0, text.casefold(), str(row.get("Alert ID") or ""))


def _sorted_alert_rows(rows: list[dict], column: str = "Alert ID", ascending: bool = True) -> list[dict]:
    """Sort the alert table by any displayed column, ascending or descending."""
    filled = [row for row in rows if not _sort_blank(row.get(column))]
    blank = [row for row in rows if _sort_blank(row.get(column))]
    ordered = sorted(filled, key=lambda row: _alert_sort_key(column, row), reverse=not ascending)
    return ordered + blank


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
                _remember_user(user)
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
        '<div class="work-banner"><div class="crumb">Work Items &gt; Currency Transaction Report &gt; Alerts</div>'
        "<h1>CTR Alert Work Items</h1></div>",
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

search_nonce = int(st.session_state.get("global_search_nonce", 0))
search_input_key = f"global_alert_query_input_{search_nonce}"

with st.container(border=True):
    st.markdown("**Global search**")
    with st.form("global_alert_search", border=False, clear_on_submit=False):
        search_col, search_btn, clear_btn = st.columns([6, 1, 1])
        with search_col:
            typed_query = st.text_input(
                "Search all CTR, MIL, and DOEP alerts",
                value=st.session_state.get("global_alert_query", ""),
                placeholder="Alert ID, party, date, amount, TIN, transaction",
                key=search_input_key,
                label_visibility="collapsed",
            )
        with search_btn:
            apply_search = st.form_submit_button("Search", type="primary", width="stretch")
        with clear_btn:
            clear_search = st.form_submit_button("Clear", width="stretch")
    if apply_search:
        st.session_state["global_alert_query"] = typed_query.strip()
    if clear_search:
        st.session_state["global_alert_query"] = ""
        st.session_state["global_search_nonce"] = search_nonce + 1
        st.rerun()
    alert_query = str(st.session_state.get("global_alert_query") or "").strip()
    st.caption("Search runs across CTR, MIL, and DOEP. Filters below then narrow the matching alerts.")

VIEW_LABELS = {
    "CTR_REPORT": "Currency Transaction Report",
    "CTR": "All CTRs",
    "MIL": "MIL",
    "DOEP": "DOEP",
}
requested_view = str(st.query_params.get("view") or "").strip()
if st.session_state.get("alert_view") not in VIEW_LABELS:
    st.session_state["alert_view"] = requested_view if requested_view in VIEW_LABELS else "CTR"
alert_view = st.selectbox(
    "View",
    list(VIEW_LABELS),
    format_func=lambda key: VIEW_LABELS[key],
    key="alert_view",
) or "CTR"
alert_kind = "CTR" if alert_view == "CTR_REPORT" else alert_view
if st.session_state.get("last_alert_view") != alert_view:
    previous_view = st.session_state.get("last_alert_view")
    st.session_state["last_alert_view"] = alert_view
    if previous_view is not None:
        st.session_state.pop("status_sel", None)
        st.session_state.pop("selected_alert_id", None)
        st.session_state.pop("queue_pick", None)
        _clear_alert_query()
        st.session_state["alert_table_nonce"] = int(st.session_state.get("alert_table_nonce", 0)) + 1
st.caption("Select Currency Transaction Report, All CTRs, MIL, or DOEP. Only alerts of the selected view are listed.")

filter_left, filter_status, filter_right = st.columns([2, 3, 2])
with filter_left:
    selected_date = st.selectbox("Business date", ["All dates", *view["dates"]])
    account_query = ""
    if alert_kind == "DOEP":
        account_query = st.text_input("Account search for DOEPs", placeholder="Account ID, party, or TIN")
with filter_status:
    status_choices = sorted({row["Filing status"] for row in view["alerts"] if row.get("Alert type", "CTR") == alert_kind and row.get("Filing status") != "Obsolete"})
    st.session_state["status_sel"] = [s for s in st.session_state.get("status_sel", status_choices) if s in status_choices] or status_choices
    selected_statuses = st.multiselect("Filing status", status_choices, key="status_sel")
with filter_right:
    st.caption("Ledger: Oracle (`" + os.environ.get("CTR_ORACLE_DSN", "") + "`)" if os.environ.get("CTR_DB_BACKEND", "").lower() == "oracle" else "Ledger: PostgreSQL (`CTR_DATABASE_URL` or the local default)")
    st.caption(f"Filter the queue, then click a {VIEW_LABELS.get(alert_view, alert_view)} Item ID hyperlink to open notes, attachments, and RFI on this page.")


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
        haystack = " ".join(
            str(row.get(key, ""))
            for key in (
                "Alert ID",
                "Item ID",
                "Display ID",
                "Party",
                "Person name",
                "Business date",
                "TIN",
                "Person TIN",
                "Instrument",
                "Alert type",
                "Item type",
                "Transactions",
                "Branch",
                "Account number",
                "Owner",
                "Has notes",
                "Report aggregator key",
                "Last adjustment date",
            )
        ).lower()
        if _indexed_ids is not None and row.get("Alert type", "CTR") == "CTR":
            return row.get("Alert ID") in _indexed_ids or query.lower() in haystack
        return query.lower() in haystack
    return True


def _matches_account(row: dict, query: str) -> bool:
    if not query:
        return True
    return query.lower() in " ".join(
        str(row.get(key, ""))
        for key in ("Alert ID", "Party", "TIN", "Person TIN", "Transactions", "Source ID", "Account number", "Branch")
    ).lower()


searched_alerts = [
    row
    for row in view["alerts"]
    if row.get("Filing status") != "Obsolete"
    and _matches_alert(row, "All dates", alert_query)
]
filtered_alerts = [
    row
    for row in searched_alerts
    if row.get("Alert type", "CTR") == alert_kind
    and _matches_alert(row, selected_date, "")
    and (not selected_statuses or row["Filing status"] in selected_statuses)
    and _matches_account(row, account_query.strip())
]
if alert_query and not filtered_alerts:
    other_matches = [
        row
        for row in searched_alerts
        if row.get("Alert type", "CTR") != alert_kind
        and _matches_alert(row, selected_date, "")
        and _matches_account(row, account_query.strip())
    ]
    if other_matches:
        match_kinds = sorted({row.get("Alert type", "CTR") for row in other_matches})
        st.info(
            f"No {VIEW_LABELS.get(alert_view, alert_view)} alerts match this search. "
            f"{len(other_matches)} matching alert(s) are in {', '.join(match_kinds)}. "
            "Switch the alert view to open them."
        )
filtered_acks = [row for row in view["submissions"] if _matches_alert(row, selected_date, alert_query.strip())]
filtered_held = [
    row
    for row in view["aggregations"]
    if row["status"] == "HELD_INCOMPLETE_INPUT"
    and (selected_date == "All dates" or row.get("business_date") == selected_date)
]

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
            ("Ask the regulations", "regulations"),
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
            st.dataframe(_validation_issue_frame(model["blockingIssues"]), width="stretch", hide_index=True)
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


def _unknown_flag(alert_id: str, party_id: str, field_name: str, blank: bool) -> None:
    st.checkbox(
        "Unknown",
        value=blank,
        disabled=True,
        key=f"unknown_{alert_id}_{party_id}_{field_name}",
    )


def _render_person_tab(detail: dict) -> None:
    persons = detail.get("persons") or []
    if not persons:
        st.info("No persons involved are stored on this alert.")
        return
    labels = [
        f"{index} {person['partyId']}"
        for index, person in enumerate(persons, start=1)
    ]
    selected = st.selectbox("Select Person Information", labels, key=f"person_{detail['alertId']}")
    person = persons[labels.index(selected)]
    missing_tin = not str(person.get("taxId") or "").strip()
    if missing_tin:
        st.error(f"Party {person['partyId']} is missing TIN. This alert cannot move to Ready to e-file.")
    individual = str(person.get("lastOrEntityName") or "") != "" and bool(str(person.get("firstName") or "").strip())
    alert_id = detail["alertId"]
    party_id = str(person.get("partyId") or "")
    with st.container(border=True):
        st.markdown(f"**{person['displayName'] or person['lastOrEntityName'] or person['partyId']}** · FinCEN Item {person['role']} · Party {person['partyId']}")
        _field("Party ID", person["partyId"], required=True)
        last_col, last_unknown = st.columns([4, 1])
        with last_col:
            _field("Individual Last Name or Entity Name", person["lastOrEntityName"], required=True)
        with last_unknown:
            st.write("")
            _unknown_flag(alert_id, party_id, "last", not str(person.get("lastOrEntityName") or "").strip())
        first_col, first_unknown = st.columns([4, 1])
        with first_col:
            _field("First Name", person["firstName"], required=individual)
        with first_unknown:
            st.write("")
            _unknown_flag(alert_id, party_id, "first", not str(person.get("firstName") or "").strip())
        mid_col, suffix_col = st.columns(2)
        with mid_col:
            _field("Middle Name", person["middleName"])
        with suffix_col:
            _field("Name Suffix", person["nameSuffix"])
        tax_col, id_col, addr_col = st.columns(3)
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
        with addr_col:
            st.caption("ADDRESS")
            _field("Street", person["street"], required=True)
            _field("City, state, ZIP", ", ".join(x for x in (person["city"], person["region"], person["postalCode"]) if x), required=True)
            _field("Country", person["country"], required=True)
        contact_col, cash_col = st.columns(2)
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
                "partyId": "Party ID",
                "role": "FinCEN item",
                "lastOrEntityName": "Last or entity name",
                "firstName": "First name",
                "middleName": "Middle name",
                "nameSuffix": "Name suffix",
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


def _actor_name(role: str) -> str:
    user = _current_user() or {}
    return str(user.get("username") or role)


def _validation_issue_frame(issues: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "Rule ID": issue.get("Category") or "VAL",
                "Entity Type": issue.get("Category") or "",
                "Identification": issue.get("Record ID") or "",
                "Rule Description": issue.get("What is missing") or "",
            }
            for issue in issues
        ]
    )


def _render_workpaper_table(headers: list[str], rows: list[list[object]], empty_message: str) -> None:
    header = "".join(f"<th>{html.escape(column)}</th>" for column in headers)
    if rows:
        body = "".join(
            "<tr>" + "".join(f"<td>{html.escape(str(cell if cell is not None else ''))}</td>" for cell in row) + "</tr>"
            for row in rows
        )
    else:
        body = f'<tr><td colspan="{len(headers)}">{html.escape(empty_message)}</td></tr>'
    st.html(
        '<div class="workpaper-table-wrap"><table class="workpaper-table"><thead><tr>'
        + header
        + "</tr></thead><tbody>"
        + body
        + "</tbody></table></div>"
    )


def _render_alert_workpaper(ledger, detail: dict, role: str) -> None:
    from ctr_mvp.engine import MvpError
    from ctr_ui.alert_workpaper import (
        ATTACH_ROLES,
        NOTE_ROLES,
        RFI_ROLES,
        record_alert_rfi_reply,
        save_alert_attachment,
        save_alert_note,
        send_alert_rfi,
    )

    alert_id = detail["alertId"]
    actor = _actor_name(role)
    st.markdown("### Notes, attachments, and RFI")
    focus = st.session_state.get("workpaper_focus") or "notes"
    tab_order = ["Notes", "Attachments", "RFI email"]
    if focus == "attachments":
        tab_order = ["Attachments", "Notes", "RFI email"]
    elif focus == "rfi":
        tab_order = ["RFI email", "Notes", "Attachments"]
    tabs = dict(zip(tab_order, st.tabs(tab_order)))
    note_tab, attach_tab, rfi_tab = tabs["Notes"], tabs["Attachments"], tabs["RFI email"]
    with note_tab:
        notes = detail.get("notes") or []
        _render_workpaper_table(
            ["When", "By", "Note"],
            [[item.get("created_at"), item.get("actor"), item.get("note_text")] for item in notes],
            "No notes are stored on this alert.",
        )
        if role in NOTE_ROLES:
            with st.form(f"note_form_{alert_id}"):
                note = st.text_area("Add Note")
                submitted = st.form_submit_button("Save note")
            if submitted:
                try:
                    save_alert_note(ledger, alert_id, role, actor, note)
                    st.rerun()
                except MvpError as exc:
                    st.error(str(exc))
        else:
            st.caption("This role can view notes.")
    with attach_tab:
        attachments = detail.get("attachments") or []
        _render_workpaper_table(
            ["When", "By", "File", "Type", "Bytes"],
            [
                [
                    item.get("created_at"),
                    item.get("actor"),
                    item.get("file_name"),
                    item.get("content_type"),
                    item.get("byte_size"),
                ]
                for item in attachments
            ],
            "No attachments are stored on this alert.",
        )
        if attachments:
            labels = [f"{item['file_name']} · {item['attachment_id']}" for item in attachments]
            chosen = st.selectbox("View Attachments", labels, key=f"attach_view_{alert_id}")
            selected = attachments[labels.index(chosen)]
            path = Path(selected["storage_path"])
            if path.exists():
                st.download_button(
                    "Download attachment",
                    data=path.read_bytes(),
                    file_name=selected["file_name"],
                    mime=selected.get("content_type") or "application/octet-stream",
                    key=f"attach_dl_{alert_id}_{selected['attachment_id']}",
                )
            else:
                st.warning("The stored attachment file is missing from disk.")
        if role in ATTACH_ROLES:
            with st.form(f"attach_form_{alert_id}"):
                uploaded = st.file_uploader(
                    "Add Attachments",
                    type=["pdf", "png", "jpg", "jpeg", "txt", "csv", "xlsx", "docx"],
                )
                submitted = st.form_submit_button("Save attachment")
            if submitted:
                try:
                    if uploaded is None:
                        raise MvpError("Choose a file before saving the attachment.")
                    save_alert_attachment(
                        ledger,
                        alert_id,
                        role,
                        actor,
                        uploaded.name,
                        uploaded.type or "application/octet-stream",
                        uploaded.getvalue(),
                    )
                    st.rerun()
                except MvpError as exc:
                    st.error(str(exc))
        else:
            st.caption("This role can view attachments.")
    with rfi_tab:
        messages = detail.get("rfiMessages") or []
        _render_workpaper_table(
            ["When", "Direction", "From", "To", "Subject", "In reply to", "Message"],
            [
                [
                    item.get("created_at"),
                    item.get("direction"),
                    item.get("from_address"),
                    item.get("to_address"),
                    item.get("subject"),
                    item.get("in_reply_to_message_id"),
                    item.get("body_text"),
                ]
                for item in messages
            ],
            "No RFI email is stored on this alert.",
        )
        persons = detail.get("persons") or []
        default_to = next((str(person.get("email") or "") for person in persons if person.get("email")), "")
        if role in RFI_ROLES:
            st.markdown("**Send RFI email**")
            with st.form(f"rfi_send_form_{alert_id}"):
                to_address = st.text_input("To", value=default_to)
                subject = st.text_input("Subject", value=f"RFI for {alert_id}")
                body = st.text_area("Message")
                send_submitted = st.form_submit_button("Send RFI email")
            if send_submitted:
                try:
                    send_alert_rfi(ledger, alert_id, role, actor, to_address=to_address, subject=subject, body_text=body)
                    st.rerun()
                except MvpError as exc:
                    st.error(str(exc))
            outbound = [item for item in messages if item.get("direction") == "OUTBOUND"]
            st.markdown("**Record received reply**")
            if outbound:
                reply_labels = [f"{item['created_at']} · {item['subject']} · {item['message_id']}" for item in outbound]
                with st.form(f"rfi_reply_form_{alert_id}"):
                    reply_choice = st.selectbox("Reply to previously sent email", reply_labels)
                    original = outbound[reply_labels.index(reply_choice)]
                    reply_from = st.text_input("Reply from", value=original.get("to_address") or "")
                    reply_subject = st.text_input("Reply subject", value=f"Re: {original.get('subject') or ''}")
                    reply_body = st.text_area("Reply message")
                    reply_submitted = st.form_submit_button("Save received reply")
                if reply_submitted:
                    try:
                        record_alert_rfi_reply(
                            ledger,
                            alert_id,
                            role,
                            actor,
                            in_reply_to_message_id=original["message_id"],
                            from_address=reply_from,
                            subject=reply_subject,
                            body_text=reply_body,
                        )
                        st.rerun()
                    except MvpError as exc:
                        st.error(str(exc))
            else:
                st.caption("Send an RFI email first. A received reply is stored against that sent message.")
            st.caption("RFI mail is stored on this local alert workpaper. Nothing is sent to a live mailbox.")
        else:
            st.caption("This role can view RFI email.")


def _ack_error_frame(errors: list[dict]) -> pd.DataFrame:
    if not errors:
        return pd.DataFrame(columns=["Error Code", "Entity Type", "Identification", "Error Description"])
    rows = []
    for error in errors:
        rows.append(
            {
                "Error Code": error.get("Error Code") or error.get("error_code") or "",
                "Entity Type": error.get("Entity Type") or error.get("entity_type") or "",
                "Identification": error.get("Identification") or error.get("identification") or "",
                "Error Description": error.get("Error Description") or error.get("error_description") or "",
            }
        )
    return pd.DataFrame(rows)


def _render_ctr_header(detail: dict) -> None:
    st.markdown(
        f"### Work Items &gt; Currency Transaction Report &gt; Alerts: {html.escape(ui_alert_id(detail['alertId']))}"
        f" &nbsp; {_status_html(detail['filingStatus'])}",
        unsafe_allow_html=True,
    )
    if detail.get("filingStatus") in {"Submitted to FinCEN", "FinCEN accepted"}:
        st.markdown('<div class="read-only-flag">Read-Only</div>', unsafe_allow_html=True)
    with st.container(border=True):
        h1, h2, h3 = st.columns(3)
        with h1:
            _field("CTR Identifier", ui_alert_id(detail["alertId"]))
            _field("CTR Transaction Date", detail["businessDate"])
            _field("Adjustment Date", detail.get("adjustmentDate"))
            _field("Is Stand Alone?", detail.get("standAlone") or "N")
        with h2:
            _field("Creation Date", _display_time(detail.get("createdAt")))
            _field("Branch Code", detail.get("branchCode"))
            _field("BSA ID", detail.get("bsaId"))
            _field("Is Legacy", "N")
        with h3:
            _field("Last Update Date", _display_time(detail.get("updatedAt")))
            _field("Status", detail["filingStatus"])
            _field("Acknowledgment Date", _display_time(detail.get("acknowledgementDate")))


def _render_alert_toolbar(ledger, detail: dict, role: str) -> None:
    alert_id = detail["alertId"]
    buttons = st.columns(3)
    with buttons[0]:
        if role == "admin":
            if detail.get("legalHold") == "Y":
                if st.button("Cancel Legal Hold", key=f"tb_hold_off_{alert_id}", width="stretch"):
                    from ctr_mvp.guide_ops import set_legal_hold

                    set_legal_hold(ledger, alert_id, role, enable=False)
                    st.rerun()
            elif st.button("Legal Hold", key=f"tb_hold_on_{alert_id}", width="stretch"):
                from ctr_mvp.guide_ops import set_legal_hold

                set_legal_hold(ledger, alert_id, role, enable=True)
                st.rerun()
    with buttons[1]:
        if st.button("Print", key=f"tb_print_{alert_id}", width="stretch"):
            st.session_state["print_alert_id"] = alert_id
    with buttons[2]:
        st.caption(f"Has notes: {'Y' if detail.get('notes') else 'N'}")
    if st.session_state.get("print_alert_id") == alert_id:
        st.info("Use the browser print command to print this alert display.")


def _render_alert_footer(detail: dict) -> None:
    foot = st.columns(2)
    with foot[0]:
        st.caption(f"Legal Hold: {detail.get('legalHold') or 'N'}")
    with foot[1]:
        if st.button("Close", key=f"ft_close_{detail['alertId']}"):
            st.session_state.pop("selected_alert_id", None)
            st.session_state.pop("queue_pick", None)
            _clear_alert_query()
            st.session_state["alert_table_nonce"] = int(st.session_state.get("alert_table_nonce", 0)) + 1
            st.rerun()


def _render_typed_alert_detail(ledger, detail: dict, role: str) -> None:
    kind = detail.get("alertType") or "CTR"
    _render_alert_workpaper(ledger, detail, role)
    _render_alert_toolbar(ledger, detail, role)
    if kind == "CTR":
        _render_ctr_header(detail)
    else:
        st.markdown(
            f"### {kind} alert: {detail['alertId']} &nbsp; {_status_html(detail['filingStatus'])}",
            unsafe_allow_html=True,
        )
        with st.container(border=True):
            h1, h2, h3 = st.columns(3)
            if kind == "MIL":
                with h1:
                    _field("MIL Identifier", detail["alertId"])
                    _field("MIL Transaction Date", detail["businessDate"])
                    _field("Adjustment Date", detail.get("adjustmentDate"))
                    _field("Is Stand Alone?", detail.get("standAlone") or "Y")
                with h2:
                    _field("Creation Date", _display_time(detail.get("createdAt")))
                    _field("Branch Code", (detail.get("payload") or {}).get("branch_id") or detail.get("branchCode"))
                    _field("Purchaser", detail["party"])
                    _field("Instrument", detail.get("instrumentKind"))
                with h3:
                    _field("Last Update Date", _display_time(detail.get("updatedAt")))
                    _field("Status", detail["filingStatus"])
                    _field("Amount", detail.get("cashIn"))
                    _field("Acknowledgment Date", _display_time(detail.get("acknowledgementDate")))
            else:
                designation = detail.get("designation") or {}
                with h1:
                    _field("Exemption ID", detail["alertId"])
                    _field("TIN", detail.get("tin"))
                    _field("Customer name", designation.get("exempt_person_name") or detail["party"])
                    _field("Effective date", detail.get("businessDate"))
                with h2:
                    _field("Creation Date", _display_time(detail.get("createdAt")))
                    _field("Exemption type", detail.get("exemptionType"))
                    _field("Next certification", detail.get("nextCertificationDate"))
                    _field("BSA ID", detail.get("bsaId"))
                with h3:
                    _field("Last Update Date", _display_time(detail.get("updatedAt")))
                    _field("Status", detail["filingStatus"])
                    _field("E-file status", detail.get("efileStatus") or detail["filingStatus"])
                    _field("Acknowledgment Date", _display_time(detail.get("acknowledgementDate")))
    next_status = detail.get("nextStatus")
    if kind == "CTR":
        st.markdown(_stepper_html(detail["filingStatus"] if detail["filingStatus"] in FILING_STEPS else "CTR created"), unsafe_allow_html=True)
    if next_status and role != "viewer":
        if st.button(f"Change step to {next_status}", type="primary"):
            try:
                change_alert_status(ledger, detail["alertId"], next_status, role)
                st.rerun()
            except AlertWorkflowError as exc:
                st.error(str(exc))
    if detail.get("sourceAlerts"):
        st.subheader("Source alerts")
        st.dataframe(pd.DataFrame(detail["sourceAlerts"]), width="stretch", hide_index=True)
    if role in {"analyst", "admin"} and detail["filingStatus"] in {"Validation hold", "MIL created", "Ready to file", "Manual Review"}:
        with st.expander(f"Modify {kind} alert"):
            edit_party = st.text_input("Party ID", value=detail.get("party") or "", key=f"edit_party_{detail['alertId']}")
            edit_amount = st.text_input("Amount", value=str(detail.get("cashIn") or ""), key=f"edit_amount_{detail['alertId']}")
            edit_tin = st.text_input("TIN", value=detail.get("tin") or "", key=f"edit_tin_{detail['alertId']}")
            edit_instrument = st.text_input("Instrument", value=detail.get("instrumentKind") or "", key=f"edit_instrument_{detail['alertId']}")
            edit_exemption = st.text_input("Exemption type", value=detail.get("exemptionType") or "", key=f"edit_exemption_{detail['alertId']}")
            if st.button("Save modifications", key=f"save_mod_{detail['alertId']}"):
                from ctr_mvp.guide_ops import modify_ops_alert
                from ctr_mvp.engine import MvpError

                try:
                    modify_ops_alert(
                        ledger,
                        detail["alertId"],
                        role,
                        party_id=edit_party,
                        cash_amount=edit_amount,
                        tin=edit_tin,
                        instrument_kind=edit_instrument,
                        exemption_type=edit_exemption,
                    )
                    st.rerun()
                except MvpError as exc:
                    st.error(str(exc))
    tabs = (
        ["Validation(s)", "Person(s) Involved in Transaction(s)", "Financial Institution Where Transaction(s) Take(s) Place", "Transaction(s)", "Amount and Type of Transaction(s)"]
        if kind == "MIL"
        else ["Validation(s) & Acknowledgement(s)", "CTR Exemption Details", "Business Information", "Account(s) Information", "Filing & Affiliated Financial Institution(s)"]
    )
    section_tabs = st.tabs(tabs)
    with section_tabs[0]:
        st.markdown(f"**Validation Issue(s) as of:** {_display_time(detail.get('updatedAt')) or '—'}")
        if detail["blockingIssues"]:
            st.error("Validations are open on this alert.")
            st.dataframe(_validation_issue_frame(detail["blockingIssues"]), width="stretch", hide_index=True)
        else:
            st.success("No validations are open on this alert.")
        st.markdown(f"**E-file Acknowledgement Error(s) as of:** {_display_time(detail.get('acknowledgementDate')) or '—'}")
        st.dataframe(_ack_error_frame(detail.get("acknowledgementErrors") or []), width="stretch", hide_index=True)
        if kind == "DOEP":
            st.write(f"**BSA ID:** `{detail.get('bsaId') or ''}`")
    with section_tabs[1]:
        st.write(f"**Party:** {detail.get('party')}")
        if kind == "DOEP":
            designation = detail.get("designation") or {}
            st.write(f"**Exempt person name:** {designation.get('exempt_person_name', '')}")
            st.write(f"**TIN / type:** {designation.get('tin', '')} / {designation.get('tin_type', '')}")
            st.write(f"**Status:** {designation.get('status', '')}")
    with section_tabs[2]:
        designation = detail.get("designation") or {}
        st.write(f"**Address:** {designation.get('address', '')}")
        st.write(f"**City, state, ZIP:** {designation.get('city', '')}, {designation.get('state', '')} {designation.get('zip', '')}")
        st.write(f"**Country:** {designation.get('country', '')}")
    with section_tabs[3]:
        tx_ids = detail.get("transactionIds") or []
        if tx_ids:
            st.write(", ".join(tx_ids))
        else:
            st.info("No transactions are stored on this alert.")
    with section_tabs[4]:
        if kind == "MIL":
            st.write(f"**Total cash:** {detail.get('cashIn')}")
            st.write(f"**Instrument:** {detail.get('instrumentKind')}")
        else:
            st.write("DOEP filing uses the local simulated acknowledgement path. Nothing is sent to BSA E-Filing.")
    if detail.get("history"):
        st.subheader("History")
        st.dataframe(pd.DataFrame(detail["history"]), width="stretch", hide_index=True)
    if role == "admin":
        if st.button("Mark candidate for purge"):
            from ctr_mvp.guide_ops import mark_candidate_for_purge

            try:
                mark_candidate_for_purge(ledger, detail["alertId"], role)
                st.rerun()
            except Exception as exc:
                st.error(str(exc))
    _render_alert_footer(detail)


def _queue_action_alert_id(rows: list[dict]) -> str:
    selected = str(st.session_state.get("selected_alert_id") or st.session_state.get("queue_pick") or "")
    return resolve_alert_id(selected, rows)


def _render_queue_toolbar(ledger, rows: list[dict], role: str) -> None:
    alert_id = _queue_action_alert_id(rows)
    hold_col, add_col, view_col, refresh_col, action_col = st.columns([1.3, 1.5, 1.5, 1, 2])
    with hold_col:
        if st.button("Legal Hold", key="queue_legal_hold", width="stretch"):
            if not alert_id:
                st.warning("Click an Item ID hyperlink first, then use Legal Hold.")
            elif role != "admin":
                st.warning("Only admin can change legal hold.")
            else:
                from ctr_mvp.guide_ops import load_ops_alert, set_legal_hold

                current = load_ops_alert(ledger, alert_id) or {}
                set_legal_hold(ledger, alert_id, role, enable=current.get("legal_hold") != "Y")
                st.rerun()
    with add_col:
        if st.button("Add Attachments", key="queue_add_attachments", width="stretch"):
            if not alert_id:
                st.warning("Click an Item ID hyperlink first, then add attachments.")
            else:
                st.session_state["selected_alert_id"] = alert_id
                st.session_state["workpaper_focus"] = "attachments"
                st.rerun()
    with view_col:
        if st.button("View Attachments", key="queue_view_attachments", width="stretch"):
            if not alert_id:
                st.warning("Click an Item ID hyperlink first, then view attachments.")
            else:
                st.session_state["selected_alert_id"] = alert_id
                st.session_state["workpaper_focus"] = "attachments"
                st.rerun()
    with refresh_col:
        if st.button("Refresh", key="queue_refresh", width="stretch"):
            st.rerun()
    with action_col:
        action = st.selectbox(
            "CTR Actions",
            ["CTR Actions", "Open alert", "Add Note", "View Notes", "RFI email"],
            key="queue_ctr_actions",
            label_visibility="collapsed",
        )
        if action != "CTR Actions":
            if not alert_id:
                st.warning("Click an Item ID hyperlink first.")
            else:
                st.session_state["selected_alert_id"] = alert_id
                if action == "Add Note" or action == "View Notes":
                    st.session_state["workpaper_focus"] = "notes"
                elif action == "RFI email":
                    st.session_state["workpaper_focus"] = "rfi"
                st.session_state["queue_ctr_actions"] = "CTR Actions"
                st.rerun()


def _item_id_href(item_id: str) -> str:
    sid = _ui_sid()
    view = str(st.session_state.get("alert_view") or "CTR")
    return f"/?sid={sid}&view={view}&alert={item_id}"


def _queue_column_label(column: str) -> str:
    return QUEUE_COLUMN_LABELS.get(column, column)


def _format_queue_value(column: str, value: object) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)) or str(value).strip() == "":
        return ""
    if column in {"Business date", "Last adjustment date", "Last update date", "Adjustment date", "Creation date"}:
        parsed = pd.to_datetime(value, errors="coerce")
        if pd.notna(parsed):
            return parsed.strftime("%m/%d/%Y")
    if column in {"Cash in", "Cash out", "Amount"}:
        try:
            return f"${float(value):,.2f}"
        except (TypeError, ValueError):
            return str(value)
    if column == "Filing status":
        status = str(value)
        return f"{STATUS_ICON.get(status, '⚪')} {status}"
    return str(value)


def _render_queue_html_table(rows: list[dict], columns: list[str]) -> None:
    header = "".join(f"<th>{html.escape(_queue_column_label(column))}</th>" for column in columns)
    body_rows = []
    for row in rows:
        cells = []
        for column in columns:
            if column == "Item ID":
                item_id = str(row.get("Item ID") or ui_alert_id(row.get("Internal alert ID") or row.get("Alert ID") or ""))
                href = html.escape(_item_id_href(item_id), quote=True)
                cells.append(
                    f'<td><a class="item-id-link" href="{href}" target="_self">{html.escape(item_id)}</a></td>'
                )
            else:
                cells.append(f"<td>{html.escape(_format_queue_value(column, row.get(column)))}</td>")
        body_rows.append("<tr>" + "".join(cells) + "</tr>")
    st.html(
        '<div class="queue-table-wrap"><table class="queue-table"><thead><tr>'
        + header
        + "</tr></thead><tbody>"
        + "".join(body_rows)
        + "</tbody></table></div>"
    )


def _alert_row_ids(rows: list[dict]) -> list[str]:
    return [str(row.get("Internal alert ID") or row.get("Alert ID") or "") for row in rows]


def _render_open_alert(ledger, selected_alert_id: str, alert_ids: list[str], role: str, rows: list[dict]) -> None:
    if selected_alert_id not in alert_ids:
        alert_ids = [selected_alert_id, *alert_ids]
    current_index = alert_ids.index(selected_alert_id)
    nav_prev, nav_close, nav_next, nav_count = st.columns([1, 2, 1, 2])
    with nav_prev:
        if st.button("Previous", disabled=current_index == 0):
            next_id = alert_ids[current_index - 1]
            st.session_state["selected_alert_id"] = next_id
            _set_alert_query(next_id, rows)
            st.rerun()
    with nav_close:
        if st.button("Close alert", width="stretch"):
            st.session_state.pop("selected_alert_id", None)
            st.session_state.pop("queue_pick", None)
            _clear_alert_query()
            st.session_state["alert_table_nonce"] = int(st.session_state.get("alert_table_nonce", 0)) + 1
            st.rerun()
    with nav_next:
        if st.button("Next", disabled=current_index >= len(alert_ids) - 1):
            next_id = alert_ids[current_index + 1]
            st.session_state["selected_alert_id"] = next_id
            _set_alert_query(next_id, rows)
            st.rerun()
    with nav_count:
        st.caption(f"Item {current_index + 1} of {len(alert_ids)}")

    detail = load_alert_detail(ledger, selected_alert_id)
    if detail is None:
        st.warning("The selected alert could not be loaded.")
        return
    payload = detail.get("payload") or {}
    typed_only = (detail.get("alertType") or "CTR") != "CTR" or bool(
        payload.get("consolidationKind") or payload.get("ingested") or payload.get("manual")
    )
    if typed_only:
        _render_typed_alert_detail(ledger, detail, role)
        return

    _render_alert_workpaper(ledger, detail, role)
    _render_alert_toolbar(ledger, detail, role)
    _render_ctr_header(detail)

    st.markdown(_stepper_html(detail["filingStatus"]), unsafe_allow_html=True)
    render_alert_guidance(ledger, detail)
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
        st.markdown(f"**Validation Issue(s) as of:** {_display_time(detail.get('updatedAt')) or '—'}")
        if detail["blockingIssues"]:
            st.error("Validations are open on this alert. Ready to e-file stays blocked until they are cleared.")
            st.dataframe(_validation_issue_frame(detail["blockingIssues"]), width="stretch", hide_index=True)
            with st.expander("Regulation help for these validations"):
                render_issue_guidance(ledger, detail["blockingIssues"], detail["alertId"])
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
        st.markdown(f"**E-file Acknowledgement Error(s) as of:** {_display_time(detail.get('acknowledgementDate')) or '—'}")
        st.dataframe(_ack_error_frame(detail.get("acknowledgementErrors") or []), width="stretch", hide_index=True)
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
    _render_alert_footer(detail)


def _render_alert_view(ledger, rows: list[dict], role: str, all_alerts: list[dict] | None = None) -> None:
    alert_view = st.session_state.get("alert_view", "CTR")
    source_rows = all_alerts or rows
    selected_token = str(st.query_params.get("alert") or st.session_state.get("selected_alert_id") or "")
    selected_alert_id = resolve_alert_id(selected_token, source_rows)
    source_ids = _alert_row_ids(source_rows)
    if selected_alert_id and selected_alert_id in source_ids:
        st.session_state["selected_alert_id"] = selected_alert_id
        _set_alert_query(selected_alert_id, source_rows)
        filtered_ids = _alert_row_ids(rows)
        nav_ids = filtered_ids if selected_alert_id in filtered_ids else source_ids
        _render_open_alert(ledger, selected_alert_id, nav_ids, role, source_rows)
        return

    if not rows:
        st.info(f"No {VIEW_LABELS.get(alert_view, alert_view)} alerts match the selected date, ID, or filing status.")
        return

    title = {
        "CTR_REPORT": "Currency Transaction Report",
        "CTR": "All CTRs",
        "MIL": "All MILs",
        "DOEP": "All DOEPs",
    }.get(alert_view, alert_view)
    st.markdown(f'<div class="queue-title">{title}</div>', unsafe_allow_html=True)
    _render_queue_toolbar(ledger, rows, role)
    if alert_view == "MIL":
        queue_columns = [
            column
            for column in (
                "Item ID",
                "Business date",
                "Item type",
                "Filing status",
                "Owner",
                "Source channel",
                "Last adjustment date",
                "Person name",
                "Branch",
                "Party",
                "Person TIN",
                "Amount",
                "Instrument",
                "Account number",
                "Has notes",
                "Last update date",
                "Validation errors",
            )
            if column in rows[0]
        ]
    elif alert_view == "DOEP":
        queue_columns = [
            column
            for column in (
                "Item ID",
                "Business date",
                "Item type",
                "Filing status",
                "Owner",
                "Source channel",
                "Last adjustment date",
                "Person name",
                "Party",
                "Person TIN",
                "TIN",
                "Exemption type",
                "Has notes",
                "Last update date",
                "Validation errors",
                "BSA ID",
            )
            if column in rows[0]
        ]
    elif alert_view == "CTR_REPORT":
        queue_columns = [
            column
            for column in (
                "Item ID",
                "Business date",
                "Item type",
                "Filing status",
                "Owner",
                "Source channel",
                "Last adjustment date",
                "Person name",
                "Person TIN",
            )
            if column in rows[0]
        ]
    else:
        queue_columns = [
            column
            for column in (
                "Item ID",
                "Business date",
                "Branch",
                "Report aggregator key",
                "Person TIN",
                "Person name",
                "Party",
                "Owner",
                "Filing status",
                "Cash in",
                "Cash out",
                "Last update date",
                "Source channel",
                "Account number",
                "Has notes",
                "Stand alone",
                "Last adjustment date",
                "BSA ID",
                "Validation errors",
            )
            if column in rows[0]
        ]
    sort_left, sort_right = st.columns([3, 2])
    with sort_left:
        sort_by = st.selectbox(
            "Sort table by",
            queue_columns,
            index=0,
            key=f"alert_table_sort_{alert_view}",
        )
    with sort_right:
        sort_order = st.segmented_control(
            "Order",
            ["Ascending", "Descending"],
            default="Ascending",
            key=f"alert_table_order_{alert_view}",
        ) or "Ascending"
    display_rows = []
    for row in rows:
        item = dict(row)
        item["Internal alert ID"] = row.get("Internal alert ID") or row.get("Alert ID")
        item["Item ID"] = row.get("Item ID") or ui_alert_id(item["Internal alert ID"])
        item["Alert ID"] = item["Item ID"]
        display_rows.append(item)
    rows = _sorted_alert_rows(display_rows, sort_by if sort_by != "Alert ID" else "Item ID", sort_order != "Descending")
    # Pager sits on top of the table: Previous / Next, page size, and the range being shown.
    all_rows = rows
    total = len(all_rows)
    size_col, prev_col, page_col, next_col, range_col = st.columns([2, 1, 2, 1, 3])
    with size_col:
        page_size = st.selectbox("Alerts per page", PAGE_SIZES, index=PAGE_SIZES.index(DEFAULT_PAGE_SIZE), key="queue_page_size")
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
        st.caption(f"Showing {start + 1:,}–{start + len(rows):,} of {total:,} {VIEW_LABELS.get(st.session_state.get('alert_view', 'CTR'), 'CTR')} alerts · page {page} of {page_count}")

    st.caption(
        f"Sorted by {sort_by} ({sort_order.lower()}). "
        f"Every column can be sorted ascending or descending from Sort table by or Order. "
        f"Click an Item ID hyperlink in the table to open that {VIEW_LABELS.get(st.session_state.get('alert_view', 'CTR'), 'CTR')} alert with notes, attachments, and RFI on this page."
    )
    _render_queue_html_table(rows, queue_columns)
    st.info("Click an Item ID hyperlink to open notes, attachments, and RFI on this page.")


requested_alert = str(st.query_params.get("alert") or "").strip()
if requested_alert:
    resolved = resolve_alert_id(requested_alert, view["alerts"])
    if resolved:
        st.session_state["selected_alert_id"] = resolved

if "alerts" in tab_map:
    with tab_map["alerts"]:
        _render_alert_view(ledger, filtered_alerts, role, view["alerts"])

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
if "regulations" in tab_map:
    with tab_map["regulations"]:
        render_regulations(ledger)
