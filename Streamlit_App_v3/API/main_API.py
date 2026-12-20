from fastapi import FastAPI, HTTPException, Request,Query
from pydantic import BaseModel, constr
from fastapi.responses import JSONResponse
from starlette.background import BackgroundTask
from typing import List, Dict , Literal, Optional
from importlib import reload
import sys
import os
import time
# Write print() output to the Docker log line by line instead of in 8 KB blocks,
# so log timestamps match when things happened (same effect as PYTHONUNBUFFERED=1).
try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass
import numpy as np
import json
import requests
import re
# Get the directory of the current file
current_dir = os.path.dirname(__file__)
# If you specifically want to use os.path.join() for clarity
up_one_folder = os.path.join(current_dir, '..')
# Normalize the path to resolve any '..'
library_path = os.path.normpath(up_one_folder)
# Add the path to sys.path
sys.path.append(library_path)
def getURLAPI_pdu():
    return "http://pdumitradome.id/dome_api/"
def getURLAPI_FastAPI():
    return "http://pdumitradome.id:8090/"

import pandas as pd

from fastapi.responses import HTMLResponse
from PDU_Func import Activity , IO_Data #Authentification, 
from Page.Override import DomeUpdateRealtimeData
from importlib import reload
import datetime
reload(Activity)
# reload(IO_Data)
# reload(IO_Data)
# reload(Activity)
app = FastAPI()
from PDU_Func import MemLogger
MemLogger.install(app)

# ---------------------------------------------------------------------------
# Application log (PDU_Func/AppLog.py, Tools/LOGGING.md): Logs/app_fastapi.jsonl
# and Logs/errors_fastapi.jsonl. Every request gets a request_id (= run_id) that
# is added to all its events, prints and sync stages, and is returned in the
# X-Request-ID header so a caller can report it.
# ---------------------------------------------------------------------------
from PDU_Func import AppLog
AppLog.setup("fastapi")
_APPLOG_SLOW_MS = 30000


@app.middleware("http")
async def _applog_middleware(request, call_next):
    path = request.url.path
    if path.startswith("/memlog/"):
        return await call_next(request)
    rid = AppLog.new_id()
    wid = request.query_params.get("wid")
    cid = request.query_params.get("cid")
    token = AppLog.reset_context(run_id=rid, request_id=rid, endpoint=path, method=request.method,
                                 wid=int(wid) if wid and wid.isdigit() else None,
                                 cid=int(cid) if cid and cid.isdigit() else None,
                                 client=request.client.host if request.client else None)
    t0 = time.time()
    try:
        response = await call_next(request)
    except Exception as e:
        AppLog.exception("request_error", e, duration_ms=int((time.time() - t0) * 1000))
        AppLog.event("request", level="error", status=500, duration_ms=int((time.time() - t0) * 1000),
                     query=str(request.url.query)[:300] or None)
        AppLog.unbind(token)
        # same 500 as before, but with the error code so the caller can report it
        return JSONResponse(status_code=500, headers={"X-Request-ID": rid},
                            content={"detail": "Internal Server Error", "error_code": rid,
                                     "error": f"{type(e).__name__}: {str(e)[:300]}"})
    dur = int((time.time() - t0) * 1000)
    status = response.status_code
    if status >= 500:
        level = "error"
    elif status == 404 and not path.startswith(("/v2/", "/v3/", "/get", "/sync", "/update", "/recalculate", "/force", "/override", "/section")):
        level = None            # scanner noise (/phpmyadmin, /.env, ...): not logged
    elif dur >= _APPLOG_SLOW_MS:
        level = "warning"
    else:
        level = "info"
    if level:
        AppLog.event("request", level=level, status=status, duration_ms=dur,
                     query=str(request.url.query)[:300] or None, slow=dur >= _APPLOG_SLOW_MS or None)
    response.headers["X-Request-ID"] = rid
    AppLog.unbind(token)
    return response

# ---------------------------------------------------------------------------
# Per-well sync lock
#
# The DOME scheduler calls the sync endpoints for every well every 15 minutes
# without checking whether the previous call finished. When DOME is slow, syncs
# for the same well pile up: each holds a worker thread (pool of 40) and its own
# memory, sends the same queries to an already slow DOME, and two of them
# delete/re-insert the same Activity Summary rows. Sept-Oct 2026 this filled the
# pool and the API stopped answering for days.
#
# With this lock at most ONE sync runs per well. A second call for the same wid
# is answered immediately with HTTP 409 and does nothing; the next 15-minute
# cycle picks the data up. A lock older than SYNC_LOCK_STALE_S is treated as
# dead so a hung request can never block a well forever.
#
# The Streamlit app (v4) changes the same rows from another container, so a sync
# also takes the lock file of the well (PDU_Func/WellLock.py). While a user saves,
# the sync is answered with 409 as well; a save in the app waits for a sync.
# ---------------------------------------------------------------------------
import threading
import functools
from PDU_Func import WellLock

_SYNC_GUARD = threading.Lock()
_SYNC_RUNNING = {}            # wid -> {"since": epoch seconds, "endpoint": name, "file_lock": WellLock.Lock}
SYNC_LOCK_STALE_S = 2 * 3600
_NO_FILE_LOCK = {"force_cache_update"}      # only downloads sensor data, writes nothing to DOME


def _take_well_lock(wid, kind, since):
    """Take the lock file shared with the Streamlit app, or answer 409."""
    try:
        lock = WellLock.acquire(wid, "a recalculation by the API" if kind == "recalculate_data" else "the automatic sync")
    except WellLock.Busy as busy:
        AppLog.event("sync_rejected", wid=wid, kind=kind, running_endpoint=busy.by, running_for_s=busy.running_for_s)
        print(f"[sync-lock] wid={wid} rejected: {busy.by} already running for {busy.running_for_s}s")
        raise HTTPException(status_code=409, detail={
            "error": "another program is changing this well; try again later",
            "wid": wid,
            "running_endpoint": busy.by,
            "running_for_s": busy.running_for_s,
        })
    except OSError as e:
        # A missing folder must not stop the syncs of every well
        AppLog.exception("well_lock_unusable", e, wid=wid, kind=kind, folder=WellLock.DIR)
        return
    with _SYNC_GUARD:
        running = _SYNC_RUNNING.get(wid, {})
        if running.get("since") == since:
            running["file_lock"] = lock
            return
    lock.release()


