import requests
import pandas as pd
import streamlit as st
import numpy as np
import json
import time
import os

from datetime import datetime,timedelta
try:
    from PDU_Func import MemLogger, AppLog, Activity
except Exception:  # PDU_Func not importable as a package
    import MemLogger
    import AppLog
    import Activity
# from stqdm import stqdm

# Detailed per-request / per-chunk prints are off by default. Set the
# environment variable PDU_VERBOSE_LOG=1 in the container to turn them back on.
# Errors, retries and cache problems are always printed.
VERBOSE_LOG = os.environ.get("PDU_VERBOSE_LOG", "0") == "1"


def _vlog(*args):
    if VERBOSE_LOG:
        print(*args)

# Detailed per-request / per-chunk prints are off by default. Set the
# environment variable PDU_VERBOSE_LOG=1 in the container to turn them back on.
# Errors, retries and cache problems are always printed.
VERBOSE_LOG = os.environ.get("PDU_VERBOSE_LOG", "0") == "1"


def _vlog(*args):
    if VERBOSE_LOG:
        print(*args)


# HTTP timeouts in seconds. The connect timeout is short; the read timeout is
# the longest silence tolerated before giving up. Without these, a DOME
# connection that never answers blocks a worker thread forever (Sept-Oct 2026:
# the FastAPI pool filled up with such requests and the API went dead).
# Values chosen from measured durations: light calls p99 ~5 s, ActivitySummary
# full-table fetch p99 ~310 s, one realtime chunk p99 ~290 s.
HTTP_CONNECT_TIMEOUT = 10
HTTP_TIMEOUT_DEFAULT = 60      # get_well, section params, override, insert/update/delete rows
HTTP_TIMEOUT_ACTSUM = 600      # ActivitySummary get_data (whole table since 2000)
HTTP_TIMEOUT_REALTIME = 300    # one 30-minute realtime chunk


def _timeout(read=HTTP_TIMEOUT_DEFAULT):
    return (HTTP_CONNECT_TIMEOUT, read)


def call_or_stop(label, func, *args, **kwargs):
    """Run func(*args, **kwargs) for a Streamlit page. On failure show a clear
    error and stop the script run, instead of an endless spinner or a raw
    traceback. Streamlit's own control-flow exceptions (st.stop, st.rerun) pass
    through untouched."""
    try:
        return func(*args, **kwargs)
    except Exception as e:
        if type(e).__module__.startswith("streamlit"):
            raise
        code = AppLog.exception("step_failed", e, step=label)
        st.error(
            f"**{label}** gagal: server tidak merespons atau mengembalikan error. "
            f"Coba muat ulang halaman dalam beberapa menit.\n\n"
            f"Detail: `{type(e).__name__}: {str(e)[:300]}`\n\n"
            f"Kode error: `{code}` (sebutkan kode ini saat melapor; detail lengkap ada di log server)."
        )
        st.stop()


def getURLAPI_pdu():
    try:
        with open('app_config.json') as json_file:
            return dict(json.load(json_file))['url_pdu_api']
    except :
        return  "http://pdumitradome.id/dome_api/"
def getURLAPI_FastAPI():
    try:
        with open('app_config.json') as json_file:
            return dict(json.load(json_file))['url_pdu_fastapi']
    except :
        return "http://pdumitradome.id:8090/"
    
# for IO trial
# def retry_on_error(max_retries=10, retry_interval=10):
#     def decorator(func):
#         def wrapper(*args, **kwargs):
#             for _ in range(max_retries):
#                 try:
#                     result = func(*args, **kwargs)
#                     return result
#                 except Exception as e:
#                     print(f"Error: {e}. Retrying in {retry_interval} seconds...")
#                     time.sleep(retry_interval)
#             raise Exception(f"Function {func.__name__} still failed after {max_retries} retries.")
#         return wrapper
#     return decorator
def retry_on_error(max_retries=3, retry_interval=5):
    """Retry func on any exception. Callers may override the count per call with
    the keyword argument _max_retries (it is removed before calling func)."""
    def decorator(func):
        def wrapper(*args, **kwargs):

            last_error = None
            max_retries_call = kwargs.pop("_max_retries", max_retries)

            for attempt in range(1, max_retries_call + 1):
                try:
                    return func(*args, **kwargs)

                except Exception as e:
                    last_error = e
                    print(
                        f"[Retry {attempt}/{max_retries_call}] "
                        f"Error: {e}. Retrying in {retry_interval} seconds..."
                    )
                    if attempt < max_retries_call:
                        time.sleep(retry_interval)

            raise Exception(
                f"Function {func.__name__} failed after {max_retries_call} retries.\n"
                f"Last error: {last_error}"
            )

        return wrapper
    return decorator
@retry_on_error()
def DomeRequestGET(API, Data_params, timeout=HTTP_TIMEOUT_DEFAULT):
    _vlog(API)
    _vlog(Data_params)
    response = requests.get(
        API,
        data=Data_params,
        timeout=_timeout(timeout),
    )

    if response.status_code >= 500:
        raise RuntimeError(
            f"Server error {response.status_code} | "
            f"URL: {API} | "
            f"Params: {Data_params} | "
            f"Response: {response.text}"
        )

    if response.status_code >= 400:
        raise RuntimeError(
            f"Client error {response.status_code} | "
            f"URL: {API} | "
            f"Params: {Data_params} | "
            f"Response: {response.text}"
        )

    return response
@retry_on_error()
def DomeRequestPOST(API, Data_params, timeout=HTTP_TIMEOUT_DEFAULT):
    _vlog(API)
    _vlog(Data_params)
    response = requests.post(
        API,
        data=Data_params,
        timeout=_timeout(timeout),
    )

    if response.status_code >= 500:
        raise RuntimeError(
            f"Server error {response.status_code} | "
            f"URL: {API} | "
            f"Payload: {Data_params} | "
            f"Response: {response.text}"
        )

    if response.status_code >= 400:
        raise RuntimeError(
            f"Client error {response.status_code} | "
            f"URL: {API} | "
            f"Payload: {Data_params} | "
            f"Response: {response.text}"
        )

    return response

_TABLE_TYPE_ENDPOINT = {
    "ActivityLogTable":     "ActivitylogRT",
    "ActivitySummaryTable": "ActivitySummaryRT",
    "ActivityLog":          "Activitylog",
    "ActivitySummary":      "ActivitySummary",
}

@retry_on_error()
def DomeCheckTable(wid: int, table_type: str = "ActivityLogTable"):
    url_pdu_api = getURLAPI_pdu()
    endpoint = _TABLE_TYPE_ENDPOINT.get(table_type)
    if endpoint is None:
        raise ValueError(f"Unknown table_type: {table_type}")

    WellAPI = f"{url_pdu_api}rtdc/{endpoint}/cek_table"
    json_queries = {"wid": wid}
    response = requests.post(WellAPI, data=json.dumps(json_queries, indent=4), timeout=_timeout())
    print(f'check {table_type}')
    return dict(response.json())

@retry_on_error()
def DomeCreateTable(wid: int, table_type: str = "ActivityLogTable"):
    url_pdu_api = getURLAPI_pdu()
    endpoint = _TABLE_TYPE_ENDPOINT.get(table_type)
    if endpoint is None:
        raise ValueError(f"Unknown table_type: {table_type}")

    WellAPI = f"{url_pdu_api}rtdc/{endpoint}/create_table"
    json_queries = {"wid": wid}
    response = requests.post(WellAPI, data=json.dumps(json_queries, indent=4), timeout=_timeout())
    print(f'create {table_type}')
    return dict(response.json())


def ensureTable(wid: int, table_type: str):
    """Check if DOME table exists for this wid; create it if not.
    Returns True if the table is ready (existed or successfully created)."""
    try:
        check = DomeCheckTable(wid, table_type)
    except Exception as e:
        print(f"[ensureTable] check failed for {table_type} wid={wid}: {e}")
        return False

    if check.get('table') == 0:
        try:
            DomeCreateTable(wid, table_type)
        except Exception as e:
            print(f"[ensureTable] create failed for {table_type} wid={wid}: {e}")
            return False
    return True


def initiateTable(WellInfoDict):
    wid = WellInfoDict['wid']
    for table_type in ['ActivityLogTable', 'ActivitySummaryTable']:
        if DomeCheckTable(wid, table_type)['table'] == 0:
            DomeCreateTable(wid, table_type)

# @retry_on_error()
def getAvailableCompanyDF(UserAuthDict):
    url_pdu_api = getURLAPI_pdu()
    UserAuthDict = UserAuthDict['data']
    if UserAuthDict["user_cid"]=='1':
        GetCompAPI = f"{url_pdu_api}rtdc/get_company/" 
    else :
        GetCompAPI = f"{url_pdu_api}rtdc/get_company/" + UserAuthDict["user_cid"]
    # st.text(GetCompAPI)
    CompName_JSON = requests.get(GetCompAPI, timeout=_timeout()).json()

    # st.text(CompName_JSON)

    # st.json(CompName_JSON)
    CompDF = pd.json_normalize(CompName_JSON, record_path = 'result')

    return CompDF

# @retry_on_error()
def getAvailableWellDF(SelectComp,UserAuthDict):
    url_pdu_api = getURLAPI_pdu()
    CompDF = getAvailableCompanyDF(UserAuthDict)
    # st.dataframe(CompDF)
    cid = CompDF.loc[CompDF['company_name']==SelectComp, 'cid'].values[0]
    # st.text(cid)
    # print(cid.values[0])
    # st.text(cid)
    GetAvailableWellAPI =  f"{url_pdu_api}rtdc/get_well?cid=" + str(cid)
    AvailableWell_JSON = requests.get(GetAvailableWellAPI, timeout=_timeout()).json()
    # st.json(AvailableWell_JSON)
    AvailableWellDF = pd.json_normalize(AvailableWell_JSON, record_path = 'result')
    # st.dataframe(AvailableWellDF)
    if not AvailableWellDF.empty:


        AvailableWellDF['cid'] = cid
        AvailableWellDF = AvailableWellDF.astype({"cid": int,"wid": int, "well_name": 'string', 'rig_name':'string', 'active_date':'string', 'end_date':'string'})
    else:
        AvailableWellDF =pd.DataFrame.from_dict({"cid":[],"wid": [], "well_name": [], 'active_date': [], 'end_date': [], 'rig_name':[], 'active_date': [], 'end_date': []})
    return AvailableWellDF

def getWellInfoDict(UserAuthDict, SelectComp, SelectWell):

    SelectWellDF = getAvailableWellDF(SelectComp, UserAuthDict)
    match = SelectWellDF.loc[SelectWellDF['well_name'] == SelectWell]
    if match.empty:
        # State mismatch: sidebar still holds a well from the previous company.
        # Stop this run cleanly; Streamlit will rerun once the selectbox resets.
        st.warning(f"Well '{SelectWell}' is not available under company '{SelectComp}'. Please re-select.")
        st.stop()

    Comp_ID = int(match['cid'].values[0])
    Well_ID = int(match['wid'].values[0])
    AppLog.bind(wid=Well_ID, cid=Comp_ID, well=SelectWell, company=SelectComp)
    WellActiveDate = match['active_date'].tolist()[0]
    WellEndDate = match['end_date'].tolist()[0]
    RigName = match['rig_name']

    SelectWellInfoDict = {
        'cid': Comp_ID,
        'wid': Well_ID,
        'WellName': SelectWell,
        'RigName': RigName,
        'ActiveDate': WellActiveDate,
        'EndDate': WellEndDate
    }
    return SelectWellInfoDict
