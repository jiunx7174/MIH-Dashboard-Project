import streamlit as st
import numpy as np 
import pandas as pd
from PDU_Func import Activity, AppLog, Authentification, IO_Data, SaveJob
from Page import Override
from Page.SubPage import SaveStatus
from datetime import datetime, timedelta
from importlib import reload
def time_input_with_seconds(
    label: str,
    default=None,
    key: str | None = None,
):
    if default is None:
        default = datetime.strptime("00:00:00", "%H:%M:%S").time()

    time_text = st.text_input(
        label,
        value=default.strftime("%H:%M:%S"),
        placeholder="HH:MM:SS",
        key=key,
    )

    try:
        return datetime.strptime(time_text, "%H:%M:%S").time()

    except ValueError:
        st.error(
            "Invalid time. Please use HH:MM:SS format, "
            "for example 14:30:05."
        )
        return None

reload(IO_Data)
NO_ROWS = pd.DataFrame()           # the confirmation when nothing is recalculated

def _changedInterval(times, old, new, end_of_data):
    """The hours whose Rig Activity changes when a row moves from old to new (the same time for
    a new, removed or only renamed row): from the earlier of the two times to the next row after
    the later one. times: the times of the other rows. end_of_data(): the end when no row comes after."""
    start, later = min(old, new), max(old, new)
    after = [t for t in times if t > later]
    return start, (min(after) if after else end_of_data())


def _newPlan(WellInfoDict):
    """sends [(action, row id, time, ActCode)], ranges [(start, end)] to recalculate,
    changes and problems as text for the user."""
    end = []

    def end_of_data():
        """End of the realtime data of the well, read once. Now when DOME does not tell."""
        if not end:
            try:
                end.append(pd.Timestamp(IO_Data.DomeGetRealtimeRange(WellInfoDict)['EndDateTime'].iloc[0]))
            except Exception as e:
                AppLog.exception("step_failed", e, step="Reading the end of the realtime data")
                end.append(pd.Timestamp(datetime.now()))
        return end[0]
    return {"sends": [], "ranges": [], "changes": [], "problems": [], "end_of_data": end_of_data}


def _add(Plan, action, row_id, time, code, text, other_times, old_time=None):
    Plan["changes"].append(text)
    Plan["sends"].append((action, row_id, f"{time:%Y-%m-%d %H:%M:%S}", code))
    start, stop = _changedInterval(list(other_times), time if old_time is None else old_time, time, Plan["end_of_data"])
    if start < stop:            # no realtime data after the row: nothing to recalculate
        Plan["ranges"].append((f"{start:%Y-%m-%d %H:%M:%S}", f"{stop:%Y-%m-%d %H:%M:%S}"))


def planInsert(WellInfoDict, Table, time, activity, codes):
    """Insert a row at time. Table: the Rig Activity now."""
    Plan = _newPlan(WellInfoDict)
    time, times = pd.Timestamp(time), pd.to_datetime(Table['DateTime']).dropna()
    if (times == time).any():
        Plan["problems"].append(f"A row with the time {time:%Y-%m-%d %H:%M:%S} already exists. Use **Update** to change it.")
    else:
        _add(Plan, "insert", None, time, codes[activity], f"Insert {time:%Y-%m-%d %H:%M:%S} {activity}", times)
    return Plan


def planRemove(WellInfoDict, Table, row_ids):
    """Remove the rows row_ids (index of Table)."""
    Plan = _newPlan(WellInfoDict)
    times = pd.to_datetime(Table['DateTime'])
    left = times.drop(index=list(row_ids)).dropna()
    for row_id in row_ids:
        time, activity = pd.Timestamp(times.loc[row_id]), Table.loc[row_id, 'Detail Rig Activity']
        _add(Plan, "remove", row_id, time, None, f"Remove {time:%Y-%m-%d %H:%M:%S} {activity}", left)
    return Plan


