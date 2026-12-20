"""Date range and sensor data shared by the Activity mapping and Activity override pages."""
from datetime import datetime, timedelta

import streamlit as st

from PDU_Func import Activity, AppLog, IO_Data, OverrideLogic

MAX_RANGE = timedelta(hours=48)

# ---------------------------------------------------------------------------
# Realtime sensor data cache (result level, in memory, shared by all sessions)
#
# The parquet cache in IO_Data avoids re-downloading chunks from DOME, but every
# rerun still loops over all chunks, concatenates and interpolates. This caches
# the finished DataFrame so a rerun or reconnect with the same well and range
# returns immediately.
# - Ranges ending in the last 2 hours (live well) expire after 5 minutes,
#   matching the "IsStillUpdate" rule in IO_Data.DomeGetRealtimeSensorData.
# - Fully historical ranges expire after 1 hour.
# - "Refresh data" in the sidebar clears both caches.
# ---------------------------------------------------------------------------
REALTIME_CACHE_TTL_LIVE = 300        # seconds
REALTIME_CACHE_TTL_HISTORY = 3600    # seconds
REALTIME_CACHE_MAX_ENTRIES = 8       # per cache; one entry can be ~10-100 MB
REALTIME_LIVE_WINDOW = timedelta(hours=2)


class NoData(Exception):
    """No sensor data in the range. An exception, so the empty answer is not cached."""


def _download_realtime(wid, active_date, end_date, start, end):
    # Only the keys DomeGetRealtimeSensorData reads. Plain arguments keep the
    # cache key hashable (WellInfoDict['RigName'] is a pandas Series).
    well_info = {'wid': wid, 'ActiveDate': active_date, 'EndDate': end_date}
    date_range = {'StartDate': start.date(), 'StartTime': start.time(), 'EndDate': end.date(), 'EndTime': end.time()}
    # runOnStreamlit=False: no per-chunk progress bar inside a cached function.
    # return_gaps: without data it answers None instead of stopping the page.
    rows, _ = IO_Data.DomeGetRealtimeSensorData(well_info, date_range, hours=0.5, show_progress=False,
                                                runOnStreamlit=False, return_gaps=True)
    if rows is None or rows.empty:
        raise NoData()
    return rows


cache_realtime_history = st.cache_data(ttl=REALTIME_CACHE_TTL_HISTORY, max_entries=REALTIME_CACHE_MAX_ENTRIES,
                                       show_spinner="Loading the realtime sensor data...")(_download_realtime)


@st.cache_data(ttl=REALTIME_CACHE_TTL_LIVE, max_entries=REALTIME_CACHE_MAX_ENTRIES,
               show_spinner="Loading the realtime sensor data...")
def cache_realtime_live(wid, active_date, end_date, start, end):
    return _download_realtime(wid, active_date, end_date, start, end)


def clear():
    """Read the sensor data from DOME again."""
    cache_realtime_history.clear()
    cache_realtime_live.clear()


def loadRealtime(WellInfoDict, start, end):
    """Sensor data of the range, or None without any."""
    live = end >= datetime.now() - REALTIME_LIVE_WINDOW
    try:
        return (cache_realtime_live if live else cache_realtime_history)(
            int(WellInfoDict['wid']), WellInfoDict['ActiveDate'], WellInfoDict['EndDate'], start, end)
    except NoData:
        return None


def addLabels(RTSensor_DF, RigActivity_DF, SectionParams_DF):
    """The automatic Activity, SubActivity, Section Size and In-Slip Threshold."""
    # translateRigActivity2Activity changes the table it gets
    RTSensor_DF = Activity.addRigActivityLabel(RTSensor_DF, Activity.translateRigActivity2Activity(RigActivity_DF.copy()))
    RTSensor_DF = Activity.addSectionParams(RTSensor_DF, SectionParams_DF)
    return Activity.predictSubActivityLabel(RTSensor_DF, TripActivityList='default', DrillActivityList='default',
                                            OverrideActivityList='default')


def wellInfo():
    return IO_Data.call_or_stop("Loading the well info from DOME", IO_Data.getWellInfoDict, st.session_state['UserAuthDict'],
                                st.session_state['SelComp'], st.session_state['SelWell'])


def loadWellTables(WellInfoDict):
    """(Rig Activity, Section Params): what the automatic labels are made from."""
    return (
        IO_Data.call_or_stop("Loading the Rig Activity from DOME", IO_Data.getRigActivity, WellInfoDict),
        IO_Data.call_or_stop("Loading the Section Params from the FastAPI server", IO_Data.DomeSectionParamsTable_Get, WellInfoDict))


def load(WellInfoDict, start, end, RigActivity_DF, SectionParams_DF):
    """Sensor data with the automatic labels, so without overrides. None without sensor data."""
    RTSensor_DF = IO_Data.call_or_stop("Loading the sensor data from DOME", loadRealtime, WellInfoDict, start, end)
    return None if RTSensor_DF is None else addLabels(RTSensor_DF, RigActivity_DF, SectionParams_DF)


# ---- date range -----------------------------------------------------------------
# The range is kept in the URL with the same names as in v3 and v4, so links that were
# shared keep working and the Dashboard shows the same range.
def getRange(WellInfoDict):
    """(start, end) of the URL; without one, the active dates of the well."""
    def read(date_key, time_key, default):
        try:
            return datetime.fromisoformat(f"{st.query_params[date_key]} {st.query_params[time_key]}")
        except (KeyError, ValueError):
            return default
    end = min(datetime.strptime(WellInfoDict['EndDate'], '%Y-%m-%d').date(), datetime.today().date())
    return (read('StrtDateRT', 'StrtTimeRT', datetime.strptime(WellInfoDict['ActiveDate'], '%Y-%m-%d')),
            read('EndDateRT', 'EndTimeRT', datetime.combine(end, datetime.strptime('23:59', '%H:%M').time())))


def fillRange(start, end):
    """Fill in the dates. They count after Apply range."""
    for name, value in (('Strt', start), ('End', end)):
        st.query_params[f'{name}DateRT'], st.query_params[f'{name}TimeRT'] = f"{value:%Y-%m-%d}", f"{value:%H:%M:%S}"
        st.session_state[f'{name}DateRT'], st.session_state[f'{name}TimeRT'] = value.date(), value.time()


def setRange(start, end):
    """Show these hours on the pages."""
    fillRange(start, end)
    st.session_state['IsFormSubmit'] = True


def rangeProblem(start, end):
    """Why this range cannot be shown, or ""."""
    if start >= end:
        return "***Start*** must be less than ***End***. Please adjust the dates/times."
    if end - start > MAX_RANGE:
        return "Date range cannot be more than ***48 hours***. Please adjust the dates/times."
    return ""


def dataStatus(last):
    """Right part of the page header: are these the newest data?"""
    live = last >= AppLog.now().replace(tzinfo=None) - timedelta(minutes=30)
    return dict(status="Receiving data" if live else "Historical data", note=f"Last sample {last:%d %b %Y, %H:%M:%S}", live=live)


@st.cache_data(max_entries=24, show_spinner=False)
def applyOverrides(Base_DF, Overrides_DF):
    return OverrideLogic.apply(Base_DF, Overrides_DF)