# @retry_on_error()
def getWellInfoDict_byID(cid, wid):
    url_pdu_api = getURLAPI_pdu()
    GetAvailableWellAPI =  f"{url_pdu_api}rtdc/get_well?cid=" + str(cid)
    # print(GetAvailableWellAPI)
    AvailableWell_JSON = requests.get(GetAvailableWellAPI, timeout=_timeout()).json()
    # st.json(AvailableWell_JSON)
    SelectWellDF = pd.json_normalize(AvailableWell_JSON, record_path = 'result')
    _vlog("------------------")
    _vlog(SelectWellDF)
    # print(SelectWellDF.loc[SelectWellDF['wid']==str(wid), 'well_name'])

    WellName = SelectWellDF.loc[SelectWellDF['wid']==str(wid), 'well_name'].tolist()[0]
    AppLog.bind(wid=int(wid), cid=int(cid), well=WellName)
    WellActiveDate = SelectWellDF.loc[SelectWellDF['wid']==str(wid), 'active_date'].tolist()[0]
    WellEndDate = SelectWellDF.loc[SelectWellDF['wid']==str(wid), 'end_date'].tolist()[0]
    RigName = SelectWellDF.loc[SelectWellDF['wid']==str(wid), 'rig_name']

    SelectWellInfoDict = {
        'wid': wid,
        'cid': cid,
        'WellName':WellName,
        'RigName':RigName,
        'ActiveDate':WellActiveDate,
        'EndDate':WellEndDate
    }

    return SelectWellInfoDict
def round_seconds_to_nearest_5_seconds(dt):
    # dt = datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S")
    rounded_seconds = round(dt.second / 5) * 5
    if rounded_seconds >= 60:
        dt += timedelta(minutes=1)
        rounded_seconds = 0
    dt = dt.replace(second=rounded_seconds)
    return dt
def getRigActivity(WellInfoDict, start_date="2000-01-01 00:00:01", end_date="2100-01-01 00:00:01"):
    """
    Retrieves the drilling activity for a specific well within a given time range.

    Parameters:
    - WellInfoDict (dict): A dictionary containing information about the well.
    - start_date (str): The start date of the time range (default: "2000-01-01 00:00:01").
    - end_date (str): The end date of the time range (default: "2100-01-01 00:00:01").

    Returns:
    - dict: A dictionary containing the drilling activity response.

    """
    url_pdu_api = getURLAPI_pdu()
    # getRigActAPI = 'https://pdumitradome.id/dome_api/rtdc/get_drilling_activity'
    getRigActAPI = f'{url_pdu_api}rtdc/drilling-activity'

    getRigActAPI_json = json.dumps(
    {
                    "wid":WellInfoDict['wid'],
                    "start_date":start_date,
                    "end_date":end_date
                    },
    indent = 4
    )
    empty_df = pd.DataFrame(columns=['id', 'DateTime', 'actcode', 'Activity'])
    try:
        response = requests.get(getRigActAPI, data=getRigActAPI_json, timeout=_timeout())
    except Exception as e:
        print(f"[getRigActivity] request failed for wid={WellInfoDict['wid']}: {e}")
        return empty_df

    # DOME kadang return 200 dengan body kosong kalau tidak ada data
    if not response.text.strip():
        print(f"[getRigActivity] empty response for wid={WellInfoDict['wid']}")
        return empty_df
    try:
        payload = dict(response.json())
    except Exception as e:
        print(f"[getRigActivity] non-JSON response for wid={WellInfoDict['wid']}: {e} | body={response.text[:200]}")
        return empty_df

    data = payload.get('data', [])
    if not data:
        return empty_df

    RigActivityDF = pd.DataFrame(data, columns=['id', 'dt', 'actcode', 'activity'])
    RigActivityDF.sort_values(by='dt', inplace=True)
    RigActivityDF.rename(columns={'activity': 'Activity', 'dt': 'DateTime'}, inplace=True)
    RigActivityDF['DateTime'] = pd.to_datetime(RigActivityDF['DateTime'])
    RigActivityDF = RigActivityDF.reset_index(drop=True)
    MemLogger.checkpoint("rig_activity_fetch", wid=WellInfoDict["wid"], df=RigActivityDF)
    print("get Rig Activity")
    return RigActivityDF

def insertRigActivity(WellInfoDict, DateTime_str, ActCode_int):
    url_pdu_api = getURLAPI_pdu()
    insertRigActAPI = f'{url_pdu_api}rtdc/drilling-activity'
    insertRigActAPI_json = json.dumps(
    {
                    "wid":WellInfoDict['wid'],
                    "DateTime":DateTime_str,
                    "ActCode":int(ActCode_int)
                    },
    indent = 4
    )
    print(insertRigActAPI_json)
    print(insertRigActAPI + " Post | " + f"{DateTime_str} - {ActCode_int}")
    response = (
            requests.post(
                insertRigActAPI, data=insertRigActAPI_json, timeout=_timeout()
            )
            )
    print(response)
    # pass
# @retry_on_error()
def updateRigActivity(WellInfoDict, DateTime_str, ActCode_int, row_id):
    url_pdu_api = getURLAPI_pdu()
    # getRigActAPI = 'https://pdumitradome.id/dome_api/rtdc/get_drilling_activity'
    updateRigActAPI = f'{url_pdu_api}rtdc/drilling-activity/{row_id}'
    updateRigActAPI_json = json.dumps(
    {
                    "wid":WellInfoDict['wid'],
                    "ActCode":ActCode_int
                    },
    indent = 4
    )
    print(updateRigActAPI_json)
    print(updateRigActAPI + " PUT | " + f"{DateTime_str} - {ActCode_int}")
    response = (
            requests.put(
                updateRigActAPI, data=updateRigActAPI_json, timeout=_timeout()
            )
            )
    print(response)
def deleteRigActivity(WellInfoDict,  row_id=None):
    url_pdu_api = getURLAPI_pdu()
    # getRigActAPI = 'https://pdumitradome.id/dome_api/rtdc/get_drilling_activity'
    updateRigActAPI = f'{url_pdu_api}rtdc/drilling-activity/{row_id}'
    updateRigActAPI_json = json.dumps(
    {
                    "wid":WellInfoDict['wid']
                    },
    indent = 4
    )
    print(updateRigActAPI_json)
    print(updateRigActAPI + " DELETE | " + f"wid: {WellInfoDict['wid']} - {row_id}")
    response = (
            requests.delete(
                updateRigActAPI, data=updateRigActAPI_json, timeout=_timeout()
            )
            )
    print(response)


@retry_on_error()
def DomeGetRealtimeRange(WellInfoDict):
    url_pdu_api = getURLAPI_pdu()
    wid = WellInfoDict['wid']
    result = dict(requests.get(f"{url_pdu_api}rtdc/get_realtime_interval/{wid}", timeout=_timeout()).json()['result'])

    date_format = '%Y-%m-%d %H:%M:%S'
    AllRealtime_DF = pd.DataFrame.from_dict([{
        'StartDateTime':datetime.strptime(result['Start'], date_format),
        'EndDateTime':datetime.strptime(result['End'], date_format),
        'Y-Axis':'Realtime',
    }]
    )
    return AllRealtime_DF


# The realtime columns the app uses. DOME returns 148 columns, all as text: a
# month for one well took ~2.1 GB and got FastAPI killed at its 2 GB limit.
# 'date' and 'time' are not needed here, interpolateRealtimeData makes them.
REALTIME_NUMERIC_COLUMNS = ["bitdepth", "md", "blockpos", "rop", "hklda", "woba", "torqa", "rpm",
                            "stppress", "mudflowin", "speedup", "speeddown"]
REALTIME_COLUMNS = ["dt"] + REALTIME_NUMERIC_COLUMNS


def slimRealtime(df):
    """Keep only REALTIME_COLUMNS, with the text values as float64 (float32 saves
    nothing overall and changes results slightly)."""
    df = df[REALTIME_COLUMNS].astype({col: 'float64' for col in REALTIME_NUMERIC_COLUMNS})
    df['dt'] = df['dt'].astype('datetime64[ns]')
    return df


def interpolateRealtimeData(realtimeraw, grid_end=None):
    # realtimeraw['dt'] = pd.to_datetime(realtimeraw['dt'], format='%Y-%m-%d %H:%M:%S')
    realtimeraw.loc[:, 'dt'] = pd.to_datetime(realtimeraw['dt'], format='%Y-%m-%d %H:%M:%S')

    # realtimeraw['dt_relative'] = (realtimeraw['dt'] - realtimeraw['dt'].min()).dt.total_seconds()
    realtimeraw.loc[:, 'dt_relative'] = (realtimeraw['dt'] - realtimeraw['dt'].min()).dt.total_seconds()
    # Assuming `realtimeraw['dt']` is a Series of datetime objects
    start_time = realtimeraw['dt'].min()
    end_time = realtimeraw['dt'].max()
    if grid_end is not None:
        end_time = min(end_time, pd.Timestamp(grid_end))

    # Round the start time to the nearest 5 seconds
    rounded_start_time = start_time - timedelta(seconds=start_time.second % 5,
                                                        microseconds=start_time.microsecond)
    finalRealtime = pd.DataFrame({
        'dt': pd.date_range(start=rounded_start_time, end=end_time, freq='5S'),
    })


    # finalRealtime = pd.DataFrame(
    # {
    #     'dt':pd.date_range(start=realtimeraw['dt'].min(), end=realtimeraw['dt'].max(), freq='5S'),
    # }
    # )
    finalRealtime['date'] = finalRealtime['dt'].dt.date
    finalRealtime['time'] = finalRealtime['dt'].dt.time
    finalRealtime['dt_relative'] = (finalRealtime['dt'] - finalRealtime['dt'].min()).dt.total_seconds()
    # column_list = ["dt", "date", "time", "bitdepth", "md", "blockpos", "rop", "hklda", "woba", "torqa", "rpm", "stppress", "mudflowin","speedup", "speeddown"]
    list_cols = ["bitdepth", "md", "blockpos", "rop", "hklda", "woba", "torqa", "rpm", "stppress", "mudflowin", "speedup", "speeddown"]
    realtimeraw[list_cols] = realtimeraw[list_cols].astype(float)

    for cols in list_cols:
        # realtimeraw[cols] = realtimeraw[cols].astype(float)
        finalRealtime[cols] = np.interp(finalRealtime['dt_relative'], realtimeraw['dt_relative'].values, realtimeraw[cols])
    finalRealtime = finalRealtime.drop('dt_relative',axis=1)
    finalRealtime["speedup"] = finalRealtime['speedup'].astype(int)
    finalRealtime["speeddown"] = finalRealtime['speeddown'].astype(int)

    return finalRealtime
def splitDateTime_BU(UserDateRange, hours=0.5):
    startDateTimeStr = UserDateRange['StartDate'] + ' ' + UserDateRange['StartTime']
    endDateTimeStr = UserDateRange['EndDate'] + ' ' + UserDateRange['EndTime']


    startDateTime = pd.Timestamp(startDateTimeStr)
    endDateTime = pd.Timestamp(endDateTimeStr)
    deltaTime = pd.Timedelta(hours=hours)

    date_ranges = pd.date_range(start=startDateTime, end=endDateTime.floor("H"), freq=deltaTime)

    date_list = date_ranges.tolist() + [endDateTime]
    StartDateTimeList,EndDateTimeList = date_list[:-1],date_list[1:]
    return StartDateTimeList,EndDateTimeList
