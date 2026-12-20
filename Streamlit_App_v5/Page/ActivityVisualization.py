import streamlit as st
from PDU_Func import Activity, AppLog, Authentification, IO_Data, SaveJob, Viz_Data
from Page.SubPage import Dashboard, ActSumTableViz, SaveStatus
from Page import  Override
from datetime import datetime,timedelta
import streamlit_ext as ste
import pandas as pd
from importlib import reload
reload(IO_Data)
reload(Activity)
reload(Viz_Data)
reload(Dashboard)
# from streamlit_elements import elements, mui, html
# reload(RealtimeDataViz)
def IsSubmitFormTrue(UserDateRange):
    # st.session_state['IsFormSubmit'] = CheckUserDateRange(UserDateRange)
    # if st.session_state['IsFormSubmit']:
    st.session_state['IsFormSubmit'] = True
    st.session_state['ActSumRefresh'] = True        # Submit always reads DOME again


    
@st.fragment
def RecalculateForm(WellInfoDict, DefaultDate):
    """A fragment: Submit only opens the confirmation, the charts are not made again."""
    with st.form(key='RecalculateForm', border=False):
        StartDateCol, StartTimeCol, MiddleCol, EndDateCol, EndTimeCol, SubmitCol = st.columns([1.4, 1, 0.1, 1.4, 1, 1], vertical_alignment="bottom")
        HiddenLabel = '<h7 style="text-align: center; font-size: 15px; margin-top: 0px;opacity: 0;">-</h7>'
        StartDateCol.markdown("**Start** Datetime")
        StartTimeCol.markdown(HiddenLabel, unsafe_allow_html=True)
        EndDateCol.markdown("**End** Datetime:")
        EndTimeCol.markdown(HiddenLabel, unsafe_allow_html=True)
        StartDate = StartDateCol.date_input("**Start** Datetime", label_visibility='collapsed',
                                            value=DefaultDate, key="RecalculateStrtDateRT")
        StartTime = StartTimeCol.time_input("Start Time", label_visibility='collapsed',
                                            value=datetime.strptime('00:00', '%H:%M').time(), key="RecalculateStrtTimeRT")
        EndDate = EndDateCol.date_input("**End** Datetime", label_visibility='collapsed',
                                        value=DefaultDate, key="RecalculateEndDateRT")
        EndTime = EndTimeCol.time_input("End Time", label_visibility='collapsed',
                                        value=datetime.strptime('23:59', '%H:%M').time(), key="RecalculateEndTimeRT")
        IsSubmit = SubmitCol.form_submit_button(width='stretch', type="primary")
    if not IsSubmit:
        return
    Start, End = datetime.combine(StartDate, StartTime), datetime.combine(EndDate, EndTime)
    if Start >= End:
        st.error("***Start*** *Datetime* must be less than ***End*** *Datetime*. Please adjust the dates/times.")
        return
    PIC = st.session_state['UserAuthDict']['data']['user_id']
    Parts = Override.recalculateParts(Start, End)
    Range = (Parts[0][0].to_pydatetime(), Parts[-1][1].to_pydatetime())     # whole hours
    SaveStatus.confirm(SaveStatus.Request(
        WellInfoDict, "Recalculate", [Range],
        preview=lambda: Override.previewRecalculate(WellInfoDict, [Range]),
        func=lambda: Override.recalculate(WellInfoDict, Parts, PIC)))

# Activity Summary cache, shared by all sessions. Reading it takes 10-15 s for a whole
# well, and every click on the page needs it. Rows changed by the 15-minute sync or by the
# v3 app are seen after at most ACTSUM_CACHE_TTL seconds, or with Submit. Only for showing:
# a save always reads DOME itself.
ACTSUM_CACHE_TTL = 300
ACTSUM_CACHE_MAX_ENTRIES = 32


@st.cache_data(ttl=ACTSUM_CACHE_TTL, max_entries=ACTSUM_CACHE_MAX_ENTRIES,
               show_spinner="Loading the Activity Summary from DOME...")
def _readActivitySummary(wid, start, end, save):
    """(rows, when they were read). save only makes the key: see getActivitySummary."""
    read_at = AppLog.now()
    UserDateRange = {'StartDate': start.date(), 'StartTime': start.time(), 'EndDate': end.date(), 'EndTime': end.time()}
    # One attempt only: with DOME slow this is the call users wait on. The
    # 600 s read timeout in IO_Data bounds it; the error is shown by call_or_stop.
    rows = IO_Data.DomeGetActivitySummaryByStart({'wid': wid}, UserDateRange, retries=1, raise_on_error=True)
    return Activity.GroupCasingJoint(rows), read_at


