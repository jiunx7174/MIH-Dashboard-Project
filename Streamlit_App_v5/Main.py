import sys
# Write print() output to the Docker log line by line instead of in 8 KB blocks,
# so log timestamps match when things happened (same effect as PYTHONUNBUFFERED=1).
try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass
import time
from datetime import datetime, timedelta
import streamlit as st
from PDU_Func import AppLog
# Application log: Logs/app_streamlit.jsonl + Logs/errors_streamlit.jsonl
# (see Tools/LOGGING.md). setup() runs once per process; every script run below
# gets its own run_id, which is also the error code shown to the user.
AppLog.setup("streamlit")
from PDU_Func import Authentification, IO_Data
from Page import ActivityMapping, ActivityOverride, ActivityVisualization
from Page.SubPage import WellData
from Page import Welcome, PageNotFound
import pdu_ui as ui
import streamlit_ext as ste
def init_session():
    if 'AppName' not in st.session_state:
        st.session_state['AppName'] = 'Home'

def changeCompWell():
    list_query_params = [
        'StrtDateRT',
        'StrtTimeRT',
        'EndDateRT',
        'EndTimeRT',
    ]
    for i in list_query_params:
        if i in st.query_params:
            del st.query_params[i]

    list_del = [
        'SectionParamsTable_DataEditor',
        'SectionParamsTable_df',
        'OverrideActivityTable_DataEditor',
        'OverrideActivityTable_df',
        'StrtDateRT',
        'StrtTimeRT',
        'EndDateRT',
        'EndTimeRT',
        # widgets of the Activity mapping / override pages that belong to the old well
        'IsFormSubmit',         # the dates of the new well count after Apply range
        'RangeStart', 'RangeEnd', 'OverrideRangeD0', 'OverrideRangeT0', 'OverrideRangeD1', 'OverrideRangeT1',
        ]
    for i in list_del:
        if i in st.session_state:
            del st.session_state[i]
    if 'SelComp' in st.session_state:
        st.query_params['SelComp'] = st.session_state['SYNC_SelComp']
    if 'SelWell' in st.session_state:
        st.query_params['SelWell'] = st.session_state['SYNC_SelWell']

    

def openWell(company, well, last_update=None):
    """For a click on the Welcome page: select this company and well in the sidebar, and open Activity mapping with
    the last 24 hours of data filled in. The data is read after Apply range."""
    if (st.session_state.get('SelComp'), st.session_state.get('SelWell')) != (company, well):
        st.session_state['SYNC_SelComp'] = st.session_state['SelComp'] = company
        st.session_state['SYNC_SelWell'] = st.session_state['SelWell'] = well
        changeCompWell()
        if last_update:
            end = datetime.fromisoformat(last_update)
            WellData.fillRange(end - timedelta(hours=24), end)
    setPage('Activity Mapping')


def setPage(AppName):
    st.session_state['AppName'] = AppName


def refreshData():
    """Read everything again. Drafts on the Activity override page are kept."""
    WellData.clear()
    Welcome.refresh()
    for key in ('SectionParamsTable_DataEditor', 'SectionParamsTable_df', 'OverrideActivityTable_df'):
        st.session_state.pop(key, None)
    st.session_state['ActSumRefresh'] = True        # Dashboard

init_session()


def _session_hash():
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        return AppLog.hash_id(get_script_run_ctx().session_id)
    except Exception:
        return None


_RUN_T0 = time.time()
AppLog.reset_context(run_id=AppLog.new_id(), session=_session_hash(), page=st.session_state['AppName'])
ui.setup_page("RTDC App v5 (BETA)")

query_params = st.query_params
UserAuthDict = IO_Data.call_or_stop("Verifying the login with DOME", Authentification.getUserID, query_params)
st.session_state['UserAuthDict'] = UserAuthDict
try:
    # who is using the page; the login token (?ID=) and the email are never logged
    AppLog.bind(user_name=UserAuthDict['data'].get('user_name'),
                user_id=UserAuthDict['data'].get('user_id'),
                user_company=UserAuthDict['data'].get('user_company_name'))
