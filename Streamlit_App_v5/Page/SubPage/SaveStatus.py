"""Confirmation before saving, and the status of a save (see PDU_Func/SaveJob.py)."""
import time

import pandas as pd
import streamlit as st

from PDU_Func import AppLog, IO_Data, SaveJob

MINE = "SaveJob_mine"           # job started in this session, until its edits are cleared
WATCHED = "SaveJob_watched"     # id of the job whose result this session will show
TOASTED = "SaveJob_toasted"     # id of the job whose result was already shown as a toast


def start(WellInfoDict, title, func, clear_keys=(), rows=None):
    """Start func() as a save job of this well. Raises SaveJob.Busy."""
    user = st.session_state['UserAuthDict']['data'].get('user_name', '')
    job = SaveJob.start(WellInfoDict['wid'], title, func, user=user, clear_keys=clear_keys, rows=rows)
    st.session_state[MINE] = job
    st.session_state[WATCHED] = job.id
    return job


def clearSavedEdits():
    """Drop the edits that are stored now, so the table is read again. Nothing written:
    keep them, so the user does not have to type them again."""
    job = st.session_state.get(MINE)
    if job is None or job.running:
        return
    del st.session_state[MINE]
    if job.changed:
        for key in job.clear_keys:
            if key in st.session_state:
                del st.session_state[key]


# ---- small saves, without a job -------------------------------------------------
def notice(key, saved="", error=""):
    """The result of a save, for showNotice() in the next run: the page reloads first, to
    show what is stored."""
    st.session_state[f"{key}_notice"] = (saved, error)


def showNotice(key, container=st):
    saved, error = st.session_state.pop(f"{key}_notice", ("", ""))
    if saved:
        st.toast(saved, icon=":material/check:")
    if error:
        container.error(error)


# ---- status ---------------------------------------------------------------------
def _atText(job, at):
    """The hours a stage is working on, with the Activity / Sub-Activity stored there."""
    start, end, label = at
    start, end = pd.Timestamp(start), None if end is None else pd.Timestamp(end)
    if label is None and job.rows is not None and not job.rows.empty:
        row_start, row_end = pd.to_datetime(job.rows["StartDateTime"]), pd.to_datetime(job.rows["EndDateTime"])
        found = job.rows[row_start == start if end is None else (row_start < end) & (row_end > start)]
        if end is None and not found.empty:
            end = pd.Timestamp(found["EndDateTime"].iloc[0])
        names = (found["LABEL_Activity"].astype(str) + " / " + found["LABEL_SubActivity"].astype(str)).unique().tolist()
        label = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    hours = f"{start:%Y-%m-%d %H:%M:%S}"
    if end is not None:
        hours += f" - {end:%H:%M:%S}" if end.date() == start.date() else f" - {end:%Y-%m-%d %H:%M:%S}"
    return f"{hours}{': ' + label if label else ''}"


def _stageLines(job):
    lines = []
    for s in list(job.stages):
        count = f" {s['done']}/{s['total']}" if s["total"] else ""
        if s["end"] is None:
            icon = ":material/hourglass_top:"
        elif s is job.stopped_at:
            icon = ":red[:material/close:]"
        else:
            icon = ":green[:material/check:]"
        seconds = (s["end"] or time.time()) - s["start"]
        lines.append(f"{icon} {s['text']}{count} :gray[({seconds:.0f} s)]")
        if s["end"] is None and s["at"] is not None:
            lines.append(f"&emsp;&ensp;:blue[{_atText(job, s['at'])}]")
    return "  \n".join(lines) or "Starting..."


def follow(job, container):
    """Show the stages until the job is finished. Leaving the page only stops the
    showing, not the saving."""
    box = container.status(f"{job.title} is running", expanded=True)
    lines, bar = box.empty(), box.empty()
    while True:
        running = job.running           # read first, so the last state is drawn too
        lines.markdown(_stageLines(job))
        s = job.stages[-1] if job.stages else None
        if s and s["total"] and running:
            bar.progress(min(s["done"] / s["total"], 1.0))
        else:
            bar.empty()
        if not running:
            break
        job.wait(0.5)
    box.update(label=f"{job.title} {'finished' if job.error is None else 'failed'}",
               state="complete" if job.error is None else "error")


def showResult(job):
    if job.error is None:
        st.success(f"{job.title} finished.")
    else:
        last = f" at the step **{job.stopped_at['text']}**" if job.stopped_at else ""
        if not job.changed:
            stored = "No data has been changed."
        else:
            stored = ("The old rows were put back." if job.was_put_back else
                      "Some data may already have changed, so rows can be missing.")
            stored += " Run **Recalculate** for the same range when the server is back to normal."
        st.error(f"{job.title} stopped{last}. {stored}\n\n"
                 f"Detail: `{job.error}`\n\n"
                 f"Error code: `{job.id}` (mention this code when you report it; the full details are in the server log).")
    for message in job.messages:
        st.warning(message)


@st.fragment(run_every=2)
def _runningBanner(job):
    if not job.running:
        st.rerun()
    by = f" (started by {job.user})" if job.user else ""
    with st.container(border=True):
        st.markdown(f"**{job.title}** is running{by}. The data on this page can be incomplete until it is finished; "
                    f"the page reloads automatically.")
        st.markdown(_stageLines(job))


def _close():
    st.session_state.pop(WATCHED, None)


