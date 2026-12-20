import streamlit as st
import requests
import time
import pandas as pd 
import json
import numpy as np
from datetime import datetime, timedelta
import datetime as datetime_module
from PDU_Func import Activity,  IO_Data
from PDU_Func import AppLog, MemLogger, SaveJob
from Page.SubPage import RealtimeDataViz, SaveStatus
from importlib import reload
import streamlit_ext as ste
reload(IO_Data)
reload(Activity)
reload(RealtimeDataViz)
def DomeRequestPOST(API, Data_params):
    return requests.post(API, data=Data_params, timeout=IO_Data._timeout())
def DomeRequestGET(API, Data_params):
    return requests.get(API, data=Data_params, timeout=IO_Data._timeout())
# =================================================================================================

def planOverrideChanges(OverideActivity_df, WellInfoDict, Edits):
    """What Submit has to do, without doing it yet. Edits: state of the data editor.

    Returns a dict: delete and insert (rows for the FastAPI), ranges [(start, end)] to
    recalculate, changes and problems as text for the user."""
    OverideActivity_df = OverideActivity_df.copy()
    OverideActivity_df['wid'] = int(WellInfoDict['wid'])
    OverideActivity_df['StartDateTime'] = OverideActivity_df['StartDateTime'].dt.strftime('%Y-%m-%d %H:%M:%S')
    OverideActivity_df['EndDateTime'] = OverideActivity_df['EndDateTime'].dt.strftime('%Y-%m-%d %H:%M:%S')
    list_col_str = ['LABEL_ACTIVITY', 'LABEL_SUBACTIVITY', 'PIC']
    OverideActivity_df[list_col_str] = Activity.asText(OverideActivity_df[list_col_str])
    required = ['StartDateTime', 'EndDateTime', 'LABEL_ACTIVITY', 'LABEL_SUBACTIVITY']
    Plan = {"delete": [], "insert": [], "ranges": [], "changes": [], "problems": []}

    def describe(row):
        return f"{row.get('LABEL_ACTIVITY')} / {row.get('LABEL_SUBACTIVITY')}, {row['StartDateTime']} - {row['EndDateTime']}"

    def delete(row):
        Plan["delete"].append(json.loads(row[['wid', 'StartDateTime', 'EndDateTime']].to_json()))
        Plan["ranges"].append((row['StartDateTime'], row['EndDateTime']))

    def insert(row, body):
        start, end = (datetime_strptime_multiple_formats(row[c]) for c in ('StartDateTime', 'EndDateTime'))
        if start >= end:
            Plan["problems"].append(f"**Start** must be earlier than **End**: {describe(row)}")
        Plan["insert"].append(body)
        Plan["ranges"].append((row['StartDateTime'], row['EndDateTime']))

    for key, val in Edits['edited_rows'].items():
        # The old range is recalculated too: hours the edited override no longer
        # covers must go back to their automatic label.
        Old = OverideActivity_df.loc[int(key)]
        New = Old.copy()
        for colname, colval in val.items():
            if colname in ('StartDateTime', 'EndDateTime') and colval:
                colval = datetime_strptime_multiple_formats(colval).strftime('%Y-%m-%d %H:%M:%S')
            New[colname] = colval
        if not all(New[c] for c in required):
            Plan["problems"].append(f"The edited row is incomplete: {describe(Old)}")
            continue
        delete(Old)
        insert(New, json.loads(New.to_json()))
        Plan["changes"].append(f"Change: {describe(Old)} to {describe(New)}")

    for row in Edits['added_rows']:
        InsertDict = {**row, 'wid': int(WellInfoDict['wid'])}
        if not all(InsertDict.get(c) for c in required):
            Plan["problems"].append("The new row is incomplete: fill in Start, End, Activity and Sub Activity.")
            continue
        for key in ('StartDateTime', 'EndDateTime'):
            InsertDict[key] = datetime_strptime_multiple_formats(InsertDict[key]).strftime('%Y-%m-%d %H:%M:%S')
        insert(InsertDict, InsertDict)
        Plan["changes"].append(f"Add: {describe(InsertDict)}")

    for idxrow in Edits['deleted_rows']:
        Old = OverideActivity_df.loc[int(idxrow)]
        delete(Old)
        Plan["changes"].append(f"Delete: {describe(Old)}")
    return Plan

def saveOverrideChanges(WellInfoDict, Plan, PIC):
    """Write the planned changes to the Override table, then recalculate their hours."""
    SaveJob.stage("Saving the changes in the Override table")
    IO_Data.DomeOverrideActivity_Change(Plan["delete"], Plan["insert"])
    SaveJob.writing()           # after it: if FastAPI is down the user keeps the unsaved edits
    SyncUpdateRealtimeData(WellInfoDict, [r[0] for r in Plan["ranges"]], [r[1] for r in Plan["ranges"]], PIC=PIC)

def saveRemarks(OverrideRemark_df, WellInfoDict, PIC):
    OverrideRemark_df = OverrideRemark_df.copy()
    OverrideRemark_df['Remarks'] = Activity.asText(OverrideRemark_df['Remarks'].fillna(''))
    IO_Data.tryRestoreSummaryRows(WellInfoDict)
    SaveJob.stage("Reading the edited rows")
    Old_list, New_list = [], []
    for _, row in OverrideRemark_df.iterrows():
        Old_DF = IO_Data.DomeGetActivitySummaryData(
                WellInfoDict, row[['StartDate','StartTime', 'EndDate', 'EndTime']].to_dict(), raise_on_error=True)
        Old_list.append(Old_DF)
        New_list.append(Old_DF.assign(Remarks=row['Remarks'], PIC=PIC))
    IO_Data.replaceSummaryRows(WellInfoDict, pd.concat(Old_list, ignore_index=True), pd.concat(New_list, ignore_index=True),
                               save_stage="Saving the Remarks")

def UpdateRemarksActSumTable(OverrideRemark_df, WellInfoDict,UserAuthDict, PrefixKey):
    """Save the edited Remarks and show the result. A row is deleted and inserted again,
    so this runs as a save job too: a click in between lost the row."""
    PIC = UserAuthDict['data']['user_id']
    try:
        job = SaveStatus.start(WellInfoDict, "Update Remarks", lambda: saveRemarks(OverrideRemark_df, WellInfoDict, PIC),
                               clear_keys=(f"{PrefixKey}_DataEditor",))
    except SaveJob.Busy as busy:
        st.warning(f"Remarks are not saved yet, because this well is being saved ({busy.job.title}). Please try again when it is finished.")
        return
    status = st.empty()
    SaveStatus.follow(job, status)
    SaveStatus.clearSavedEdits()
    status.empty()
    if job.error is not None:
        st.rerun()              # the page shows the result, see SaveStatus.result
    st.session_state.pop(SaveStatus.WATCHED, None)
    st.success("Remarks Updated!")