def splitDateTime(UserDateRange, hours=0.5):
    # Concatenate start date and time, and end date and time
    startDateTimeStr = UserDateRange['StartDate'] + ' ' + UserDateRange['StartTime']
    endDateTimeStr = UserDateRange['EndDate'] + ' ' + UserDateRange['EndTime']

    # Convert to Timestamp
    startDateTime = pd.Timestamp(startDateTimeStr)
    endDateTime = pd.Timestamp(endDateTimeStr)

    # Round down the start time to the nearest hour and round up the end time to the next hour
    startDateTimeRounded = startDateTime.floor('H')
    endDateTimeRounded = endDateTime.ceil('H')

    # Define the time interval
    deltaTime = pd.Timedelta(hours=hours)

    # Generate date ranges
    date_ranges = pd.date_range(start=startDateTimeRounded, end=endDateTimeRounded.floor("H"), freq=deltaTime)

    # Add the rounded end time to the date list
    date_list = date_ranges.tolist()
    if endDateTimeRounded not in date_list:
        date_list.append(endDateTimeRounded)

    StartDateTimeList, EndDateTimeList = date_list[:-1], date_list[1:]

    return StartDateTimeList, EndDateTimeList
@retry_on_error(max_retries=2, retry_interval=1)
def DomeGetRealtimeSensorDataChunk(Data_params):
    # UserDateRange = {
    #         "StartDate": UserDateRange['StartDate'].strftime('%Y-%m-%d'),
    #         "StartTime": UserDateRange['StartTime'].strftime('%H:%M:%S'),
    #         "EndDate": UserDateRange['EndDate'].strftime('%Y-%m-%d'),
    #         "EndTime": UserDateRange['EndTime'].strftime('%H:%M:%S'),
    #         }

    # Data_params ={
    #     "wid" : int(WellInfoDict['wid']),
    #     "start" : str(UserDateRange['StartDate']) + " " + str(UserDateRange['StartTime']),
    #     "end" : str(UserDateRange['EndDate']) + " " + str(UserDateRange['EndTime']),
    # }
    # print(Data_params)
    url_pdu_api = getURLAPI_pdu()
    _vlog(f"Request Realtime on :{url_pdu_api}rtdc/get_data")
    _vlog(Data_params)
    column_list = ["dt", "date", "time", "bitdepth", "md", "blockpos", "rop", "hklda", "woba", "torqa", "rpm", "stppress", "mudflowin","speedup", "speeddown"]
    WellData = (
        (
            # requests.get("https://pdumitradome.id/dome_api/rtdc/rtdc/get_data", data=json.dumps(Data_params))
            requests.get(f"{url_pdu_api}rtdc/get_data", data=json.dumps(Data_params), timeout=_timeout(HTTP_TIMEOUT_REALTIME))
        ).text
    )
    WellData = json.loads(WellData)
    # print(WellData)
    _vlog(WellData['status'])
    if WellData['status'] == 404:
        return pd.DataFrame(columns=column_list)
    else:
        return pd.json_normalize(WellData, record_path='result')
    


# @st.cache_data(
#         # ttl=60*60*1.5,
#         persist=True,
#         show_spinner="Downloading Realtime Data...")
def DomeGetRealtimeSensorDataChunk_DiskCache(Data_params):
    print("====================================")
    print("======== Use Streamlit Cache =======")
    print("====================================")
    return DomeGetRealtimeSensorDataChunk(Data_params)
def DomeGetRealtimeSensorDataChunk_ParquetCache(Data_params):
    def validate_and_cleanup_parquet(file_path: str, retries: int = 5, delay: int = 10) -> bool:
        """
        Check if a .parquet file can be read. 
        If not readable after multiple retries, delete the file.
        
        Args:
            file_path (str): Path to the parquet file.
            retries (int): Number of retry attempts before deleting.
            delay (int): Delay in seconds between retries.
        
        Returns:
            bool: True if the file is valid and readable, False if deleted.
        """
        for attempt in range(1, retries + 1):
            try:
                # Try to read just the metadata (faster than full read)
                pd.read_parquet(file_path, engine="pyarrow", columns=[])
                print(f"File {file_path} is valid (attempt {attempt}).")
                return True
            except Exception as e:
                print(f"Attempt {attempt} failed for {file_path}: {e}")
                if attempt < retries:
                    time.sleep(delay)  # wait before retrying
        
        # If all retries failed, delete the file
        try:
            os.remove(file_path)
            print(f"Deleted corrupted file after {retries} attempts: {file_path}")
        except Exception as remove_err:
            print(f"Failed to delete {file_path}: {remove_err}")
        return False
    _vlog(f"[realtime] use parquet cache {Data_params['start']} - {Data_params['end']}")
    wid = Data_params['wid']
    dir_path = f"Data/RealtimeCache/wid_{wid}"
    StartDateTimeStr = Data_params['start'].replace(' ', '-').replace(':', '')
    EndDateTimeStr = Data_params['end'].replace(' ', '-').replace(':', '')

    ParquetCacheFilepath = dir_path + f"/{Data_params['wid']}_{StartDateTimeStr}_{EndDateTimeStr}.parquet"

    if not os.path.exists(dir_path):
        os.makedirs(dir_path)
    if os.path.isfile(ParquetCacheFilepath):
        # print(f"Read from Parquet Cache: {ParquetCacheFilepath}")
        try:
            # The file keeps every column; only the ones in use are loaded.
            OutputRealtime =  pd.read_parquet(ParquetCacheFilepath, columns=REALTIME_COLUMNS)
            return OutputRealtime
        except:
            validate_and_cleanup_parquet(ParquetCacheFilepath)
            OutputRealtime = DomeGetRealtimeSensorDataChunk(Data_params)
            
            if OutputRealtime.empty:
                return OutputRealtime
            OutputRealtime['dt'] = OutputRealtime['dt'].astype('datetime64[ns]')
            if OutputRealtime['dt'].max() >= (datetime.strptime(Data_params['end'], '%Y-%m-%d %H:%M:%S') - timedelta(seconds=20)):

                print(f"[realtime] saved parquet cache {ParquetCacheFilepath}")
                OutputRealtime.to_parquet(ParquetCacheFilepath, compression='gzip')
                return OutputRealtime
            else:
                # OutputRealtime.to_parquet(ParquetCacheFilepath, compression='gzip')
                return OutputRealtime
            
    else:
        OutputRealtime = DomeGetRealtimeSensorDataChunk(Data_params)
        
        if OutputRealtime.empty:
            return OutputRealtime
        OutputRealtime['dt'] = OutputRealtime['dt'].astype('datetime64[ns]')
        if OutputRealtime['dt'].max() >= (datetime.strptime(Data_params['end'], '%Y-%m-%d %H:%M:%S') - timedelta(seconds=20)):

            print(f"[realtime] saved parquet cache {ParquetCacheFilepath}")
            OutputRealtime.to_parquet(ParquetCacheFilepath, compression='gzip')
            return OutputRealtime
        else:
            # OutputRealtime.to_parquet(ParquetCacheFilepath, compression='gzip')
            return OutputRealtime



    # OutputRealtime[OutputRealtime['date'].astype(str) == date].to_parquet(ParquetCacheFilepath, compression='gzip')



    # return DomeGetRealtimeSensorDataChunk(Data_params)
# @st.cache_data(
#         ttl=60*60*1.5,
#         # persist=True,
#         show_spinner="Downloading Realtime Data...")
def DomeGetRealtimeSensorDataChunk_SessionCache(Data_params):
    print("====================================")
    print("======== Use Streamlit Cache =======")
    print("====================================")
    return DomeGetRealtimeSensorDataChunk(Data_params)

    # Realtime_DF['dt'] = Realtime_DF['dt'].astype('datetime64[ns]')
    # start = datetime.strptime(Data_params['start'], '%Y-%m-%d %H:%M:%S')
    # end = datetime.strptime(Data_params['end'], '%Y-%m-%d %H:%M:%S')
    # mask = (Realtime_DF['dt'] > start) & (Realtime_DF['dt'] <= end)
    # filtered_DF = Realtime_DF[mask]
    # return filtered_DF[column_list]
def ShowProgress(container, i, total):

    # ProgressContainer = container.empty()
    # if i ==0:
    #     container.progress(0.0,)
    _vlog(f"{i} - {total} - {np.round((i+1)/total,2)}")
    # print(np.round(i+1/total,2))
    if i > 0 and i < total:
        container.progress(np.round((i+1)/total,2), text=f"Download Realtime Sensor Data, {np.round((i+1)/total*100,0)} % Complete")
    elif i == total:
        container.progress(1.0)
        # container.empty()
        # container.progress(i/total)

# A hole in the realtime data this long means the dataset is missing on the server.
# Shorter ones are normal and are interpolated.
SENSOR_GAP_MINUTES = 30

def findSensorGaps(sample_times, start, end):
    """Parts of start - end without realtime data, as (from, to, is_edge). is_edge: before
    the first or after the last sample, where nothing can be interpolated."""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if len(sample_times) == 0:
        return [(start, end, True)]
    t = pd.Series(pd.to_datetime(sample_times)).sort_values().reset_index(drop=True)
    gaps = []
    if t.iloc[0] - start > pd.Timedelta(minutes=1):
        gaps.append((start, t.iloc[0], True))
    for i in t.index[t.diff() >= pd.Timedelta(minutes=SENSOR_GAP_MINUTES)]:
        gaps.append((t[i - 1], t[i], False))
    if end - t.iloc[-1] > pd.Timedelta(minutes=1):
        gaps.append((t.iloc[-1], end, True))
    return gaps