def per_well_lock(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        wid = kwargs.get("wid")
        if wid is None:
            wid = getattr(kwargs.get("data"), "wid", None)
        if wid is None:
            return func(*args, **kwargs)
        wid = int(wid)
        now = time.time()
        with _SYNC_GUARD:
            running = _SYNC_RUNNING.get(wid)
            if running and (now - running["since"]) < SYNC_LOCK_STALE_S:
                elapsed = int(now - running["since"])
                AppLog.event("sync_rejected", wid=wid, kind=func.__name__,
                             running_endpoint=running["endpoint"], running_for_s=elapsed)
                print(f"[sync-lock] wid={wid} rejected: {running['endpoint']} already running for {elapsed}s")
                raise HTTPException(status_code=409, detail={
                    "error": "a sync for this well is already running; try again later",
                    "wid": wid,
                    "running_endpoint": running["endpoint"],
                    "running_for_s": elapsed,
                })
            if running:
                if running.get("file_lock"):
                    running["file_lock"].release()
                print(f"[sync-lock] wid={wid}: previous {running['endpoint']} looks dead "
                      f"({int(now - running['since'])}s), taking over")
            _SYNC_RUNNING[wid] = {"since": now, "endpoint": func.__name__}
        if func.__name__ not in _NO_FILE_LOCK:
            try:
                _take_well_lock(wid, func.__name__, now)
            except BaseException:
                with _SYNC_GUARD:
                    _SYNC_RUNNING.pop(wid, None)
                raise
        _cid = kwargs.get("cid") if kwargs.get("cid") is not None else getattr(kwargs.get("data"), "cid", None)
        AppLog.bind(wid=wid, cid=int(_cid) if str(_cid).isdigit() else None, kind=func.__name__)
        AppLog.event("sync_start", sync_datetime=getattr(kwargs.get("data"), "sync_datetime", None))
        try:
            result = func(*args, **kwargs)
            AppLog.event("sync_done", duration_ms=int((time.time() - now) * 1000),
                         status=getattr(result, "status_code", None))
            return result
        except HTTPException as e:
            AppLog.event("sync_done", level="warning" if e.status_code >= 500 else "info",
                         duration_ms=int((time.time() - now) * 1000), status=e.status_code,
                         detail=str(e.detail)[:500])
            raise
        except Exception as e:
            AppLog.exception("sync_failed", e, duration_ms=int((time.time() - now) * 1000))
            raise
        finally:
            with _SYNC_GUARD:
                if _SYNC_RUNNING.get(wid, {}).get("since") == now:
                    file_lock = _SYNC_RUNNING.pop(wid).get("file_lock")
                    if file_lock:
                        file_lock.release()
    return wrapper


@app.get("/sync-status/")
def sync_status():
    """Which wells have a sync running right now, and for how long. locks: the wells that
    are locked by a sync or by a save in the Streamlit app."""
    now = time.time()
    with _SYNC_GUARD:
        return {"running": {str(w): {"endpoint": v["endpoint"], "running_for_s": int(now - v["since"])}
                            for w, v in _SYNC_RUNNING.items()},
                "locks": WellLock.held()}

class SectionParamsDataModel(BaseModel):
    # Define the structure of your JSON data here
    # For example:
    wid: int
    DateTime : str
    SectionSize : str
    PIC : str
class updateDataRequest(BaseModel):
    wid: int
    cid: int

def getHTML_Table(df_list):
    html_content = f"""
    <html>
    <head>
    <title>Multiple DataFrames</title>
    <style>
    table, th, td {{
      border: 1px solid black;
      border-collapse: collapse;
      padding: 5px;
      text-align: left;
    }}
    </style>
    </head>
    <body>"""
        # Concatenate the HTML strings with some formatting
    for i,df in enumerate(df_list):
        html_content += f"<h2>DataFrame {i+1}</h2>"
        html_content += df.to_html()
        html_content += "<br><hr><br>"
    html_content += "</body></html>"

    return html_content
class UpdateDataRequest(BaseModel):
    wid: int
    cid: int
    sync_datetime: str
@app.post("/update-data-multiuser/")
def update_data_multiuser(data: updateDataRequest):
    wid = data.wid
    cid = data.cid

    for i in range(20):
        if i==0:
            new_wid = wid
            new_cid = cid
        else:
            new_wid = new_wid+wid
            new_cid = new_cid+cid
        print({"new_wid":new_wid, "new_cid":new_cid})
        time.sleep(3)


    return {"new_wid":new_wid, "new_cid":new_cid}

@app.post("/update-activity-summary-data/")
@per_well_lock
def update_realtime_data(data: UpdateDataRequest):
    wid = data.wid
    cid = data.cid
    sync_datetime = data.sync_datetime
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)

    SectionParams_DF = IO_Data.DomeSectionParamsTable_Get(WellInfoDict)
    MemLogger.checkpoint("section_params", wid=wid, cid=cid, df=SectionParams_DF)
    if SectionParams_DF.empty:
        return JSONResponse(
            status_code=404,
            content={"detail": "inslip threshold not set"}
        )
    df_list = []
    try:
        LastDateTime_obj = datetime.datetime.strptime(sync_datetime, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid sync_datetime format. Please use 'YYYY-MM-DD HH:MM:SS'.")
    UserDateRange_Sync = {
    "StartDate": datetime.date(2000, 4, 9),
    "StartTime": datetime.time(00, 00),
    "EndDate": LastDateTime_obj.date(),
    "EndTime": LastDateTime_obj.time()
    }

    df_list.append(pd.DataFrame.from_records([UserDateRange_Sync]))
    StartDateTime = IO_Data.getLastActSum(WellInfoDict, UserDateRange_Sync, DrillActivityList='default')['StartDateTime']
    StartDateTime_obj = datetime.datetime.strptime(StartDateTime.values[0], '%Y-%m-%d %H:%M:%S')

    UserDateRange_Sync = {
    "StartDate": StartDateTime_obj.date(),
    "StartTime": StartDateTime_obj.time(),
    "EndDate": LastDateTime_obj.date(),
    "EndTime": LastDateTime_obj.time()
    }

    # Cover stored rows that cross the window start, so the delete below removes
    # them instead of leaving them under the new rows (overlap / double count).
    UserDateRange_Sync = IO_Data.expandRangeToStoredRows(WellInfoDict, UserDateRange_Sync)
    print(f"request realtime data {UserDateRange_Sync}")
    MemLogger.checkpoint("sync_range", wid=wid, sync_range=str(UserDateRange_Sync))
    df_list.append(pd.DataFrame.from_records([UserDateRange_Sync]))
    RTSensor_DF = IO_Data.DomeGetRealtimeSensorData(WellInfoDict,
                                                        UserDateRange_Sync, 
                                                        hours=0.5, 
                                                        show_progress=False, 
                                                        runOnStreamlit=False,
                                                        )
    MemLogger.checkpoint("realtime_downloaded", df=RTSensor_DF)
    RigActivity_DF = (IO_Data.getRigActivity(WellInfoDict, 
                    start_date="2000-01-01 00:00:01", 
                    end_date="2100-01-01 00:00:01"))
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
    Override_df = IO_Data.DomeOverrideActivity_Get(WellInfoDict)
    RTSensor_DF = Activity.Override(RTSensor_DF, Override_df)
    MemLogger.checkpoint("override_applied", df=RTSensor_DF, override_rows=len(Override_df))
    ActivitySummary_DF= Activity.groupActivity(RTSensor_DF , DrillActivityList='default')
    MemLogger.checkpoint("grouped", df=ActivitySummary_DF)
    ActivitySummary_DF = Activity.cleanFalseSensor(ActivitySummary_DF)
    # Stored rows back to the previous Connection, so the first stand of the
    # window is grouped (otherwise it loses its Stand Group ID on every sync).
    StandContext_DF = IO_Data.getStandContext(WellInfoDict, UserDateRange_Sync)
    ActivitySummary_DF = Activity.getStandLabel(ActivitySummary_DF, context_df=StandContext_DF)
    MemLogger.checkpoint("stand_labelled", df=ActivitySummary_DF)
    df_list.append(ActivitySummary_DF)

    # Keeps the Remarks and PIC already stored for these rows
    IO_Data.replaceActivitySummaryData(WellInfoDict, UserDateRange_Sync, ActivitySummary_DF)
    output_dict = {"Last Data":ActivitySummary_DF.tail(1).astype(str).to_dict()}
    

    return JSONResponse(status_code=200, content=output_dict, background=BackgroundTask(update_well_status, WellInfoDict))

class RecalculateDataRequest(BaseModel):
    wid: int
    cid: int
    startdatetime: str
    enddatetime: str
@app.post("/recalculate-activity-summary-data/")
@per_well_lock
def recalculate_data(data: RecalculateDataRequest):
    wid = data.wid
    cid = data.cid
    startdatetime = data.startdatetime
    enddatetime = data.enddatetime
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)

    # TODO redefine the startdatetime and enddatetime readjustment
    MemLogger.checkpoint("recalculate_start", wid=wid, startdatetime=startdatetime, enddatetime=enddatetime)
    DomeUpdateRealtimeData(WellInfoDict, startdatetime, enddatetime) 
    MemLogger.checkpoint("recalculate_done", wid=wid)
    return JSONResponse(content=None, background=BackgroundTask(update_well_status, WellInfoDict))