def getOverrideActivityTable(WellInfoDict, PrefixKey='OverrideActivityTable'):
    """Override table of the selected well, kept in the session. Another well than the
    one it was loaded for: drop it with its unsaved edits and read it from FastAPI."""
    wid = int(WellInfoDict['wid'])
    if st.session_state.get(f"{PrefixKey}_wid") != wid:
        for key in (f"{PrefixKey}_df", f"{PrefixKey}_DataEditor"):
            if key in st.session_state:
                del st.session_state[key]
    if f"{PrefixKey}_df" not in st.session_state:
        st.session_state[f"{PrefixKey}_df"] = IO_Data.call_or_stop("Loading the Override Activity Table", IO_Data.DomeOverrideActivity_Get, WellInfoDict)
        st.session_state[f"{PrefixKey}_wid"] = wid
    return st.session_state[f"{PrefixKey}_df"]

@st.fragment
def OverrideActivityTableWidget(WellInfoDict, 
                          PrefixKey = 'OverrideActivityTable' , 
                          TripActivityList='default', DrillActivityList='default', 
                          OverrideActivityList='default', RunCasingActivityList = 'default'):
    if isinstance(TripActivityList, str):
        TripActivityList = Activity.getTripActivityList()
    if isinstance(DrillActivityList, str):
        DrillActivityList = Activity.getDrillActivityList()
    if isinstance(OverrideActivityList, str):
        OverrideActivityList = Activity.getOverrideActivityList()
    if isinstance(RunCasingActivityList, str):
        RunCasingActivityList = Activity.getRunCasingActivityList()

    
    DrillSubActivityList = ['Rotary Drilling','Slide Drilling','Reaming','Wash Up/Down','Connection']
    TripSubActivityList = ['Wash Up/Down','Reaming','Moving','Circulation','Connection','Stationary', 'Other']

    LABEL_Activity_list = TripActivityList + DrillActivityList + OverrideActivityList + RunCasingActivityList
    LABEL_SubActivity_list = DrillSubActivityList + TripSubActivityList+ TripActivityList + DrillActivityList + RunCasingActivityList +OverrideActivityList
    LABEL_Activity_list = list(set(LABEL_Activity_list))
    LABEL_SubActivity_list = list(set(LABEL_SubActivity_list))
    LABEL_Activity_list.sort()
    LABEL_SubActivity_list.sort()

    OverideActivity_df = getOverrideActivityTable(WellInfoDict, PrefixKey)
    OverrideActivity_ColConfig = {
            "StartDateTime": st.column_config.DatetimeColumn(
                "Start Date Time",
                format="YYYY-MM-DD | HH:mm:ss",
                step=5,
                width="medium",
                required=True,
            ),
            "EndDateTime": st.column_config.DatetimeColumn(
                "End Date Time",
                format="YYYY-MM-DD | HH:mm:ss",
                step=5,
                width="medium",
                required=True,
            ),
            "LABEL_ACTIVITY": st.column_config.SelectboxColumn(
                "Activity",
                options=LABEL_Activity_list,
                width="medium",
                required=True,
            ),
            "LABEL_SUBACTIVITY": st.column_config.SelectboxColumn(
                "Sub Activity",
                options=LABEL_SubActivity_list,
                width="medium",
                required=True,
            ),
            "PIC": st.column_config.TextColumn(
                "PIC",
                default=st.session_state['UserAuthDict']['data']['user_id'],
                disabled =True,
            )
        }
    with st.form(f"{PrefixKey}_Form"):
        output = st.data_editor(OverideActivity_df, 
                                column_order=[ 'StartDateTime', 'EndDateTime', 'LABEL_ACTIVITY', 'LABEL_SUBACTIVITY', 'PIC'],
                                hide_index = True,
                                column_config=OverrideActivity_ColConfig,
                                key=f"{PrefixKey}_DataEditor", num_rows='dynamic', width='stretch')
        # st.write(f"{PrefixKey}_DataEditor")
        IsSubmit = st.form_submit_button("Submit")
    if IsSubmit:
        Plan = planOverrideChanges(OverideActivity_df, WellInfoDict, st.session_state[f"{PrefixKey}_DataEditor"])
        if not Plan["changes"] and not Plan["problems"]:
            st.info("There are no changes in the Override table.")
            return
        PIC = st.session_state['UserAuthDict']['data']['user_id']
        Ranges = [] if Plan["problems"] else mergeRanges(Plan["ranges"])
        SaveStatus.confirm(SaveStatus.Request(
            WellInfoDict, "Submit Override", Ranges,
            preview=lambda: previewRecalculate(WellInfoDict, Ranges),
            func=lambda: saveOverrideChanges(WellInfoDict, Plan, PIC),
            changes=Plan["changes"], problems=Plan["problems"],
            clear_keys=(f"{PrefixKey}_DataEditor", f"{PrefixKey}_df")))
# =================================================================================================


