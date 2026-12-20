"""Activity override: compare the realtime log with the Activity Summary, pick a window, collect overrides, then apply.

Flow on screen:
  1. View    : the realtime log (Activity, SubActivity and curves) beside tabs for the Activity Summary and the
               realtime table.
  2. Pick    : turn on Edit and choose how to select (Window range, SubActivity, Activity), then drag a box or click
               in the log, or pick rows in the Activity Summary. Start and end times can be retyped in the Window
               panel below.
  3. Collect : "Add to override table" adds one row to the Override table. It is not applied yet, but the log and
               the Activity Summary show the result at once (this can be turned off to compare). Cancel on an
               applied override is collected in the same way.
  4. Apply   : "Apply" asks to confirm, then saves all changes in one request and recalculates their hours in the
               background (see SaveStatus).

Applied overrides are the rows of the FastAPI Override table. Pending changes are only in the session, per well.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import pdu_ui as ui
from Page import Override
from Page.SubPage import SaveStatus, WellData
from PDU_Func import OverrideLogic as logic

SCALES = {"30 min": pd.Timedelta(minutes=30), "2 h": pd.Timedelta(hours=2), "6 h": pd.Timedelta(hours=6),
          "24 h": pd.Timedelta(hours=24), "48 h": pd.Timedelta(hours=48)}
MODE_NAMES = {"Range": "Window range", "SubActivity": "SubActivity", "Activity": "Activity"}
QUICK_REASONS = ["Wrong detection", "Matches DDR", "Sensor data gap", "Company man request"]
DRAFT_COLOR = "#F7B299"
TABLE_HEIGHT = 675          # about the height of the log panel
MAX_COLORED_ROWS = 3000     # coloring a longer realtime table takes seconds
MAX_POINTS = 300            # in the log, to click on a block
INFO_WIDTH = 0.28           # right part of the chart kept for the hover label
ss = st.session_state


# ---------- data of the page: ss.ovr_data, set by App() ----------
def _drafts() -> list[logic.Draft]:
    """Override table rows not applied yet."""
    return ss.setdefault(f"ovr_draft_{ss.ovr_data['wid']}", [])


def _removed() -> list[tuple]:
    """Windows (start, end) of applied overrides that Apply will remove."""
    return ss.setdefault(f"ovr_removed_{ss.ovr_data['wid']}", [])


def _effective(pending: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(sensor data, Activity Summary) with the overrides."""
    d = ss.ovr_data
    overrides = logic.combine(d["stored"], _drafts(), _removed()) if pending else logic.combine(d["stored"])
    return WellData.applyOverrides(d["base"], overrides)


def _stores_reason() -> bool:
    """False with an older FastAPI, whose Override table has no Reason column."""
    return "Reason" in ss.ovr_data["stored"]


def _reason() -> str:
    """Reason for the new override: the quick choice, the note, or both."""
    return " · ".join(x for x in (ss.get("ovr_reason_quick"), (ss.get("ovr_note") or "").strip()) if x)


def _new_number() -> int:
    ss.ovr_number = ss.get("ovr_number", 0) + 1
    return ss.ovr_number


def _clock(t) -> str:
    """Always with the date, so a row can be read without looking at the range of the page."""
    return f"{pd.Timestamp(t):%Y-%m-%d %H:%M:%S}"


def _duration(a, b) -> str:
    s = max(int((pd.Timestamp(b) - pd.Timestamp(a)).total_seconds()), 0)
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return " ".join(x for x in (f"{h} h" if h else "", f"{m} min" if m else "", f"{sec} s" if sec else "") if x) or "0 s"


def _say(text: str, icon: str) -> None:
    """A short message for the user. Not shown at once: in a fragment, what a callback shows
    replaces the elements at the top of the page. _page() shows it."""
    ss.setdefault("ovr_say", []).append((text, icon))


# ---------- key versions: changing a key drops a widget's old selection ----------
VERSION = ("clock", "editor", "history")
SUMMARY = "ovr_summary"     # this table keeps its key, only its selection is dropped


def _version(name: str) -> int:
    return ss.setdefault("ovr_version", dict.fromkeys(VERSION, 0)).setdefault(name, 0)


def _refresh(*name: str) -> None:
    if not name or "summary" in name:
        ss.ovr_summary_clear = True
    for k in [k for k in name or VERSION if k != "summary"]:
        number = _version(k) + 1
        ss["ovr_version"][k] = number


# ---------- log view: scale and position ----------
def _data_bounds() -> tuple[pd.Timestamp, pd.Timestamp]:
    base = ss.ovr_data["base"]
    return base["dt"].iloc[0], base["dt"].iloc[-1] + logic.STEP


def _full_scale() -> str:
    """The shortest scale that shows the whole range."""
    begin, finish = _data_bounds()
    return next((k for k, v in SCALES.items() if v >= finish - begin), list(SCALES)[-1])


def _view_range() -> tuple[pd.Timestamp, pd.Timestamp]:
    begin, finish = _data_bounds()
    width = min(SCALES[ss.get("ovr_scale") or _full_scale()], finish - begin)
    center = ss.get("ovr_center") or finish - width / 2
    v0 = min(max(center - width / 2, begin), finish - width)
    return v0, v0 + width


def _shift_view(direction: int) -> None:
    v0, v1 = _view_range()
    ss.ovr_center = v0 + (v1 - v0) / 2 + (v1 - v0) / 2 * direction


