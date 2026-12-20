"""Activity mapping: the sensor data with its automatic labels, and what those labels are made from
(Rig activity and in-slip thresholds). Overrides are on their own page, see ActivityOverride."""
import pandas as pd
import streamlit as st

import pdu_ui as ui
from Page import Override
from Page.SubPage import RigActivityTable, SaveStatus, WellData
from PDU_Func import Activity, OverrideLogic

MAX_COLORED_ROWS = 5000     # coloring a longer table takes seconds
MAX_LOG_ROWS = 4000         # rows in the log; more makes zooming slow
LOG_HEIGHT = 700
INFO_WIDTH = 0.23           # right part of the chart, for the hover label and the legend


def _applyRange():
    if st.session_state['RangeStart'] and st.session_state['RangeEnd']:
        WellData.setRange(st.session_state['RangeStart'], st.session_state['RangeEnd'])


def _rangeForm(WellInfoDict):
    start, end = WellData.getRange(WellInfoDict)
    with ui.panel("range"), st.form("DateForm", border=False):
        cols = st.columns([2, 2, 1], vertical_alignment="bottom")
        cols[0].datetime_input("Start", start, key="RangeStart", step=60)
        cols[1].datetime_input("End", end, key="RangeEnd", step=60)
        cols[2].form_submit_button("Apply range", type="primary", icon=":material/check:", width="stretch", on_click=_applyRange)


@st.fragment
def _chart(RTSensor_DF):
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.subheader("Realtime drilling data", anchor=False, width="content")
        blocks, tracks = ui.track_settings(RTSensor_DF, ui.LOG_RTDC, ui.DEFAULT_TRACKS)
    more = [b for b in blocks if b in ui.MORE_BLOCKS]
    if more:        # made from the Activity Summary of these hours, like the sync does
        Labelled_DF, _ = WellData.applyOverrides(RTSensor_DF, OverrideLogic.combine(pd.DataFrame(columns=OverrideLogic.COLUMNS)))
        RTSensor_DF = RTSensor_DF.assign(**{b: Labelled_DF[b].to_numpy() for b in more})
    legend = ui.legend_text(set(RTSensor_DF["Activity"].map(ui.activity_group)), any(c["col"] == "hklda" for t in tracks for c in t))
    Thin_DF = ui.thin(RTSensor_DF, MAX_LOG_ROWS, blocks=blocks)
    fig = ui.log_tracks(Thin_DF, tracks, blocks, height=LOG_HEIGHT, inside=True)
    ui.track_hover(fig, Thin_DF, tracks, legend, width=INFO_WIDTH, blocks=blocks)
    ui.chart(fig, key="MappingLog", config={"scrollZoom": True},
             alt="Activity, SubActivity and the chosen sensor logs against time")
    note = "Scroll over the log to stretch or squeeze the time, drag to move, double-click to reset."
    if more and not RTSensor_DF[more].ne("").any(axis=None):
        note = f"No {' or '.join(more).lower()} in these hours. A stand needs a connection at both ends.  \n{note}"
    st.caption(note)


def _table(RTSensor_DF):
    def num(label, f="%.2f"):
        return st.column_config.NumberColumn(label, format=f)
    RTSensor_DF = RTSensor_DF.drop(columns=["date", "time"], errors="ignore")      # already in the Date time column
    if len(RTSensor_DF) <= MAX_COLORED_ROWS:
        RTSensor_DF = ui.color_activity(RTSensor_DF, "Activity")
    ui.table_with_columns("mapping").dataframe(
        RTSensor_DF, hide_index=True, height=330, key="MappingTable", alt="Sensor data with the automatic activity labels",
        column_config={
            "dt": st.column_config.DatetimeColumn("Date time", format="YYYY-MM-DD HH:mm:ss", pinned=True),
            "bitdepth": num("Bit depth"), "md": num("MD"), "blockpos": num("Block position"), "rop": num("ROP"),
            "hklda": num("Hookload"), "woba": num("WOB"), "torqa": num("Torque"), "speeddown": num("Speed down", "%d"),
            "speedup": num("Speed up", "%d"), "rpm": num("RPM", "%d"), "stppress": num("SPP"), "mudflowin": num("Flow in"),
            "In-Slip Threshold": num("In-slip threshold", "%.1f"), "Section Size": "Section", "SubActivity": "Sub-activity"})


def App():
    WellInfoDict = WellData.wellInfo()
    RigActivity_DF, SectionParams_DF = WellData.loadWellTables(WellInfoDict)
    HeaderInfo = {"Rig": WellInfoDict['RigName'].iloc[0], "Well": WellInfoDict['WellName']}
    Header = st.empty()
    with Header:
        ui.header("Activity mapping", HeaderInfo)
    SaveStatus.App(WellInfoDict)
    _rangeForm(WellInfoDict)

    # ---------- Chart and activity ----------
    Grid = st.container(key="mapping_grid").grid(9, min_column_width=100)      # on narrow screens pdu_ui stacks the panels
    ChartPanel = Grid.cell(column_span=5).container(key="panel_chart", height="stretch")
    with Grid.cell(column_span=4):                               # first: the chart waits for the sensor data
        with ui.panel("activity"):
            RigActivity_DF_Display = RigActivity_DF.rename(columns={'Activity': 'Detail Rig Activity'})
            RigActivity_DF_Display['Simple Activity'] = Activity.translateRigActivity2Activity(RigActivity_DF.copy())['Activity']
            RigActivityTable.App(WellInfoDict, RigActivity_DF_Display)
        with ui.panel("thresholds"):
            st.subheader("In-slip thresholds", anchor=False)
            Override.SectionParamsTableWidget(WellInfoDict)
    TableArea = st.container()
    SaveStatus.result(WellInfoDict)

    start, end = WellData.getRange(WellInfoDict)
    with ChartPanel:
        missing = [name for name, df in (("rig activity", RigActivity_DF), ("in-slip threshold", SectionParams_DF)) if df.empty]
        problem = WellData.rangeProblem(start, end)
        if missing:
            st.info(f"This well has no {' and no '.join(missing)} yet. Fill it in on the right first.", icon=":material/edit_note:")
            return
        if not st.session_state.get('IsFormSubmit'):
            st.info("Choose a date range of at most 48 hours, then press **Apply range**.", icon=":material/date_range:")
            return
        if problem:
            st.error(problem)
            return
        RTSensor_DF = WellData.load(WellInfoDict, start, end, RigActivity_DF, SectionParams_DF)
        if RTSensor_DF is None:
            st.warning(f"No sensor data from {start:%d %b %Y, %H:%M} to {end:%d %b %Y, %H:%M}.", icon=":material/event_busy:")
            return
    last = RTSensor_DF['dt'].iloc[-1]
    with Header:
        ui.header("Activity mapping", HeaderInfo, **WellData.dataStatus(last))
    with ChartPanel:
        _chart(RTSensor_DF)

    # ---------- Table ----------
    with TableArea.expander("Realtime drilling data table", expanded=True, icon=":material/table_rows:"):
        _table(RTSensor_DF)