def planSectionParamsChanges(SectionParamsTable_df, wid, Edits):
    """What Submit has to do, without doing it yet. Edits: state of the data editor.

    Returns a dict: delete and insert (rows for the FastAPI), problems as text for the user."""
    names = {'DateTime': 'DateTime', 'Section Size': 'SectionSize', 'In-Slip Threshold': 'InSlipThreshold',
             'In-Slip Run Casing Threshold': 'InSlipRunCasingThreshold', 'PIC': 'PIC'}
    Plan = {"delete": [], "insert": [], "problems": []}

    def body(row):
        new = {'wid': int(wid), **{name: row.get(col) for col, name in names.items()}}
        if isinstance(new['DateTime'], str):
            new['DateTime'] = datetime_strptime_multiple_formats(new['DateTime'])
        new['DateTime'] = new['DateTime'].strftime('%Y-%m-%d %H:%M:%S')
        new['SectionSize'], new['PIC'] = str(new['SectionSize']), str(new['PIC'])
        new['InSlipThreshold'] = float(new['InSlipThreshold'])
        # Optional column: -999999 means "not filled"
        casing = new['InSlipRunCasingThreshold']
        new['InSlipRunCasingThreshold'] = -999999.0 if casing in (None, '') or pd.isna(casing) else float(casing)
        return new

    def insert(row, which):
        empty = [c for c in ('DateTime', 'Section Size', 'In-Slip Threshold') if row.get(c) in (None, '') or pd.isna(row[c])]
        if empty:
            Plan["problems"].append(f"{which} is incomplete. Fill in: {', '.join(empty)}.")
        else:
            Plan["insert"].append(body(row))

    for key, val in Edits['edited_rows'].items():
        Old = SectionParamsTable_df.iloc[int(key)].to_dict()
        Plan["delete"].append(body(Old))
        insert({**Old, **val}, f"The row of {Old['DateTime']}")
    for row in Edits['added_rows']:
        insert(row, "The new row")
    for idxrow in Edits['deleted_rows']:
        Plan["delete"].append(body(SectionParamsTable_df.iloc[int(idxrow)].to_dict()))
    return Plan

def saveSectionParams(SectionParamsTable_df, WellInfoDict, PrefixKey):
    """Save the edits. If that fails nothing is stored and the edits stay in the table."""
    Plan = planSectionParamsChanges(SectionParamsTable_df, WellInfoDict['wid'], st.session_state[f"{PrefixKey}_DataEditor"])
    for problem in Plan["problems"]:
        st.error(problem)
    if Plan["problems"]:
        return
    if not Plan["delete"] and not Plan["insert"]:
        st.info("There are no changes in the Section Params table.")
        return
    try:
        with st.spinner("Saving the Section Params..."):
            IO_Data.DomeSectionParamsTable_Change(Plan["delete"], Plan["insert"])
    except Exception as e:
        code = AppLog.exception("step_failed", e, step="Saving the Section Params")
        st.error("The Section Params could not be saved, because the server did not respond. Your changes are still in the "
                 f"table: press Submit again in a few minutes.\n\nDetail: `{type(e).__name__}: {str(e)[:300]}`\n\nError code: `{code}`")
        return
    del st.session_state[f"{PrefixKey}_DataEditor"]
    del st.session_state[f"{PrefixKey}_df"]
    SaveStatus.notice(PrefixKey, "Section Params saved.")
    st.rerun()

def SectionParamsTableWidget(WellInfoDict, container,
                          PrefixKey = 'SectionParamsTable' , 
                          SectionSizeList='default',):
    if isinstance(SectionSizeList, str):
        SectionSizeList=['36"', '26"','17-1/2"','12-1/4"','9-7/8"', '7-7/8"', '8.5"','6-3/4"', '6-1/8"','6"', ]

    SaveStatus.showNotice(PrefixKey, container)
    if f"{PrefixKey}_df" not in st.session_state:
        st.session_state[f"{PrefixKey}_df"] = IO_Data.call_or_stop("Loading the Section Params Table", IO_Data.DomeSectionParamsTable_Get, WellInfoDict)
    SectionParamsTable_df = st.session_state[f"{PrefixKey}_df"]
    SectionParamsTable_ColConfig = {
            "DateTime": st.column_config.DatetimeColumn(
                "Date Time",
                format="YYYY-MM-DD | HH:mm:ss",
                step=5,
                # width="medium",
                required=True,
            ),
            "Section Size": st.column_config.TextColumn(
                "Section Size",
                # options=SectionSizeList,
                validate=r'^.*"$',
                # width="medium",
                required=True,
            ),
            "In-Slip Threshold": st.column_config.NumberColumn(
                "In-Slip Threshold",
                min_value=0,
                max_value=1000,
                step=1,
                format="%.1f",
                # width="medium",
                required=True,
            ),
            "In-Slip Run Casing Threshold": st.column_config.NumberColumn(
                "In-Slip Run Casing Threshold",
                min_value=0,
                max_value=1000,
                step=1,
                format="%.1f",
                # width="medium",
                required=False,
            ),
            "PIC": st.column_config.TextColumn(
                "PIC",
                default=st.session_state['UserAuthDict']['data']['user_id'],
                disabled =True,
            )
        }
    with container.form(f"{PrefixKey}_Form", width="stretch",border=False):
        output = st.data_editor(SectionParamsTable_df, 
                                column_order=[ 'DateTime', 'Section Size', 'In-Slip Threshold','In-Slip Run Casing Threshold', 'PIC'],
                                hide_index = True,
                                column_config=SectionParamsTable_ColConfig,
                                key=f"{PrefixKey}_DataEditor", num_rows='dynamic', width="stretch")
        if SectionParamsTable_df.empty:
            st.error("No Data")
        IsSubmit = st.container(horizontal_alignment = 'right').form_submit_button("Submit")
    if IsSubmit:
        with container:
            saveSectionParams(SectionParamsTable_df, WellInfoDict, PrefixKey)

def datetime_strptime_multiple_formats(date_string):
    formats = [
        '%Y-%m-%dT%H:%M:%S.%f',  # With milliseconds and 'T'
        '%Y-%m-%dT%H:%M:%S',     # Without milliseconds, with 'T'
        '%Y-%m-%d %H:%M:%S',     # Without 'T', no milliseconds
    ]
    for fmt in formats:
        try:
            return datetime.strptime(date_string, fmt)
        except ValueError:
            continue
    raise ValueError(f"Time data '{date_string}' does not match any provided formats.")


def SimplifyTimeRange(list_startdatetime, list_enddatetime):
    time_intervals = []
    for start, end in zip(list_startdatetime, list_enddatetime):

        try:
            time_intervals.append((
                datetime_strptime_multiple_formats(start), 
                datetime_strptime_multiple_formats(end)
                ))
        except:
            print("Error: Unable to parse datetime strings. please check the following datetime:")
            print(start)
            print(end)
            time_intervals.append((datetime.strptime(start, '%Y-%m-%d %H:%M:%S'), datetime.strptime(end, '%Y-%m-%d %H:%M:%S')))
            # raise

    # Sort intervals by start time
    time_intervals.sort(key=lambda x: x[0])

    # Merging overlapping intervals
    merged_intervals = [time_intervals[0]]

    for current_start, current_end in time_intervals[1:]:
        last_start, last_end = merged_intervals[-1]
        
        if current_start <= last_end:  # There is an overlap
            merged_intervals[-1] = (last_start, max(last_end, current_end))  # Merge intervals
        else:
            merged_intervals.append((current_start, current_end))

    # Convert the datetime objects back to strings for display
    reduced_start_list = [interval[0].strftime('%Y-%m-%d %H:%M:%S') for interval in merged_intervals]
    reduced_end_list = [interval[1].strftime('%Y-%m-%d %H:%M:%S') for interval in merged_intervals]
    return reduced_start_list, reduced_end_list