def _to_window() -> None:
    if ss.get("ovr_window"):
        a, b = ss.ovr_window
        ss.ovr_center = a + (b - a) / 2


# ---------- window: one source of truth ----------
def _set_window(a, b, source: str = "", snap: bool = True) -> None:
    df, summary = _effective(ss.get("ovr_show_draft", True))
    ss.ovr_window = logic.snap(df, summary, a, b, ss.get("ovr_mode", "Range")) if snap else logic.tidy(a, b, df)
    _refresh(*[k for k in ("summary", "clock") if k != source])
    if source in ("log", "summary"):  # new window: fill New activity with the most common label in the window
        content = logic.fill_window(df, *ss.ovr_window)
        if len(content):
            main = content.iloc[0]
            ss.ovr_act = main["Activity"] if main["Activity"] in logic.ACTIVITIES else None
            choices = logic.subs_of(ss.ovr_act)
            ss.ovr_sub = main["SubActivity"] if main["SubActivity"] in choices else (choices[0] if choices else None)
    v0, v1 = _view_range()
    if source != "log" and not (v0 <= ss.ovr_window[0] and ss.ovr_window[1] <= v1):
        _to_window()  # move the log only when the window is out of view


def _show(a, b) -> None:
    begin, finish = _data_bounds()
    if b <= begin or a >= finish:
        _say(f"{a:%d %b %Y, %H:%M} is outside the range of this page. Change Start and End first.", icon=":material/info:")
        return
    _set_window(a, b, snap=False)


def _clear_window() -> None:
    ss.ovr_window = None
    _refresh("summary", "clock")


def _from_log() -> None:
    if not ss.get("ovr_edit"):  # without Edit, the log is only for reading
        return
    sel = ss.ovr_log.selection
    if sel.get("box"):
        y = sel["box"][0]["y"]
        _set_window(min(y), max(y), "log")
    elif sel.get("points"):
        # Only the column of the chosen mode has points to click, see _click_points.
        block = [p["customdata"] for p in sel["points"] if isinstance(p.get("customdata"), list)
                 and len(p["customdata"]) == 7 and p["customdata"][6] in ("Activity", "SubActivity")]
        if block:
            _set_window(block[0][4], block[0][5], "log")


def _from_summary() -> None:
    rows = ss[SUMMARY].selection.rows
    if rows:
        span = [ss.ovr_summary_span[i] for i in rows]
        _set_window(min(a for a, _ in span), max(b for _, b in span), "summary")


def _from_clock(edge: int, key: str) -> None:
    t = logic.parse_time(ss[key], ss.ovr_window[edge])
    if t is None:
        _say("Type the time as HH:MM:SS, or YYYY-MM-DD HH:MM:SS", icon=":material/error:")
        _refresh("clock")
        return
    _move_edge(edge, t)


def _shift(edge: int, seconds: int) -> None:
    _move_edge(edge, ss.ovr_window[edge] + pd.Timedelta(seconds=seconds))


def _move_edge(edge: int, t: pd.Timestamp) -> None:
    a, b = ss.ovr_window
    a, b = (t, b) if edge == 0 else (a, t)
    if b <= a:
        _say("End must be after start", icon=":material/error:")
        _refresh("clock")
        return
    _set_window(a, b, snap=False)  # what the user types is always used as is


def _change_activity() -> None:
    choices = logic.subs_of(ss.ovr_act)
    ss.ovr_sub = choices[0] if choices else None


# ---------- override table ----------
def _previous(a, b) -> str:
    """Labels in the window before any pending change, for the Was column."""
    begin, finish = _data_bounds()
    if b <= a or a < begin or b > finish:
        return "Not in the range of this page"
    content = logic.fill_window(_effective(False)[0], a, b)
    return ", ".join(f"{r.Activity} / {r.SubActivity} ({r.minutes:.1f} min)" for r in content.itertuples())


def _add() -> None:
    # Check again when the button is pressed. A disabled button is only a hint.
    a, b = ss.get("ovr_window") or (None, None)
    act, sub = ss.get("ovr_act"), ss.get("ovr_sub")
    if a is None or not act or not sub:
        _say("Pick a window and the new activity first", icon=":material/error:")
        return
    if _stores_reason() and not _reason():
        _say("Pick a reason or write a note first", icon=":material/error:")
        return
    content = logic.fill_window(_effective()[0], a, b)
    if ((content["Activity"] == act) & (content["SubActivity"] == sub)).all():
        _say("The window already has that label", icon=":material/info:")
        return
    number = _new_number()
    _drafts().append(logic.Draft(number, a, b, act, sub, _previous(a, b), _reason()))
    ss.ovr_reason_quick, ss.ovr_note = None, ""
    _clear_window()
    _refresh("editor")
    _say(f"Row #{number} added to the override table. Not applied yet.", icon=":material/playlist_add:")