def planUpdate(WellInfoDict, Table, Result, edited_rows, codes):
    """Table: the Rig Activity before the edits, Result: the table with the edits (both with
    the row id as index)."""
    Plan = _newPlan(WellInfoDict)
    New_times = pd.to_datetime(Result['DateTime'])
    for pos in sorted(int(k) for k in edited_rows):
        row_id = Result.index[pos]
        old_time, new_time = pd.Timestamp(Table.loc[row_id, 'DateTime']), New_times.iloc[pos]
        old_act, new_act = Table.loc[row_id, 'Detail Rig Activity'], Result.iloc[pos]['Detail Rig Activity']
        if pd.isna(new_time) or new_act not in codes:
            Plan["problems"].append(f"Fill in the time and the activity of the row {old_time:%Y-%m-%d %H:%M:%S}.")
            continue
        new_time = new_time.floor('s')
        if new_time == old_time and new_act == old_act:
            continue
        others = New_times.drop(index=row_id)
        if (others == new_time).any():
            Plan["problems"].append(f"Another row already has the time {new_time:%Y-%m-%d %H:%M:%S}.")
            continue
        text = f"{old_time:%Y-%m-%d %H:%M:%S} {old_act}"
        if new_time != old_time:
            text += f" -> {new_time:%Y-%m-%d %H:%M:%S}"
        if new_act != old_act:
            text += f" -> {new_act}" if new_time == old_time else f" {new_act}"
        _add(Plan, "update", row_id, new_time, codes[new_act], f"Update {text}", others.dropna(), old_time)
    return Plan


def recalculateRanges(Plan):
    """The ranges of the plan joined, in parts of at most 24 hours on whole hours.
    Returns (ranges for the confirmation, parts to recalculate)."""
    Ranges, Parts = [], []
    for start, end in (Override.mergeRanges(Plan["ranges"]) if Plan["ranges"] else []):
        P = Override.recalculateParts(start, end)
        Ranges.append((P[0][0].to_pydatetime(), P[-1][1].to_pydatetime()))
        Parts += P
    return Ranges, Parts


def saveRigChanges(WellInfoDict, Plan, Parts, PIC):
    """Send the changes to DOME, check that DOME stored them, then recalculate the Activity
    Summary of the hours whose Rig Activity changed."""
    SaveJob.stage("Saving the Rig Activity")
    SaveJob.writing()
    for action, row_id, time_text, code in Plan["sends"]:
        if action == "insert":
            IO_Data.insertRigActivity(WellInfoDict, time_text, code)
        elif action == "remove":
            IO_Data.deleteRigActivity(WellInfoDict, row_id=row_id)
        else:
            IO_Data.updateRigActivity(WellInfoDict, code, row_id, DateTime_str=time_text)
    SaveJob.stage("Checking the Rig Activity")
    Stored = IO_Data.getRigActivity(WellInfoDict)
    stored = set(zip(Stored['DateTime'].dt.strftime('%Y-%m-%d %H:%M:%S'), Stored['actcode'].astype(int)))
    ids = set(Stored['id'].astype(str))
    missing = [t for action, row_id, t, code in Plan["sends"]
               if (str(row_id) in ids if action == "remove" else (t, int(code)) not in stored)]
    if missing:
        raise RuntimeError("DOME did not store the change of: " + ", ".join(missing)
                           + ". The Activity Summary is not recalculated.")
    if Parts:
        Override.recalculate(WellInfoDict, Parts, PIC)


def confirmRigChanges(WellInfoDict, title, Plan, clear_keys=()):
    """Ask the user to confirm the changes and the hours that are recalculated."""
    if not Plan["changes"] and not Plan["problems"]:
        st.info("There are no changes in the Rig Activity.")
        return
    Ranges, Parts = recalculateRanges(Plan)
    PIC = st.session_state['UserAuthDict']['data']['user_id']
    SaveStatus.confirm(SaveStatus.Request(
        WellInfoDict, title, Ranges,
        preview=lambda: Override.previewRecalculate(WellInfoDict, Ranges) if Ranges else NO_ROWS,
        func=lambda: saveRigChanges(WellInfoDict, Plan, Parts, PIC),
        changes=Plan["changes"], problems=Plan["problems"], clear_keys=clear_keys))