@app.post("/force-cache-update/")
@per_well_lock
def force_cache_update(data: RecalculateDataRequest):
    wid = data.wid
    cid = data.cid
    startdatetime = data.startdatetime
    enddatetime = data.enddatetime
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    # TODO redefine the startdatetime and enddatetime readjustment
    UserDateRange = {
            "StartDate": startdatetime.split(' ')[0],
            "StartTime": startdatetime.split(' ')[1], 
            "EndDate": enddatetime.split(' ')[0],
            "EndTime": enddatetime.split(' ')[1],
            }
    StartDateTimeList,EndDateTimeList = IO_Data.splitDateTime(UserDateRange, hours=0.5)
    for StartDateTime,EndDateTime in zip(StartDateTimeList,EndDateTimeList):

        Data_params ={
            "wid" : int(WellInfoDict['wid']),
            "start" : str(StartDateTime),
            "end" : str(EndDateTime),
        }
        IO_Data.DomeGetRealtimeSensorDataChunk_ParquetCache(Data_params)
        MemLogger.checkpoint("cache_chunk", wid=wid, start=str(StartDateTime), end=str(EndDateTime))
        print(f"write {WellInfoDict['wid']} - {StartDateTime} - {EndDateTime} to Parquet cache")
    return {"message": "Cache updated successfully"}
    ### Visualization API
class VisualDataModel(BaseModel):
    wid: int
    cid: int
    start_time: str
    end_time: str

@app.get("/get-activity-duration/")
def get_activity_duration(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ActivityType: Literal["activity", "subactivity"] = Query(None, title="type"),
               ):

    if ActivityType == "activity":
        ColumnName = 'LABEL_Activity'
    elif ActivityType == "subactivity":
        ColumnName = 'LABEL_SubActivity'
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()


    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ActSum_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    DurationCol = 'Duration'

    ActSum_df[DurationCol] = ActSum_df[DurationCol].astype(float)
    SumDuration_DF = (ActSum_df.groupby([ColumnName])[DurationCol].sum().reset_index())
    return SumDuration_DF.to_dict(orient='records')



@app.get("/get-activity-drilling-meterage/")
def get_activity_drilling_meterage(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ActSum_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    ActSum_df['DrillingMeterage'] = ActSum_df['DrillingMeterage'].astype(float)
    # Group by the new 'Date' column and sum the 'DrillingMeterage'
    ActSum_df['Date'] = pd.to_datetime(ActSum_df['Date']).dt.date
    DrilingMeterage_df = ActSum_df.groupby('Date')['DrillingMeterage'].sum().reset_index()
    return DrilingMeterage_df.to_dict(orient='records')

@app.get("/get-activity-rop-per-stand/")
def get_activity_rop_per_stand(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ROP_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    ROP_df['StartDateTime'] = pd.to_datetime(ROP_df['StartDateTime'])
    ROP_df['EndDateTime'] = pd.to_datetime(ROP_df['EndDateTime'])
    ROP_df[['DrillingMeteragePerStand', 'OnBottomDurationPerStand', 'StandDuration']] = ROP_df[['DrillingMeteragePerStand', 'OnBottomDurationPerStand', 'StandDuration']].astype(float)
    # Calculate MidDateTime as the average of StartDateTime and EndDateTime
    ROP_df['MidDateTime'] = ROP_df['StartDateTime'] + (ROP_df['EndDateTime'] - ROP_df['StartDateTime']) / 2

    idx_logic = (ROP_df['LABEL_Activity'].isin(["DRILLING FORMATION", 'CIRCULATE HOLE CLEANING',])) & (ROP_df['LABEL_SubActivity'] == 'Connection')


    ROP_df = ROP_df[idx_logic]

    ROP_df['ROP_OnBottom'] = ROP_df['DrillingMeteragePerStand'] / (ROP_df['OnBottomDurationPerStand']/60)
    ROP_df['ROP_Stand'] = ROP_df['DrillingMeteragePerStand'] / (ROP_df['StandDuration']/60)
    ROP_df.replace([np.inf, -np.inf], np.nan, inplace=True)
    ROP_df['ROP_OnBottom'].fillna(0, inplace=True)
    ROP_df['ROP_Stand'].fillna(0, inplace=True)
    # ROP_df.fillna('', inplace=True)

    # display(ROP_df[['MidDateTime', 'LABEL_SubActivity', 'LABEL_Activity', 'DrillingMeteragePerStand', 'OnBottomDurationPerStand', 'StandDuration', 'ROP_OnBottom', 'ROP_Stand']])
    # ROP stand m/hr 



    # Assuming your DataFrame is named df and contains columns 'ROP_OnBottom', 'ROP_Stand', and 'DateTime'
    # First, convert your 'DateTime' column to a datetime type if it's not already
    # df = pd.DataFrame(ROP_df[['MidDateTime', 'LABEL_SubActivity', 'LABEL_Activity', 'DrillingMeteragePerStand', 'OnBottomDurationPerStand', 'StandDuration', 'ROP_OnBottom', 'ROP_Stand']])
    df = pd.DataFrame(ROP_df)
    if df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Drilling available", "item_id": {'wid':wid, 'cid':cid}}
        )
    else:
        return df.to_dict(orient='records')


@app.get("/get-activity-stand-time/")
def get_activity_stand_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    StandTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    StandTime_df[['RotateDrillingDuration', 'SlideDrillingDuration', 'ReamingDuration', 'ConnectionDuration']] = StandTime_df[['RotateDrillingDuration', 'SlideDrillingDuration', 'ReamingDuration', 'ConnectionDuration']].astype(float)
    StandTime_df = StandTime_df[ StandTime_df['Stand Group_Pred'].str.contains(r'Drilling', case=False, na=False)]
    StandTime_df = StandTime_df.groupby('Stand Group_Pred').agg({
        'RotateDrillingDuration': 'sum',
        'SlideDrillingDuration': 'sum',
        'ReamingDuration': 'sum',
        'ConnectionDuration': 'sum',
        'EndDateTime': 'max'
    })
    return StandTime_df.to_dict(orient='records')



@app.get("/get-casing-trip-time/")
def get_casing_trip_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    CasingTrip_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)

    if ("TRIP IN" in CasingTrip_df['LABEL_Activity'].unique()) or ("TRIP OUT" in CasingTrip_df['LABEL_Activity'].unique()):
        CasingTrip_df = CasingTrip_df[CasingTrip_df['LABEL_Activity'].isin(['TRIP IN', 'TRIP OUT'])]
        CasingTrip_df = CasingTrip_df.reset_index(drop=True)
        CasingTrip_df['Stand Group_Pred_TRIP'] = None

        # Step 2: Find indices where the activity is 'Connection'
        if 'Connection' in CasingTrip_df['LABEL_SubActivity'].unique():
            connection_indices = CasingTrip_df[CasingTrip_df['LABEL_SubActivity'] == 'Connection'].index.tolist()
            CasingTrip_df['StartDateTime'] = pd.to_datetime((CasingTrip_df['StartDateTime']))
            CasingTrip_df['EndDateTime'] = pd.to_datetime((CasingTrip_df['EndDateTime']))
            segments_start_list = []
            segments_end_list = []

            for i,indices in enumerate(connection_indices):
                if i == 0:
                    segments_start_list.append(0)
                    segments_end_list.append(indices)
                else:
                    segments_start_list.append(connection_indices[i-1]+1)
                    segments_end_list.append(indices)

            for segments_start,segments_end, connection_idx in zip(segments_start_list, segments_end_list, connection_indices):
                ReferenceTime = CasingTrip_df.loc[connection_idx, 'StartDateTime']
                CasingTrip_df.loc[segments_start:segments_end, 'Stand Group_Pred_TRIP'] = int(CasingTrip_df.loc[connection_idx,'StartDateTime'].timestamp())
                CasingTrip_df.loc[segments_start:segments_end, 'Stand Group_Pred_TRIP'] = "Joint-" + CasingTrip_df.loc[segments_start:segments_end, 'Stand Group_Pred_TRIP'].astype(str)

            CasingTrip_df = CasingTrip_df.dropna(subset = ['Stand Group_Pred_TRIP'])
            FinalCasingTrip_df = CasingTrip_df[["Stand Group_Pred_TRIP", "LABEL_SubActivity", "Duration", "StartDateTime"]]
            FinalCasingTrip_df = FinalCasingTrip_df.groupby("Stand Group_Pred_TRIP", as_index=False).agg(
                    Duration=("Duration", "sum"),
                    StartDateTime=("StartDateTime", "first")
                )

            FinalCasingTrip_df.drop_duplicates(subset=['StartDateTime'], keep='first', inplace=True)
            FinalCasingTrip_df['StartDateTime'] = pd.to_datetime(FinalCasingTrip_df['StartDateTime'])
            FinalCasingTrip_df['Duration_Hours'] = FinalCasingTrip_df['Duration'] / 60
            FinalCasingTrip_df['Joint Per Hour'] = 1/FinalCasingTrip_df['Duration_Hours']
            return FinalCasingTrip_df.to_dict(orient='records')
        else:
            raise HTTPException(
                status_code=404,
                detail={"error": "No Detail Casing Trip were defined, please check the Activity Summary Table Definition", "item_id": {'wid':wid, 'cid':cid}}
            )
    else:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Trip Activity in this time range ", "item_id": {'wid':wid, 'cid':cid}}
        )