def _edit_draft(number_per_row: list[int], key: str) -> None:
    """Copy edits, new rows and deleted rows in the Override table to the drafts."""
    changes = ss[key]
    for position, edit in changes.get("edited_rows", {}).items():
        d = next(d for d in _drafts() if d.number == number_per_row[int(position)])
        for col, value in edit.items():
            if col in ("Start", "End"):
                t = logic.parse_time(value, d.start if col == "Start" else d.end)
                if t is None:
                    _say(f"Row #{d.number}: type the time as HH:MM:SS, or YYYY-MM-DD HH:MM:SS", icon=":material/error:")
                    continue
                d.start, d.end = (t, d.end) if col == "Start" else (d.start, t)
                d.previous = _previous(d.start, d.end)
            elif col == "Activity":
                d.activity = value or ""
                if "SubActivity" not in edit:
                    d.sub = (logic.subs_of(value) or [""])[0]
            elif col == "SubActivity":
                d.sub = value or ""
            elif col == "Reason":
                d.reason = value or ""
    delete = {number_per_row[int(i)] for i in changes.get("deleted_rows", [])}
    _drafts()[:] = [d for d in _drafts() if d.number not in delete]
    for row in changes.get("added_rows", []):  # row typed in by hand
        begin, _ = _data_bounds()
        a0, b0 = ss.get("ovr_window") or (begin, begin)     # without a window End = Start, so Check asks for the end
        a = logic.parse_time(row.get("Start"), a0) or a0
        b = logic.parse_time(row.get("End"), b0) or b0
        act = row.get("Activity") or ""
        sub = row.get("SubActivity") or (logic.subs_of(act) or [""])[0]
        _drafts().append(logic.Draft(_new_number(), a, b, act, sub, _previous(a, b), row.get("Reason") or ""))
    _refresh("editor")


def _draft_action(number_per_row: list[int]) -> None:
    click = ss.ovr_action_draft
    d = next(d for d in _drafts() if d.number == number_per_row[click.row])
    if "Remove" in click.label:
        _drafts().remove(d)
        _refresh("editor")
    else:
        _show(d.start, d.end)


def _discard_all() -> None:
    _drafts().clear()
    _removed().clear()
    _refresh("editor", "history")


def _cancel(window: tuple) -> None:
    """Collect the removal of an applied override; a second click takes it back."""
    if window in _removed():
        _removed().remove(window)
    else:
        _removed().append(window)
        _say("The override will be removed when you press Apply.", icon=":material/undo:")
    _refresh("history")


def _history_action(windows: list[tuple]) -> None:
    click = ss.ovr_action
    window = windows[click.row]
    if "Show" in click.label:
        _show(*window)
    else:
        _cancel(window)


def _confirm_apply() -> None:
    d = ss.ovr_data
    wid, info = d["wid"], d["info"]
    pic = ss['UserAuthDict']['data']['user_id']
    plan = logic.plan(wid, d["stored"], _drafts(), _removed(), pic)
    ranges = [] if plan["problems"] else Override.mergeRanges(plan["ranges"])
    SaveStatus.confirm(SaveStatus.Request(
        info, "Apply overrides", ranges,
        preview=lambda: Override.previewRecalculate(info, ranges),
        func=lambda: Override.saveOverrideChanges(info, plan, pic),
        changes=plan["changes"], problems=plan["problems"],
        clear_keys=(f"ovr_draft_{wid}", f"ovr_removed_{wid}", "OverrideActivityTable_df")))


