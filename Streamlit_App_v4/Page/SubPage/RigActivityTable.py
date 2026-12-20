import streamlit as st
import numpy as np 
import pandas as pd
from PDU_Func import Activity, AppLog, Authentification, IO_Data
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
NOTICE = "RigActivity"

def save(changes, hint="The table shows what is stored now. Please check it, and try again in a few minutes."):
    """Send changes [(text, function)] one by one, then reload the page and tell which
    are saved. hint: what to do with the others."""
    saved, error = [], ""
    for i, (text, send) in enumerate(changes):
        try:
            send()
        except Exception as e:
            code = AppLog.exception("step_failed", e, step="Saving the Rig Activity")
            not_saved = "\n".join(f"- {t}" for t, _ in changes[i:])
            error = (f"Rig Activity not saved:\n{not_saved}\n\n{hint}\n\n"
                     f"Detail: `{type(e).__name__}: {str(e)[:300]}`\n\nError code: `{code}`")
            break           # the server has a problem, so do not let the user wait for the others too
        saved.append(text)
    SaveStatus.notice(NOTICE, "Rig Activity saved:\n" + "\n".join(f"- {t}" for t in saved) if saved else "", error)
    st.rerun()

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
    SaveStatus.showNotice(NOTICE)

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
                save([(f"Remove {row['DateTime']}: {row['Detail Rig Activity']}",
                       lambda idx=idx: IO_Data.deleteRigActivity(WellInfoDict, row_id=idx))
                      for idx, row in deleted_RigActivity_DF.iterrows()])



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
                ActCode_int = replacement_dict[st.session_state['RigInsertActivityWidget']]
                save([(f"Insert {DateTime_str}: {st.session_state['RigInsertActivityWidget']}",
                       lambda: IO_Data.insertRigActivity(WellInfoDict, DateTime_str, ActCode_int))])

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
                        # only the activity is sent; a changed time was shown as saved, but was not
                        disabled=True,
                        help="To change the time, remove the row and insert it again.",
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
                UpdatedResult_df = pd.DataFrame(result.iloc[list(st.session_state['RigUpdateActivityWidget']['edited_rows'].keys())])
                
                # the editor itself drops an edit once the reloaded table has that value
                save([(f"Update {row['DateTime']}: {row['Detail Rig Activity']}",
                       lambda idx=idx, row=row: IO_Data.updateRigActivity(
                           WellInfoDict, replacement_dict[row['Detail Rig Activity']], row_id=idx))
                      for idx, row in UpdatedResult_df.iterrows()],
                     hint="These changes are still in the table: press **Update** again in a few minutes.")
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