@app.get("/get-bitdepth-vs-time")
def get_bitdepth_vs_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    BitDepthTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    BitDepthTime_df = BitDepthTime_df[['StartDateTime', 'EndDateTime', 'Bit_Depth_avg', 'LABEL_Activity', 'LABEL_SubActivity', ]]
    return BitDepthTime_df.to_dict(orient='records')

@app.get("/get-casing-trip-breakdown-time/")
def get_casing_trip_breakdown_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    CasingTrip_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    CasingTrip_df = CasingTrip_df[CasingTrip_df['LABEL_Activity'].isin(['TRIP IN', 'TRIP OUT'])]
    CasingTrip_df = CasingTrip_df.reset_index(drop=True)
    CasingTrip_df['Stand Group_Pred_TRIP'] = None
    # Step 2: Find indices where the activity is 'Connection'
    connection_indices = CasingTrip_df[CasingTrip_df['LABEL_SubActivity'] == 'Connection'].index.tolist()
    CasingTrip_df['StartDateTime'] = pd.to_datetime((CasingTrip_df['StartDateTime']))
    CasingTrip_df['EndDateTime'] = pd.to_datetime((CasingTrip_df['EndDateTime']))
    segments_start_list = []
    segments_end_list = []

    for i,indices in enumerate(connection_indices):
        if i == 0:
            segments_start_list.append(0)
            segments_end_list.append(indices)
        else:
            segments_start_list.append(connection_indices[i-1]+1)
            segments_end_list.append(indices)

    for segments_start,segments_end, connection_idx in zip(segments_start_list, segments_end_list, connection_indices):
        ReferenceTime = CasingTrip_df.loc[connection_idx, 'StartDateTime']
        CasingTrip_df.loc[segments_start:segments_end, 'Stand Group_Pred_TRIP'] = int(CasingTrip_df.loc[connection_idx,'StartDateTime'].timestamp())
        CasingTrip_df.loc[segments_start:segments_end, 'Stand Group_Pred_TRIP'] = "Joint-" + CasingTrip_df.loc[segments_start:segments_end, 'Stand Group_Pred_TRIP'].astype(str)

    CasingTrip_df = CasingTrip_df.dropna(subset = ['Stand Group_Pred_TRIP'])
    FinalCasingTripBreakdown_df = CasingTrip_df[["Stand Group_Pred_TRIP", "LABEL_SubActivity", "Duration", "StartDateTime"]]
    FinalCasingTripBreakdown_df = FinalCasingTripBreakdown_df.groupby(["Stand Group_Pred_TRIP", "LABEL_SubActivity"], as_index=False).agg(
            Duration=("Duration", "sum"),
            StartDateTime=("StartDateTime", "first")
        )
    # FinalCasingTripBreakdown_df
    return FinalCasingTripBreakdown_df.to_dict(orient='records')

@app.get("/get-activity-bha-trip-breakdown/")
def get_BHA_trip_breakdown(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    BHA_Trip_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    BHA_Trip_df = BHA_Trip_df[BHA_Trip_df['LABEL_SubActivity'].str.contains(r'BHA|N/D|N/U BOP', case=False, na=False)]
    BHA_Trip_df['StartDateTime'] = pd.to_datetime(BHA_Trip_df['StartDateTime'])
    BHA_Trip_df['EndDateTime'] = pd.to_datetime(BHA_Trip_df['EndDateTime'])
    BHA_Trip_df['Duration'] = BHA_Trip_df['Duration'].astype(float)
    return BHA_Trip_df.to_dict(orient='records')

@app.get("/get_connection_time/")
def get_connection_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ConnectionTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    # print(ConnectionTime_df['LABEL_ConnectionActivity'].to_csv("Connection.csv"))
    if ConnectionTime_df['LABEL_ConnectionActivity'].isnull().any():
        raise HTTPException(
            status_code=404,
            detail={"error": "No data available", "item_id": {'wid':wid, 'cid':cid}}
        )
    if ConnectionTime_df['LABEL_ConnectionActivity'] is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "No data available", "item_id": {'wid':wid, 'cid':cid}}
        )

    if (ConnectionTime_df['LABEL_ConnectionActivity'] == '').all():
        raise HTTPException(
            status_code=404,
            detail={"error": "No data available", "item_id": {'wid':wid, 'cid':cid}}
        )

    ConnectionTime_df[['ConnectionCategory', 'ConnectionID']] = ConnectionTime_df['LABEL_ConnectionActivity'].str.split('-', expand=True)
    ConnectionTime_df['StartDateTime'] = pd.to_datetime(ConnectionTime_df['StartDateTime'])
    ConnectionTime_df['EndDateTime'] = pd.to_datetime(ConnectionTime_df['EndDateTime'])
    ConnectionTime_df['Duration'] =ConnectionTime_df['Duration'].astype(float)

    ConnectionTime_agg_df = ConnectionTime_df.groupby(['ConnectionID', 'ConnectionCategory']).agg(
        Total_Duration=('Duration', 'sum'),
        First_StartDatetime=('StartDateTime', 'min'),
        Latest_EndDatetime=('EndDateTime', 'max')
    ).reset_index()
    # Pivot the data to match the requested output format
    ConnectionTime_pivot_df = ConnectionTime_agg_df.pivot(index='ConnectionID', columns='ConnectionCategory', values='Total_Duration').reset_index()
    
    # Renaming columns to match the desired output
    ConnectionTime_pivot_df = ConnectionTime_pivot_df.rename(columns={
        'Connection': 'ConnectionDuration', 
        'Post Connection': 'PostConnectionDuration', 
        'Pre Connection': 'PreConnectionDuration'
    })
    ConnectionTime_pivot_df = ConnectionTime_pivot_df.fillna(0)
    # Merge with the original DataFrame to get the StartDatetime and EndDatetime
    start_end_times = ConnectionTime_df.groupby('ConnectionID').agg(
        StartDatetime=('StartDateTime', 'min'),
        EndDatetime=('EndDateTime', 'max')
    ).reset_index()

    # Merging the pivoted DataFrame with the start and end times
    # print(ConnectionTime_pivot_df)
    for col in ['ConnectionDuration', 'PostConnectionDuration', 'PreConnectionDuration']:
        ConnectionTime_pivot_df[col] = ConnectionTime_pivot_df[col].astype(float)
    ConnectionTime_pivot_df = pd.merge(ConnectionTime_pivot_df, start_end_times, on='ConnectionID')
    # for col in ['StartDateTime', 'EndDateTime']:
    #     ConnectionTime_pivot_df[col] = pd.to_datetime(ConnectionTime_pivot_df[col])
    ConnectionTime_pivot_df['ConnectionID'] = ConnectionTime_pivot_df['ConnectionID'].astype(int)


    return ConnectionTime_pivot_df.to_dict(orient='records')