# =================================================================================================
def mergeRanges(Ranges):
    """[(start, end)] as text -> sorted datetimes, overlapping ranges joined."""
    starts, ends = SimplifyTimeRange([r[0] for r in Ranges], [r[1] for r in Ranges])
    return [(datetime.strptime(a, '%Y-%m-%d %H:%M:%S'), datetime.strptime(b, '%Y-%m-%d %H:%M:%S'))
            for a, b in zip(starts, ends)]

def getRecalculateRange(WellInfoDict, start, end):
    """The range that is really replaced when start - end is recalculated."""
    # TODO redefine the startdatetime and enddatetime readjustment
    UserDateRange = RedefinedUserDateRange(WellInfoDict, {
        "StartDate": start.date(), "StartTime": start.time(),
        "EndDate": end.date(), "EndTime": end.time(),
        })
    # Cover stored rows that cross either edge of the window, so the delete
    # removes them instead of leaving them under the new rows (overlap / double count).
    return IO_Data.expandRangeToStoredRows(WellInfoDict, UserDateRange)

def previewRecalculate(WellInfoDict, Ranges):
    """For the confirmation: the stored rows that will be recalculated, whole rows and
    stands around Ranges, so more than the user asked for."""
    Stored = [IO_Data.DomeGetActivitySummaryData(WellInfoDict, getRecalculateRange(WellInfoDict, start, end), raise_on_error=True)
              for start, end in Ranges]
    return (pd.concat(Stored)[['StartDateTime', 'EndDateTime', 'LABEL_Activity', 'LABEL_SubActivity']]
            .drop_duplicates('StartDateTime').sort_values('StartDateTime', ignore_index=True))

def recalculateParts(start, end):
    """Parts of at most 24 hours, on whole hours."""
    Starts, Ends = IO_Data.splitDateTime({
        'StartDate': f"{start:%Y-%m-%d}", 'StartTime': f"{start:%H:%M:%S}",
        'EndDate': f"{end:%Y-%m-%d}", 'EndTime': f"{end:%H:%M:%S}"}, hours=24)
    return list(zip(Starts, Ends))

def recalculate(WellInfoDict, Parts, PIC):
    """Recalculate the Activity Summary of Parts [(start, end)], for a user (PIC)."""
    SyncUpdateRealtimeData(WellInfoDict, [f"{a:%Y-%m-%d %H:%M:%S}" for a, _ in Parts],
                           [f"{b:%Y-%m-%d %H:%M:%S}" for _, b in Parts], PIC=PIC, from_override=False, merge=False)

def SyncUpdateRealtimeData(WellInfoDict, list_startdatetime, list_enddatetime, PIC=None, from_override=True, merge=True):
    print(f"[override] sync ranges wid={WellInfoDict['wid']} start={list_startdatetime} end={list_enddatetime}")
    if merge and (list_enddatetime != []) and (list_startdatetime != []):
        list_startdatetime, list_enddatetime = SimplifyTimeRange(list_startdatetime, list_enddatetime)
    n = len(list_startdatetime)
    for i, (startdatetime, enddatetime) in enumerate(zip(list_startdatetime, list_enddatetime)):
        if n > 1:
            SaveJob.part(f"({i + 1}/{n}) ")
        Kept_DF = DomeUpdateRealtimeData(WellInfoDict, startdatetime, enddatetime,
                                         PIC=PIC, from_override=from_override)
        if not Kept_DF.empty:
            SaveJob.warn(keptRowsMessage(Kept_DF))

def keptRowsMessage(Kept_DF):
    """Which hours were not recalculated, for the user."""
    hours = []
    for start, end in zip(pd.to_datetime(Kept_DF['StartDateTime']), pd.to_datetime(Kept_DF['EndDateTime'])):
        if hours and start - hours[-1][1] <= pd.Timedelta(seconds=10):
            hours[-1][1] = end
        else:
            hours.append([start, end])
    hours = ", ".join(f"{start} - {end}" for start, end in hours)
    return f"Not recalculated, because the realtime data is not available on the server (the old rows are kept): {hours}"