def getActivitySummary(WellInfoDict, UserDateRange, refresh=False):
    """(rows that start in the range, when they were read from DOME)."""
    wid = int(WellInfoDict['wid'])
    job = SaveJob.newest(wid)
    # A save that starts or finishes gives another key, so the old rows are not shown again
    save = None if job is None else (job.id, job.running)
    args = (wid, datetime.combine(UserDateRange['StartDate'], UserDateRange['StartTime']),
            datetime.combine(UserDateRange['EndDate'], UserDateRange['EndTime']), save)
    if refresh:
        _readActivitySummary.clear(*args)
    return _readActivitySummary(*args)
def validate_start_end_dates(UserDateRange):
    """
    Check if StartDateTime is less than EndDateTime.

    Parameters:
    UserDateRange (dict): A dictionary containing the start and end dates and times.

    Returns:
    bool: True if StartDateTime < EndDateTime, False otherwise.
    """

    # Combine date and time for start and end to form complete datetime objects
    startDateTime = datetime.combine(UserDateRange['StartDate'], UserDateRange['StartTime'])
    endDateTime = datetime.combine(UserDateRange['EndDate'], UserDateRange['EndTime'])

    # Check if startDateTime is less than endDateTime
    if startDateTime >= endDateTime:
        st.error("***Start*** *Datetime* must be less than ***End*** *Datetime*. Please adjust the dates/times.")
        st.stop()
