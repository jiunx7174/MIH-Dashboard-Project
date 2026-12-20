"""Activity override logic for RTDC. There is no display code here, so other pages can reuse it.

How it works: the sensor data is never changed. Each override is one record (time window, new
Activity, new SubActivity, reason). The page shows the automatic labels "overwritten" by those records in
order, and the Activity Summary made from the result with the same steps as the sync.

Two kinds of records: the stored ones (Override table of the FastAPI) and the drafts of the user,
which are only in the session until Apply.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import pandas as pd

from PDU_Func import Activity

STEP = pd.Timedelta("5s")  # spacing between realtime data rows
AUTO = "Auto"
COLUMNS = ["StartDateTime", "EndDateTime", "LABEL_ACTIVITY", "LABEL_SUBACTIVITY", "PIC"]

DRILL_SUBS = ["Rotary Drilling", "Slide Drilling", "Reaming", "Wash Up/Down", "Connection"]
TRIP_SUBS = ["Wash Up/Down", "Reaming", "Moving", "Circulation", "Connection", "Stationary", "Other"]
CASING_SUBS = ["Moving", "Connection", "Other"]


def _activities() -> list[str]:
    return sorted({*Activity.getTripActivityList(), *Activity.getDrillActivityList(),
                   *Activity.getOverrideActivityList(), *Activity.getRunCasingActivityList()})


ACTIVITIES = _activities()
ALL_SUBS = sorted({*DRILL_SUBS, *TRIP_SUBS, *ACTIVITIES})


def subs_of(activity: str | None) -> list[str]:
    """SubActivity choices: the usual ones of this Activity first, then all others."""
    if not activity:
        return []
    if activity in Activity.getOverrideActivityList():      # the automatic label is the Activity itself
        usual = [activity]
    elif activity in Activity.getDrillActivityList():
        usual = DRILL_SUBS
    elif activity in Activity.getRunCasingActivityList():
        usual = CASING_SUBS
    else:
        usual = TRIP_SUBS
    return usual + [s for s in ALL_SUBS if s not in usual]


@dataclass
class Draft:
    number: int
    start: pd.Timestamp
    end: pd.Timestamp  # exclusive: the row at time == end is not overwritten
    activity: str
    sub: str
    previous: str  # summary of the window content before it was overwritten
    reason: str = ""


def combine(stored: pd.DataFrame, drafts: list[Draft] = (), removed=()) -> pd.DataFrame:
    """Overrides in the order they count: the stored ones without the removed windows, then the drafts."""
    rows = [(*o, "Override") for o in zip(*(stored[c] for c in COLUMNS[:4])) if (o[0], o[1]) not in removed]
    rows += [(d.start, d.end, d.activity, d.sub, f"Draft #{d.number}") for d in drafts if d.activity and d.sub and d.end > d.start]
    return pd.DataFrame(rows, columns=[*COLUMNS[:4], "Source"]).astype(
        {"StartDateTime": "datetime64[ns]", "EndDateTime": "datetime64[ns]"})


def apply(df: pd.DataFrame, overrides: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(sensor data, Activity Summary) with the overrides of combine() applied in order.

    The Activity and SubActivity of the sensor data are those of their Activity Summary row, so a block
    in the log is the same as a row in the table. The "Source" column tells where a label came from.
    """
    d = df.copy()
    d["Source"] = AUTO
    d["date"] = d["dt"].dt.date
    for o in overrides.itertuples():
        m = (d["dt"] >= o.StartDateTime) & (d["dt"] < o.EndDateTime)
        d.loc[m, ["Activity", "SubActivity", "Source"]] = o.LABEL_ACTIVITY, o.LABEL_SUBACTIVITY, o.Source
    r = Activity.cleanFalseSensor(Activity.groupActivity(d, DrillActivityList="default"))
    r = Activity.GroupCasingJoint(Activity.getStandLabel(r))
    r = r.rename(columns={"LABEL_Activity": "Activity", "LABEL_SubActivity": "SubActivity"})
    r["start"] = pd.to_datetime(r["StartDateTime"])
    r["end"] = r["start"].shift(-1).fillna(d["dt"].iloc[-1] + STEP)
    row = r["start"].searchsorted(d["dt"], side="right") - 1
    d["Activity"], d["SubActivity"] = r["Activity"].to_numpy()[row], r["SubActivity"].to_numpy()[row]
    # Casing joints are the stands of running casing
    r["Stand"] = r["Stand Group_Pred"].where(r["Stand Group_Pred"] != "", r["Stand Group_Pred_TRIP"])
    d["Stand"], d["Connection"] = r["Stand"].to_numpy()[row], r["LABEL_ConnectionActivity"].to_numpy()[row]
    source = d.groupby(row)["Source"]
    r["Source"] = source.first().where(source.nunique() == 1, "Mixed").to_numpy()
    return d.drop(columns=["LABEL_All", "date"]), r