def DomeUpdateRealtimeData(WellInfoDict:dict, 
               startdatetime: str ,
               enddatetime: str , PIC=None, from_override=False):
    """PIC: user who started the recalculation. None (API call) keeps the stored PIC.
    from_override: the range is that of an added, changed or deleted override.

    Stored rows whose realtime data is no longer on the server are kept. Returns those
    inside the range; if a user asked for it (PIC), they also get a note in Remarks."""

    # WellInfoDict = {
    # "cid": cid,
    # "wid": wid,
    # }
    # TODO change with the SectionParams Table
    IO_Data.tryRestoreSummaryRows(WellInfoDict)
    SaveJob.stage("Finding the rows to replace")
    SectionParams_DF = IO_Data.DomeSectionParamsTable_Get(WellInfoDict)
    df_list = []
    datetime_format = "%Y-%m-%dT%H:%M:%S.%f"
    # InsertDict[datetime_key] =  datetime.strptime(InsertDict[datetime_key],datetime_format)
    # InsertDict[datetime_key] =  datetime.strftime(InsertDict[datetime_key],"%Y-%m-%d %H:%M:%S")
    # datetime.strptime(date_string, "%Y-%m-%dT%H:%M:%S.%f")
    # print(startdatetime)
    # print(enddatetime)
    try:
        EndDateTime_obj = datetime.strptime(enddatetime, datetime_format)
    except:
        EndDateTime_obj = datetime.strptime(enddatetime, '%Y-%m-%d %H:%M:%S')
    try:
        StartDateTime_obj = datetime.strptime(startdatetime, datetime_format)
    except:
        StartDateTime_obj = datetime.strptime(startdatetime, '%Y-%m-%d %H:%M:%S')
    # except ValueError:
    #     try:
    #         StartDateTime_obj = datetime.strptime(startdatetime, '%Y-%m-%dT%H:%M:%S.%f')
    #         EndDateTime_obj = datetime.strptime(enddatetime, '%Y-%m-%dT%H:%M:%S.%f')  
    #     except ValueError:
    #         print("Error: Unable to parse datetime strings.")

    # UserDateRange_Sync = {
    # "StartDate": StartDateTime_obj.date(),
    # "StartTime": StartDateTime_obj.time(),
    # "EndDate": EndDateTime_obj.date(),
    # "EndTime": EndDateTime_obj.time(),
    # }

    # df_list.append(pd.DataFrame.from_records([UserDateRange_Sync]))

    UserDateRange_Sync = getRecalculateRange(WellInfoDict, StartDateTime_obj, EndDateTime_obj)
    print(f"[override] recalculate wid={WellInfoDict['wid']} range={UserDateRange_Sync}")
    MemLogger.checkpoint("sync_range", wid=WellInfoDict["wid"], sync_range=str(UserDateRange_Sync))
    # st.toast(UserDateRange_Sync)
    # defined_startdate = StartDateTime_obj.date()
    # defined_starttime = StartDateTime_obj.time()
    # defined_enddate = EndDateTime_obj.date()
    # defined_endtime = EndDateTime_obj.time()

    # # Section Parameter
    # UserDateRange = {
    # "StartDate": datetime.date(2003, 4, 10),
    # "StartTime": datetime.time(10, 51),
    # "EndDate": defined_startdate,
    # "EndTime": defined_starttime
    # }
    # LastActSum = (IO_Data.getBeforeActSum(WellInfoDict,
    #                                        {
    #                                             "StartDate": datetime.date(2003, 4, 10),
    #                                             "StartTime": datetime.time(10, 51),
    #                                             "EndDate": defined_startdate,
    #                                             "EndTime": defined_starttime
    #                                         }, 
    #                                        DrillActivityList='default'))
    # display(LastActSum)
    # UserDateRange = {
    # "StartDate": defined_enddate,
    # "StartTime": defined_endtime,
    # "EndDate": datetime.date(2300, 4, 10),
    # "EndTime": datetime.time(11, 9)
    # }
    # NextActSum = (IO_Data.getNextActSum(WellInfoDict, 
    #                             {
    #                                 "StartDate": defined_enddate,
    #                                 "StartTime": defined_endtime,
    #                                 "EndDate": datetime.date(2300, 4, 10),
    #                                 "EndTime": datetime.time(11, 9)
    #                             }, 
    #                             DrillActivityList='default'))


    # display(NextActSum)
    # StartDateTime_obj =  datetime.strptime(LastActSum['StartDateTime'].values[0], '%Y-%m-%d %H:%M:%S')

    # EndDateTime_obj =  datetime.strptime(NextActSum['EndDateTime'].values[0], '%Y-%m-%d %H:%M:%S')
    # NewUserDateRange = {
    #     "StartDate": StartDateTime_obj.date(),
    #     "StartTime": StartDateTime_obj.time(),
    #     "EndDate": EndDateTime_obj.date(),
    #     "EndTime": EndDateTime_obj.time(),
    #     }
    # DomeGetActivitySummaryData(WellInfoDict, NewUserDateRange)
    