@st.fragment
def App(WellInfoDict, RigName, RigActivity_DF_Display, is_editable=False):
    replacement_dict = {
        "Cementing":16,
        "Undefined Status":0,
        "Drilling":2,
        "Connection (drilling)":3,
        "Reaming":4,
        "Condition and/or Circulate mud":7,
        "Tripping In":8,
        "Tripping Out":9,
        "Lubricate Rig":10,
        "Rig Repair":11,
        "Cut/Slip Drilling Line":12,
        "Wireline Logs":14,
        "Run Casing":15,
        "Plug Back":17,
        "Squeeze Cementing":18,
        "Wait on Cement":19,
        "Drill Cement and/or Float Equipment":20,
        "Nipple Up /Nipple Down BOP Stack":21,
        "Test BOP":22,
        "Fishing":24,
        "Stuck Pipe":27,
        "Flow Check":30,
        "Pressure Integrity Test":31,
        "Lost Circulation":32,
        "Short Trip In":33,
        "Short Trip Out":34,
    }
    RigNameCols, IsRigEditCol = st.columns([7,3], vertical_alignment='center') 
    RigNameCols.markdown(f"##### Rig Name: *{RigName}*")

# IsRigEditCol.container(horizontal_alignment='right')
    if is_editable:
        is_edit = IsRigEditCol.container(horizontal_alignment='right').toggle("Edit Rig Activity", key="IsRigActivityEdit")
    else:
        is_edit = False

    # if is_edit = False:
    # else:
    #     is_edit = IsRigEditCol.toggle("Edit Rig Activity", key="IsRigActivityEdit")
    RigActivity_DF_Display = RigActivity_DF_Display[['id', 'DateTime', 'Detail Rig Activity', 'Simple Activity']].sort_values(by='DateTime', ascending=False)
    RigActivity_DF_Display.set_index('id', inplace=True)
    if is_edit:
        selection = st.segmented_control(
                "", ['Insert', 'Remove', 'Update'], selection_mode="single", width= 'stretch', label_visibility="collapsed", default=None,key="RigEditAction"
            )
        
        # st.write(selection)
        if selection == 'Remove':
            
            event = st.dataframe(
                RigActivity_DF_Display,
                # key="RigActivityTable",
                on_select="rerun",
                selection_mode="multi-row",
                column_config={
                    "DateTime": st.column_config.DatetimeColumn(
                        "DateTime",
                        format="YYYY-MM-DD | HH:mm:ss",
                        ),
                    
                    
                    "Detail Rig Activity": st.column_config.SelectboxColumn(
                        "Detail Rig Activity",
                        options = RigActivity_DF_Display['Detail Rig Activity'].unique().tolist(),
                        # max_chars=50,
                        # ed
                        ),
                    },   
                hide_index=True,
                height=150,
            )
            deleted_RigActivity_DF = RigActivity_DF_Display.loc[list(RigActivity_DF_Display.index[event.selection['rows']])]
            st.warning("Select rows to remove from the table above, then click the button below to confirm.")
            isDisabled = len(event.selection['rows'])==0
            if st.button("Remove Selected Rows", type="primary", disabled=isDisabled, width='stretch'):
                confirmRigChanges(WellInfoDict, "Remove Rig Activity",
                                  planRemove(WellInfoDict, RigActivity_DF_Display, list(deleted_RigActivity_DF.index)))



        elif selection == 'Insert':
            st.dataframe(
                RigActivity_DF_Display,
                hide_index=True,
                height=150,
            )
            RigEditDateCol, RigEditTimeCol, RigEditActivityCol = st.columns([2.5,2.5,5])
            RigEditDateCol.date_input("Select Date", key="RigEditDate")
            # RigEditTimeCol.time_input("Select Time", key="RigEditTime", value="00:00:00")
            with RigEditTimeCol:
                selected_time = time_input_with_seconds(
                    label="Select Time",
                    default=datetime.strptime("00:00:00", "%H:%M:%S").time(),
                    key="RigEditTime",
                )

            RigEditActivityCol.selectbox("Detail Rig Activity",list(replacement_dict.keys()),index=None, key="RigInsertActivityWidget")
            if st.session_state['RigInsertActivityWidget'] == None:
                st.warning("Fill in the details above, then click the button below to insert a new activity.")
            if st.button("Insert", type="primary",disabled=st.session_state['RigInsertActivityWidget'] == None or selected_time is None, key="RigEditSubmit", width='stretch'):
                DateTime_str = f"{st.session_state['RigEditDate']} {selected_time:%H:%M:%S}"
                confirmRigChanges(WellInfoDict, "Insert Rig Activity",
                                  planInsert(WellInfoDict, RigActivity_DF_Display, DateTime_str,
                                             st.session_state['RigInsertActivityWidget'], replacement_dict),
                                  clear_keys=("RigInsertActivityWidget",))

        elif selection == 'Update':
            result = st.data_editor(
                RigActivity_DF_Display,
                height=150,
                # key="RigActivityTable",
                num_rows="fixed",
                column_config={
                    "DateTime": st.column_config.DatetimeColumn(
                        "DateTime",
                        format="YYYY-MM-DD | HH:mm:ss",
                        step=1,
                        required=True,
                        help="Click to change the time. The hours whose activity changes are recalculated.",
                        ),
                    
                    
                    "Detail Rig Activity": st.column_config.SelectboxColumn(
                        "Detail Rig Activity",
                        options = list(replacement_dict.keys()),
                        
                        # max_chars=50,
                        # ed
                        ),

                    "Simple Activity": st.column_config.TextColumn(
                        "Simple Activity",
                        disabled=True,


                        # max_chars=50,
                        # ed
                        ),
                    },   
                hide_index=True,
                key='RigUpdateActivityWidget'
            )
            # st.write(st.session_state['RigUpdateActivityWidget']['edited_rows'].keys())
            # st.write(result)



            isDisabled = len(st.session_state['RigUpdateActivityWidget']['edited_rows'].keys())==0
            if isDisabled:
                st.warning("Edit the details directly in the table above, then click the button below to confirm updates.")
                HelpMsg = "Please modify a row first. The button will become available once a change is detected."
            else:
                HelpMsg = "Click **Update** to submit."

        
            if st.button("Update", type="primary", disabled=isDisabled, width='stretch', help = HelpMsg):
                
                confirmRigChanges(WellInfoDict, "Update Rig Activity",
                                  planUpdate(WellInfoDict, RigActivity_DF_Display, result,
                                             st.session_state['RigUpdateActivityWidget']['edited_rows'], replacement_dict),
                                  clear_keys=("RigUpdateActivityWidget",))
        else:
            st.dataframe(
                RigActivity_DF_Display,
                # key="RigActivityTable",
                height=150,
                # on_select="rerun",
                # selection_mode="multi-row",
                hide_index=True,
            )

        # st.write(event.selection)
        # if len(event.selection['rows'])>0 :
        #     # RigEditActivityCol, RigEditDeleteCol = st.columns([5,5])

        #     # st.selectbox("Select Action", ["Update Selected Rows","Remove Selected Rows"], key="RigEditAction")
        #     # RigEditDeleteCol.button("Update/Remove Selected Rows", type="primary", width='stretch')
        # else:

        #     RigEditDateCol, RigEditTimeCol, RigEditActivityCol = st.columns([2.5,2.5,5])
        #     RigEditDateCol.date_input("Select Date", key="RigEditDate")
        #     RigEditTimeCol.time_input("Select Time", key="RigEditTime")
        #     RigEditActivityCol.text_input("Detail Rig Activity", key="RigEditActivity")

        #     st.button("Submit", type="primary",disabled=False, key="RigEditSubmit", width='stretch')

        
        #     # st.write("tes")







    else:
        st.dataframe(
            RigActivity_DF_Display,
            # key="RigActivityTable",
            height=200,
            # on_select="rerun",
            # selection_mode="multi-row",
            hide_index=True,
        )
        st.session_state["RigEditAction"] = None
    # st.dataframe(df)
    
    # Add more functionality as needed