### Automatic API Update API
@app.get("/update-data/",response_class=HTMLResponse)
@per_well_lock
def UpdateRealtimeData(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               sync_datetime: str = Query(None, title="sync_datetime")):

    # WellInfoDict = {
    # "cid": cid,
    # "wid": wid,
    # }
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    reload(Activity)

    # SectionParams_DF = pd.read_excel('Data/SectionParams.xlsx')
    SectionParams_DF = IO_Data.DomeSectionParamsTable_Get(WellInfoDict)
    MemLogger.checkpoint("section_params", wid=wid, cid=cid, df=SectionParams_DF)
    if SectionParams_DF.empty:
        return JSONResponse(
            status_code=404,
            content={"detail": "inslip threshold not set"}
        )
    df_list = []
    # LastDateTime_obj = datetime.datetime.strptime(sync_datetime, '%Y-%m-%d %H:%M:%S')
    try:
        LastDateTime_obj = datetime.datetime.strptime(sync_datetime, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid sync_datetime format. Please use 'YYYY-MM-DD HH:MM:SS'.")
    UserDateRange_Sync = {
    "StartDate": datetime.date(2000, 4, 9),
    "StartTime": datetime.time(00, 00),
    "EndDate": LastDateTime_obj.date(),
    "EndTime": LastDateTime_obj.time()
    }

    df_list.append(pd.DataFrame.from_records([UserDateRange_Sync]))
    # display(UserDateRange_Sync)
    StartDateTime = IO_Data.getLastActSum(WellInfoDict, UserDateRange_Sync, DrillActivityList='default')['StartDateTime']
    StartDateTime_obj = datetime.datetime.strptime(StartDateTime.values[0], '%Y-%m-%d %H:%M:%S')

    UserDateRange_Sync = {
    "StartDate": StartDateTime_obj.date(),
    "StartTime": StartDateTime_obj.time(),
    "EndDate": LastDateTime_obj.date(),
    "EndTime": LastDateTime_obj.time()
    }
    # Cover stored rows that cross the window start, so the delete below removes
    # them instead of leaving them under the new rows (overlap / double count).
    UserDateRange_Sync = IO_Data.expandRangeToStoredRows(WellInfoDict, UserDateRange_Sync)
    print(f"request realtime data {UserDateRange_Sync}")
    MemLogger.checkpoint("sync_range", wid=wid, sync_range=str(UserDateRange_Sync))
    df_list.append(pd.DataFrame.from_records([UserDateRange_Sync]))
    RTSensor_DF = IO_Data.DomeGetRealtimeSensorData(WellInfoDict,
                                                        UserDateRange_Sync, 
                                                        hours=0.5, 
                                                        show_progress=False, 
                                                        runOnStreamlit=False,
                                                        )
    MemLogger.checkpoint("realtime_downloaded", df=RTSensor_DF)
    RigActivity_DF = (IO_Data.getRigActivity(WellInfoDict, 
                    start_date="2000-01-01 00:00:01", 
                    end_date="2100-01-01 00:00:01"))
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
    Override_df = IO_Data.DomeOverrideActivity_Get(WellInfoDict)
    RTSensor_DF = Activity.Override(RTSensor_DF, Override_df)
    MemLogger.checkpoint("override_applied", df=RTSensor_DF, override_rows=len(Override_df))
    ActivitySummary_DF= Activity.groupActivity(RTSensor_DF , DrillActivityList='default')
    MemLogger.checkpoint("grouped", df=ActivitySummary_DF)
    ActivitySummary_DF = Activity.cleanFalseSensor(ActivitySummary_DF)
    # Stored rows back to the previous Connection, so the first stand of the
    # window is grouped (otherwise it loses its Stand Group ID on every sync).
    StandContext_DF = IO_Data.getStandContext(WellInfoDict, UserDateRange_Sync)
    ActivitySummary_DF = Activity.getStandLabel(ActivitySummary_DF, context_df=StandContext_DF)
    MemLogger.checkpoint("stand_labelled", df=ActivitySummary_DF)
    df_list.append(ActivitySummary_DF)

    # Keeps the Remarks and PIC already stored for these rows
    IO_Data.replaceActivitySummaryData(WellInfoDict, UserDateRange_Sync, ActivitySummary_DF)
    

    # Convert the DataFrame to HTML
    html_content = getHTML_Table(df_list)
    
    return HTMLResponse(content=html_content)

@app.get("/hello/",response_class=HTMLResponse)
def hello_func():
    return "Hello"



### Override Activity Table API
from PDU_Func.TableFile import TableFile
# One FastAPI serves several versions of the Streamlit app. Reason came with v5: the other
# versions do not send it, and the rows they made have an empty Reason.
OVERRIDE_TABLE = TableFile('Data/OverrideActivity_TABLE.parquet', defaults={'Reason': ''})
SECTION_TABLE = TableFile('Data/SectionParams_TABLE.parquet', columns=[
    'wid', 'DateTime', 'SectionSize', 'InSlipThreshold', 'InSlipRunCasingThreshold', 'PIC'])

class Insert_OverrideActivityDataModel(BaseModel):
    # Define the structure of your JSON data here
    # For example:
    wid: int
    StartDateTime: str
    EndDateTime : str
    LABEL_ACTIVITY : str
    LABEL_SUBACTIVITY : str
    PIC : str
    Reason : Optional[str] = None
class Get_OverrideActivityDataModel(BaseModel):
    wid:int
    cid:int

class Delete_OverrideActivityDataModel(BaseModel):
    wid:int
    StartDateTime: str
    EndDateTime : str



def convert_datetime_column(df, column_list, datetime_format = "%Y-%m-%dT%H:%M:%S.%f"):
    for column_name in column_list:
        try:
            # Convert the column to datetime using the provided format
            df[column_name] = pd.to_datetime(df[column_name], format=datetime_format)
            # Reformat the datetime to the desired string format
            df[column_name] = df[column_name].dt.strftime("%Y-%m-%d %H:%M:%S")
            
        except:
            pass
    return df
        # print(f"An error occurred: {e}")


@app.post("/override-activity-table/insert/")
def override_activity_insert(data: Insert_OverrideActivityDataModel):
    insert_df = pd.DataFrame.from_records([data.model_dump()])
    insert_df = convert_datetime_column(insert_df, ['StartDateTime', 'EndDateTime'])
    OVERRIDE_TABLE.change(insert_df=insert_df)
    return {"message": "Data inserted successfully"}

@app.post("/override-activity-table/delete/")
def override_activity_delete(data: Delete_OverrideActivityDataModel):
    OVERRIDE_TABLE.change(delete=[data.model_dump()])
    return {"message": "Data deleted successfully"}

class Change_OverrideActivityDataModel(BaseModel):
    delete: List[Delete_OverrideActivityDataModel] = []
    insert: List[Insert_OverrideActivityDataModel] = []

@app.post("/override-activity-table/change/")
def override_activity_change(data: Change_OverrideActivityDataModel):
    """All changes of one Submit in one step: first the delete, then the insert."""
    insert_df = None
    if data.insert:
        insert_df = convert_datetime_column(pd.DataFrame.from_records([r.model_dump() for r in data.insert]),
                                            ['StartDateTime', 'EndDateTime'])
    deleted, added = OVERRIDE_TABLE.change([r.model_dump() for r in data.delete], insert_df)
    return {"deleted": deleted, "added": added}


@app.post("/override-activity-table/get/")
def override_activity_get(data: Get_OverrideActivityDataModel):
    list_col_str = 'StartDateTime'
    WellInfoDict = data.model_dump()
    OverrideActivity_df = OVERRIDE_TABLE.read()
    OverrideActivity_df = OverrideActivity_df[OverrideActivity_df['wid'] == WellInfoDict['wid']]
    if OverrideActivity_df.empty:
        empty_data = {col: [] for col in ['wid', 'StartDateTime', 'EndDateTime', 'LABEL_ACTIVITY', 'LABEL_SUBACTIVITY', 'PIC', 'Reason']}
        return empty_data
    return OverrideActivity_df.to_dict(orient='records')



### Latest operation of every well, for the Welcome page of the app
from PDU_Func import WellStatus
STATUS_TABLE = TableFile('Data/WellStatus_TABLE.parquet', columns=WellStatus.COLUMNS)

def update_well_status(WellInfoDict):
    """After a sync or recalculation, when its answer is already sent: a problem here never
    makes a sync fail. Only reads from DOME."""
    wid = int(WellInfoDict['wid'])
    try:
        status = WellStatus.make(wid, AppLog.now().replace(tzinfo=None), WellInfoDict['ActiveDate'])
        if status:
            STATUS_TABLE.change(delete=[{"wid": wid}], insert_df=pd.DataFrame([status]))
    except Exception as e:
        AppLog.exception("well_status_failed", e, wid=wid)

class Get_WellStatusDataModel(BaseModel):
    wids: List[int]

@app.post("/well-status/get/")
def well_status_get(data: Get_WellStatusDataModel):
    """The stored status of these wells. A well that had no sync yet is not in the answer."""
    df = STATUS_TABLE.read()
    return json.loads(df[df['wid'].isin(data.wids)].to_json(orient='records'))



### Section Params Table API
class Insert_SectionParamsDataModel(BaseModel):
    # Define the structure of your JSON data here
    # For example:
    wid: int
    DateTime : str
    SectionSize : str
    InSlipThreshold : float
    InSlipRunCasingThreshold : float
    PIC : str
class Get_SectionParamsDataModel(BaseModel):
    wid:int
    cid:int
class Delete_SectionParamsDataModel(BaseModel):
    wid: int
    DateTime : str
    SectionSize : str
    InSlipThreshold : float
    InSlipRunCasingThreshold : float
    PIC : str

@app.post("/section-params-table/insert/")
def section_params_insert(data: Insert_SectionParamsDataModel):
    insert_df = pd.DataFrame.from_records([data.model_dump()])
    insert_df['InSlipRunCasingThreshold'] = insert_df['InSlipRunCasingThreshold'].fillna(-999999)
    SECTION_TABLE.change(insert_df=insert_df)
    return {"message": "Data inserted successfully"}

@app.post("/section-params-table/delete/")
def section_params_delete(data: Delete_SectionParamsDataModel):
    SECTION_TABLE.change(delete=[data.model_dump()])
    return {"message": "Data deleted successfully"}

class Change_SectionParamsDataModel(BaseModel):
    delete: List[Delete_SectionParamsDataModel] = []
    insert: List[Insert_SectionParamsDataModel] = []

@app.post("/section-params-table/change/")
def section_params_change(data: Change_SectionParamsDataModel):
    """All changes of one Submit in one step: first the delete, then the insert."""
    insert_df = pd.DataFrame.from_records([r.model_dump() for r in data.insert]) if data.insert else None
    deleted, added = SECTION_TABLE.change([r.model_dump() for r in data.delete], insert_df)
    return {"deleted": deleted, "added": added}
@app.post("/section-params-table/get/")
def section_params_get(data: Get_SectionParamsDataModel):
    list_col_str = 'DateTime'
    WellInfoDict = data.model_dump()
    empty_data = {col: [] for col in ['wid',
                                      'DateTime',
                                      'SectionSize',
                                      'InSlipThreshold',
                                      'InSlipRunCasingThreshold',
                                      'PIC']}
    SectionParams_df = SECTION_TABLE.read()
    SectionParams_df = SectionParams_df[SectionParams_df['wid'] == WellInfoDict['wid']]
    if SectionParams_df.empty:
        return empty_data
    return SectionParams_df.to_dict(orient='records')
@app.post("/section-params-table/getUniqueSectionSize/")
def get_unique_section_size(data: Get_SectionParamsDataModel):
    WellInfoDict = data.model_dump()

    SectionParams_df = SECTION_TABLE.read()
    SectionParams_df = SectionParams_df[SectionParams_df['wid'] == WellInfoDict['wid']]
    
    # Handle empty result
    if SectionParams_df.empty:
        return {"SectionSize": []}
    
    # Get unique SectionSize values
    unique_sizes = SectionParams_df['SectionSize'].dropna().unique().tolist()
    
    return {"SectionSize": unique_sizes}
@app.get("/get_company/")
def getAvailableCompanyDF():
    url_pdu_api = getURLAPI_pdu()
    GetCompAPI = f"{url_pdu_api}rtdc/get_company/" 
    CompName_JSON = requests.get(GetCompAPI, timeout=IO_Data._timeout()).json()
    return CompName_JSON


@app.get("/get_well/")
def getAvailableWellDF(cid: int):
    url_pdu_api = getURLAPI_pdu()
    GetAvailableWellAPI =  f"{url_pdu_api}rtdc/get_well?cid=" + str(cid)
    AvailableWell_JSON = requests.get(GetAvailableWellAPI, timeout=IO_Data._timeout()).json()
    return AvailableWell_JSON

@app.post("/ActivitySummary/delete/")
def deleteActivitySummary(wid: int, ID_or_timestart:str):
    print(ID_or_timestart)
    url_pdu_api = getURLAPI_pdu()
    TableAPI = f"{url_pdu_api}rtdc/ActivitySummary/delete"
    response = (
        requests.post(
            TableAPI, timeout=IO_Data._timeout(),
            data=json.dumps(
                            {
                                "wid": wid,
                                "time_start":str(ID_or_timestart)
                            },
                            indent = 4
                        ) 
            )
    )
    return response
#########################################################################################
################################ Version 2 ##############################################
#########################################################################################

@app.get("/v2/get-remarks/")
def v2_get_remarks(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    Remarks_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    Remarks_df = Activity.getRemarks(Remarks_df)
    if Remarks_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Remarks available", "item_id": {'wid':wid, 'cid':cid}}
        )
    return Remarks_df.astype(str).to_dict(orient='records')


@app.get("/v2/get-activity-duration/")
def v2_get_activity_duration(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ActivityType: Literal["activity", "subactivity"] = Query(None, title="type"),
               ):

    if ActivityType == "activity":
        ColumnName = 'LABEL_Activity'
    elif ActivityType == "subactivity":
        ColumnName = 'LABEL_SubActivity'
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()


    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ActSum_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    DurationCol = 'Duration'

    ActSum_df[DurationCol] = ActSum_df[DurationCol].astype(float)
    SumDuration_DF = (ActSum_df.groupby([ColumnName])[DurationCol].sum().reset_index())
    if SumDuration_DF.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Activity available", "item_id": {'wid':wid, 'cid':cid}}
        )
    return SumDuration_DF.astype(str).to_dict(orient='records')