# New startdatetime and enddatetime
    # UserDateRange_Sync = {
    # "StartDate": StartDateTime_obj.date(),
    # "StartTime": StartDateTime_obj.time(),
    # "EndDate": EndDateTime_obj.date(),
    # "EndTime": EndDateTime_obj.time()
    # }
    # df_list.append(pd.DataFrame.from_records([UserDateRange_Sync]))
    SaveJob.stage("Downloading the sensor data")
    RTSensor_DF, SensorGaps = IO_Data.DomeGetRealtimeSensorData(WellInfoDict,
                                                        UserDateRange_Sync, 
                                                        hours=0.5, 
                                                        show_progress=False, 
                                                        runOnStreamlit=False,
                                                        return_gaps=True,
                                                        )
    Override_df = IO_Data.DomeOverrideActivity_Get(WellInfoDict)
    # Rows without realtime data cannot be made again, so they must not be deleted.
    OverrideRanges = list(zip(Override_df['StartDateTime'], Override_df['EndDateTime']))
    if from_override:
        OverrideRanges.append((StartDateTime_obj, EndDateTime_obj))
    Kept_DF = IO_Data.getRowsWithoutSensor(
        IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange_Sync, raise_on_error=True)
               .sort_values('StartDateTime', ignore_index=True),
        SensorGaps, OverrideRanges)
    KeptStart, KeptEnd = pd.to_datetime(Kept_DF['StartDateTime']), pd.to_datetime(Kept_DF['EndDateTime'])
    if not Kept_DF.empty:
        print(f"[override] wid={WellInfoDict['wid']} no realtime data for {len(Kept_DF)} stored rows, kept: "
              f"{KeptStart.min()} - {KeptEnd.max()}")
    KeptInRange_DF = Kept_DF[(KeptStart < EndDateTime_obj) & (KeptEnd >= StartDateTime_obj)]
    if RTSensor_DF is None:
        if PIC is not None:
            IO_Data.addNoSensorRemark(WellInfoDict, KeptInRange_DF)
        if KeptInRange_DF.empty:
            SaveJob.warn(f"No data found for {StartDateTime_obj} - {EndDateTime_obj}")
        return KeptInRange_DF
    MemLogger.checkpoint("realtime_downloaded", df=RTSensor_DF)
    SaveJob.stage("Calculating the activities")
    SaveJob.at(RTSensor_DF['dt'].iloc[0], RTSensor_DF['dt'].iloc[-1])
    RigActivity_DF = (IO_Data.getRigActivity(WellInfoDict, 
                    start_date="2000-01-01 00:00:01", 
                    end_date="2100-01-01 00:00:01"))
    if RigActivity_DF.empty:
        raise ValueError("this well has no Rig Activity yet; insert one on the Activity Mapping page first")
    RTSensor_DF = Activity.addRigActivityLabel (
                        RTSensor_DF, 
                        Activity.translateRigActivity2Activity(RigActivity_DF)
                        )
    MemLogger.checkpoint("rig_activity_labelled", df=RTSensor_DF, rig_rows=len(RigActivity_DF))
    RTSensor_DF = Activity.addSectionParams (
                        RTSensor_DF, 
                        SectionParams_DF
                        )
    MemLogger.checkpoint("section_params_applied", df=RTSensor_DF)
    RTSensor_DF = Activity.predictSubActivityLabel(
                        RTSensor_DF, 
                        TripActivityList='default', 
                        DrillActivityList='default', 
                        OverrideActivityList='default')
    MemLogger.checkpoint("subactivity_predicted", df=RTSensor_DF)
    RTSensor_DF = Activity.Override(RTSensor_DF, Override_df)

    # TODO add the override labelling here

    MemLogger.checkpoint("override_applied", df=RTSensor_DF, override_rows=len(Override_df))
    Parts = [RTSensor_DF]
    if not Kept_DF.empty:
        # Only the hours between the kept rows, each part on its own: otherwise the same
        # activity before and after a kept row becomes one row on top of it.
        is_kept = pd.Series(False, index=RTSensor_DF.index)
        for kept_start, kept_end in zip(KeptStart, KeptEnd):
            is_kept |= (RTSensor_DF['dt'] >= kept_start) & (RTSensor_DF['dt'] <= kept_end)
        Parts = [part.copy() for _, part in RTSensor_DF[~is_kept].groupby(is_kept.cumsum()[~is_kept])]
    Parts = [Activity.cleanFalseSensor(Activity.groupActivity(part, DrillActivityList='default')) for part in Parts]
    if not Parts:
        if PIC is not None:
            IO_Data.addNoSensorRemark(WellInfoDict, KeptInRange_DF)
        return KeptInRange_DF
    ActivitySummary_DF = pd.concat(Parts, ignore_index=True)
    MemLogger.checkpoint("grouped", df=ActivitySummary_DF)
    # Stored rows back to the previous Connection, so the first stand of the
    # window is grouped (otherwise it stays without Stand Group ID).
    StandContext_DF = IO_Data.getStandContext(WellInfoDict, UserDateRange_Sync)
    if not Kept_DF.empty:
        # The kept rows are only there for the stand grouping (their Connections end a
        # stand) and are taken out again: they are not written.
        NewStart = ActivitySummary_DF['StartDateTime']
        ActivitySummary_DF = pd.concat([ActivitySummary_DF, Activity._alignContextRows(Kept_DF, ActivitySummary_DF)],
                                       ignore_index=True).sort_values('StartDateTime', ignore_index=True)
    ActivitySummary_DF = Activity.getStandLabel(ActivitySummary_DF, context_df=StandContext_DF)
    if not Kept_DF.empty:
        ActivitySummary_DF = ActivitySummary_DF[ActivitySummary_DF['StartDateTime'].isin(NewStart)].reset_index(drop=True)
    MemLogger.checkpoint("stand_labelled", df=ActivitySummary_DF)
    # Remarks are kept. PIC is only set on the range the user asked for, not on the
    # extra rows of the widened window.
    IO_Data.replaceActivitySummaryData(WellInfoDict, UserDateRange_Sync, ActivitySummary_DF,
                                       PIC=PIC, PIC_range=(StartDateTime_obj, EndDateTime_obj),
                                       Kept_df=Kept_DF)
    if PIC is not None:
        IO_Data.addNoSensorRemark(WellInfoDict, KeptInRange_DF)
    print(f"[override] activity summary updated wid={WellInfoDict['wid']} rows={len(ActivitySummary_DF)}")
    IO_Data._vlog(ActivitySummary_DF)
    return KeptInRange_DF












# =================================================================================================
def RedefinedUserDateRange(WellInfoDict, UserDateRange):
    # print(UserDateRange)
    UserDateRange= UserDateRange.copy()
    defined_startdate = UserDateRange['StartDate']
    defined_starttime = UserDateRange['StartTime']
    defined_enddate = UserDateRange['EndDate']
    defined_endtime = UserDateRange['EndTime']
    # date_temp = datetime_module.date(2023, 1, 1)  # Example date
    # time_temp = datetime.time(12, 0)      # Example time

    start_datetime =  datetime.combine(defined_startdate, defined_starttime)
    new_start_datetime = start_datetime - timedelta(hours=12)
    
    UserDateRange = {
      "StartDate":  new_start_datetime.date(),
      "StartTime":  new_start_datetime.time(),
    #   "StartDate":  datetime_module.date(2003, 4, 10),
    #   "StartTime":  datetime_module.time(10, 51),
      "EndDate": defined_startdate,
      "EndTime": defined_starttime
    }
    LastActSum = (getBeforeActSum(WellInfoDict, UserDateRange, DrillActivityList='default'))
    try:
        StartDateTime_obj =  datetime.strptime(LastActSum['StartDateTime'].values[0], '%Y-%m-%d %H:%M:%S')
    except:
        # Convert the array of numpy.datetime64 objects to an array of strings
        try:
            StartDateTime_obj =  datetime.strptime(LastActSum['StartDateTime'].values[0], "%Y-%m-%dT%H:%M:%S.%f")
        except:
            # Convert to pandas datetime object
            StartDateTime_obj = pd.to_datetime(LastActSum['StartDateTime'].values[0])
        # # Calculate the new StartDate and StartTime by subtracting 3 hours
    end_datetime =  datetime.combine(defined_enddate, defined_endtime)
    new_end_datetime = end_datetime + timedelta(hours=12)
    UserDateRange = {
      "StartDate": defined_enddate,
      "StartTime": defined_endtime,
      "EndDate":  new_end_datetime.date(),
      "EndTime":  new_end_datetime.time(),
    #   "EndDate":  datetime_module.date(2300, 4, 10),
    #   "EndTime":  datetime_module.time(11, 9)
    }
    NextActSum = (getNextActSum(WellInfoDict, UserDateRange, DrillActivityList='default'))
    try:
        EndDateTime_obj =  datetime.strptime(NextActSum['EndDateTime'].values[0], '%Y-%m-%d %H:%M:%S')
    except:
        # Convert the array of numpy.datetime64 objects to an array of strings
        # datetime_strings = 
        try:
            EndDateTime_obj =  datetime.strptime(NextActSum['EndDateTime'].values[0], "%Y-%m-%dT%H:%M:%S.%f")
        except:
            EndDateTime_obj =  pd.to_datetime(NextActSum['EndDateTime'].values[0])

    NewUserDateRange = {
        "StartDate": StartDateTime_obj.date(),
        "StartTime": StartDateTime_obj.time(),
        "EndDate": EndDateTime_obj.date(),
        "EndTime": EndDateTime_obj.time(),
        }
    print("New Redefined User Date Range")
    print(NewUserDateRange)

    return NewUserDateRange   
