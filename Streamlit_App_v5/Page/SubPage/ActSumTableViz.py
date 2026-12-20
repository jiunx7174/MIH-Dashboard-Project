
import streamlit as st
import pandas as pd
from Page import Override
import pdu_ui as ui

SHOWN = ['StartDateTime', 'EndDateTime', 'Duration', 'Hole_Depth_max', 'Bit_Depth_avg', 'LABEL_SubActivity', 'LABEL_Activity',
         'InSlip_Treshold', 'PIC', 'Section', 'Remarks']

def is_empty_dict(d):
    """
    Checks if a dictionary contains only empty dictionaries or lists.
    """
    if isinstance(d, dict):
        return all(is_empty_dict(v) for v in d.values())
    elif isinstance(d, list):
        return len(d) == 0  # Empty list
    else:
        return False  # Non-empty value

    # Recursively check all values in the dictionary
    return all(is_nested_dict_empty(v) for v in d.values())
@st.fragment
def App(ActivitySummary_DF, WellInfoDict, UserAuthDict, RemarksEdit=True):
    if "PIC" not in ActivitySummary_DF.columns:
        ActivitySummary_DF['PIC'] = ""
    if "Remarks" not in ActivitySummary_DF.columns:
        ActivitySummary_DF['Remarks'] = ""
    ActSumColumnConfig = {
    "Date": st.column_config.DatetimeColumn(
        "Date",
        disabled=True
    ),
    "StartDateTime": st.column_config.DatetimeColumn(
        "Start Datetime",
        disabled=True
    ),
    "EndDateTime": st.column_config.DatetimeColumn(
        "End Datetime",
        disabled=True
    ),
    "Duration": st.column_config.TextColumn(
        "Duration(min)",
        disabled=True
    ),
    "Hole_Depth_max": st.column_config.TextColumn(
        "Hole Depth (Max)",
        disabled=True
    ),
    "Bit_Depth_avg": st.column_config.TextColumn(
        "Bit Depth (Avg)",
        disabled=True
    ),
    "DrillingMeterage": st.column_config.TextColumn(
        "Drilling Meterage (m)",
        disabled=True
    ),
    "RotateDrillingDuration": st.column_config.TextColumn(
        "Rotate Drilling Duration (min)",
        disabled=True
    ),
    "SlideDrillingDuration": st.column_config.TextColumn(
        "Slide Drilling Duration (min)",
        disabled=True
    ),
    "ReamingDuration": st.column_config.TextColumn(
        "Reaming Duration(min)",
        disabled=True
    ),
    "DrillingMeteragePerStand": st.column_config.TextColumn(
        "Total Drilling Meterage per. Stand",
        disabled=True
    ),
    "OnBottomDurationPerStand": st.column_config.TextColumn(
        "Total On-Bottom Duration per. Stand",
        disabled=True
    ),
    "StandDuration": st.column_config.TextColumn(
        "Total Duration per. Stand",
        disabled=True
    ),
    "Stand Group_Pred": st.column_config.TextColumn(
        "Stand Group ID",
        disabled=True
    ),
    "Stand Group_Pred_TRIP": st.column_config.TextColumn(
        "Casing Joint Group ID",
        disabled=True
    ),
    "LABEL_ConnectionActivity": st.column_config.TextColumn(
        "Connection Group ID",
        disabled=True
    ),
    "ConnectionDuration": st.column_config.TextColumn(
        "Connection Duration (min)",
        disabled=True
    ),
    "LABEL_SubActivity": st.column_config.TextColumn(
        "Sub-Activity Group",
        disabled=True
    ),
    "LABEL_Activity": st.column_config.TextColumn(
        "Activity Group",
        disabled=True
    ),
    "InSlip_Treshold": st.column_config.TextColumn(
        "In-Slip Threshold",
        disabled=True
    ),
    "stand_on_bottom": st.column_config.TextColumn(
        "?",
        disabled=True
    ),
    "PIC": st.column_config.TextColumn(
        "PIC",
        disabled=True
    ),
    "Section": st.column_config.TextColumn(
        "Section Size",
        disabled=True
    ),
    "Remarks": st.column_config.TextColumn(
        "Remarks",
        disabled=False
    )
}


    # All columns go to the browser. The user shows or hides them in the menu of the table,
    # without a rerun; SHOWN is what is visible at first.
    Table_DF = ActivitySummary_DF[[c for c in ActSumColumnConfig if c in ActivitySummary_DF.columns]]
    Table_Settings = dict(hide_index=True, width='stretch', column_config=ActSumColumnConfig,
                          column_order=[c for c in SHOWN if c in Table_DF.columns])
    Box = ui.table_with_columns("dashboard")
    if RemarksEdit :
        Box.data_editor(Table_DF, key='RemarksActSumTable_DataEditor', **Table_Settings)
        isRemarksActSumUpdateEmpty = True
        for RemarksActSumKey in ['edited_rows', 'added_rows', 'deleted_rows']:
            if is_empty_dict(st.session_state['RemarksActSumTable_DataEditor']):
            # if st.session_state['RemarksActSumTable'][RemarksActSumKey] != []:
                isRemarksActSumUpdateEmpty = True
            else:
                isRemarksActSumUpdateEmpty = False
        if not isRemarksActSumUpdateEmpty:

            FinalOverrideRemark_df = pd.DataFrame(st.session_state['RemarksActSumTable_DataEditor']['edited_rows']).T.reset_index(names="Idx")

            # edited_rows holds row positions, not index labels: with the Section Filter on
            # they differ. Times come from the full table, as their columns can be hidden.
            EditedRows_df = ActivitySummary_DF.iloc[FinalOverrideRemark_df['Idx'].astype(int).tolist()]
            FinalOverrideRemark_df['StartDateTime'] = EditedRows_df['StartDateTime'].tolist()
            FinalOverrideRemark_df['EndDateTime'] = EditedRows_df['EndDateTime'].tolist()

            # Split the 'datetime' column into 'Date' and 'Time'

            FinalOverrideRemark_df[['StartDate', 'StartTime']] = FinalOverrideRemark_df['StartDateTime'].astype(str).str.split(' ', expand=True)
            FinalOverrideRemark_df[['EndDate', 'EndTime']] = FinalOverrideRemark_df['EndDateTime'].astype(str).str.split(' ', expand=True)

            # Drop the 'datetime' column
            FinalOverrideRemark_df = FinalOverrideRemark_df.drop(columns=['StartDateTime'])
            FinalOverrideRemark_df = FinalOverrideRemark_df.drop(columns=['EndDateTime'])
            

            # st.write(FinalOverrideRemark_df)
            # st.write(FinalOverrideRemark_df)
            if st.button("Update Remarks", type="primary", width='stretch'):

                Override.UpdateRemarksActSumTable(FinalOverrideRemark_df, WellInfoDict,UserAuthDict, 'RemarksActSumTable',)
    else:
        Box.dataframe(Table_DF, **Table_Settings)