@app.get("/v2/get-activity-drilling-meterage/")
def v2_get_activity_drilling_meterage(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ActSum_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    ActSum_df['DrillingMeterage'] = ActSum_df['DrillingMeterage'].astype(float)
    # Group by the new 'Date' column and sum the 'DrillingMeterage'
    ActSum_df['Date'] = pd.to_datetime(ActSum_df['Date']).dt.date
    DrilingMeterage_df = ActSum_df.groupby('Date')['DrillingMeterage'].sum().reset_index()
    return DrilingMeterage_df.astype(str).to_dict(orient='records')

@app.get("/v2/get-bitdepth-vs-time")
def v2_get_bitdepth_vs_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    BitDepthTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    BitDepthTime_df = BitDepthTime_df[['StartDateTime', 'EndDateTime', 'Bit_Depth_avg', 'LABEL_Activity', 'LABEL_SubActivity', ]]
    return BitDepthTime_df.to_dict(orient='records')
@app.get("/v2/get-flattime")
def v2_get_flattime(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    FlatTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    DrillActivityList = ["DRILLING FORMATION"]
    FlatTime_df = FlatTime_df[~FlatTime_df['LABEL_Activity'].isin(DrillActivityList)]
    FlatTime_df = FlatTime_df[['StartDateTime', 'EndDateTime', 'Duration', 'LABEL_Activity', 'LABEL_SubActivity', ]]
    # Make sure StartDateTime and EndDateTime are datetime types
    FlatTime_df['StartDateTime'] = pd.to_datetime(FlatTime_df['StartDateTime'])
    FlatTime_df['EndDateTime'] = pd.to_datetime(FlatTime_df['EndDateTime'])
    FlatTime_df['Duration'] = FlatTime_df['Duration'].astype(float)


    # Group by blocks of continuous LABEL_Activity
    grouped = FlatTime_df.groupby((FlatTime_df['LABEL_Activity'].shift() != FlatTime_df['LABEL_Activity']).cumsum())

    # Aggregate
    summary_df = grouped.agg({
        'StartDateTime': 'min',
        'EndDateTime': 'max',
        'Duration': 'sum',
        'LABEL_Activity': 'first',
        # 'LABEL_SubActivity': 'first'
    }).reset_index(drop=True)
    summary_df['Duration'] = summary_df['Duration'].astype(str)
    summary_df['StartDateTime'] = summary_df['StartDateTime'].dt.strftime('%Y-%m-%d %H:%M:%S')
    summary_df['EndDateTime'] = summary_df['EndDateTime'].dt.strftime('%Y-%m-%d %H:%M:%S')


    # for k,DF_Temp in FlatTime_df .groupby((FlatTime_df ['LABEL_Activity'].shift() != FlatTime_df ['LABEL_Activity']).cumsum()):






    return summary_df.to_dict(orient='records')


@app.get("/v2/get-activity-rop-per-stand/")
def v2_get_activity_rop_per_stand(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ROP_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    ROP_df = Activity.getROP_df(ROP_df)
    ROP_df.replace([np.inf, -np.inf], np.nan, inplace=True)
    ROP_df['ROP_OnBottom'].fillna(0, inplace=True)
    ROP_df['ROP_Stand'].fillna(0, inplace=True)

    df = pd.DataFrame(ROP_df)
    if df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Drilling available", "item_id": {'wid':wid, 'cid':cid}}
        )
    else:
        return df.astype(str).to_dict(orient='records')

@app.get("/v2/get_connection_time/")
def v2_get_connection_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ConnectionTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    # print(ConnectionTime_df['LABEL_ConnectionActivity'].to_csv("Connection.csv"))
    ConnectionTime_df = Activity.getConnectionTime_df(ConnectionTime_df)
    if ConnectionTime_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Connection Time available", "item_id": {'wid':wid, 'cid':cid}})

    return ConnectionTime_df.astype(str).to_dict(orient='records')

@app.get("/v2/get-activity-stand-time/")
def v2_get_activity_stand_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    StandTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    StandTime_df = Activity.getStandTime_df(StandTime_df)
    if StandTime_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Stand Time available", "item_id": {'wid':wid, 'cid':cid}}
        )
    return StandTime_df.astype(str).to_dict(orient='records')

@app.get("/v2/get-activity-bha-trip-breakdown/")
def v2_get_BHA_trip_breakdown(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    BHA_Trip_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    BHA_Trip_df = Activity.getBHA_TripBreakdown_df(BHA_Trip_df)
    if BHA_Trip_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No BHA Trip available", "item_id": {'wid':wid, 'cid':cid}}
        )
    return BHA_Trip_df.astype(str).to_dict(orient='records')

@app.get("/v2/get-casing-trip-time/")
def v2_get_casing_trip_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    CasingTrip_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    CasingTrip_df = Activity.GroupCasingJoint(CasingTrip_df)
    CasingTrip_df = Activity.getCasingTrip_df(CasingTrip_df)
    if CasingTrip_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Casing Trip available", "item_id": {'wid':wid, 'cid':cid}}
        )
    return CasingTrip_df.astype(str).to_dict(orient='records')