def getBeforeActSum(WellInfoDict, UserDateRange, DrillActivityList='default'):
    """
    This function retrieves the last activity summary for a given well within a specified date range.
    If the activity summary is empty, it adjusts the start date and time by subtracting 3 hours until it finds data or has adjusted a total of 24 hours.
    If the last activity is in the DrillActivityList, it retrieves the last connection date and time.
    
    Parameters:
    WellInfoDict (dict): Dictionary containing well information.
    UserDateRange (dict): Dictionary containing the start and end date and time for the data retrieval.
    DrillActivityList (list, optional): List of drilling activities to check in the last activity summary. Defaults to a predefined list of activities.
    
    Returns:
    DataFrame or None: Returns the last activity summary as a DataFrame if found, else returns None.
    """
    UserDateRange= UserDateRange.copy()
    print("Initial UserDateRange")
    print(UserDateRange)
    # Set default DrillActivityList if not provided
    if DrillActivityList =='default':
        DrillActivityList = ["DRILLING FORMATION", 'CIRCULATE HOLE CLEANING','CONNECTION']
    
    # Initialize variables
    ActSum_df = None
    total_hours_adjusted = 1
    max_hours_to_adjust = 336

    
    # Loop until we get a non-empty activity summary or have adjusted the start time by 24 hours
    while (ActSum_df is None or ActSum_df.empty) and (total_hours_adjusted <= max_hours_to_adjust):
        # Get Activity Summary Data
        print('getBeforeActSum')
        ActSum_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)

        # If ActSum_df is not empty, break the loop
        if not ActSum_df.empty:
            # UserDateRange['StartDate']  = ActSum_df['EndDateTime'].values[0]
            # UserDateRange['StartTime']  = ActSum_df['EndDateTime'].values[0]
            break
        
        # Calculate the new StartDate and StartTime by subtracting 3 hours
        start_datetime =  datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])
        new_start_datetime = start_datetime - timedelta(hours=total_hours_adjusted)
        
        # Update the UserDateRange
        UserDateRange["StartDate"] = new_start_datetime.date()
        UserDateRange["StartTime"] = new_start_datetime.time()
        
        # Update the total hours adjusted
        total_hours_adjusted += 24
        
        # If we've adjusted more than 2 weeks, stop adjusting
        if total_hours_adjusted >= max_hours_to_adjust:
            UserDateRange["StartDate"] = datetime_module.datetime(2003, 4, 10)
            UserDateRange["StartTime"] = datetime_module.time(10, 51)
            break
    
        # return None
    print("After UserDateRange")
    print(UserDateRange)
    # Get the last row of the activity summary
    LastActSum_df = ActSum_df.tail(1)
    
    # If ActSum_df is still empty after the loop, return None
    if ActSum_df.empty:
        LastActSum_df = pd.DataFrame({
            # "StartDateTime": [datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])],
            "StartDateTime": [datetime.combine(UserDateRange["EndDate"], UserDateRange["EndTime"])],
            # "StartDateTime": [datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])],
            # "EndDateTime": [datetime.combine(UserDateRange["EndDate"], UserDateRange["EndTime"])],
            'LABEL_Activity': ['N/A'],
        })
        LastActSum_df['StartDateTime'] = LastActSum_df['StartDateTime'].dt.strftime('%Y-%m-%d %H:%M:%S')
    # If the last activity is in the DrillActivityList, get the last connection date and time
    if LastActSum_df['LABEL_Activity'].values[0] in DrillActivityList:
        return getBeforeConnectionDateTime(WellInfoDict, UserDateRange)
    else:
        return LastActSum_df
def getNextActSum(WellInfoDict, UserDateRange, DrillActivityList='default'):
    """
    This function retrieves the last activity summary for a given well within a specified date range.
    It looks for the first row in steps of 2 hours, up to the end of UserDateRange.
    If that activity is in the DrillActivityList, it retrieves the next connection date and time.
    
    Parameters:
    WellInfoDict (dict): Dictionary containing well information.
    UserDateRange (dict): Dictionary containing the start and end date and time for the data retrieval.
    DrillActivityList (list, optional): List of drilling activities to check in the last activity summary. Defaults to a predefined list of activities.
    
    Returns:
    DataFrame or None: Returns the last activity summary as a DataFrame if found, else returns None.
    """
    UserDateRange= UserDateRange.copy()
    # Set default DrillActivityList if not provided
    if DrillActivityList =='default':
        DrillActivityList = ["DRILLING FORMATION", 'CIRCULATE HOLE CLEANING','CONNECTION']
    
    # Look for the first row after the window in steps of 2 hours, up to the end of
    # the given range (12 hours). Nothing found = the window is already at the newest
    # data, so continue with the calculation. Before, this sent 336 requests, the
    # last one for data up to the year 2033.
    start_datetime = datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])
    limit_datetime = datetime.combine(UserDateRange["EndDate"], UserDateRange["EndTime"])
    end_datetime = start_datetime
    while True:
        end_datetime = min(end_datetime + timedelta(hours=2), limit_datetime)
        ActSum_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, {
            **UserDateRange, "EndDate": end_datetime.date(), "EndTime": end_datetime.time(),
        })
        if not ActSum_df.empty or end_datetime >= limit_datetime:
            break

    # Get the last row of the activity summary
    NextActSum_df = ActSum_df.head(1)
    
    # If ActSum_df is still empty after the loop, return the same values
    if ActSum_df.empty:
        NextActSum_df = pd.DataFrame({
            "EndDateTime": [datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])],
            "StartDateTime": [datetime.combine(UserDateRange["EndDate"], UserDateRange["EndTime"])],
            # "StartDateTime": [datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])],
            # "EndDateTime": [datetime.combine(UserDateRange["EndDate"], UserDateRange["EndTime"])],
            'LABEL_Activity': ['N/A'],
        })
        # NextActSum_df['StartDateTime'] = NextActSum_df['StartDateTime'].dt.strftime('%Y-%m-%d %H:%M:%S')
    # If the last activity is in the DrillActivityList, get the last connection date and time
    if NextActSum_df['LABEL_Activity'].values[0] in DrillActivityList:
        return getNextConnectionDateTime(WellInfoDict, UserDateRange)
    else:
        return NextActSum_df