# ---------- charts ----------
def _click_points(fig: go.Figure, summary: pd.DataFrame, df: pd.DataFrame, column: str) -> None:
    """Invisible points in the Activity or SubActivity column, for the hover label and the click on a block.

    Clicks on Plotly bars do not always reach Streamlit, and a line cannot be clicked. Each point is one more element for
    the browser to draw, so only: both ends of every block, so the nearest point is always in the block at the pointer,
    and MAX_POINTS spread over the log, so the label stays near the pointer.
    customdata: label, start clock, end clock, Activity, start, end, column.
    """
    r = logic.merge_activity(summary) if column == "Activity" else summary
    block = pd.Series(r["start"].searchsorted(df["dt"], side="right") - 1, index=df.index)
    keep = (block != block.shift()) | (block != block.shift(-1))
    keep.iloc[::-(-len(df) // MAX_POINTS)] = True
    r, t = r.iloc[block[keep]], df.loc[keep, "dt"]
    cd = list(zip(r[column], r["start"].dt.strftime("%H:%M"), r["end"].dt.strftime("%H:%M"), r["Activity"],
                  r["start"].dt.strftime("%Y-%m-%dT%H:%M:%S"), r["end"].dt.strftime("%Y-%m-%dT%H:%M:%S"), [column] * len(t)))
    fig.add_scatter(x=[column] * len(t), y=t, xaxis="x" if column == "Activity" else "x2", yaxis="y", mode="markers",
                    customdata=cd, showlegend=False, marker=dict(size=14, opacity=0, color=ui.BRAND),
                    selected=dict(marker=dict(opacity=0)), unselected=dict(marker=dict(opacity=0)),
                    hovertemplate=f"<b>{column}: %{{customdata[0]}}</b><br>%{{customdata[1]}} to %{{customdata[2]}}"
                                  "<br>Click to select<extra></extra>",
                    hoverlabel=dict(bgcolor=ui.colors()["panel"], bordercolor=ui.BRAND, align="left",
                                    font=dict(color=ui.colors()["text"], size=12)))
    # Only one trace may take part in hover; with more, Plotly rotates the label (tilted).
    # While picking a block, the block label shows and the log values on the right are hidden.
    fig.update_traces(selector=dict(name=ui.HOVER_NAME), hovertemplate=None, hoverinfo="skip")


def _log(df: pd.DataFrame, summary: pd.DataFrame, v0, v1, window, revision: str, blocks: list[str], tracks: list[list[dict]]) -> go.Figure:
    w = ui.colors()
    df = ui.thin(df, blocks=blocks)
    fig = ui.log_tracks(df, tracks, blocks, height=680)
    stored, pending = ss.ovr_data["stored"], ss.get("ovr_show_draft", True)
    hidden = _removed() if pending else []
    marks = [(a, b, "", w["text"], 1.5) for a, b in zip(stored["StartDateTime"], stored["EndDateTime"]) if (a, b) not in hidden]
    if pending:
        marks += [(d.start, d.end, f"D{d.number}", DRAFT_COLOR, 2) for d in _drafts()]
    for a, b, name, color, width in marks:  # mark overrides and drafts
        if b > v0 and a < v1 and b > a:
            a, b = max(a, v0), min(b, v1)
            for c in (1, 2):
                fig.add_hrect(y0=a, y1=b, row=1, col=c, fillcolor="rgba(0,0,0,0)", line=dict(color=color, width=width, dash="dot"))
            if name:
                fig.add_annotation(x=-0.5, y=a + (b - a) / 2, text=name, showarrow=False, xanchor="left",
                                   font=dict(size=10, color=w["text"]), bgcolor=w["panel"], row=1, col=1)
    if window:
        fig.add_hrect(y0=window[0], y1=window[1], row="all", col="all", fillcolor=ui.BRAND, opacity=0.2,
                      line=dict(color=ui.BRAND, width=1.5), layer="below")
    fig.update_yaxes(range=[v1, v0], fixedrange=False)
    ui.side_hover(fig, df, tracks, width=INFO_WIDTH, blocks=blocks)    # one time axis, a hover line across all tracks
    mode = ss.get("ovr_mode") if ss.get("ovr_edit") else None
    if mode in ("Activity", "SubActivity"):
        _click_points(fig, summary, df, mode)
    pan = mode != "Range"
    fig.update_layout(dragmode="pan" if pan else "select", selectdirection="v", uirevision=revision,
                      newselection=dict(line=dict(color=ui.BRAND, width=1)), activeselection=dict(fillcolor=ui.BRAND, opacity=0.25))
    return fig


def _strip(before: pd.DataFrame, after: pd.DataFrame, a, b, column: str, clock: bool = True) -> go.Figure:
    """Two time lanes around the window for one column (Activity or SubActivity): now and after the override."""
    w = ui.colors()
    pad = max((b - a) * 0.6, pd.Timedelta(minutes=4))
    r0, r1 = a - pad, b + pad
    fig = go.Figure()
    for time, d in (("now", before), ("after", after)):
        g = logic.blocks(d[(d["dt"] >= r0) & (d["dt"] < r1)])
        if column == "Activity":
            g = logic.merge_activity(g)
        # names are only written on blocks wide enough, so there is no unreadable small text
        text = g[column].where((g["end"] - g["start"]) >= (r1 - r0) * 0.07, "")
        for k in ui.GROUPS:
            pick = g["Activity"].map(ui.activity_group) == k
            t = g[pick]
            if t.empty:
                continue
            fig.add_bar(y=[f"{column} · {time}"] * len(t), x=(t["end"] - t["start"]).dt.total_seconds() * 1000,
                        base=t["start"].dt.strftime("%Y-%m-%d %H:%M:%S"), orientation="h", width=0.7,
                        marker=dict(color=w[k], opacity=1 if column == "Activity" else 0.75,
                                    line=dict(color=w["panel"], width=1.5)),
                        text=text[pick], textposition="inside", insidetextanchor="middle", textangle=0,
                        textfont=dict(color="#1A1614", size=11),
                        customdata=list(zip(t[column], t["start"].dt.strftime("%H:%M:%S"),
                                            t["end"].dt.strftime("%H:%M:%S"))),
                        hovertemplate="%{customdata[0]}<br>%{customdata[1]} to %{customdata[2]}<extra></extra>")
    fig.add_vrect(x0=a, x1=b, fillcolor=ui.BRAND, opacity=0.12, line=dict(color=ui.BRAND, width=1.5, dash="dot"))
    fig.update_xaxes(type="date", range=[r0, r1], tickformat="%H:%M", nticks=6, fixedrange=True, showticklabels=clock)
    fig.update_yaxes(fixedrange=True, categoryorder="array", tickfont=dict(size=11),
                     categoryarray=[f"{column} · after", f"{column} · now"])
    fig.update_layout(height=110 + 22 * clock, barmode="overlay", showlegend=False, bargap=0.2,
                      margin=dict(l=8, r=8, t=4, b=4 + 18 * clock))
    return fig


def _change_text(content: pd.DataFrame, column: str, new: str) -> str:
    """One column: the current label in the window, an arrow, the new label. When unchanged, it says "(no change)"."""
    old = content[column].unique().tolist()
    before = ", ".join(old[:3]) + (f" +{len(old) - 3}" if len(old) > 3 else "")
    if old == [new]:
        return f"{column}  \n{before} :gray[(no change)]"
    return f"{column}  \n:gray[~~{before}~~] :material/arrow_forward: **{new}**"


def _highlight(df: pd.DataFrame, inside: pd.Series, draft: pd.Series | None = None):
    """Activity colors, an orange background for rows inside the window, and a pale one for rows from drafts."""
    style = pd.Series("", index=df.index, dtype=object)
    if draft is not None:
        style[draft] = f"background-color: {DRAFT_COLOR}26"
    style[inside] = f"background-color: {ui.BRAND}2E"
    other = [c for c in df.columns if c != "Activity"]
    return ui.color_activity(df, "Activity").apply(lambda column: style, subset=other)


# ================= page =================
def _apply_range() -> None:
    try:
        start, end = (pd.Timestamp.combine(ss[f"OverrideRangeD{i}"], ss[f"OverrideRangeT{i}"]).to_pydatetime() for i in (0, 1))
    except TypeError:       # a field was made empty
        return
    WellData.setRange(start, end)
    ss.ovr_reload = True


def _range_form(WellInfoDict) -> None:
    """Start and End of the page. Other hours have to be downloaded, so they only count after Apply range."""
    with st.form("DateForm", border=False, width="content"), \
            st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
        for i, (name, t) in enumerate(zip(("Start", "End"), WellData.getRange(WellInfoDict))):
            st.date_input(name, t.date(), key=f"OverrideRangeD{i}", format="DD/MM/YYYY", width=130)
            st.time_input(f"{name} time", t.time(), key=f"OverrideRangeT{i}", step=60, width=100, label_visibility="hidden")
            if i == 0:
                st.markdown(":gray[:material/arrow_forward:]", width="content")
        st.form_submit_button("Apply range", icon=":material/check:", on_click=_apply_range,
                              type="secondary" if ss.get("IsFormSubmit") else "primary")


def _log_panel(view: pd.DataFrame, summary: pd.DataFrame, v0, v1, window) -> None:
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        st.markdown("**Realtime log**")
        st.space("stretch")
        names = list(SCALES)
        st.segmented_control("Scale", names[:max(names.index(_full_scale()), 1) + 1], required=True, key="ovr_scale",
                             label_visibility="collapsed", help="Vertical scale: how much time the log shows")
        st.button("", icon=":material/keyboard_arrow_up:", key="ovr_up", type="tertiary", on_click=_shift_view, args=(-1,),
                  help="Earlier (half a screen)")
        st.button("", icon=":material/keyboard_arrow_down:", key="ovr_down", type="tertiary", on_click=_shift_view,
                  args=(1,), help="Later (half a screen)")
        st.button("", icon=":material/center_focus_strong:", key="ovr_focus", type="tertiary", on_click=_to_window,
                  disabled=not window, help="Centre on the window")
        blocks, tracks = ui.track_settings(ss.ovr_data["base"], ui.LOG_RTDC, ui.DEFAULT_TRACKS)
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        st.toggle("Edit", key="ovr_edit",
                  help="Off: the log is for reading. Drag up or down to move, scroll to stretch or squeeze the time scale, "
                       "double-click to reset. On: choose how to select a window.")
        if ss.ovr_edit:
            st.segmented_control("Select by", logic.MODE, format_func=MODE_NAMES.get, required=True, key="ovr_mode",
                                 label_visibility="collapsed",
                                 help="Window range: drag a box over the log. SubActivity or Activity: hover a block in "
                                      "that column to see it, click to select the whole block. The log still pans and zooms.")
    revision = f"{ss.ovr_scale}|{v0}"
    ui.chart(_log(view, summary, v0, v1, window, revision, blocks, tracks), key="ovr_log", on_select=_from_log,
             selection_mode=("points", "box"), config={"scrollZoom": True},
             alt="Activity, SubActivity and the sensor logs against time, with the overrides marked")
    ui.legend(set(view["Activity"].map(ui.activity_group)), in_slip=True, line="In-slip threshold")


def _summary_tab(summary: pd.DataFrame, v0, v1, window) -> None:
    summary = summary[(summary["end"] > v0) & (summary["start"] < v1)].reset_index(drop=True)
    cov = logic.coverage(summary, *window) if window else pd.Series("", index=summary.index)
    ss.ovr_summary_span = list(zip(summary["start"], summary["end"]))

    def number(column):     # 0 = not filled
        return pd.to_numeric(summary[column], errors="coerce").replace(0, float("nan"))
    table = pd.DataFrame({
        "In window": cov, "Start": summary["start"].map(_clock), "End": summary["end"].map(_clock),
        "Min": (summary["end"] - summary["start"]).dt.total_seconds() / 60,
        "Activity": summary["Activity"], "SubActivity": summary["SubActivity"],
        "Bit depth": summary["Bit_Depth_avg"], "Hole depth": summary["Hole_Depth_max"], "Source": summary["Source"],
        "Section": summary["Section"], "In-slip threshold": summary["InSlip_Treshold"], "Meterage": number("DrillingMeterage"),
        "Stand": summary["Stand Group_Pred"], "Casing joint": summary["Stand Group_Pred_TRIP"],
        "Connection": summary["LABEL_ConnectionActivity"], "Stand min": number("StandDuration"),
        "Stand on-bottom min": number("OnBottomDurationPerStand"), "Stand meterage": number("DrillingMeteragePerStand")})
    box = ui.table_with_columns("summary", "Select rows to use them as the window. Pale orange rows come from the override table.")
    if ss.pop("ovr_summary_clear", False):      # same key, so the columns that the user shows or hides are kept
        ss[SUMMARY] = {"selection": {"rows": [], "columns": [], "cells": []}}
    numbers = {c: st.column_config.NumberColumn(format="%.1f") for c in table.select_dtypes("number").columns}
    box.dataframe(_highlight(table, cov != "", summary["Source"].str.startswith("Draft")), key=SUMMARY, height=TABLE_HEIGHT,
                 hide_index=True, column_order=[c for c in table.columns[:9] if c != "Hole depth"], placeholder="",
                 on_select=_from_summary, selection_mode="multi-row",
                 alt="Activity Summary of the hours in the log",
                 column_config={**numbers, "End": st.column_config.TextColumn(
                     help="The start of the next row. The Dashboard shows the last sample, 5 seconds earlier.")})


def _realtime_tab(view: pd.DataFrame, window) -> None:
    rt = view[["dt", "Activity", "SubActivity", "bitdepth", "hklda", "blockpos", "rop", "woba", "rpm", "stppress",
               "mudflowin"]].reset_index(drop=True)
    inside = rt["dt"].between(*window, inclusive="left") if window else pd.Series(False, index=rt.index)
    colored = len(rt) <= MAX_COLORED_ROWS
    box = ui.table_with_columns("rt", "Rows in the window are shaded orange." if colored else
                                "Choose a shorter scale to see the colors and the window.")
    numbers = {c: st.column_config.NumberColumn(ui.LOG_RTDC[c], format="%.1f") for c in rt.select_dtypes("number").columns}
    box.dataframe(_highlight(rt, inside) if colored else rt, key="ovr_rt", height=TABLE_HEIGHT, hide_index=True,
                 alt="Sensor data of the hours in the log",
                 column_config={**numbers, "dt": st.column_config.DatetimeColumn(
                     "Time", format="YYYY-MM-DD HH:mm:ss", pinned=True)})


def _window_panel(window) -> None:
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown("**Window**")
        st.space("stretch")
        if window:
            st.button("Clear window selection", icon=":material/close:", type="tertiary", on_click=_clear_window, key="ovr_delete")
    if not window:
        method = {"Range": "drag a box over the log", "SubActivity": "click a block in the SubActivity column",
                  "Activity": "click a block in the Activity column"}[ss.ovr_mode]
        st.info(f"Select by **{MODE_NAMES[ss.ovr_mode]}**: {method}, or select rows in the Activity summary." if ss.ovr_edit
                else "Turn on **Edit** above the log, then choose Window range, SubActivity or Activity. "
                     "You can also select rows in the Activity summary.", icon=":material/touch_app:")
        return
    a, b = window
    all_rows, _ = _effective()
    content = logic.fill_window(all_rows, a, b)
    k1, k2, k3 = st.columns([1, 1.1, 1.1], gap="large")
    with k1:  # when
        v = _version("clock")
        for edge, name, value in ((0, "Start", a), (1, "End", b)):
            key = f"ovr_{name.lower()}_{v}"
            with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
                st.text_input(name, value=_clock(value), key=key, on_change=_from_clock, args=(edge, key), max_chars=19,
                              help="HH:MM:SS, or YYYY-MM-DD HH:MM:SS. Typed times are used as they are, whatever the Select by mode.")
                st.button("−30 s", key=f"ovr_{edge}_min", on_click=_shift, args=(edge, -30),
                          help=f"Move {name.lower()} 30 seconds earlier")
                st.button("+30 s", key=f"ovr_{edge}_plus", on_click=_shift, args=(edge, 30),
                          help=f"Move {name.lower()} 30 seconds later")
        n_points = int(all_rows["dt"].between(a, b, inclusive="left").sum())
        st.markdown(f":primary-badge[:material/schedule: {_duration(a, b)}] :gray-badge[{n_points} rows]")
        st.caption("Labels in the window now")
        st.markdown("  \n".join(f"- {r.Activity} / {r.SubActivity}: **{r.minutes:.1f} min**" for r in content.itertuples()))

    with k2:  # becomes what
        ss.setdefault("ovr_act", None)
        ss.setdefault("ovr_sub", None)
        st.selectbox("New activity", logic.ACTIVITIES, placeholder="Choose activity", key="ovr_act", on_change=_change_activity)
        st.selectbox("New subactivity", logic.subs_of(ss.ovr_act), key="ovr_sub", disabled=not ss.ovr_act,
                     placeholder="Choose subactivity", help="The usual choices for the activity come first.")
        st.pills("Reason", QUICK_REASONS, key="ovr_reason_quick", wrap=True)
        st.text_input("Note", key="ovr_note", max_chars=160, label_visibility="collapsed",
                      placeholder="Optional with a reason above, required without one" if _stores_reason() else "Optional note")
        if not _stores_reason():
            st.caption(":orange[:material/info:] The server does not store reasons yet. The override is saved without it.")

    with k3:  # preview and add
        act, sub = ss.get("ovr_act"), ss.get("ovr_sub")
        ready = bool(act and sub)
        if ready:
            after = all_rows.copy()
            after.loc[after["dt"].between(a, b, inclusive="left"), ["Activity", "SubActivity"]] = act, sub
            st.caption("Preview")
            for column, new, clock in (("Activity", act, False), ("SubActivity", sub, True)):
                st.markdown(_change_text(content, column, new))
                ui.chart(_strip(all_rows, after, a, b, column, clock), key=f"ovr_strip_{column}",
                         alt=f"{column} around the window, now and after the override")
            if ((content["Activity"] == act) & (content["SubActivity"] == sub)).all():
                ready = False
                st.caption(":orange[:material/info:] This is the label the window has now. Change the activity or "
                           "subactivity to override it.")
        else:
            st.caption("Choose the new activity and subactivity to see a preview.")
        if ready and _stores_reason() and not _reason():
            ready = False
            st.caption("Pick a reason or write a note to add this override.")
        st.button("Add to override table", type="primary", icon=":material/playlist_add:", width="stretch",
                  disabled=not ready, on_click=_add, key="ovr_add", shortcut="Ctrl+Enter",
                  help="Ctrl+Enter. Nothing is applied until you press Apply in the override table.")


def _draft_panel(window) -> None:
    """Override table: what is not applied yet."""
    draft, removed = _drafts(), _removed()
    problems = {d.number: logic.check(d, _stores_reason()) for d in draft}
    n = len(draft) + len(removed)
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown(f"**Override table** :gray[· {n} pending, not applied yet]")
        st.space("stretch")
        st.button("Discard all", icon=":material/delete_sweep:", type="tertiary", disabled=not n, on_click=_discard_all,
                  key="ovr_discard")
        apply = st.button(f"Apply {n} change{'s' * (n != 1)}" if n else "Apply", icon=":material/done_all:", type="primary",
                          disabled=not n or any(problems.values()), key="ovr_apply")
    number = [d.number for d in draft]
    key = f"ovr_editor_{_version('editor')}"
    new_a, new_b = (_clock(window[0]), _clock(window[1])) if window else (None, None)
    time_column = dict(validate=logic.TIME_FORMAT, help="HH:MM:SS, or YYYY-MM-DD HH:MM:SS")

    def text(values):
        return pd.Series(values, dtype=object)
    st.data_editor(
        pd.DataFrame({
            "Action": text([[":material/visibility: Show", ":material/delete: Remove"]] * len(draft)),
            "#": pd.Series(number, dtype="Int64"),
            "Start": text([_clock(d.start) for d in draft]), "End": text([_clock(d.end) for d in draft]),
            "Length": text([_duration(d.start, d.end) for d in draft]), "Was": text([d.previous for d in draft]),
            "Activity": text([d.activity or None for d in draft]), "SubActivity": text([d.sub or None for d in draft]),
            "Reason": text([d.reason for d in draft]),
            "Check": text([problems[i] or "OK" for i in number])}),
        key=key, on_change=_edit_draft, args=(number, key), hide_index=True, num_rows="dynamic",
        disabled=["#", "Length", "Was", "Check"], placeholder="", alt="Overrides that are not applied yet",
        column_config={
            "Action": st.column_config.ButtonColumn("", type="tertiary", pinned=True, width=40, key="ovr_action_draft",
                                                    on_click=_draft_action, args=(number,)),
            "Start": st.column_config.TextColumn(default=new_a, **time_column),
            "End": st.column_config.TextColumn(default=new_b, **time_column),
            "Activity": st.column_config.SelectboxColumn(options=logic.ACTIVITIES, default=ss.get("ovr_act")),
            "SubActivity": st.column_config.SelectboxColumn(options=logic.ALL_SUBS, default=ss.get("ovr_sub")),
            "Reason": st.column_config.TextColumn(max_chars=200),
            "Was": st.column_config.TextColumn(width="medium")})
    if removed:
        st.markdown(f":orange-badge[:material/undo: {len(removed)} applied override{'s' * (len(removed) != 1)} to remove] "
                    + ", ".join(f"{_clock(a)} → {_clock(b)}" for a, b in removed))
    st.caption("Add a row with + to type an override by hand. A new row starts with the current window, if any. "
               "Later rows win where windows overlap. Rows with a problem in Check block Apply.")
    if apply:
        _confirm_apply()


def _history_panel() -> None:
    """Applied overrides, newest on top."""
    history = ss.ovr_data["stored"].drop_duplicates(logic.COLUMNS).iloc[::-1].reset_index(drop=True)
    windows = list(zip(history["StartDateTime"], history["EndDateTime"]))
    reason = ["Reason"] if _stores_reason() else []
    removed = [w in _removed() for w in windows]
    with st.container(horizontal=True, vertical_alignment="center"):
        st.space("stretch")
        st.button("Undo last", icon=":material/undo:", type="tertiary", disabled=history.empty or removed[0],
                  on_click=lambda: _cancel(windows[0]), key="ovr_undo", help="Cancel the override that was added last")
        st.download_button("Export CSV", history[[*logic.COLUMNS, *reason]].to_csv(index=False), file_name="override_activity.csv",
                           mime="text/csv", icon=":material/download:", type="tertiary", on_click="ignore", disabled=history.empty)
    if history.empty:
        st.caption("Nothing applied yet.")
        return
    show, cancel, keep = ":material/visibility: Show", ":material/undo: Cancel", ":material/redo: Keep"
    st.dataframe(pd.DataFrame({
        "Action": [[show, keep if r else cancel] for r in removed],
        "Start": [_clock(a) for a, _ in windows], "End": [_clock(b) for _, b in windows],
        "Length": [_duration(a, b) for a, b in windows],
        "Now": history["LABEL_ACTIVITY"] + " / " + history["LABEL_SUBACTIVITY"], **{c: history[c] for c in reason},
        "PIC": history["PIC"],
        "Status": ["Removed with Apply" if r else "Applied" for r in removed]}),
        key=f"ovr_history_{_version('history')}", hide_index=True, alt="Applied overrides of this well, newest first",
        column_config={
            "Action": st.column_config.ButtonColumn("", type="tertiary", pinned=True, width=40, key="ovr_action",
                                                    on_click=_history_action, args=(windows,)),
            "Now": st.column_config.TextColumn(width="medium")})


@st.fragment
def _page(WellInfoDict) -> None:
    """A fragment: picking a window or adding a row does not read the well from the server again."""
    if ss.pop("ovr_reload", False):
        st.rerun()                          # other hours
    for text, icon in ss.pop("ovr_say", []):
        st.toast(text, icon=icon)
    show_drafts = ss.setdefault("ovr_show_draft", True)
    window = ss.setdefault("ovr_window", None)
    # These are kept even while their widgets are not on the screen
    ss["ovr_mode"] = ss.get("ovr_mode") or "Range"
    ss["ovr_edit"] = ss.get("ovr_edit", False)
    ss["ovr_scale"] = ss.get("ovr_scale") or _full_scale()
    data, summary = _effective(show_drafts)
    begin, finish = _data_bounds()
    last = finish - logic.STEP

    n_applied = len(ss.ovr_data["stored"].drop_duplicates(logic.COLUMNS))
    date = f"{begin:%d %b %Y}" + (f" – {last:%d %b %Y}" if last.date() != begin.date() else "")
    ui.header("Activity override", {"Well": WellInfoDict["WellName"], "Date": date, "Pending": str(len(_drafts()) + len(_removed())),
                                    "Applied": str(n_applied)}, **WellData.dataStatus(last))
    with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
        _range_form(WellInfoDict)
        st.caption(f"{_duration(begin, finish)} of data", width="content")
        st.space("stretch")
        st.toggle("Show pending overrides", key="ovr_show_draft",
                  help="Turn off to see the log and Activity summary without the changes that are not applied yet.")

    v0, v1 = _view_range()
    view = data[(data["dt"] >= v0) & (data["dt"] < v1)]
    grid = st.grid(2, min_column_width=460)     # stacks by itself on narrow screens
    with grid, ui.panel("log"):
        _log_panel(view, summary, v0, v1, window)
    with grid, ui.panel("table"):
        tab_summary, tab_rt = st.tabs([":material/summarize: Activity summary", ":material/table_rows: Realtime table"],
                                      key="ovr_tabs", on_change="rerun")
        if tab_summary.open:
            with tab_summary:
                _summary_tab(summary, v0, v1, window)
        if tab_rt.open:
            with tab_rt:
                _realtime_tab(view, window)
    with ui.panel("override"):
        _window_panel(window)
    with ui.panel("draft"):
        _draft_panel(window)
    with st.expander(f"Applied overrides · {n_applied}", icon=":material/history:"):
        _history_panel()


def _set_data(WellInfoDict, base: pd.DataFrame, stored: pd.DataFrame) -> None:
    hours = (int(WellInfoDict["wid"]), *WellData.getRange(WellInfoDict))
    ss.ovr_data = dict(wid=hours[0], info=WellInfoDict, base=base, stored=stored)
    # somebody else can have removed them already
    windows = set(zip(stored["StartDateTime"], stored["EndDateTime"]))
    _removed()[:] = [w for w in _removed() if w in windows]
    if ss.get("ovr_hours") != hours:
        # New range: the scale adjusts so the whole range is visible
        ss.ovr_hours, ss.ovr_scale = hours, _full_scale()
        ss.ovr_center = ss.ovr_window = None
        _refresh()


def App():
    WellInfoDict = WellData.wellInfo()
    SaveStatus.App(WellInfoDict)        # first: after a save it drops the old Override table from the session
    RigActivity_DF, SectionParams_DF = WellData.loadWellTables(WellInfoDict)
    stored = Override.getOverrideActivityTable(WellInfoDict)
    start, end = WellData.getRange(WellInfoDict)
    show, icon, message = st.error, None, WellData.rangeProblem(start, end)
    base = None
    if RigActivity_DF.empty or SectionParams_DF.empty:
        show, icon = st.info, ":material/edit_note:"
        message = "Fill in the rig activity and the in-slip thresholds of this well on the **Activity mapping** page first."
    elif not ss.get("IsFormSubmit"):
        show, icon = st.info, ":material/date_range:"
        message = "Choose a date range of at most 48 hours, then press **Apply range**."
    elif not message:
        base = WellData.load(WellInfoDict, start, end, RigActivity_DF, SectionParams_DF)
        if base is None:
            show, icon = st.warning, ":material/event_busy:"
            message = f"No sensor data from {start:%d %b %Y, %H:%M} to {end:%d %b %Y, %H:%M}."
    if base is None:
        ui.header("Activity override", {"Well": WellInfoDict["WellName"]})
        _range_form(WellInfoDict)
        show(message, icon=icon)
    else:
        _set_data(WellInfoDict, base.drop(columns=["date", "time"]), stored)
        _page(WellInfoDict)
    SaveStatus.result(WellInfoDict)
