"""Welcome page: the wells that are active today and what each of them is doing.

The status of a well comes from the FastAPI, which makes it after every sync (see
PDU_Func/WellStatus.py). For a well without a fresh one there (older FastAPI, no sync yet) it
is made here from the same Activity Summary rows. This page only reads.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta

import pandas as pd
import streamlit as st
from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx

import pdu_ui as ui
from PDU_Func import AppLog, IO_Data, WellStatus

STATUS_TTL = 300                        # seconds; the sync runs every 15 minutes
FRESH = timedelta(hours=1)              # older: "late", and a stored status is made again


def _now():
    return AppLog.now().replace(tzinfo=None)


@st.cache_data(ttl=60, max_entries=50, show_spinner=False)
def _stored(wids):
    """{wid: status} from the FastAPI. Empty with a FastAPI that does not have it."""
    try:
        return {int(s["wid"]): s for s in IO_Data.FastAPIWellStatus_Get(wids)}
    except Exception as e:
        print(f"[Welcome] no well status from the FastAPI: {e}")
        return {}


@st.cache_data(ttl=STATUS_TTL, max_entries=200, show_spinner=False)
def _make(wid, active_from):
    return WellStatus.make(wid, _now(), active_from)


def _statuses(wells):
    """Gives (wid, status) one by one, as soon as each is known. status: a dict, None without
    an Activity Summary, or an Exception when DOME did not answer."""
    stored = _stored(tuple(wells["wid"]))
    late = []
    for w in wells.itertuples():
        status = stored.get(w.wid)
        if status and _now() - pd.Timestamp(status["UpdatedAt"]) < FRESH:
            yield w.wid, status
        else:
            late.append(w)
    pool = ThreadPoolExecutor(5, initializer=add_script_run_ctx, initargs=(None, get_script_run_ctx()))
    try:
        jobs = {pool.submit(_make, w.wid, w.active_date): w.wid for w in late}
        for job in as_completed(jobs):
            wid = jobs[job]
            error = job.exception()
            if error:
                AppLog.exception("well_status_failed", error, wid=wid)
            yield wid, (stored.get(wid) or error) if error else job.result()
    finally:
        pool.shutdown(wait=False, cancel_futures=True)      # the user clicked something: do not wait for DOME


def refresh():
    for cache in (_stored, _make, IO_Data.readActiveWells):
        cache.clear()


def _totals(wells, found):
    known = [s for s in found.values() if isinstance(s, dict)]
    live = [s for s in known if _now() - pd.Timestamp(s["LastUpdate"]) < FRESH]
    loading = len(found) < len(wells)
    info = {"Active wells": len(wells)}
    if not loading:
        info |= {"Updated in the last hour": len(live),
                 "Drilling now": sum(s["Activity"] == WellStatus.DRILLING for s in live),
                 "Drilled in 24 h": f"{sum(s['Meterage'] for s in live):,.0f} m"}
    user = st.session_state["UserAuthDict"]["data"].get("user_name") or ""
    ui.header(f"Welcome, {user}" if user else "Welcome", info,
              status="Loading the latest operations" if loading else f"{_now():%d %b %Y, %H:%M} WIB",
              note=f"{len(found)} of {len(wells)} wells" if loading else "Read from the Activity Summary", live=loading)


def _show_row(well, status, selected, openWell, state=""):
    """One row of the list. state makes the key of its button unique while the row is still loading or is moved."""
    with st.container(key=f"wellrow_{'selected_' if selected else ''}{well.wid}{state}", gap=None):
        known = isinstance(status, dict)
        last = status["LastUpdate"] if known else None
        # an invisible button over the whole row
        st.button(well.well_name, key=f"OpenWell_{well.wid}{state}", on_click=openWell, args=(well.company_name, well.well_name, last),
                  help=ui.well_operations(status) if known else None)
        rig = "" if well.rig_name in ("", "-") or pd.isna(well.rig_name) else f"Rig {well.rig_name}"
        note = ("Loading the latest operation..." if state == "_loading" else
                "DOME did not answer. Press Refresh to try again." if isinstance(status, Exception) else
                "No Activity Summary yet")
        ui.well_row(well.well_name, " · ".join(x for x in (well.company_name, rig) if x), well.active_date,
                    status if known else None, _now(), FRESH, note)


def App(openWell):
    """openWell(company, well, last update): selects them in the sidebar and opens Activity mapping."""
    top = st.empty()
    wells, failed = IO_Data.call_or_stop("Loading the active wells from DOME", IO_Data.getActiveWells,
                                         st.session_state["UserAuthDict"], _now().date())
    wells = wells.sort_values(["active_date", "well_name"], ignore_index=True)      # the longest running well first
    found = {}
    with top.container():
        _totals(wells, found)
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader("Active wells", anchor=False, width="content")
        ui.legend()
        st.space("stretch")
        st.button("Refresh", icon=":material/refresh:", type="tertiary", on_click=refresh, key="RefreshWelcome",
                  help="Read the wells and their latest operation again")
    if failed:
        st.warning(f"The wells of {len(failed)} companies could not be read: {', '.join(failed)}.")
    if wells.empty:
        st.info("No well is active today. Select a company and a well on the left.", icon=":material/event_busy:")
        return
    chosen = (st.session_state.get("SelComp"), st.session_state.get("SelWell"))
    with st.container(key="wells", gap=None):
        ui.well_row_names()
        places = {w.wid: (w, st.empty()) for w in wells.itertuples()}
        behind = {w.wid: st.empty() for w in wells.itertuples()}        # wells without an Activity Summary
    selected = {w.wid: (w.company_name, w.well_name) == chosen for w in wells.itertuples()}
    for w, place in places.values():
        with place:
            _show_row(w, None, selected[w.wid], openWell, "_loading")
    for wid, status in _statuses(wells):
        found[wid] = status
        w, place = places[wid]
        if status is None:
            place.empty()
            place = behind[wid]
        with place:
            _show_row(w, status, selected[wid], openWell)
    with top.container():
        _totals(wells, found)