def getBeforeConnectionDateTime(WellInfoDict, UserDateRange):
    UserDateRange= UserDateRange.copy()
    # Initialize variables
    ActSum_df = None
    total_hours_adjusted = 1
    max_hours_to_adjust = 336
    isRun = True

    while isRun:
        # print(UserDateRange)
        # Get Activity Summary Data
        ActSum_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
        
        # print(ActSum_df['LABEL_ConnectionActivity'].unique())
        try:
            ActSum_df[['LABEL_Connection', 'LABEL_ConnectionID']] = ActSum_df['LABEL_ConnectionActivity'].str.split('-',n=1, expand=True)
        except:
            ActSum_df[['LABEL_Connection', 'LABEL_ConnectionID']] = None

        NoStandRow = IO_Data.getNoStandRowAfterLastConnection(ActSum_df)
        if NoStandRow is not None:
            return NoStandRow

        # If ActSum_df is not empty, break the loop
        if ("Connection" in ActSum_df['LABEL_Connection'].values) or (len(ActSum_df['LABEL_Activity'].unique())> 1):
            isRun = False
            break
        
        # Calculate the new StartDate and StartTime by subtracting 3 hours
        start_datetime =  datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])
        new_start_datetime = start_datetime - timedelta(hours=total_hours_adjusted)
        
        # Update the UserDateRange
        UserDateRange["StartDate"] = new_start_datetime.date()
        UserDateRange["StartTime"] = new_start_datetime.time()
        
        # Update the total hours adjusted
        total_hours_adjusted += 24
        
        # # If we've adjusted more than 24 hours, stop adjusting
        if total_hours_adjusted >= max_hours_to_adjust:
            isRun = False
            break
    
    # # If ActSum_df is still empty after the loop, return None or handle as needed
    # if ActSum_df.empty:
    #     return None

    # Return the last 'EndDateTime' if ActSum_df is not empty
    if ("Connection" in ActSum_df['LABEL_Connection'].values):

        # LastActSumDateTime = ActSum_df[ActSum_df['LABEL_Connection']=='Connection']
        LastConnectionID = ActSum_df[ActSum_df['LABEL_Connection']=='Connection'].tail(1)
        LastConnectionID = LastConnectionID['LABEL_ConnectionID'].values[0]
        LastConnectionGroup = ActSum_df[ActSum_df['LABEL_ConnectionID']==LastConnectionID]

        

        
        LastActSumDateTime = LastConnectionGroup.head(1)


    else:
        LABEL_Act_temp = list(ActSum_df.tail(1)['LABEL_Activity'].values)[0]
        # display(LABEL_Act_temp)
        LastActSumDateTime = ActSum_df[ActSum_df['LABEL_Activity']==LABEL_Act_temp]
        LastActSumDateTime = LastActSumDateTime.head(1)

    return LastActSumDateTime
def getNextConnectionDateTime(WellInfoDict, UserDateRange):
    # Initialize variables
    UserDateRange= UserDateRange.copy()
    ActSum_df = None
    total_hours_adjusted = 1
    max_hours_to_adjust = 24
    isRun = True

    while isRun:
        # print(UserDateRange)
        # Get Activity Summary Data
        ActSum_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
        
        # print(ActSum_df['LABEL_ConnectionActivity'].unique())
        try:
            ActSum_df[['LABEL_Connection', 'LABEL_ConnectionID']] = ActSum_df['LABEL_ConnectionActivity'].str.split('-',n=1, expand=True)
        except:
            ActSum_df[['LABEL_Connection', 'LABEL_ConnectionID']] = None

        # If ActSum_df is not empty, break the loop
        if ("Connection" in ActSum_df['LABEL_Connection'].values) or (len(ActSum_df['LABEL_Activity'].unique())> 1):
            isRun = False
            break
        
        # Calculate the new StartDate and StartTime by subtracting 3 hours
        end_datetime =  datetime.combine(UserDateRange["EndDate"], UserDateRange["EndTime"])
        new_end_datetime = end_datetime + timedelta(hours=3)
        
        # Update the UserDateRange
        UserDateRange["EndDate"] = new_end_datetime.date()
        UserDateRange["EndTime"] = new_end_datetime.time()
        
        # Without this the limit below was never reached: a well still drilling with
        # no later Connection (JNG-005, Dec 2026) requested DOME forever.
        total_hours_adjusted += 3

        # # If we've adjusted more than 24 hours, stop adjusting
        if total_hours_adjusted >= max_hours_to_adjust:
            isRun = False
            break
    
    # # If ActSum_df is still empty after the loop, return None or handle as needed
    # if ActSum_df.empty:
    #     return None

    # Return the last 'EndDateTime' if ActSum_df is not empty
    if ("Connection" in ActSum_df['LABEL_Connection'].values):

        # LastActSumDateTime = ActSum_df[ActSum_df['LABEL_Connection']=='Connection']
        LastConnectionID = ActSum_df[ActSum_df['LABEL_Connection']=='Connection'].head(1)
        LastConnectionID = LastConnectionID['LABEL_ConnectionID'].values[0]
        LastConnectionGroup = ActSum_df[ActSum_df['LABEL_ConnectionID']==LastConnectionID]
        LastActSumDateTime = LastConnectionGroup.tail(1)
    else:
        LABEL_Act_temp = list(ActSum_df.head(1)['LABEL_Activity'].values)[0]
        # display(LABEL_Act_temp)
        LastActSumDateTime = ActSum_df[ActSum_df['LABEL_Activity']==LABEL_Act_temp]
        LastActSumDateTime = LastActSumDateTime.head(1)
    return LastActSumDateTime
def App():
    st.markdown("## Input Parameter")
    UserAuthDict = st.session_state['UserAuthDict']
    SelectComp = st.session_state['SelComp']
    SelectWell = st.session_state['SelWell']
    WellInfoDict = IO_Data.getWellInfoDict(UserAuthDict, SelectComp, SelectWell)
    st.markdown("## Override Activity Table")
    # st.write(WellInfoDict)
    OverrideActivityTableWidget(WellInfoDict, 
                          PrefixKey = 'OverrideActivityTable' , 
                          TripActivityList='default', DrillActivityList='default', OverrideActivityList='default')
    st.markdown("## Section Parameter Table")
    SectionParamsTableWidget(WellInfoDict, st.container(), 
                          PrefixKey = 'SectionParamsTable' , 
                          SectionSizeList='default',)

