def App():
    if 'IsFormSubmit' not in st.session_state:
        st.session_state['IsFormSubmit'] = False
    UserAuthDict = st.session_state['UserAuthDict']

    SelectComp = st.session_state['SelComp']
    SelectWell = st.session_state['SelWell']
    WellInfoDict = IO_Data.call_or_stop("Loading the well info from DOME", IO_Data.getWellInfoDict, UserAuthDict, SelectComp, SelectWell)
    st.markdown('<h1 style="text-align: center; font-size: 40px; margin-top: 0px;">ACTIVITY DASHBOARD</h1>', unsafe_allow_html=True)
    SaveStatus.App(WellInfoDict)
    WellActivityContainer = st.container(border=True)
    DatetimeRangeCol = WellActivityContainer.container()

    SectionFilter_col, DrillingCheckbox_col, TripCheckbox_col, TableCheckbox_col = WellActivityContainer.columns([3, 2.2,2.2,2.2], vertical_alignment="bottom")
    with DrillingCheckbox_col:
        st.checkbox("Display Drilling Chart", key="DrillingCheckbox", value=True)
    with TripCheckbox_col:
        st.checkbox("Display Trip Chart", key="TripCheckbox", value=True)
    with TableCheckbox_col:
        st.checkbox("Activity Summary Table", key="TableCheckbox", value=True)

    ActivateDate = datetime.strptime(WellInfoDict['ActiveDate'], '%Y-%m-%d').strftime('%d-%m-%Y')
    if datetime.strptime(WellInfoDict['EndDate'], '%Y-%m-%d') > datetime.today():
        EndDate = datetime.today().strftime('%d-%m-%Y')
    else:
        EndDate = datetime.strptime(WellInfoDict['EndDate'], '%Y-%m-%d').strftime('%d-%m-%Y')
    with DatetimeRangeCol.form(key='DateForm', border=False):

        TitleCol, StartDateCol,StartTimeCol, MiddleCol, EndDateCol, EndTimeCol, BtnSubmitCol = st.columns([1.2, 1.4,1,0.1,1.4,1,0.7])
        TitleCol.markdown('## WELL ACTIVITY')
        # TitleCol.markdown('<h3 style="text-align: left; font-size: 40px; margin-top: -10px;">WELL ACTIVITY</h3>', unsafe_allow_html=True)
        RealtimeLoadingContainer = st.empty()

        UserDateRange = {}
        StartDateCol.markdown("**Start** Datetime")
        StartTimeCol.markdown('<h7 style="text-align: center; font-size: 15px; margin-top: 0px;opacity: 0;">-</h7>', unsafe_allow_html=True)
        

        EndDateCol.markdown("**End** Datetime:")
        EndTimeCol.markdown('<h7 style="text-align: center; font-size: 15px; margin-top: 0px;opacity: 0;">-</h7>', unsafe_allow_html=True)

        BtnSubmitCol.markdown('<h7 style="text-align: center; font-size: 15px; margin-top: 0px;opacity: 0;">-</h7>', unsafe_allow_html=True)
        with StartDateCol:
            UserDateRange['StartDate'] = ste.date_input(
                                        "**Start** Datetime",
                                        label_visibility='collapsed',
                                        # "Start Date",
                                        value = datetime.strptime(ActivateDate, '%d-%m-%Y').date(),
                                        key="StrtDateRT"
                                        )
        with StartTimeCol:
            UserDateRange['StartTime'] = ste.time_input(
                                        "Start Time",
                                        # "Start Time",
                                        label_visibility='collapsed',
                                        value = datetime.strptime('00:00', '%H:%M').time(),
                                        key="StrtTimeRT")
            
        with EndDateCol:
            UserDateRange['EndDate'] = ste.date_input(
                                        "**End** Datetime",
                                        label_visibility='collapsed',
                                        # "End Date",
                                        value = datetime.strptime(EndDate, '%d-%m-%Y').date(),
                                        key="EndDateRT")
        with EndTimeCol:
            UserDateRange['EndTime'] = ste.time_input(
                                        "End Time",
                                        label_visibility='collapsed',
                                        # "End Time",
                                        value = datetime.strptime('23:59', '%H:%M').time(),
                                        key="EndTimeRT")

        BtnSubmitCol.form_submit_button(on_click=IsSubmitFormTrue, 
                                           args=(UserDateRange,), 
                                           width='stretch', 
                                           type="secondary" if st.session_state['IsFormSubmit'] else "primary")
        st.session_state['StrtDateRT'] = st.session_state['SYNC_StrtDateRT']
        st.session_state['StrtTimeRT'] = st.session_state['SYNC_StrtTimeRT']
        st.session_state['EndDateRT'] = st.session_state['SYNC_EndDateRT']
        st.session_state['EndTimeRT'] = st.session_state['SYNC_EndTimeRT']
    DashboardTab = st.container()
    TableTab = st.container()
    SaveStatus.result(WellInfoDict)         # below the Recalculate form, which is last in TableTab
    if not st.session_state['IsFormSubmit']:
        st.warning("Please select a date range")
    else:
        validate_start_end_dates(UserDateRange)
        ActivitySummary_DF, ReadAt = IO_Data.call_or_stop(
            "Loading the Activity Summary from DOME", getActivitySummary, WellInfoDict, UserDateRange,
            refresh=st.session_state.pop('ActSumRefresh', False))
        DatetimeRangeCol.caption(f"Data read from DOME at {ReadAt:%H:%M}. Press **Submit** to read it again.")
        if ActivitySummary_DF.empty:
            st.warning("No data available for the selected date range.")
            st.stop()
        SectionFilter_col.selectbox("Section Filter", options=['All'] + ActivitySummary_DF['Section'].unique().tolist(), key="SectionFilter", index=0)
        if st.session_state['SectionFilter'] != 'All':
            ActivitySummary_DF = ActivitySummary_DF[ActivitySummary_DF['Section'] == st.session_state['SectionFilter']]


        # DashboardButtonCol, TableButtonCol = st.columns(2)
        # DashboardTab, TableTab = st.tabs(["Dashboard", "Table"])
        # with DashboardButtonCol:
        #     st.button("Dashboard", on_click=st.experimental_rerun, width='stretch')
        # with TableButtonCol:
        #     st.button("Table", on_click=st.experimental_rerun, width='stretch')

        # Dashboard.SingleWellChart(ActivitySummary_DF)
        with TableTab:
            ActSumTableViz.App(ActivitySummary_DF, WellInfoDict, UserAuthDict)


            with st.expander("Recalculate Activity Summary Form"):
                RecalculateForm(WellInfoDict, datetime.strptime(EndDate, '%d-%m-%Y').date())

        with DashboardTab:
            # A copy: the charts turn Duration into numbers. On the table's own data that
            # counts as a new table, and the first Remarks edit was thrown away.
            Dashboard.SingleWellChart(ActivitySummary_DF.copy(), 
                                      UserDateRange, 
                                      DisplayDrillingChart=st.session_state['DrillingCheckbox'], 
                                      DisplayTripChart=st.session_state['TripCheckbox'])

        # st.write(ActivitySummary_DF)
        # st.plotly_chart(
        #     Viz_Data.getDurationPieChart(
        #                     ActivitySummary_DF, 
        #                     'LABEL_Activity', 
        #                     Title='', 
        #                     DurationCol='Duration', 
        #                     height=400,
        #                     width=400,
        #                     hole=0.5),
        #                     width='stretch'
        # )
        # st.plotly_chart(
        #     Viz_Data.getDurationPieChart(
        #                     ActivitySummary_DF, 
        #                     'LABEL_SubActivity', 
        #                     Title='', 
        #                     DurationCol='Duration', 
        #                     height=400,
        #                     width=400,
        #                     hole=0.5),
        #                     width='stretch'
        # )
        # First, import the elements you need