def _restore(WellInfoDict):
    try:
        start(WellInfoDict, "Restore rows", lambda: IO_Data.restoreSummaryRows(WellInfoDict))
    except SaveJob.Busy:
        pass                    # the page shows the save that is running


def App(WellInfoDict):
    """Top of a page: the save that is running for this well. A finished one only gives
    a short message here; result() shows the rest near the form."""
    clearSavedEdits()
    job = SaveJob.newest(WellInfoDict['wid'])
    if job is None:
        return
    if job.running:
        st.session_state[WATCHED] = job.id
        _runningBanner(job)
    elif st.session_state.get(WATCHED) == job.id:
        if st.session_state.get(TOASTED) != job.id:
            # the result is at the bottom; the user may be looking at a chart
            st.session_state[TOASTED] = job.id
            st.toast(f"{job.title} {'finished' if job.error is None else 'failed'}. See the result at the bottom of the page.",
                     icon=":material/check:" if job.error is None else ":material/error:")


def result(WellInfoDict):
    """Near the form: the result of the last save, until the user closes it. Call it
    before the page loads its data, so it is also shown when there is no data."""
    job = SaveJob.newest(WellInfoDict['wid'])
    if job is not None and job.running:
        return
    if job is not None and st.session_state.get(WATCHED) == job.id:
        with st.container(border=True):
            showResult(job)
            with st.expander("Steps"):
                st.markdown(_stageLines(job))
            st.button("Close", key="SaveStatusClose", on_click=_close)
    if IO_Data.hasRowsToRestore(WellInfoDict):
        with st.container(border=True):
            st.warning("A save of this well stopped halfway, so Activity Summary rows can be missing. Restore them when the "
                       "server is back to normal. Rows that are there now are not changed.")
            st.button("Restore rows", key="SaveRestore", type="primary", on_click=_restore, args=(WellInfoDict,))


# ---- confirmation ---------------------------------------------------------------
class Request:
    """What the user is asked to confirm. preview() returns the stored rows in the recalculated
    range and the hours without stored rows (see Override.previewRecalculate)."""

    def __init__(self, WellInfoDict, title, ranges, preview, func, changes=(), problems=(), clear_keys=()):
        self.WellInfoDict, self.title, self.ranges = WellInfoDict, title, ranges
        self.preview, self.func, self.clear_keys = preview, func, clear_keys
        self.changes, self.problems = changes, problems
        self.rows = None
        self.new_hours = []
        self.job = None

    def start(self):
        if self.job is None:
            try:
                self.job = start(self.WellInfoDict, self.title, self.func, self.clear_keys, self.rows)
            except SaveJob.Busy:
                pass            # the dialog shows who is saving


def _rangeText(start, end):
    return f"**{start:%Y-%m-%d %H:%M:%S}** to **{end:%Y-%m-%d %H:%M:%S}**"


def _confirmBody(request):
    area = st.empty()
    if request.job is not None:
        follow(request.job, area)
        st.rerun()              # closes the dialog; the page shows the result and the new data

    with area.container():
        if request.changes:
            st.markdown("Changes:\n" + "\n".join(f"- {c}" for c in request.changes))
        for problem in request.problems:
            st.error(problem)
        if request.problems:
            return
        st.markdown("Requested range:\n" + "\n".join(f"- {_rangeText(*r)}" for r in request.ranges))
        if request.rows is None:
            try:
                with st.spinner("Finding the rows that will be recalculated..."):
                    request.rows, request.new_hours = request.preview()
            except Exception as e:
                code = AppLog.exception("step_failed", e, step="Loading the rows to recalculate")
                st.error(f"The rows to recalculate could not be loaded, because the server did not respond. No data has been changed.\n\n"
                         f"Detail: `{type(e).__name__}: {str(e)[:300]}`\n\nError code: `{code}`")
                return
        if request.rows.empty:
            st.markdown("There are no stored Activity Summary rows here yet; new rows are made from the sensor data.")
        else:
            st.markdown(f"**{len(request.rows)}** stored Activity Summary rows are in the range to recalculate, "
                        "with the whole rows and stands around the requested range:")
            st.dataframe(request.rows, hide_index=True, width="stretch", height=min(38 + 35 * len(request.rows), 320),
                         column_config={"StartDateTime": "Start Datetime", "EndDateTime": "End Datetime",
                                        "LABEL_Activity": "Activity", "LABEL_SubActivity": "Sub-Activity"})
            st.caption("Remarks are kept. Rows whose sensor data is no longer on the server are not changed.")
            if request.new_hours:
                st.warning("These hours have no stored rows yet. **New rows** will be made for them too:\n"
                           + "\n".join(f"- {_rangeText(*r)}" for r in request.new_hours)
                           + "\n\nWhere sensor data is missing in these hours, the new rows can be wrong.",
                           icon=":material/add_row_below:")
        busy = SaveJob.newest(request.WellInfoDict['wid'])
        if busy is not None and busy.running:
            by = f" by {busy.user}" if busy.user else ""
            st.warning(f"This well is being saved{by} ({busy.title}). Please try again when it is finished.")
        st.button("Yes, recalculate", key="SaveConfirm", type="primary", on_click=request.start)
        st.caption("Close this window to cancel.")


def confirm(request):
    st.dialog(f"Confirm {request.title}", width="medium")(_confirmBody)(request)