def DomeGetRealtimeSensorData(WellInfoDict, UserDateRange, hours=0.5, show_progress=True,runOnStreamlit=True, _container=None, return_gaps=False):
    """return_gaps: return (data, findSensorGaps) instead of only the data, and
    (None, gaps) instead of stopping the page when there is no data at all."""
    _t0 = time.time()
    _vlog(WellInfoDict)
    active_start_date = datetime.strptime(WellInfoDict['ActiveDate'], '%Y-%m-%d').date()
    active_end_date = datetime.strptime(WellInfoDict['EndDate'], '%Y-%m-%d').date()
    # .time(): the caller reuses this dict for the delete query; a full datetime
    # here made the query "2026-10-15 1900-01-01 00:00:00", so nothing was deleted.
    if active_start_date > UserDateRange['StartDate']:
        UserDateRange['StartDate'] = active_start_date
        UserDateRange['StartTime'] = datetime.strptime("00:00:00", '%H:%M:%S').time()
    if active_end_date < UserDateRange['EndDate']:
        UserDateRange['EndDate'] = active_end_date
        UserDateRange['EndTime'] = datetime.strptime("23:59:55", '%H:%M:%S').time()

    UserDateRange = {
            "StartDate": UserDateRange['StartDate'].strftime('%Y-%m-%d'),
            "StartTime": UserDateRange['StartTime'].strftime('%H:%M:%S'),
            "EndDate": UserDateRange['EndDate'].strftime('%Y-%m-%d'),
            "EndTime": UserDateRange['EndTime'].strftime('%H:%M:%S'),
            }
    # active_date_dict = {
    #     "start_date": WellInfoDict['active_date'],
    #     "end_date": WellInfoDict['end_date'],
    # }
    StartDateTimeList,EndDateTimeList = splitDateTime(UserDateRange, hours=hours)

    Realtime_List = []
    time_elapsed = []
    i = 0
    StartEndList=list(zip(StartDateTimeList,EndDateTimeList))
    # ProgressContainer = st.empty()
    # my_bar = ProgressContainer.progress(0.0,)
    # max_retries=10
    # retry_delay = 5
    if show_progress:
        # container.empty()
        my_bar = _container.progress(0.0,)
    if runOnStreamlit:
        ProgressStatus = st.progress(0., text=" Download Realtime Sensor Data, 0 % Complete")

    for ii in range(len((StartEndList))):
        _vlog(f" Download Realtime Sensor Data, {np.round(ii/len(StartEndList),2)*100} % Complete")
        _vlog(StartEndList[ii])
        # my_bar.progress(np.round(ii/len(StartEndList),2), text=f" Download Realtime Sensor Data, {np.round(ii/len(StartEndList),2)*100} % Complete")
        StartDateTime,EndDateTime = StartEndList[ii]
        # loopStartTime = time.time()
        Data_params ={
            "wid" : int(WellInfoDict['wid']),
            "start" : str(StartDateTime),
            "end" : str(EndDateTime),
        }

        
        current_time = datetime.now()
        # Define the 3-hour range before the current time
        hours_before = current_time - timedelta(hours=2)

        # Check if the range matches 3 hours before the current time
        
        if EndDateTime >= hours_before:
            IsStillUpdate = True
        else:
            IsStillUpdate = False
        # print(IsStillUpdate)

        # if runOnStreamlit and IsStillUpdate:
        #     ProgressStatus.progress(np.round(ii/len(StartEndList),2),  text=f" Download Realtime Sensor Data, {np.round(ii/len(StartEndList),2)*100} % Complete")
        #     if IsStillUpdate:
        #         Realtime_DF_temp = DomeGetRealtimeSensorDataChunk_SessionCache(Data_params)
        #     else:
        #         Realtime_DF_temp = DomeGetRealtimeSensorDataChunk_DiskCache(Data_params)

        # else:
        #     Realtime_DF_temp = DomeGetRealtimeSensorDataChunk(Data_params)
        
        if IsStillUpdate and ((EndDateTime - StartDateTime) != timedelta(hours=hours)):
            Realtime_DF_temp = DomeGetRealtimeSensorDataChunk(Data_params)
        else:
            Realtime_DF_temp = DomeGetRealtimeSensorDataChunk_ParquetCache(Data_params)
        if runOnStreamlit :
            ProgressStatus.progress(np.round(ii/len(StartEndList),2),  text=f" Download Realtime Sensor Data, {np.round(ii/len(StartEndList),2)*100} % Complete")

        # else:
        #     Realtime_DF_temp = DomeGetRealtimeSensorDataChunk(Data_params)
        # Realtime_DF_temp = DomeGetRealtimeSensorDataChunk(Data_params)
        # print(Realtime_DF_temp)
        if not Realtime_DF_temp.empty:
            # st.warning(f"No data found for {StartDateTime} - {EndDateTime}")
            # st.stop()
            # Only drops the unused columns and turns text into numbers. The download
            # was always in 30-min files; they are joined below and the prediction
            # runs once on the whole range, never per file.
            Realtime_List.append(slimRealtime(Realtime_DF_temp))

        # loopEndTime = time.time()
        i=i+1
        # time_elapsed.append(loopEndTime-loopStartTime)
        if show_progress:
            ShowProgress(my_bar, ii, (len((StartEndList))))
    if show_progress:
        _container.empty()
    if Realtime_List == []:
        if return_gaps:
            return None, findSensorGaps([], f"{UserDateRange['StartDate']} {UserDateRange['StartTime']}",
                                        f"{UserDateRange['EndDate']} {UserDateRange['EndTime']}")
        st.warning(f"No data found for {UserDateRange['StartDate']} {UserDateRange['StartTime']} - {UserDateRange['EndDate']} {UserDateRange['EndTime']}")
        st.stop()
        # return pd.DataFrame(columns=column_list)
    Realtime_DF = pd.concat(Realtime_List, axis=0, ignore_index=True)
    n_chunks_with_data = len(Realtime_List)
    del Realtime_List, Realtime_DF_temp     # free the chunks before the next steps
    MemLogger.checkpoint("realtime_concat", wid=WellInfoDict["wid"], chunks=n_chunks_with_data,
                         range=f"{UserDateRange['StartDate']} {UserDateRange['StartTime']} - {UserDateRange['EndDate']} {UserDateRange['EndTime']}",
                         df=Realtime_DF)

    start = str(UserDateRange['StartDate']) + " " + str(UserDateRange['StartTime'])
    end = str(UserDateRange['EndDate']) + " " + str(UserDateRange['EndTime'])
    # >= : the range starts at a stored row's first sample. With > every 15-min sync
    # of a long activity dropped one more sample from its start (WK-05, 30 Nov 2026:
    # RIG REPAIR of 30 h lost its first 6 minutes).
    mask = (Realtime_DF['dt'] >= start) & (Realtime_DF['dt'] <= end)
    # The sensor time rarely falls exactly on the 5-second grid, so the grid stopped
    # one step before `end` and every Recalculate lost the last 5 seconds. Keep the
    # sensor rows just after `end` for the interpolation; the result still stops at `end`.
    if mask.any():
        mask = (Realtime_DF['dt'] >= start) & (Realtime_DF['dt'] <= str(pd.Timestamp(end) + pd.Timedelta(seconds=10)))
    filtered_DF = Realtime_DF[mask]
    del Realtime_DF
    # print( np.mean(time_elapsed))
    # my_bar.progress(1.0)
    # ProgressContainer.empty()
    if runOnStreamlit:
        ProgressStatus.progress(1.,  text="Download Realtime Sensor Data Complete")
        ProgressStatus.empty()
    # return filtered_DF
    MemLogger.checkpoint("realtime_filtered", wid=WellInfoDict["wid"], df=filtered_DF)
    if return_gaps:
        Gaps = findSensorGaps(filtered_DF['dt'], start, end)
        if filtered_DF.empty:
            return None, Gaps
    Result_DF = interpolateRealtimeData(filtered_DF, grid_end=end)
    print(f"[realtime] wid={WellInfoDict['wid']} {start} -> {end} chunks={len(StartEndList)} "
          f"with_data={n_chunks_with_data} rows={len(Result_DF)} in {time.time() - _t0:.1f}s")
    return (Result_DF, Gaps) if return_gaps else Result_DF


# Activity Log
def DomeGetActivityLogData(WellInfoDict, start_date="2000-01-01 00:00:01", end_date="2100-01-01 00:00:01"):
    url_pdu_api = getURLAPI_pdu()
    ActivityLogColumnRenameDict = {
                            'id': 'id',
                            'dt': 'DateTime',
                            'date': 'Date',
                            'time': 'Time',
                            'activity': 'Activity',
                            'in_slip_threshold': 'In-Slip Threshold', 
                            'remarks': 'Remarks',
                            'pic': 'PIC',
                            'section': 'Section Size'
                            }
    
    # ActivityLogColumns = ['id', 'dt', 'date', 'time', 'activity', 'in_slip_threshold', 'remarks', 'pic', 'section']
    ensureTable(WellInfoDict['wid'], 'ActivityLog')
    TableAPI = f"{url_pdu_api}rtdc/Activitylog/get_data"

    json_queries = json.dumps(
        {
        "wid": WellInfoDict['wid'],
        "start" : start_date,
        "end" : end_date,
        },
        indent = 4
    )
    try:
        response = DomeRequestGET(TableAPI, json_queries)
        result = dict(response.json()).get('result', [])
    except Exception as e:
        print(f"[DomeGetActivityLogData] get_data failed for wid={WellInfoDict['wid']}: {e}")
        result = []

    if result == []:
        ActivityLog_DF = pd.DataFrame(columns=list(ActivityLogColumnRenameDict.keys()))
    else:
        ActivityLog_DF = pd.DataFrame(result)
        ActivityLog_DF = ActivityLog_DF.sort_values(by='dt')

    ActivityLog_DF.rename(columns = ActivityLogColumnRenameDict, inplace = True)
    ActivityLog_DF['DateTime'] = pd.to_datetime(ActivityLog_DF['DateTime'], errors='coerce')
    ActivityLog_DF.reset_index(inplace=True)
    # ActivityLog_DF = ActivityLog_DF.set_index('id')
    return ActivityLog_DF

def DomeInsertActivityLogData(WellInfoDict, ActLogDF):
    url_pdu_api = getURLAPI_pdu()
    ActivityLogColumnRenameDict = {
        'id': 'id',
        'DateTime': 'dt',
        'Date': 'date',
        'Time': 'time',
        'Activity': 'activity',
        'In-Slip Threshold': 'in_slip_threshold',
        'Remarks': 'remarks',
        'PIC': 'pic',
        'Section Size': 'section'
    }
    ActLogDF = ActLogDF.copy()
    

    ActLogDF['wid'] = WellInfoDict['wid']
    keys_list = ["wid", "dt", "date", "time", "activity",
                        "in_slip_threshold", "remarks", "pic", "section"]
    ActLogDF = ActLogDF.rename(columns=ActivityLogColumnRenameDict)
    # st.write(ActLogDF)
    # st.stop()
    ActLogDF = ActLogDF[keys_list]
    # Convert to datetime format before formatting, if necessary
    if ActLogDF['dt'].dtype != 'datetime64[ns]':
        ActLogDF['dt'] = pd.to_datetime(ActLogDF['dt'], errors='coerce')
    ActLogDF['dt'] = ActLogDF['dt'].dt.strftime('%Y-%m-%d %H:%M:%S')

    ActLogDF['date'] = ActLogDF['date'].astype(str)
    ActLogDF['time'] = ActLogDF['time'].astype(str)

    ActLogDF['activity'] = ActLogDF['activity'].astype(str)
    ActLogDF['in_slip_threshold'] = ActLogDF['in_slip_threshold'].astype(str)
    ActLogDF['remarks'] = ActLogDF['remarks'].astype(str)
    ActLogDF['pic'] = ActLogDF['pic'].astype(str)
    ActLogDF['section'] = ActLogDF['section'].astype(str)
    ActLogDF['wid'] = ActLogDF['wid'].astype(int)

    
    AddRowAPI = f"{url_pdu_api}rtdc/Activitylog/create"

    for index, row in ActLogDF.iterrows():



        json_queries = json.dumps(
            row.to_dict(),
            indent = 4
        )

        response = DomeRequestPOST(AddRowAPI, json_queries)
        st.toast(dict(response.json())['message'])
        # st.stop()
    # return dict(response.json())

def DomeUpdateActivityLogData(WellInfoDict, ActLogDF):
    """Update existing Activity Log rows. ActLogDF must contain the 'id' column
    of the rows to update (plus any fields to change)."""
    url_pdu_api = getURLAPI_pdu()
    ActivityLogColumnRenameDict = {
        'id': 'id',
        'DateTime': 'dt',
        'Date': 'date',
        'Time': 'time',
        'Activity': 'activity',
        'In-Slip Threshold': 'in_slip_threshold',
        'Remarks': 'remarks',
        'PIC': 'pic',
        'Section Size': 'section'
    }
    ActLogDF = ActLogDF.copy()
    ActLogDF['wid'] = WellInfoDict['wid']
    ActLogDF = ActLogDF.rename(columns=ActivityLogColumnRenameDict)

    keys_list = ["id", "wid", "dt", "date", "time", "activity",
                 "in_slip_threshold", "remarks", "pic", "section"]
    ActLogDF = ActLogDF[[c for c in keys_list if c in ActLogDF.columns]]

    if 'dt' in ActLogDF.columns:
        if ActLogDF['dt'].dtype != 'datetime64[ns]':
            ActLogDF['dt'] = pd.to_datetime(ActLogDF['dt'], errors='coerce')
        ActLogDF['dt'] = ActLogDF['dt'].dt.strftime('%Y-%m-%d %H:%M:%S')

    for col in ['date', 'time', 'activity', 'in_slip_threshold',
                'remarks', 'pic', 'section']:
        if col in ActLogDF.columns:
            ActLogDF[col] = ActLogDF[col].astype(str)
    ActLogDF['wid'] = ActLogDF['wid'].astype(int)

    UpdateRowAPI = f"{url_pdu_api}rtdc/Activitylog/update"
    for _, row in ActLogDF.iterrows():
        json_queries = json.dumps(row.to_dict(), indent=4)
        response = DomeRequestPOST(UpdateRowAPI, json_queries)
        try:
            st.toast(dict(response.json()).get('message', 'updated'))
        except Exception:
            pass

