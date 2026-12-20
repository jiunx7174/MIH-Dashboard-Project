"""Activity mapping: the sensor data with its activity labels, what those labels are made from, and the overrides.

  - Left : the realtime log with the labels, overrides included.
  - Right: tabs for the Rig activity, the Section params (in-slip thresholds) and the Override. With the Override tab
           open, windows are selected in the log (edit mode), see ActivityOverride.
  - Below: tabs for the Activity summary, the Realtime data and the Override table. Every row ticked in the Activity
           summary is marked in the log, with any tab open on the right.
The two panels on top have the same height, so the Activity summary stays in view while editing.
"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import pdu_ui as ui
from Page import ActivityOverride as ovr
from Page import Override
from Page.SubPage import RigActivityTable, SaveStatus, WellData
from PDU_Func import Activity
from PDU_Func import OverrideLogic as logic

LOG_HEIGHT = 480            # at least; it grows with the window, see panel_chart in pdu_ui
TABLE_HEIGHT = 330
MAX_COLORED_ROWS = 5000     # coloring a longer table takes seconds
MAX_LOG_ROWS = 4000         # rows in the log; more makes zooming slow
MAX_POINTS = 300            # in the log, to click on a block
INFO_WIDTH = 0.23           # right part of the chart, for the hover label and the legend
SUMMARY = "map_summary"
ss = st.session_state


def _applyRange():
    if ss['RangeStart'] and ss['RangeEnd']:
        WellData.setRange(ss['RangeStart'], ss['RangeEnd'])


def _rangeForm(WellInfoDict):
    start, end = WellData.getRange(WellInfoDict)
    # a row of its own, so it stays in place when the sidebar opens or closes
    with st.form("DateForm", border=False, enter_to_submit=False), \
            st.container(horizontal=True, vertical_alignment="center", gap="small"):
        for name, value in (("Start", start), ("End", end)):
            st.markdown(name, width="content")
            st.datetime_input(name, value, key=f"Range{name}", step=60, width=200, label_visibility="collapsed",
                              format="YYYY-MM-DD")      # as in the tables, so a time copied there can be pasted here
        st.form_submit_button("Apply range", icon=":material/check:", on_click=_applyRange,
                              type="secondary" if ss.get("IsFormSubmit") else "primary")


# ---------- realtime log ----------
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
    # these points answer the pointer in this column, instead of the line of track_hover()
    fig.update_traces(selector=dict(name=column), hovertemplate=None, hovertext=None, hoverinfo="skip")
    fig.add_scatter(x=[column] * len(t), y=t, xaxis="x" if column == "Activity" else "x2", yaxis="y", mode="markers",
                    customdata=cd, showlegend=False, marker=dict(size=14, opacity=0, color=ui.BRAND),
                    selected=dict(marker=dict(opacity=0)), unselected=dict(marker=dict(opacity=0)),
                    hovertemplate=f"<b>{column}: %{{customdata[0]}}</b><br>%{{customdata[1]}} to %{{customdata[2]}}"
                                  "<br>Click to select<extra></extra>",
                    hoverlabel=dict(bgcolor=ui.colors()["panel"], bordercolor=ui.BRAND, align="left",
                                    font=dict(color=ui.colors()["text"], size=12)))


def _log(data: pd.DataFrame, summary: pd.DataFrame, blocks: list[str], tracks: list[list[dict]]) -> go.Figure:
    v0, v1 = ovr.view_range()
    data = data[(data["dt"] >= v0) & (data["dt"] < v1)]
    df = ui.thin(data, MAX_LOG_ROWS, blocks=blocks)
    fig = ui.log_tracks(df, tracks, blocks, height=LOG_HEIGHT)
    base = list(fig.layout.shapes)
    fig.layout.shapes = []
    for a, b, name, color, width in ovr.marks():        # applied overrides and drafts
        if b > v0 and a < v1 and b > a:
            a, b = max(a, v0), min(b, v1)
            for c in (1, 2):
                fig.add_hrect(y0=a, y1=b, row=1, col=c, fillcolor="rgba(0,0,0,0)", line=dict(color=color, width=width, dash="dot"))
            if name:
                fig.add_annotation(x=-0.5, y=a + (b - a) / 2, text=name, showarrow=False, xanchor="left",
                                   font=dict(size=10, color=ui.colors()["text"]), bgcolor=ui.colors()["panel"], row=1, col=1)
    fig.layout.shapes = list(fig.layout.shapes) + base      # the names of the tracks stay on top
    for a, b in ovr.windows():      # each selected window on its own
        fig.add_hrect(y0=a, y1=b, row="all", col="all", fillcolor=ui.BRAND, opacity=0.22,
                      line=dict(color=ui.BRAND, width=1.5), layer="below")
        for c in range(1, len(blocks) + 1):         # the blocks cover the color, so a solid box around it
            fig.add_hrect(y0=a, y1=b, row=1, col=c, fillcolor="rgba(0,0,0,0)", line=dict(color=ui.colors()["text"], width=1.5))
    legend = ui.legend_text(set(data["Activity"].map(ui.activity_group)), any(c["col"] == "hklda" for t in tracks for c in t))
    ui.track_hover(fig, df, tracks, legend, width=INFO_WIDTH, blocks=blocks)
    mode = ss["ovr_mode"] if ss["ovr_edit"] else None
    if mode in ("Activity", "SubActivity"):
        _click_points(fig, summary, df, mode)
    fig.update_layout(dragmode="select" if mode == "Range" else "pan", selectdirection="v",
                      uirevision=f"{fig.layout.uirevision}|{ss.get('ovr_zoom', 0)}",
                      newselection=dict(line=dict(color=ui.BRAND, width=1)), activeselection=dict(fillcolor=ui.BRAND, opacity=0.25))
    return fig


def _logPanel(data, summary):
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        st.markdown("**Realtime log**", width="content",
                    help="Scroll over the log to stretch or squeeze the time, drag to move, double-click to reset. Open the "
                         "**Override** tab to select hours in the log. Rows ticked in the Activity summary are marked in orange.")
        st.space("stretch")
        st.segmented_control("Scale", ovr.scales(), required=True, key="ovr_scale", persist_state="session",
                             label_visibility="collapsed", help="How much time the log shows")
        st.button("", icon=":material/keyboard_arrow_up:", key="ovr_up", type="tertiary", on_click=ovr.shift_view, args=(-1,),
                  help="Earlier (half a screen)")
        st.button("", icon=":material/keyboard_arrow_down:", key="ovr_down", type="tertiary", on_click=ovr.shift_view,
                  args=(1,), help="Later (half a screen)")
        st.button("", icon=":material/center_focus_strong:", key="ovr_focus", type="tertiary", on_click=ovr.to_windows,
                  args=(True,), disabled=not ovr.windows(), help="Zoom to the selected hours")
        blocks, tracks = ui.track_settings(ss.ovr_data["base"], ui.LOG_RTDC, ui.DEFAULT_TRACKS)
    missing = [b for b in blocks if b in ui.MORE_BLOCKS and not data[b].fillna("").ne("").any()]
    if missing:
        st.caption(f"No {' or '.join(missing).lower()} in these hours. A stand needs a connection at both ends.")
    ui.chart(_log(data, summary, blocks, tracks), key="ovr_log", height="stretch", on_select=ovr.fromLog,
             selection_mode=("points", "box"), config={"scrollZoom": True},
             alt="Activity, SubActivity and the chosen sensor logs against time, with overrides and selected hours marked")


# ---------- tables below ----------
def _highlight(df: pd.DataFrame, inside: pd.Series, draft: pd.Series | None = None, subset=None):
    """Activity colors, an orange background for rows inside the selected hours, and a pale one for rows from drafts."""
    style = pd.Series("", index=df.index, dtype=object)
    if draft is not None:
        style[draft] = f"background-color: {ovr.DRAFT_COLOR}26"
    style[inside] = f"background-color: {ui.BRAND}2E"
    return ui.color_activity(df, "Activity").apply(lambda column: style, subset=subset or [c for c in df.columns if c != "Activity"])


def _summaryTab(summary: pd.DataFrame):
    cov = logic.coverage(summary, ovr.windows())
    span = list(zip(summary["start"], summary["end"]))
    if SUMMARY not in ss or ss.get("ovr_summary_span") != span:     # ticks belong to hours, not to row numbers
        rows = [i for i, hours in enumerate(span) if hours in ss.get("ovr_checked", [])]
        ss[SUMMARY] = {"selection": {"rows": rows, "columns": [], "cells": []}}
        ss.ovr_summary_span = span

    def number(column):     # 0 = not filled
        return pd.to_numeric(summary[column], errors="coerce").replace(0, float("nan"))
    table = pd.DataFrame({
        "Start": summary["start"].map(ovr.clock), "End": summary["end"].map(ovr.clock),
        "Min": (summary["end"] - summary["start"]).dt.total_seconds() / 60,
        "Activity": summary["Activity"], "SubActivity": summary["SubActivity"],
        "Bit depth": summary["Bit_Depth_avg"], "Hole depth": summary["Hole_Depth_max"], "Meterage": number("DrillingMeterage"),
        "Section": summary["Section"], "Stand": summary["Stand Group_Pred"], "Connection": summary["LABEL_ConnectionActivity"],
        "Source": summary["Source"], "In window": cov, "In-slip threshold": summary["InSlip_Treshold"],
        "Casing joint": summary["Stand Group_Pred_TRIP"], "Stand min": number("StandDuration"),
        "Stand on-bottom min": number("OnBottomDurationPerStand"), "Stand meterage": number("DrillingMeteragePerStand")})
    numbers = {c: st.column_config.NumberColumn(format="%.1f") for c in table.select_dtypes("number").columns}
    ui.table_with_columns("summary", None).dataframe(
        _highlight(table, cov != "", summary["Source"].str.startswith("Draft")), key=SUMMARY, height=TABLE_HEIGHT,
        hide_index=True, column_order=list(table.columns[:12]), placeholder="", selection_mode="multi-row",
        on_select=lambda: ovr.fromSummary(ss[SUMMARY].selection.rows), alt="Activity Summary of these hours",
        column_config={**numbers, "End": st.column_config.TextColumn(
            help="The start of the next row. The Dashboard shows the last sample, 5 seconds earlier."),
            "Source": st.column_config.TextColumn(help="Auto: from the sensors. Override: applied. Draft: not applied yet."),
            "In window": st.column_config.TextColumn(help="Is this row wholly or partly in the selected hours?")})


def _realtimeTab(data: pd.DataFrame):
    def num(label, f="%.2f"):
        return st.column_config.NumberColumn(label, format=f)
    data = data.drop(columns=["Stand", "Connection"])        # in the Activity summary
    colored = len(data) <= MAX_COLORED_ROWS
    ui.table_with_columns("mapping", None).dataframe(
        _highlight(data, logic.inside(data["dt"], ovr.windows()), subset=["dt", "SubActivity"]) if colored else data,
        hide_index=True, height=TABLE_HEIGHT, key="MappingTable", alt="Sensor data with the activity labels",
        column_config={
            "dt": st.column_config.DatetimeColumn("Date time", format="YYYY-MM-DD HH:mm:ss", pinned=True),
            "bitdepth": num("Bit depth"), "md": num("MD"), "blockpos": num("Block position"), "rop": num("ROP"),
            "hklda": num("Hookload"), "woba": num("WOB"), "torqa": num("Torque"), "speeddown": num("Speed down", "%d"),
            "speedup": num("Speed up", "%d"), "rpm": num("RPM", "%d"), "stppress": num("SPP"), "mudflowin": num("Flow in"),
            "In-Slip Threshold": num("In-slip threshold", "%.1f"), "Section Size": "Section", "SubActivity": "Sub-activity"})


# ---------- page ----------
def _load(page: dict):
    """The sensor data with its automatic labels. Returns (how to show a message, icon, message) when there is none."""
    missing = [name for name, df in (("rig activity", page["rig"]), ("in-slip threshold", page["sections"])) if df.empty]
    start, end = page["range"]
    if missing:
        return st.info, ":material/edit_note:", f"This well has no {' and no '.join(missing)} yet. Fill it in on the right first."
    if not ss.get("IsFormSubmit"):
        return st.info, ":material/date_range:", "Choose a date range of at most 48 hours, then press **Apply range**."
    if WellData.rangeProblem(start, end):
        return st.error, None, WellData.rangeProblem(start, end)
    base = WellData.load(page["info"], start, end, page["rig"], page["sections"])
    if base is None:
        return st.warning, ":material/event_busy:", f"No sensor data from {start:%d %b %Y, %H:%M} to {end:%d %b %Y, %H:%M}."
    page["last"] = base["dt"].iloc[-1]
    ovr.setData(page["info"], base.drop(columns=["date", "time"], errors="ignore"), page["stored"])
    return None


@st.fragment
def _page(page: dict):
    """A fragment: selecting hours or adding an override does not read the well from the server again.
    page: made by App(). The sensor data is loaded here once, after the tabs on the right are on the screen."""
    for text, icon in ss.pop("ovr_say", []):
        st.toast(text, icon=icon)
    Grid = st.container(key="mapping_grid").grid(12, min_column_width=60)      # on narrow screens pdu_ui stacks the panels
    Left = Grid.cell(column_span=7).container(key="panel_chart", height="stretch")
    with Grid.cell(column_span=5), ui.panel("tabs", height="stretch"):
        Rig, Section, Over = st.tabs(["Rig activity", "Section params", "Override"], key="map_panel", on_change="rerun",
                                     height="stretch")
    with Rig:           # these two are always filled: an edit that is not saved yet must not get lost
        RigActivityTable.App(page["info"], page["rig_display"])
    with Section:
        Override.SectionParamsTableWidget(page["info"])
    Below = st.container()

    with Left:
        if "message" not in page:
            page["message"] = _load(page)
        if page["message"]:
            show, icon, text = page["message"]
            show(text, icon=icon)
            if Over.open:
                Over.info("The override needs the realtime log.", icon=":material/info:")
            return
    ss["ovr_edit"] = Over.open          # edit mode
    ovr.prepare()
    if Over.open:
        with Over:
            ovr.panel()
    data, summary = ovr.effective()
    with Left:
        _logPanel(data, summary)
    with Below, ui.panel("tables"):
        tabs = st.tabs(["Activity summary", "Realtime data", "Override table"], key="map_table", on_change="rerun")
        for tab, draw in zip(tabs, (lambda: _summaryTab(summary), lambda: _realtimeTab(data), ovr.table)):
            if tab.open:
                with tab:
                    draw()


def App():
    WellInfoDict = WellData.wellInfo()
    Header = st.empty()
    HeaderInfo = {"Rig": WellInfoDict['RigName'].iloc[0], "Well": WellInfoDict['WellName']}
    with Header:
        ui.header("Activity mapping", HeaderInfo)
    _rangeForm(WellInfoDict)
    SaveStatus.App(WellInfoDict)        # before the tables: after a save it drops the old ones from the session
    RigActivity_DF, SectionParams_DF = WellData.loadWellTables(WellInfoDict)
    RigActivity_DF_Display = RigActivity_DF.rename(columns={'Activity': 'Detail Rig Activity'})
    RigActivity_DF_Display['Simple Activity'] = Activity.translateRigActivity2Activity(RigActivity_DF.copy())['Activity']
    page = dict(info=WellInfoDict, rig=RigActivity_DF, rig_display=RigActivity_DF_Display, sections=SectionParams_DF,
                stored=Override.getOverrideActivityTable(WellInfoDict), range=WellData.getRange(WellInfoDict))
    _page(page)
    if "last" in page:
        with Header:
            ui.header("Activity mapping", HeaderInfo, **WellData.dataStatus(page["last"]))
    SaveStatus.result(WellInfoDict)