@app.get("/v2/get-casing-trip-breakdown-time/")
def v2_get_casing_trip_breakdown_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    CasingTripBreakdown_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    CasingTripBreakdown_df = Activity.GroupCasingJoint(CasingTripBreakdown_df)
    CasingTripBreakdown_df = Activity.getCasingTripBreakdown_df(CasingTripBreakdown_df)
    if CasingTripBreakdown_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Casing Trip Breakdown available", "item_id": {'wid':wid, 'cid':cid}}
        )


    return CasingTripBreakdown_df.astype(str).to_dict(orient='records')





#########################################################################################
################################ Version 3 ##############################################
#########################################################################################

@app.get("/v3/get-remarks/")
def v3_get_remarks(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               SectionSize: str = Query("", title="SectionSize"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    Remarks_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        Remarks_df = Remarks_df[Remarks_df['Section'] == SectionSize]
    Remarks_df = Activity.getRemarks(Remarks_df)
    if Remarks_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Remarks available", "item_id": {'wid':wid, 'cid':cid}}
        )
    return Remarks_df.astype(str).to_dict(orient='records')


@app.get("/v3/get-activity-duration/")
def v3_get_activity_duration(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               ActivityType: Literal["activity", "subactivity"] = Query(None, title="type"),
               SectionSize: str = Query("", title="SectionSize"),
               ):

    if ActivityType == "activity":
        ColumnName = 'LABEL_Activity'
    elif ActivityType == "subactivity":
        ColumnName = 'LABEL_SubActivity'
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()


    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ActSum_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    DurationCol = 'Duration'
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        ActSum_df = ActSum_df[ActSum_df['Section'] == SectionSize]

    ActSum_df[DurationCol] = ActSum_df[DurationCol].astype(float)
    SumDuration_DF = (ActSum_df.groupby([ColumnName])[DurationCol].sum().reset_index())
    if SumDuration_DF.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Activity available", "item_id": {'wid':wid, 'cid':cid}}
        )
    return SumDuration_DF.astype(str).to_dict(orient='records')


