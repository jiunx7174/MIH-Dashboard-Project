"""The latest operation of a well, for the Welcome page of the app.

Made from the stored Activity Summary rows: what the well is doing now, since when, how
deep it is, and the totals of its last 24 hours. The FastAPI makes it after every sync and
keeps one row per well (Data/WellStatus_TABLE.parquet), so the app reads all wells in one
request. Without that table the app makes the same thing itself, see Page/Welcome.py.

Only reads from DOME. IO_Data.DomeGetActivitySummaryData is not used here on purpose: it
makes an empty table on DOME for a well that has none, and looking at a list must not.

This file must be the same in Streamlit_App_v3 and Streamlit_App_v5.
"""
import json

import pandas as pd

from PDU_Func import IO_Data

HOURS = 24                  # the totals are for the last 24 hours with data
RECENT = 6                  # activities in the list of latest operations
DRILLING = "DRILLING FORMATION"
COLUMNS = ["wid", "UpdatedAt", "LastUpdate", "Activity", "SubActivity", "ActivityStart", "IsStartKnown",
           "HoleDepth", "BitDepth", "Section", "Remarks", "Meterage", "OnBottomMinutes", "Connections",
           "ConnectionMinutes", "Minutes", "Recent"]


def _rows(wid, start, end):
    """Stored rows that lie completely between start and end."""
    response = IO_Data.DomeRequestGET(
        f"{IO_Data.getURLAPI_pdu()}rtdc/ActivitySummary/get_data",
        json.dumps({"wid": int(wid), "start": f"{start:%Y-%m-%d %H:%M:%S}", "end": f"{end:%Y-%m-%d %H:%M:%S}"}),
        timeout=IO_Data.HTTP_TIMEOUT_ACTSUM, _max_retries=2)
    rows = pd.DataFrame(dict(response.json()).get("result") or [])
    if rows.empty:
        return rows
    rows = rows.rename(columns=IO_Data.ActivitySummaryColumnRenameDict()["ColumnName"])
    rows["start"], rows["end"] = pd.to_datetime(rows["StartDateTime"]), pd.to_datetime(rows["EndDateTime"])
    return rows


def readRows(wid, now, active_from):
    """The rows of the last 24 hours with data, and the row that was going on when they began."""
    if IO_Data.DomeCheckTable(int(wid), "ActivitySummary").get("table") == 0:
        return pd.DataFrame()
    until = now + pd.Timedelta(days=1)          # the clock of a rig can be ahead
    for hours in (HOURS, 72, 24 * 14, 24 * 60):
        rows = _rows(wid, now - pd.Timedelta(hours=hours), until)
        if len(rows) or now - pd.Timedelta(hours=hours) <= active_from:
            break
    if rows.empty:
        return rows
    for hours in (2, 12, 72):
        first, begin = rows["start"].min(), rows["end"].max() - pd.Timedelta(hours=HOURS)
        if first <= begin + pd.Timedelta(minutes=1):
            break
        rows = pd.concat([_rows(wid, begin - pd.Timedelta(hours=hours), first), rows], ignore_index=True)
    return rows.drop_duplicates("StartDateTime").sort_values("start", ignore_index=True)


def summarize(rows):
    """One row for the status table, without wid and UpdatedAt. None without Activity Summary rows."""
    if rows.empty:
        return None
    rows = rows.sort_values("start", ignore_index=True)
    begin = rows["end"].max() - pd.Timedelta(hours=HOURS)

    def number(column):
        return pd.to_numeric(rows[column], errors="coerce").fillna(0.0)
    minutes = (rows["end"] - rows["start"].clip(lower=begin)).dt.total_seconds().clip(lower=0) / 60
    whole = (rows["end"] - rows["start"]).dt.total_seconds() / 60
    share = (minutes / whole.where(whole > 0)).fillna((rows["start"] >= begin).astype(float))   # of a row that began earlier
    connection = (rows["LABEL_Activity"] == DRILLING) & (rows["LABEL_SubActivity"] == "Connection") & (minutes > 0)

    blocks = rows.assign(minutes=whole).groupby((rows["LABEL_Activity"] != rows["LABEL_Activity"].shift()).cumsum()).agg(
        start=("start", "first"), end=("end", "last"), activity=("LABEL_Activity", "first"))
    last, now = rows.iloc[-1], blocks.iloc[-1]
    text = lambda value: "" if pd.isna(value) else str(value)
    stamp = lambda t: f"{t:%Y-%m-%d %H:%M:%S}"
    by_activity = minutes.groupby(rows["LABEL_Activity"]).sum()
    return {
        "LastUpdate": stamp(last["end"]), "Activity": text(last["LABEL_Activity"]), "SubActivity": text(last["LABEL_SubActivity"]),
        "ActivityStart": stamp(now["start"]),
        # the activity can have begun before the rows that were read
        "IsStartKnown": len(blocks) > 1,
        "HoleDepth": float(number("Hole_Depth_max").iloc[-1]), "BitDepth": float(number("Bit_Depth_avg").iloc[-1]),
        "Section": text(last.get("Section")), "Remarks": text(last.get("Remarks")),
        "Meterage": round(float((number("DrillingMeterage") * share).sum()), 2),
        "OnBottomMinutes": round(float(((number("RotateDrillingDuration") + number("SlideDrillingDuration")) * share).sum()), 2),
        "Connections": int(connection.sum()), "ConnectionMinutes": round(float(minutes[connection].sum()), 2),
        "Minutes": json.dumps({k: round(float(v), 1) for k, v in by_activity.items() if v > 0}),
        "Recent": json.dumps([[stamp(b.start), stamp(b.end), b.activity] for b in blocks.iloc[::-1].head(RECENT).itertuples()])}


def make(wid, now, active_from):
    """The status of one well, or None when it has no Activity Summary yet."""
    status = summarize(readRows(wid, pd.Timestamp(now), pd.Timestamp(active_from)))
    return None if status is None else {"wid": int(wid), "UpdatedAt": f"{now:%Y-%m-%d %H:%M:%S}", **status}