def DomeDeleteActivityLogData(WellInfoDict, row_id):
    url_pdu_api = getURLAPI_pdu()
    DeleteRowAPI = f"{url_pdu_api}rtdc/Activitylog/delete"
    error_msg = ""
    dict_row = {
        "wid": WellInfoDict['wid'],
        "id": row_id,
    }
    if error_msg == "":
        json_queries = json.dumps(
            dict_row,
            indent = 4
        )
        response = (
            DomeRequestPOST(DeleteRowAPI, json_queries)
        )
        
        return dict(response.json())


# Activity Summary
def DomeGetActivitySummaryData(WellInfoDict, UserDateRange, retries=3, raise_on_error=False):
    """Fetch Activity Summary rows for the range. On a DOME failure returns an
    empty frame (sync pipeline behaviour) unless raise_on_error=True, which the
    Streamlit pages use so the user sees an error instead of 'no data'."""
    url_pdu_api = getURLAPI_pdu()
    ensureTable(int(WellInfoDict['wid']), 'ActivitySummary')
    TableAPI = f"{url_pdu_api}rtdc/ActivitySummary/get_data"
    # print(wid)
    json_queries = json.dumps(
        {"wid" : int(WellInfoDict['wid']),
            "start" : str(UserDateRange['StartDate']) + " " + str(UserDateRange['StartTime']),
            "end" : str(UserDateRange['EndDate']) + " " + str(UserDateRange['EndTime']),
        },
        indent = 4
    )

    empty_cols = list(ActivitySummaryColumnRenameDict()['ColumnName'].values())
    try:
        response = DomeRequestGET(TableAPI, json_queries, timeout=HTTP_TIMEOUT_ACTSUM, _max_retries=retries)
        result = dict(response.json()).get('result', [])
    except Exception as e:
        print(f"[DomeGetActivitySummaryData] get_data failed for wid={WellInfoDict['wid']}: {e}")
        if raise_on_error:
            raise
        return pd.DataFrame(columns=empty_cols)

    ActivitySummary_DF = pd.DataFrame(result)
    ActivitySummary_DF.rename(columns = ActivitySummaryColumnRenameDict()['ColumnName'], inplace = True)
    MemLogger.checkpoint("actsum_fetch", wid=WellInfoDict["wid"],
                         start=f"{UserDateRange['StartDate']} {UserDateRange['StartTime']}",
                         end=f"{UserDateRange['EndDate']} {UserDateRange['EndTime']}", df=ActivitySummary_DF)

    if ActivitySummary_DF.empty:
        return pd.DataFrame(columns=empty_cols)
    else:
        return ActivitySummary_DF
def DomeGetActivitySummaryByStart(WellInfoDict, UserDateRange, **kwargs):
    """Activity Summary rows that START inside the range, for display.

    DOME get_data returns only rows that also END inside it: with the range ending
    at 04:55, a Connection of 04:51 - 05:04 was missing and its stand was shown
    without connection time. That last row is now included completely. Do not use
    it for a sync or recalculation: those delete and rebuild whole rows and use
    expandRangeToStoredRows. A last row ending more than 3 days later is not found."""
    ActSum_df = DomeGetActivitySummaryData(WellInfoDict, UserDateRange, **kwargs)
    end = datetime.combine(UserDateRange['EndDate'], UserDateRange['EndTime'])
    after = datetime.combine(UserDateRange['StartDate'], UserDateRange['StartTime'])
    if not ActSum_df.empty:
        after = pd.to_datetime(ActSum_df['StartDateTime']).max().to_pydatetime() + timedelta(seconds=1)
    # Fetch only what follows the last row. Most rows are short, so start small:
    # asking for 3 days at once made the page about 8 s slower.
    for hours in (2, 12, 72):
        q_end = end + timedelta(hours=hours)
        Next_df = DomeGetActivitySummaryData(WellInfoDict, {
            "StartDate": after.date(), "StartTime": after.time(),
            "EndDate": q_end.date(), "EndTime": q_end.time(),
        }, **kwargs)
        if not Next_df.empty:
            Next_df = Next_df[pd.to_datetime(Next_df['StartDateTime']) < end]
            break
    if Next_df.empty:
        return ActSum_df
    if ActSum_df.empty:
        return Next_df.reset_index(drop=True)
    return pd.concat([ActSum_df, Next_df], ignore_index=True)
# def DomeInsertActivitySummaryData():
#     # TODO create API for Activity Summary upload
#     pass
def expandRangeToStoredRows(WellInfoDict, UserDateRange, lookback_days=3, max_iter=5):
    """Widen a recalculation window so it covers every stored Activity Summary row
    that crosses its edges.

    DOME ActivitySummary/get_data returns only rows that lie fully inside the
    queried range. The delete step of a sync or recalculation therefore never
    sees a stored row that starts before the window (or ends after it): that row
    survives and the new rows are inserted inside it, which double counts the
    time (e.g. AKP-004, RUN CASING/Moving 2026-11-09 23:38 -> 11-11 16:09).
    Moving the window start back to that row's start (and the end forward to a
    row's end) lets the delete remove it and the recalculation rebuild it.

    Rows longer than lookback_days are not found. Raises if DOME does not answer,
    so the caller stops before deleting or inserting anything."""
    start = datetime.combine(UserDateRange['StartDate'], UserDateRange['StartTime'])
    end = datetime.combine(UserDateRange['EndDate'], UserDateRange['EndTime'])
    orig_start, orig_end = start, end
    for _ in range(max_iter):
        q_start = start - timedelta(days=lookback_days)
        q_end = end + timedelta(days=lookback_days)
        ActSum_df = DomeGetActivitySummaryData(WellInfoDict, {
            "StartDate": q_start.date(), "StartTime": q_start.time(),
            "EndDate": q_end.date(), "EndTime": q_end.time(),
        }, raise_on_error=True)
        if ActSum_df.empty:
            break
        s = pd.to_datetime(ActSum_df['StartDateTime'])
        e = pd.to_datetime(ActSum_df['EndDateTime'])
        cross_start = s[(s < start) & (e >= start)]
        cross_end = e[(s <= end) & (e > end)]
        new_start = min(start, cross_start.min().to_pydatetime()) if not cross_start.empty else start
        new_end = max(end, cross_end.max().to_pydatetime()) if not cross_end.empty else end
        if new_start == start and new_end == end:
            break
        start, end = new_start, new_end
    if (start, end) != (orig_start, orig_end):
        print(f"[ActivitySummary] wid={WellInfoDict['wid']} window widened to cover stored rows: "
              f"{orig_start} -> {start}, {orig_end} -> {end}")
    return {
        "StartDate": start.date(), "StartTime": start.time(),
        "EndDate": end.date(), "EndTime": end.time(),
    }

def getStandContext(WellInfoDict, UserDateRange, lookback_hours=48):
    """Stored Activity Summary rows from the last Connection (or DRILL OUT CEMENT)
    before the window start up to the window start, for Activity.getStandLabel(context_df=...).

    getStandLabel groups a stand between two Connection rows. A sync or
    recalculation window starts right after a Connection (or inside a stand), so
    without these rows the first stand of the window has no left Connection and
    stays ungrouped. The sync then deletes its old label, and the next sync
    restarts further back (AKP-004: 5 Nov 22:03 -> 6 Nov 05:48 and 17 Oct 22:23,
    empty Stand Group ID). The rows are context only: they are not re-inserted.

    Returns an empty DataFrame if DOME does not answer or no Connection is found,
    which gives the old behaviour."""
    start = datetime.combine(UserDateRange['StartDate'], UserDateRange['StartTime'])
    q_start = start - timedelta(hours=lookback_hours)
    try:
        ActSum_df = DomeGetActivitySummaryData(WellInfoDict, {
            "StartDate": q_start.date(), "StartTime": q_start.time(),
            "EndDate": start.date(), "EndTime": start.time(),
        })
    except Exception as e:
        print(f"[getStandContext] wid={WellInfoDict['wid']} read failed: {e}")
        return pd.DataFrame()
    if ActSum_df is None or ActSum_df.empty:
        return pd.DataFrame()
    ActSum_df = ActSum_df.copy()
    ActSum_df['StartDateTime'] = pd.to_datetime(ActSum_df['StartDateTime'])
    ActSum_df['EndDateTime'] = pd.to_datetime(ActSum_df['EndDateTime'])
    ActSum_df = ActSum_df[ActSum_df['StartDateTime'] < start].sort_values('StartDateTime').reset_index(drop=True)
    # DRILL OUT CEMENT is a left boundary too: the first stand after it starts there.
    conn = ActSum_df.index[(ActSum_df['LABEL_SubActivity'] == 'Connection')
                           | ActSum_df['LABEL_Activity'].isin(Activity.getNoStandActivityList())]
    if len(conn) == 0:
        return pd.DataFrame()
    return ActSum_df.loc[conn[-1]:].reset_index(drop=True)

def DomeDeleteActivitySummaryData(DateTimeRangeList, WellInfoDict, runOnStreamlit=False):
    url_pdu_api = getURLAPI_pdu()
    TableAPI = f"{url_pdu_api}rtdc/ActivitySummary/delete"
    if isinstance(DateTimeRangeList, dict):
        # raise_on_error: if DOME fails to answer, stop here. Before, a failed read
        # returned an empty frame, nothing was deleted, and the caller still
        # inserted the new rows on top of the old ones (duplicates / overlaps).
        ActSum_df = DomeGetActivitySummaryData(WellInfoDict, DateTimeRangeList, raise_on_error=True)
        DeleteList = ActSum_df['StartDateTime'].astype('str').tolist() if not ActSum_df.empty else []
        if not DeleteList:
            print(f"No data to delete | {DateTimeRangeList}")
    else:
        DeleteList = DateTimeRangeList
    if runOnStreamlit:
        ProgressStatusDelete = st.progress(0., text=f"Delete Activity Summary Data, 0 % Complete")
        i = 0

    MemLogger.checkpoint("actsum_delete_start", wid=WellInfoDict["wid"], n_rows=len(DeleteList) if "DeleteList" in locals() else -1)
    _t0 = time.time()
    n_ok = 0
    n_fail = 0
    for ID_or_timestart in DeleteList:
        if runOnStreamlit:
            i = i+1
            ProgressStatusDelete.progress(np.round(i/len(DeleteList),2), text=f"Delete Activity Summary Data, {ID_or_timestart} - {np.round(i/len(DeleteList),2)*100} % Complete", )
        response = (
            requests.post(
                TableAPI, timeout=_timeout(),
                data=json.dumps(
                                {
                                    "wid": WellInfoDict['wid'],
                                    "time_start":ID_or_timestart
                                },
                                indent = 4
                            ) 
                )
        )
        if response.ok:
            n_ok += 1
            _vlog(f"{ID_or_timestart} - {response.text}")
        else:
            n_fail += 1
            print(f"[ActivitySummary] delete failed wid={WellInfoDict['wid']} time_start={ID_or_timestart} "
                  f"status={response.status_code} body={response.text[:200]}")
    print(f"[ActivitySummary] deleted {n_ok} rows wid={WellInfoDict['wid']} failed={n_fail} in {time.time() - _t0:.1f}s")

    if runOnStreamlit:
        ProgressStatusDelete.progress(1., text=f"Delete Activity Summary Data Complete")
        ProgressStatusDelete.empty()
    #     # DateTimeRangeList = [DateTimeRangeList]
    # # TODO create API for Activity Summary delete
    # # Delete by range
    # # Delete by list of DateTime
    # pass