except Exception:
    AppLog.bind(user_name="unverified")
if UserAuthDict['verification'] != 'verified':
    # st.stop()
    PageNotFound.App()

MenuContainer = st.sidebar.container(key="pdu_menu")       # the look of the menu is in pdu_ui
SelCompWellContainer = st.sidebar.container()
UserInfoContainer = st.sidebar.container()

AvailComp_DF = IO_Data.call_or_stop("Loading the company list from DOME", IO_Data.getAvailableCompanyDF, UserAuthDict)
SelectWell = None
SelectComp = None
with SelCompWellContainer:
    SelectComp = ste.selectbox("Company", AvailComp_DF['company_name'].tolist(), index=None, key='SelComp', on_change=changeCompWell,
                               icon=":material/apartment:", placeholder="Select a company")
    st.session_state['SelComp'] = st.session_state['SYNC_SelComp']
    if SelectComp != None:
        AvailWell_DF = IO_Data.call_or_stop("Loading the well list from DOME", IO_Data.getAvailableWellDF, SelectComp, UserAuthDict)
        SelectWell = ste.selectbox("Well", AvailWell_DF['well_name'].tolist(), index=None, key='SelWell', on_change=changeCompWell,
                                   icon=":material/oil_barrel:", placeholder="Select a well")
        st.session_state['SelWell'] = st.session_state['SYNC_SelWell']
        if SelectWell == None:
            st.warning("Please select a well")
    else:
        st.warning("Please select a company")
    st.button("Refresh data", icon=":material/refresh:", width="stretch", key="RefreshData", on_click=refreshData,
              disabled=SelectWell is None, help="Read the data from the server again")

with UserInfoContainer:
    User = UserAuthDict['data']
    ui.account(f"{User['user_name']} ({User['user_id']})", User['user_email'], User['user_company_name'])
    st.caption(":orange-badge[BETA v5] Trial version. Data saved here goes to the same database as the main application.")

if SelectWell is None:          # every other page needs a well
    setPage('Home')

with MenuContainer:
    for name, label, icon in (('Home', 'Home', 'home'), ('Activity Mapping', 'Activity mapping', 'view_timeline'),
                              ('Activity Override', 'Activity override', 'edit_note'), ('Dashboard', 'Dashboard', 'monitoring')):
        st.button(label, width='stretch', key=name, icon=f":material/{icon}:", on_click=setPage, args=(name,),
                  disabled=name != 'Home' and SelectWell in (None, '-'),
                  type='primary' if st.session_state['AppName'] == name else 'secondary')

AppDict = {
    'Home': lambda: Welcome.App(openWell),
    'Activity Mapping': ActivityMapping.App,
    'Activity Override': ActivityOverride.App,
    'Dashboard': ActivityVisualization.App,
}
AppLog.bind(page=st.session_state['AppName'], company=SelectComp, well=SelectWell)
_outcome = "stopped"          # st.stop()/st.rerun() end the run without returning
try:
    AppDict[st.session_state['AppName']]()
    _outcome = "ok"
except Exception as e:
    if type(e).__module__.startswith("streamlit"):
        raise
    _outcome = "error"
    _code = AppLog.exception("page_error", e)
    st.error(
        f"An error occurred on the page **{st.session_state['AppName']}**.\n\n"
        f"Detail: `{type(e).__name__}: {str(e)[:300]}`\n\n"
        f"Error code: `{_code}` (mention this code when you report it; the full details are in the server log)."
    )
finally:
    _dur = int((time.time() - _RUN_T0) * 1000)
    AppLog.event("page_run", level="warning" if _dur > 120000 else "info",
                 outcome=_outcome, duration_ms=_dur, slow=_dur > 120000 or None)