@app.get("/v3/get-activity-drilling-meterage/")
def v3_get_activity_drilling_meterage(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               SectionSize: str = Query("", title="SectionSize"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ActSum_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        ActSum_df = ActSum_df[ActSum_df['Section'] == SectionSize]
    ActSum_df['DrillingMeterage'] = ActSum_df['DrillingMeterage'].astype(float)
    # Group by the new 'Date' column and sum the 'DrillingMeterage'
    ActSum_df['Date'] = pd.to_datetime(ActSum_df['Date']).dt.date
    DrilingMeterage_df = ActSum_df.groupby('Date')['DrillingMeterage'].sum().reset_index()
    return DrilingMeterage_df.astype(str).to_dict(orient='records')

@app.get("/v3/get-bitdepth-vs-time")
def v3_get_bitdepth_vs_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               SectionSize: str = Query("", title="SectionSize"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    BitDepthTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        BitDepthTime_df = BitDepthTime_df[BitDepthTime_df['Section'] == SectionSize]
    BitDepthTime_df = BitDepthTime_df[['StartDateTime', 'EndDateTime', 'Bit_Depth_avg', 'LABEL_Activity', 'LABEL_SubActivity', ]]
    return BitDepthTime_df.to_dict(orient='records')
@app.get("/v3/get-flattime")
def v3_get_flattime(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               SectionSize: str = Query("", title="SectionSize"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    FlatTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        FlatTime_df = FlatTime_df[FlatTime_df['Section'] == SectionSize]
    DrillActivityList = ["DRILLING FORMATION"]
    FlatTime_df = FlatTime_df[~FlatTime_df['LABEL_Activity'].isin(DrillActivityList)]
    FlatTime_df = FlatTime_df[['StartDateTime', 'EndDateTime', 'Duration', 'LABEL_Activity', 'LABEL_SubActivity', ]]
    # Make sure StartDateTime and EndDateTime are datetime types
    FlatTime_df['StartDateTime'] = pd.to_datetime(FlatTime_df['StartDateTime'])
    FlatTime_df['EndDateTime'] = pd.to_datetime(FlatTime_df['EndDateTime'])
    FlatTime_df['Duration'] = FlatTime_df['Duration'].astype(float)


    # Group by blocks of continuous LABEL_Activity
    grouped = FlatTime_df.groupby((FlatTime_df['LABEL_Activity'].shift() != FlatTime_df['LABEL_Activity']).cumsum())

    # Aggregate
    summary_df = grouped.agg({
        'StartDateTime': 'min',
        'EndDateTime': 'max',
        'Duration': 'sum',
        'LABEL_Activity': 'first',
        # 'LABEL_SubActivity': 'first'
    }).reset_index(drop=True)
    summary_df['Duration'] = summary_df['Duration'].astype(str)
    summary_df['StartDateTime'] = summary_df['StartDateTime'].dt.strftime('%Y-%m-%d %H:%M:%S')
    summary_df['EndDateTime'] = summary_df['EndDateTime'].dt.strftime('%Y-%m-%d %H:%M:%S')


    # for k,DF_Temp in FlatTime_df .groupby((FlatTime_df ['LABEL_Activity'].shift() != FlatTime_df ['LABEL_Activity']).cumsum()):






    return summary_df.to_dict(orient='records')


@app.get("/v3/get-activity-rop-per-stand/")
def v3_get_activity_rop_per_stand(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               SectionSize: str = Query("", title="SectionSize"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ROP_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        ROP_df = ROP_df[ROP_df['Section'] == SectionSize]
    ROP_df = Activity.getROP_df(ROP_df)
    ROP_df.replace([np.inf, -np.inf], np.nan, inplace=True)
    ROP_df['ROP_OnBottom'].fillna(0, inplace=True)
    ROP_df['ROP_Stand'].fillna(0, inplace=True)

    df = pd.DataFrame(ROP_df)
    if df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Drilling available", "item_id": {'wid':wid, 'cid':cid}}
        )
    else:
        return df.astype(str).to_dict(orient='records')

@app.get("/v3/get_connection_time/")
def v3_get_connection_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               SectionSize: str = Query("", title="SectionSize"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    ConnectionTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        ConnectionTime_df = ConnectionTime_df[ConnectionTime_df['Section'] == SectionSize]
    # print(ConnectionTime_df['LABEL_ConnectionActivity'].to_csv("Connection.csv"))
    ConnectionTime_df = Activity.getConnectionTime_df(ConnectionTime_df)
    if ConnectionTime_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Connection Time available", "item_id": {'wid':wid, 'cid':cid}})

    return ConnectionTime_df.astype(str).to_dict(orient='records')

@app.get("/v3/get-activity-stand-time/")
def v3_get_activity_stand_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               SectionSize: str = Query("", title="SectionSize"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    StandTime_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        StandTime_df = StandTime_df[StandTime_df['Section'] == SectionSize]
    StandTime_df = Activity.getStandTime_df(StandTime_df)
    if StandTime_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Stand Time available", "item_id": {'wid':wid, 'cid':cid}}
        )
    return StandTime_df.astype(str).to_dict(orient='records')

@app.get("/v3/get-activity-bha-trip-breakdown/")
def v3_get_BHA_trip_breakdown(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               SectionSize: str = Query("", title="SectionSize"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    BHA_Trip_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        BHA_Trip_df = BHA_Trip_df[BHA_Trip_df['Section'] == SectionSize]
    BHA_Trip_df = Activity.getBHA_TripBreakdown_df(BHA_Trip_df)
    if BHA_Trip_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No BHA Trip available", "item_id": {'wid':wid, 'cid':cid}}
        )
    return BHA_Trip_df.astype(str).to_dict(orient='records')

@app.get("/v3/get-casing-trip-time/")
def v3_get_casing_trip_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               SectionSize: str = Query("", title="SectionSize"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    CasingTrip_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        CasingTrip_df = CasingTrip_df[CasingTrip_df['Section'] == SectionSize]
    CasingTrip_df = Activity.GroupCasingJoint(CasingTrip_df)
    CasingTrip_df = Activity.getCasingTrip_df(CasingTrip_df)
    if CasingTrip_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Casing Trip available", "item_id": {'wid':wid, 'cid':cid}}
        )
    return CasingTrip_df.astype(str).to_dict(orient='records')

@app.get("/v3/get-casing-trip-breakdown-time/")
def v3_get_casing_trip_breakdown_time(wid: int = Query(None, title="wid"), 
               cid: int = Query(None, title="cid"), 
               StartDateTime: str = Query(None, title="StartDateTime"),
               EndDateTime: str = Query(None, title="EndDateTime"),
               SectionSize: str = Query("", title="SectionSize"),
               ):
    UserDateRange = {
    "StartDateTime": datetime.datetime.strptime(StartDateTime, '%Y-%m-%d %H:%M:%S'),
    "EndDateTime": datetime.datetime.strptime(EndDateTime, '%Y-%m-%d %H:%M:%S')
    }
    UserDateRange['StartDate'] = UserDateRange['StartDateTime'].date()
    UserDateRange['StartTime'] = UserDateRange['StartDateTime'].time()
    UserDateRange['EndDate'] = UserDateRange['EndDateTime'].date()
    UserDateRange['EndTime'] = UserDateRange['EndDateTime'].time()
    WellInfoDict = IO_Data.getWellInfoDict_byID(cid, wid)
    CasingTripBreakdown_df = IO_Data.DomeGetActivitySummaryData(WellInfoDict, UserDateRange)
    if SectionSize:  # Will skip if empty string
        SectionSize = re.sub(r'\\"', '"', SectionSize)
        CasingTripBreakdown_df = CasingTripBreakdown_df[CasingTripBreakdown_df['Section'] == SectionSize]
    CasingTripBreakdown_df = Activity.GroupCasingJoint(CasingTripBreakdown_df)
    CasingTripBreakdown_df = Activity.getCasingTripBreakdown_df(CasingTripBreakdown_df)
    if CasingTripBreakdown_df.empty:
        raise HTTPException(
            status_code=404,
            detail={"error": "No Casing Trip Breakdown available", "item_id": {'wid':wid, 'cid':cid}}
        )


    return CasingTripBreakdown_df.astype(str).to_dict(orient='records')