def ActivitySummaryColumnRenameDict():
    out= {
        "ColumnName":{"wid":"wid",
                            "date":"Date",
                            "time_start":"StartDateTime",
                            "time_end":"EndDateTime",
                            "duration_minutes":"Duration",
                            "hole_depth":"Hole_Depth_max",
                            "bit_depth":"Bit_Depth_avg",
                            "meterage_drilling":"DrillingMeterage",
                            "rotate_drilling_time":"RotateDrillingDuration",
                            "slide_drilling_time":"SlideDrillingDuration",
                            "reaming_time":"ReamingDuration",
                            "connection_time":"ConnectionDuration",
                            "on_bottom_hours":"OnBottomDurationPerStand",
                            "stand_duration":"StandDuration",
                            "label_subactivity":"LABEL_SubActivity",
                            "label_activity":"LABEL_Activity",
                            "stand_meterage_drilling":"DrillingMeteragePerStand",
                            "stand_durationx":"InSlip_Treshold",
                            # "stand_on_bottom":"OnBottomDurationPerStand",
                            "connection_activity":"LABEL_ConnectionActivity",
                            "pic":"PIC",
                            "section":"Section",
                            "remark":"Remarks",
                            "stand_group":"Stand Group_Pred",
                            },
        "DataTypeDict":{
                    "wid": 'int',
                    "Date": "datetime64[ns]",
                    "StartDateTime": "datetime64[ns]",
                    "EndDateTime": "datetime64[ns]",
                    "Duration": "float",
                    "Hole_Depth_max": "float",
                    "Bit_Depth_avg": "float",
                    "DrillingMeterage": "float",
                    "RotateDrillingDuration": "float",
                    "SlideDrillingDuration": "float",
                    "ReamingDuration": "float",
                    "ConnectionDuration": "float",
                    "OnBottomDurationPerStand": "float",
                    "StandDuration": "float",
                    "LABEL_SubActivity": "string",
                    "LABEL_Activity": "string",
                    "DrillingMeteragePerStand": "float",
                    "InSlip_Treshold": "float",
                    "PIC": "string",
                    "Section": "string",
                    "Remarks": "string",
                    "Stand Group_Pred": "string",
                    "LABEL_ConnectionActivity":"string",
                    },

    }
    return out
def DomeInsertActivitySummaryData(WellInfoDict, ActSumdf, insert_remark=False, insert_pic=False, runOnStreamlit=False):
    url_pdu_api = getURLAPI_pdu()
    # try:
    # TODO create API for Activity Summary upload
    # st.write(ActSumdf.dtypes)
    ConversionDict = ActivitySummaryColumnRenameDict()
    ActSumdf['wid'] = WellInfoDict['wid']
    if "LABEL_All" in ActSumdf.columns:
        ActSumdf = ActSumdf.drop(['LABEL_All'], axis=1)
    ActSumdf = ActSumdf.rename(
        columns={value: key for key, value in ConversionDict['ColumnName'].items()}
    )
    ActSumdf['stand_on_bottom']=0
    ActSumdf = ActSumdf.astype('string')
    i = 0
    i_end = len(ActSumdf)
    # if progressbar:
    #     ProgressBarContainer = st.session_state['PopUpWindow'].empty()
    #     ProgressBarContainer.progress(0.0)
    keys_list = ['wid', 'date', 'time_start', 'time_end', 'duration_minutes', 'hole_depth', 
                    'bit_depth', 'meterage_drilling', 'rotate_drilling_time', 'slide_drilling_time', 
                    'reaming_time', 'connection_time', 'on_bottom_hours', 'stand_duration', 'label_subactivity', 
                    'label_activity', 'stand_meterage_drilling', 'stand_durationx','connection_activity', 'stand_on_bottom',
                    'section', 'stand_group']
    if insert_remark:
        keys_list.append('remark')
    else:
        keys_list.append('remark')
        ActSumdf['remark'] = ""
    if insert_pic:
        keys_list.append('pic')
    else:
        keys_list.append('pic')
        ActSumdf['pic'] = ""
    # additional_key_list = ['pic', 'remark',] 
    ActSumdf = ActSumdf[keys_list]
    ActSumdf[["pic", "remark"]] = ActSumdf[["pic", "remark"]].fillna("")
    # ActSumdf[additional_key_list] = ""

    if runOnStreamlit:
        ProgressStatusInsert = st.progress(0., text="Upload **Activity Summary** Data, 0 % Complete")

    MemLogger.checkpoint("actsum_insert_start", wid=WellInfoDict["wid"], n_rows=len(ActSumdf))
    _t0 = time.time()
    for idx,row in ActSumdf.iterrows():
        i = i+1
        if runOnStreamlit:
            ProgressStatusInsert.progress(np.round(i/i_end,2), text=f"Upload **New Activity Summary** Data, {np.round(i/i_end,2)*100} % Complete", )
        dict_row = row.to_dict()
        # print(dict_row)
        # IO_Data.DomeInsertData(dict_row, table_type='ActivitySummaryTable')


        AddRowAPI = f"{url_pdu_api}rtdc/ActivitySummary/create"
        json_queries = json.dumps(
                dict_row,
                indent = 4
            )
        
        # st.write(dict_row)
        response = (
            DomeRequestPOST(AddRowAPI, json_queries)
        )
    print(f"[ActivitySummary] inserted {i_end} rows wid={WellInfoDict['wid']} in {time.time() - _t0:.1f}s")
    if runOnStreamlit:
        ProgressStatusInsert.progress(1. , text=f"Upload **New Activity Summary** Data Complete")
        ProgressStatusInsert.empty()
        # st.stop()
        # st.toast(dict(response.json())['message'])


        # if progressbar:
        #     ProgressBarContainer.progress(np.round(i/i_end,2), text=f"Download Realtime Sensor Data, {np.round(i/i_end,2)*100} % Complete")
    
    # if progressbar:
    #     ProgressBarContainer.progress(1)
    #     ProgressBarContainer.success("Upload Success!")
    #     time.sleep(3)
    #     ProgressBarContainer.empty()

# Written in Remarks of the rows a recalculation had to leave as they are.
NO_SENSOR_REMARK = "Recalculate failed: realtime data unavailable, contact admin."

def cleanRemark(remark):
    """Stored remark as plain text ('' if empty), without NO_SENSOR_REMARK."""
    if pd.isna(remark) or str(remark).strip() in ('nan', 'None', '<NA>'):
        return ""
    parts = [p.strip() for p in str(remark).replace(NO_SENSOR_REMARK, "").split(" | ")]
    return " | ".join(p for p in parts if p)

def getRowsWithoutSensor(Stored_df, gaps, recalculated_ranges=()):
    """Stored Activity Summary rows that cannot be calculated again, because their
    realtime data is no longer on the server. A recalculation must keep them.

    - Before the first or after the last sample: every row touching that part.
    - Inside a long hole: the rows that lie completely in it. Except those touching
      recalculated_ranges (overrides): an override must also work while the sensors
      are off, and there the interpolated data is enough."""
    if Stored_df.empty:
        return Stored_df
    s, e = pd.to_datetime(Stored_df['StartDateTime']), pd.to_datetime(Stored_df['EndDateTime'])
    keep = pd.Series(False, index=Stored_df.index)
    override = pd.Series(False, index=Stored_df.index)
    for r_start, r_end in recalculated_ranges:
        override |= (s <= pd.Timestamp(r_end)) & (e >= pd.Timestamp(r_start))
    for g_start, g_end, is_edge in gaps:
        inside = (s >= g_start) & (e <= g_end)
        if is_edge:
            overlap = e.clip(upper=g_end) - s.clip(lower=g_start)
            keep |= inside | (overlap > pd.Timedelta(minutes=1))
        else:
            keep |= inside & ~override
    return Stored_df[keep]

def addNoSensorRemark(WellInfoDict, Rows_df):
    """Add NO_SENSOR_REMARK to the Remarks of stored rows, after what is already written
    there. One row at a time: these rows cannot be made again from realtime data."""
    for i in range(len(Rows_df)):
        Row_df = Rows_df.iloc[[i]].copy()
        old = Row_df['Remarks'].iloc[0] if 'Remarks' in Row_df.columns else ""
        if NO_SENSOR_REMARK in str(old):
            continue
        Row_df['Remarks'] = " | ".join(r for r in (cleanRemark(old), NO_SENSOR_REMARK) if r)
        DomeDeleteActivitySummaryData(Row_df['StartDateTime'].astype('str').tolist(), WellInfoDict)
        DomeInsertActivitySummaryData(WellInfoDict, Row_df, insert_remark=True, insert_pic=True)

def carryOverRemarkPIC(Stored_df, New_df, PIC=None, PIC_range=None):
    """Remarks and PIC for recalculated Activity Summary rows. The recalculation
    rebuilds rows from sensor data only, so both would be lost otherwise.

    - Remarks: each stored remark goes to the new row it overlaps most (the nearest
      row if none overlaps). Several on one row are joined with " | ".
    - PIC: rows touching PIC_range (start, end) get PIC, the user who recalculated.
      The other rows (window widened to whole rows/stands, or an automatic sync with
      PIC=None) keep the PIC of the stored row they overlap most."""
    New_df = New_df.copy()
    remarks = [[] for _ in range(len(New_df))]
    pics = [""] * len(New_df)
    if New_df.empty:
        New_df['Remarks'], New_df['PIC'] = "", ""
        return New_df

    n_start = pd.to_datetime(New_df['StartDateTime']).to_numpy('datetime64[ns]').astype('int64')
    n_end = pd.to_datetime(New_df['EndDateTime']).to_numpy('datetime64[ns]').astype('int64')

    if not Stored_df.empty:
        def _text(col):
            if col not in Stored_df.columns:
                return [""] * len(Stored_df)
            txt = Stored_df[col].astype('string').fillna("").str.strip()
            return txt.where(~txt.isin(['nan', 'None', '<NA>']), "").tolist()
        s_start = pd.to_datetime(Stored_df['StartDateTime']).to_numpy('datetime64[ns]').astype('int64')
        s_end = pd.to_datetime(Stored_df['EndDateTime']).to_numpy('datetime64[ns]').astype('int64')
        # overlap[new, stored]; negative = gap between the two rows
        overlap = np.minimum.outer(n_end, s_end) - np.maximum.outer(n_start, s_start)

        # cleanRemark: the rows are calculated again, so NO_SENSOR_REMARK no longer applies
        for j, remark in enumerate(cleanRemark(r) for r in _text('Remarks')):
            target = remarks[int(overlap[:, j].argmax())]
            if remark and remark not in target:
                target.append(remark)
        stored_pic = _text('PIC')
        for i, j in enumerate(overlap.argmax(axis=1)):
            if overlap[i, j] >= 0:
                pics[i] = stored_pic[j]

    if PIC is not None and PIC_range is not None:
        r_start, r_end = (pd.Timestamp(t).value for t in PIC_range)
        pics = [str(PIC) if (s < r_end and e >= r_start) else p
                for s, e, p in zip(n_start, n_end, pics)]

    New_df['Remarks'] = [" | ".join(r) for r in remarks]
    New_df['PIC'] = pics
    return New_df