def blocks(df: pd.DataFrame) -> pd.DataFrame:
    """One row for each consecutive Activity + SubActivity block."""
    block = ((df["Activity"] != df["Activity"].shift()) | (df["SubActivity"] != df["SubActivity"].shift())).cumsum()
    r = df.groupby(block, sort=False).agg(start=("dt", "first"), end=("dt", "last"), Activity=("Activity", "first"),
                                          SubActivity=("SubActivity", "first"))
    r["end"] += STEP
    return r.reset_index(drop=True)


def merge_activity(r: pd.DataFrame) -> pd.DataFrame:
    """blocks() or an Activity Summary without splitting by SubActivity."""
    return r.groupby((r["Activity"] != r["Activity"].shift()).cumsum(), sort=False).agg(
        start=("start", "first"), end=("end", "last"), Activity=("Activity", "first")).reset_index(drop=True)


MODE = ("Range", "SubActivity", "Activity")


def snap(df: pd.DataFrame, summary: pd.DataFrame, start, end, mode: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Fit the window to the selection mode.

    Range: as is. SubActivity / Activity: widened to the whole blocks the window touches.
    A block only grazed at the edge (less than half of it inside the window) is left out,
    unless there is no other block.
    """
    a, b = tidy(start, end, df)
    if mode == "Range":
        return a, b
    r = summary if mode == "SubActivity" else merge_activity(summary)
    hit = r[(r["start"] < b) & (r["end"] > a)]
    if len(hit) > 1:
        overlap = (hit["end"].clip(upper=b) - hit["start"].clip(lower=a)) / (hit["end"] - hit["start"])
        main = hit[overlap >= 0.5]
        hit = main if len(main) else hit.loc[[overlap.idxmax()]]
    return (hit["start"].min(), hit["end"].max()) if len(hit) else (a, b)


TIME_FORMAT = r"^(\d{4}-\d{2}-\d{2} )?\d{1,2}:\d{2}(:\d{2})?$"


def parse_time(text: str, ref: pd.Timestamp) -> pd.Timestamp | None:
    """Read "HH:MM:SS", "HH:MM" or the same after "YYYY-MM-DD ". A time alone takes its date from ref."""
    text = (text or "").strip()
    if not re.match(TIME_FORMAT, text):     # other formats are refused: 05/02 can be February or May
        return None
    try:
        return pd.Timestamp(text if "-" in text else f"{ref:%Y-%m-%d} {text}")
    except ValueError:
        return None


def check(d: Draft, need_reason: bool = False) -> str:
    """The problem with one draft, or "" when it is safe to apply."""
    if not (d.activity and d.sub):
        return "Choose the activity and subactivity"
    if d.end <= d.start:
        return "End must be after start"
    if need_reason and not d.reason.strip():
        return "Reason is empty"
    return ""


def join(windows) -> list[tuple]:
    """The windows in order of time. Those that touch or overlap become one; hours between them stay out."""
    result = []
    for a, b in sorted(windows):
        if result and a <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], b))
        else:
            result.append((a, b))
    return result


def inside(t: pd.Series, windows) -> pd.Series:
    """Which of these times are in one of the windows."""
    mask = pd.Series(False, index=t.index)
    for a, b in windows:
        mask |= (t >= a) & (t < b)
    return mask


def fill_windows(df: pd.DataFrame, windows) -> pd.DataFrame:
    """Duration of each Activity / SubActivity inside the windows, longest first."""
    w = df[inside(df["dt"], windows)]
    if w.empty:
        return pd.DataFrame(columns=["Activity", "SubActivity", "minutes"])
    return (w.groupby(["Activity", "SubActivity"]).size().mul(STEP.total_seconds() / 60)
            .rename("minutes").reset_index().sort_values("minutes", ascending=False))


def coverage(summary: pd.DataFrame, windows) -> pd.Series:
    """For each summary row: "Full" when it is wholly inside a window of join(), "Partial" when it overlaps, "" otherwise."""
    result = pd.Series("", index=summary.index, dtype=object)
    for start, end in windows:
        result[(summary["start"] < end) & (summary["end"] > start)] = "Partial"
    for start, end in windows:
        result[(summary["start"] >= start) & (summary["end"] <= end)] = "Full"
    return result


def tidy(start, end, df: pd.DataFrame) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Round the window to the 5-second data grid and keep it within the data range."""
    a, b = sorted((pd.Timestamp(start), pd.Timestamp(end)))
    a, b = a.floor(STEP), b.ceil(STEP)
    begin, finish = df["dt"].iloc[0], df["dt"].iloc[-1] + STEP
    a, b = min(max(a, begin), finish - STEP), min(b, finish)
    return (a, b) if b > a else (a, a + STEP)


def plan(wid, stored: pd.DataFrame, drafts: list[Draft], removed, pic: str) -> dict:
    """What Apply has to do, without doing it yet, for Override.saveOverrideChanges.

    Returns a dict: delete and insert (rows for the FastAPI), ranges [(start, end)] to
    recalculate, changes and problems as text for the user. The FastAPI finds a row by its
    start and end, so a draft with the window of a stored override replaces that one.

    stored has a Reason column only when the FastAPI keeps reasons; then every draft needs one.
    The reason is always sent: an older FastAPI ignores it."""
    need_reason = "Reason" in stored
    text = lambda t: f"{t:%Y-%m-%d %H:%M:%S}"
    windows = list(zip(stored["StartDateTime"], stored["EndDateTime"]))
    labels = {}
    for w, act, sub in zip(windows, stored["LABEL_ACTIVITY"], stored["LABEL_SUBACTIVITY"]):
        labels[w] = f"{act} / {sub}"
    last = {(d.start, d.end): d.number for d in drafts}     # of two drafts with one window, the later wins
    new = [d for d in drafts if last[(d.start, d.end)] == d.number]
    replaced = [w for w in last if w in labels]
    result = {"delete": [], "insert": [], "ranges": [], "changes": [],
              "problems": [f"Row #{d.number}: {check(d, need_reason)}." for d in drafts if check(d, need_reason)]}
    for w in dict.fromkeys([*(w for w in removed if w in labels), *replaced]):
        result["delete"].append({"wid": int(wid), "StartDateTime": text(w[0]), "EndDateTime": text(w[1])})
        result["ranges"].append((text(w[0]), text(w[1])))
        if w not in last:
            result["changes"].append(f"Remove: {labels[w]}, {text(w[0])} - {text(w[1])}")
    for d in new:
        w = (d.start, d.end)
        result["insert"].append({"wid": int(wid), "StartDateTime": text(d.start), "EndDateTime": text(d.end),
                                 "LABEL_ACTIVITY": d.activity, "LABEL_SUBACTIVITY": d.sub, "PIC": str(pic),
                                 "Reason": d.reason.strip()})
        result["ranges"].append((text(d.start), text(d.end)))
        result["changes"].append((f"Change: {labels[w]} to " if w in labels else "Add: ")
                                 + f"{d.activity} / {d.sub}, {text(d.start)} - {text(d.end)}"
                                 + (f". Reason: {d.reason.strip()}" if d.reason.strip() and need_reason else ""))
    return result