def replaceActivitySummaryData(WellInfoDict, UserDateRange, New_df, PIC=None, PIC_range=None, runOnStreamlit=False, Kept_df=None):
    """Replace the stored Activity Summary rows of UserDateRange with New_df, keeping
    Remarks and PIC (see carryOverRemarkPIC). Everything that can fail on bad data
    runs before the delete. raise_on_error: if DOME fails to answer, stop here
    instead of inserting on top of the old rows.
    Kept_df: stored rows that stay as they are (see getRowsWithoutSensor)."""
    Stored_df = DomeGetActivitySummaryData(WellInfoDict, UserDateRange, raise_on_error=True)
    if Kept_df is not None and not Kept_df.empty:
        Stored_df = Stored_df[~Stored_df['StartDateTime'].astype('str').isin(Kept_df['StartDateTime'].astype('str'))]
    New_df = carryOverRemarkPIC(Stored_df, New_df, PIC=PIC, PIC_range=PIC_range)
    DeleteList = Stored_df['StartDateTime'].astype('str').tolist() if not Stored_df.empty else []
    DomeDeleteActivitySummaryData(DeleteList, WellInfoDict, runOnStreamlit=runOnStreamlit)
    MemLogger.checkpoint("actsum_deleted", wid=WellInfoDict["wid"])
    DomeInsertActivitySummaryData(WellInfoDict, New_df, insert_remark=True, insert_pic=True, runOnStreamlit=runOnStreamlit)
    MemLogger.checkpoint("actsum_inserted", wid=WellInfoDict["wid"], df=New_df)

def DomeUpdateActivitySummaryData(WellInfoDict, ActSumdf, insert_remark=False, insert_pic=False, runOnStreamlit=False):
    """Update existing Activity Summary rows. The input DataFrame must carry
    the same columns used at insert time; the server identifies rows by
    (wid, time_start)."""
    url_pdu_api = getURLAPI_pdu()
    ConversionDict = ActivitySummaryColumnRenameDict()
    ActSumdf = ActSumdf.copy()
    ActSumdf['wid'] = WellInfoDict['wid']
    if "LABEL_All" in ActSumdf.columns:
        ActSumdf = ActSumdf.drop(['LABEL_All'], axis=1)
    ActSumdf = ActSumdf.rename(
        columns={value: key for key, value in ConversionDict['ColumnName'].items()}
    )
    ActSumdf['stand_on_bottom'] = 0
    ActSumdf = ActSumdf.astype('string')

    keys_list = ['wid', 'date', 'time_start', 'time_end', 'duration_minutes', 'hole_depth',
                 'bit_depth', 'meterage_drilling', 'rotate_drilling_time', 'slide_drilling_time',
                 'reaming_time', 'connection_time', 'on_bottom_hours', 'stand_duration',
                 'label_subactivity', 'label_activity', 'stand_meterage_drilling',
                 'stand_durationx', 'connection_activity', 'stand_on_bottom',
                 'section', 'stand_group']
    if insert_remark:
        keys_list.append('remark')
    else:
        keys_list.append('remark')
        ActSumdf['remark'] = ""
    if insert_pic:
        keys_list.append('pic')
    else:
        keys_list.append('pic')
        ActSumdf['pic'] = ""
    ActSumdf = ActSumdf[keys_list]
    ActSumdf[["pic", "remark"]] = ActSumdf[["pic", "remark"]].fillna("")

    UpdateRowAPI = f"{url_pdu_api}rtdc/ActivitySummary/update"

    i = 0
    i_end = len(ActSumdf)
    if runOnStreamlit:
        ProgressStatusUpdate = st.progress(0., text="Update **Activity Summary** Data, 0 % Complete")

    _t0 = time.time()
    for _, row in ActSumdf.iterrows():
        i += 1
        if runOnStreamlit:
            ProgressStatusUpdate.progress(
                np.round(i / i_end, 2),
                text=f"Update **Activity Summary** Data, {np.round(i / i_end, 2) * 100} % Complete",
            )
        json_queries = json.dumps(row.to_dict(), indent=4)
        DomeRequestPOST(UpdateRowAPI, json_queries)
    print(f"[ActivitySummary] updated {i_end} rows wid={WellInfoDict['wid']} in {time.time() - _t0:.1f}s")

    if runOnStreamlit:
        ProgressStatusUpdate.progress(1., text="Update **Activity Summary** Data Complete")
        ProgressStatusUpdate.empty()


def getNoStandRowAfterLastConnection(ActSum_df):
    """The last DRILL OUT CEMENT row, if it comes after the last Connection; else None.

    No stand spans DRILL OUT CEMENT, so a backward search for a Connection stops
    there and the calculation restarts from that row. WK-05 (Dec 2026) went back
    5 weeks to the Connection before it, reloaded all realtime data on every sync
    and ran FastAPI out of memory. ActSum_df needs the LABEL_Connection column."""
    is_nostand = ActSum_df['LABEL_Activity'].isin(Activity.getNoStandActivityList()).to_numpy().nonzero()[0]
    is_conn = (ActSum_df['LABEL_Connection'] == 'Connection').to_numpy().nonzero()[0]
    if len(is_nostand) and (len(is_conn) == 0 or is_nostand[-1] > is_conn[-1]):
        return ActSum_df.iloc[[is_nostand[-1]]]
    return None


def getLastConnectionDateTime(WellInfoDict, UserDateRange):
    # Initialize variables
    ActSum_df = None
    total_hours_adjusted = 1
    max_hours_to_adjust = 24
    isRun = True

    while isRun:
        # print(UserDateRange)
        # Get Activity Summary Data
        ActSum_df = DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
        
        # print(ActSum_df['LABEL_ConnectionActivity'].unique())
        try:
            ActSum_df[['LABEL_Connection', 'LABEL_ConnectionID']] = ActSum_df['LABEL_ConnectionActivity'].str.split('-',n=1, expand=True)
        except:
            ActSum_df[['LABEL_Connection', 'LABEL_ConnectionID']] = None

        NoStandRow = getNoStandRowAfterLastConnection(ActSum_df)
        if NoStandRow is not None:
            return NoStandRow

        # If ActSum_df is not empty, break the loop
        if ("Connection" in ActSum_df['LABEL_Connection'].values) or (len(ActSum_df['LABEL_Activity'].unique())> 1):
            isRun = False
            break

        # The sync asks from the year 2000, so there is nothing earlier to find;
        # moving the start back would only fetch the same table 23 more times.
        if UserDateRange["StartDate"] <= datetime(2000, 12, 31).date():
            break

        # Calculate the new StartDate and StartTime by subtracting 3 hours
        start_datetime = datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])
        new_start_datetime = start_datetime - timedelta(hours=total_hours_adjusted)

        # Update the UserDateRange
        UserDateRange["StartDate"] = new_start_datetime.date()
        UserDateRange["StartTime"] = new_start_datetime.time()

        # Update the total hours adjusted
        total_hours_adjusted += 1

        # # If we've adjusted more than 24 hours, stop adjusting
        if total_hours_adjusted >= max_hours_to_adjust:
            break

    if ActSum_df is None or ActSum_df.empty:
        return pd.DataFrame({
            "StartDateTime": [datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"]).strftime('%Y-%m-%d %H:%M:%S')],
            "LABEL_Activity": ['N/A'],
        })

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

def getLastActSum(WellInfoDict, UserDateRange, DrillActivityList='default'):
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
    
    # Set default DrillActivityList if not provided
    if DrillActivityList =='default':
        DrillActivityList = ["DRILLING FORMATION", 'CIRCULATE HOLE CLEANING','CONNECTION']
    
    # Initialize variables
    ActSum_df = None
    total_hours_adjusted = 1
    max_hours_to_adjust = 24

    # The sync always continues from the end of the stored summary, so each
    # 15-min run only recalculates the newest data. Only a well with no stored
    # summary at all starts from the beginning of its realtime data (first sync).
    # If stored rows exist but start well after the realtime data (e.g. Rayeu D-1:
    # realtime from 2026-10-30, stored rows only from 2026-11-06), the gap at the
    # start is NOT filled here: it is logged as `actsum_gap_at_start`, and is
    # filled once with Recalculate (Override page) for that date range.
    ActSum_df = DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    try:
        realtime_start = DomeGetRealtimeRange(WellInfoDict)['StartDateTime'].iloc[0].to_pydatetime()
    except Exception as e:
        print(f"[getLastActSum] realtime range unavailable for wid={WellInfoDict['wid']}: {e}")
        realtime_start = None
    if realtime_start is not None:
        if ActSum_df.empty:
            print(f"[getLastActSum] wid={WellInfoDict['wid']} no stored summary: "
                  f"first sync from the realtime start {realtime_start}")
            return pd.DataFrame({
                "StartDateTime": [realtime_start.strftime('%Y-%m-%d %H:%M:%S')],
                "LABEL_Activity": ['N/A'],
            })
        first_stored = pd.to_datetime(ActSum_df['StartDateTime']).min()
        if first_stored > realtime_start + timedelta(hours=1):
            AppLog.event("actsum_gap_at_start", level="warning",
                         dedupe_key=("actsum_gap_at_start", WellInfoDict['wid']),
                         realtime_start=str(realtime_start), first_stored=str(first_stored),
                         hint="run Recalculate for this range to fill it")

    # Loop until we get a non-empty activity summary or have adjusted the start time by 24 hours
    while ActSum_df is None or ActSum_df.empty:
        # Get Activity Summary Data
        ActSum_df = DomeGetActivitySummaryData(WellInfoDict, UserDateRange)

        # If ActSum_df is not empty, break the loop
        if not ActSum_df.empty:
            break
        
        # Calculate the new StartDate and StartTime by subtracting 3 hours
        start_datetime = datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])
        new_start_datetime = start_datetime - timedelta(hours=total_hours_adjusted)
        
        # Update the UserDateRange
        UserDateRange["StartDate"] = new_start_datetime.date()
        UserDateRange["StartTime"] = new_start_datetime.time()
        
        # Update the total hours adjusted
        total_hours_adjusted += 1
        
        # If we've adjusted more than 24 hours, stop adjusting
        if total_hours_adjusted >= max_hours_to_adjust:
            break
    

    # Get the last row of the activity summary
    LastActSum_df = ActSum_df.tail(1)
    # If ActSum_df is still empty after the loop, return None
    if ActSum_df.empty:
        LastActSum_df = pd.DataFrame({
            # "StartDateTime": [datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])],
            "StartDateTime": [datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])],
            # "StartDateTime": [datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])],
            # "EndDateTime": [datetime.combine(UserDateRange["EndDate"], UserDateRange["EndTime"])],
            'LABEL_Activity': ['N/A'],
        })
        LastActSum_df['StartDateTime'] = LastActSum_df['StartDateTime'].dt.strftime('%Y-%m-%d %H:%M:%S')
    
    # If the last activity is in the DrillActivityList, get the last connection date and time
    if LastActSum_df['LABEL_Activity'].values[0] in DrillActivityList:
        return getLastConnectionDateTime(WellInfoDict, UserDateRange)
    else:
        return LastActSum_df






def getBeforeConnectionDateTime(WellInfoDict, UserDateRange):
    # Initialize variables
    ActSum_df = None
    total_hours_adjusted = 1
    max_hours_to_adjust = 24
    isRun = True

    while isRun:
        # print(UserDateRange)
        # Get Activity Summary Data
        ActSum_df = DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
        
        # print(ActSum_df['LABEL_ConnectionActivity'].unique())
        try:
            ActSum_df[['LABEL_Connection', 'LABEL_ConnectionID']] = ActSum_df['LABEL_ConnectionActivity'].str.split('-',n=1, expand=True)
        except:
            ActSum_df[['LABEL_Connection', 'LABEL_ConnectionID']] = None

        NoStandRow = getNoStandRowAfterLastConnection(ActSum_df)
        if NoStandRow is not None:
            return NoStandRow

        # If ActSum_df is not empty, break the loop
        if ("Connection" in ActSum_df['LABEL_Connection'].values) or (len(ActSum_df['LABEL_Activity'].unique())> 1):
            isRun = False
            break
        
        # Calculate the new StartDate and StartTime by subtracting 3 hours
        start_datetime = datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])
        new_start_datetime = start_datetime - timedelta(hours=total_hours_adjusted)
        
        # Update the UserDateRange
        UserDateRange["StartDate"] = new_start_datetime.date()
        UserDateRange["StartTime"] = new_start_datetime.time()
        
        # Update the total hours adjusted
        total_hours_adjusted = total_hours_adjusted + 1
        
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
    ActSum_df = None
    total_hours_adjusted = 1
    max_hours_to_adjust = 24
    isRun = True

    while isRun:
        # print(UserDateRange)
        # Get Activity Summary Data
        ActSum_df = DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
        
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
        end_datetime = datetime.combine(UserDateRange["EndDate"], UserDateRange["EndTime"])
        new_end_datetime = end_datetime + timedelta(hours=total_hours_adjusted)

        total_hours_adjusted = total_hours_adjusted + 1
        
        # Update the UserDateRange
        UserDateRange["EndDate"] = new_end_datetime.date()
        UserDateRange["EndTime"] = new_end_datetime.time()
        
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
    
    # Set default DrillActivityList if not provided
    if DrillActivityList =='default':
        DrillActivityList = ["DRILLING FORMATION", 'CIRCULATE HOLE CLEANING','CONNECTION']
    
    # Initialize variables
    ActSum_df = None
    total_hours_adjusted = 1
    max_hours_to_adjust = 24

    # Loop until we get a non-empty activity summary or have adjusted the start time by 24 hours
    while ActSum_df is None or ActSum_df.empty:
        # Get Activity Summary Data
        ActSum_df = DomeGetActivitySummaryData(WellInfoDict, UserDateRange)

        # If ActSum_df is not empty, break the loop
        if not ActSum_df.empty:
            break
        
        # Calculate the new StartDate and StartTime by subtracting 3 hours
        start_datetime = datetime.combine(UserDateRange["StartDate"], UserDateRange["StartTime"])
        new_start_datetime = start_datetime - timedelta(hours=total_hours_adjusted)
        
        # Update the UserDateRange
        UserDateRange["StartDate"] = new_start_datetime.date()
        UserDateRange["StartTime"] = new_start_datetime.time()
        
        # Update the total hours adjusted
        total_hours_adjusted += 1
        
        # If we've adjusted more than 24 hours, stop adjusting
        if total_hours_adjusted >= max_hours_to_adjust:
            break
    
    # If ActSum_df is still empty after the loop, return None
    if ActSum_df.empty:
        return None

    # Get the last row of the activity summary
    LastActSum_df = ActSum_df.tail(1)
    
    # If the last activity is in the DrillActivityList, get the last connection date and time
    if LastActSum_df['LABEL_Activity'].values[0] in DrillActivityList:
        return getBeforeConnectionDateTime(WellInfoDict, UserDateRange)
    else:
        return LastActSum_df
def getNextActSum(WellInfoDict, UserDateRange, DrillActivityList='default'):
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
    
    # Set default DrillActivityList if not provided
    if DrillActivityList =='default':
        DrillActivityList = ["DRILLING FORMATION", 'CIRCULATE HOLE CLEANING','CONNECTION']
    
    # Initialize variables
    ActSum_df = None
    total_hours_adjusted = 1
    max_hours_to_adjust = 24

    # Loop until we get a non-empty activity summary or have adjusted the start time by 24 hours
    while ActSum_df is None or ActSum_df.empty:
        # Get Activity Summary Data
        ActSum_df = DomeGetActivitySummaryData(WellInfoDict, UserDateRange)

        # If ActSum_df is not empty, break the loop
        if not ActSum_df.empty:
            break
        
        # Calculate the new StartDate and StartTime by subtracting 3 hours
        end_datetime = datetime.combine(UserDateRange["EndDate"], UserDateRange["EndTime"])
        new_end_datetime = end_datetime + timedelta(hours=total_hours_adjusted)
        
        # Update the UserDateRange
        UserDateRange["EndDate"] = new_end_datetime.date()
        UserDateRange["EndTime"] = new_end_datetime.time()
        
        # Update the total hours adjusted
        total_hours_adjusted += 1
        # If we've adjusted more than 24 hours, stop adjusting
        if total_hours_adjusted >= max_hours_to_adjust:
            break
    
    # If ActSum_df is still empty after the loop, return None
    if ActSum_df.empty:
        return None

    # Get the last row of the activity summary
    NextActSum_df = ActSum_df.head(1)
    
    # If the last activity is in the DrillActivityList, get the last connection date and time
    if NextActSum_df['LABEL_Activity'].values[0] in DrillActivityList:
        return getNextConnectionDateTime(WellInfoDict, UserDateRange)
    else:
        return NextActSum_df


# Section Parameter
def DomeSectionParamsTable_Get(WellInfoDict):
    url_pdu_fastapi = getURLAPI_FastAPI()

    API_Request = f"{url_pdu_fastapi}section-params-table/get/"
    json_queries = json.dumps(
        {
            "wid": WellInfoDict['wid'],
            "cid": WellInfoDict['cid'],
        },
        indent = 4
    )
    _vlog('test==========================================================')
    response = DomeRequestPOST(API_Request, json_queries, _max_retries=2)
    _vlog('test==========================================================')
    _vlog(response)
    SectionParamsTable_df =  pd.DataFrame(response.json())
    # Convert 'wid' to integer
    for colname in ['wid']:
        SectionParamsTable_df[colname] = SectionParamsTable_df[colname].astype(int)

    # Convert 'StartDateTime' and 'EndDateTime' to datetime
    for colname in ['DateTime']:
        SectionParamsTable_df[colname] = pd.to_datetime(SectionParamsTable_df[colname],  format="%Y-%m-%d %H:%M:%S")

    # 'OtherColumn' is already of type string (object in pandas), but if you need to ensure:
    for colname in ['SectionSize',		'PIC']:
        SectionParamsTable_df[colname] = SectionParamsTable_df[colname].astype(str)   
    SectionParamsTable_df['InSlipThreshold'] = SectionParamsTable_df['InSlipThreshold'].astype(float)

    SectionParamsTable_df.rename(columns={'SectionSize': 'Section Size',}, inplace=True)
    SectionParamsTable_df.rename(columns={'InSlipThreshold': 'In-Slip Threshold',}, inplace=True)
    SectionParamsTable_df.rename(columns={'InSlipRunCasingThreshold': 'In-Slip Run Casing Threshold',}, inplace=True)
    SectionParamsTable_df = SectionParamsTable_df[SectionParamsTable_df['wid'] == WellInfoDict['wid']]
    SectionParamsTable_df["In-Slip Run Casing Threshold"] = SectionParamsTable_df["In-Slip Run Casing Threshold"].replace(-999999, np.nan)

    return SectionParamsTable_df

def DomeSectionParamsTable_Delete(DeleteJSON):
    print("delete: ")
    print(DeleteJSON)
    # DeleteJSON = json.loads(DeleteJSON)
    key_mapping = {'DateTime': 'DateTime', 
                   'Section Size': 'SectionSize',
                   'In-Slip Threshold': 'InSlipThreshold',
                   'In-Slip Run Casing Threshold': 'InSlipRunCasingThreshold',
                     'PIC': 'PIC',
                     'wid': 'wid',
                   }

    new_dict = {}
    for old_key, new_key in key_mapping.items():
        print(f"{old_key} = {new_key}")
        if old_key in DeleteJSON:
            new_dict[new_key] = DeleteJSON[old_key]
    DeleteJSON = new_dict
    # return None
    url_pdu_fastapi = getURLAPI_FastAPI()

    API_Request = f"{url_pdu_fastapi}section-params-table/delete/"

    # json_queries = json.dumps(
    #     DeleteDict,
    #     indent = 4
    # )
    # print(DomeRequestPOST(API_Request, json_queries))

    if isinstance(DeleteJSON, dict):

        DeleteJSON = json.dumps(
            DeleteJSON,
            indent = 4
        )
    print(DeleteJSON)
    print(DomeRequestPOST(API_Request, DeleteJSON))
def DomeSectionParamsTable_Insert(InsertJSON):
    # InsertJSON = json.loads(InsertJSON)
    key_mapping = {'DateTime': 'DateTime', 
                   'Section Size': 'SectionSize',
                   'In-Slip Threshold': 'InSlipThreshold',
                   'In-Slip Run Casing Threshold': 'InSlipRunCasingThreshold',
                     'PIC': 'PIC',
                     'wid': 'wid',
                   }

    new_dict = {}
    for old_key, new_key in key_mapping.items():
        if old_key in InsertJSON:
            new_dict[new_key] = InsertJSON[old_key]
    
    InsertJSON = new_dict
    if InsertJSON['InSlipRunCasingThreshold'] in [None, '', 'nan', np.nan]:
        InsertJSON['InSlipRunCasingThreshold'] = -999999
    try:
        new_dict['DateTime'] =  datetime.strptime(new_dict['DateTime'],"%Y-%m-%dT%H:%M:%S.%f")
        new_dict['DateTime'] =  datetime.strftime(new_dict['DateTime'],"%Y-%m-%d %H:%M:%S")
    except:
        pass
    print("insert: ")
    print(InsertJSON)
    
    # return None
    url_pdu_fastapi = getURLAPI_FastAPI()

    API_Request = f"{url_pdu_fastapi}section-params-table/insert/"
    if isinstance(new_dict, dict):
        InsertJSON = json.dumps(
            InsertJSON,
            indent = 4
        )
    # print(DomeRequestPOST(API_Request, json_queries))
    print(DomeRequestPOST(API_Request, InsertJSON))


# Override Parameter
def DomeOverrideActivity_Delete(DeleteJSON):
    print("delete: ")
    print(DeleteJSON)
    # return None
    url_pdu_fastapi = getURLAPI_FastAPI()

    API_Request = f"{url_pdu_fastapi}override-activity-table/delete/"

    # json_queries = json.dumps(
    #     DeleteDict,
    #     indent = 4
    # )
    # print(DomeRequestPOST(API_Request, json_queries))
    if isinstance(DeleteJSON, dict):
        DeleteJSON = json.dumps(
            DeleteJSON,
            indent = 4
        )
    print(DomeRequestPOST(API_Request, DeleteJSON))
    
def DomeOverrideActivity_Insert(InsertJSON):
    print("insert: ")
    print(InsertJSON)
    # return None
    url_pdu_fastapi = getURLAPI_FastAPI()

    API_Request = f"{url_pdu_fastapi}override-activity-table/insert/"
    if isinstance(InsertJSON, dict):
        InsertJSON = json.dumps(
            InsertJSON,
            indent = 4
        )
    # print(DomeRequestPOST(API_Request, json_queries))
    print(DomeRequestPOST(API_Request, InsertJSON))

def DomeOverrideActivity_Get(WellInfoDict):
    url_pdu_fastapi = getURLAPI_FastAPI()

    API_Request = f"{url_pdu_fastapi}override-activity-table/get/"
    json_queries = json.dumps(
        {
    "wid": WellInfoDict['wid'],
    "cid": WellInfoDict['cid'],
        },
        indent = 4
    )
    response = DomeRequestPOST(API_Request, json_queries, _max_retries=2)
    OverideActivity_df =  pd.DataFrame(response.json())
    # Convert 'wid' to integer
    for colname in ['wid']:
        OverideActivity_df[colname] = OverideActivity_df[colname].astype(int)

    # Convert 'StartDateTime' and 'EndDateTime' to datetime
    for colname in ['StartDateTime', 'EndDateTime']:
        # st.write(OverideActivity_df[colname])
        # st.stop()
        OverideActivity_df[colname] = pd.to_datetime(OverideActivity_df[colname], format='mixed')

    # 'OtherColumn' is already of type string (object in pandas), but if you need to ensure:
    for colname in ['LABEL_ACTIVITY', 'LABEL_SUBACTIVITY', 'PIC']:
        OverideActivity_df[colname] = OverideActivity_df[colname].astype(str)   

    return OverideActivity_df



