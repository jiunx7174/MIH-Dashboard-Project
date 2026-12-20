"""The override part of the Activity mapping page (see ActivityMapping): what is selected, the Override tab on the
right, and the Override table below.

  1. Select  : with the Override tab open, choose how to select (Window range, SubActivity, Activity), then drag a box
               or click in the log. Or tick rows in the Activity summary; that also works with another tab open. Each
               ticked row is a window of its own: the hours between them are not selected.
  2. Collect : "Add to override table" adds one row for each window. It is not applied yet, but the log and the
               Activity summary show the result at once (this can be turned off to compare). Cancel on an applied
               override is collected in the same way.
  3. Apply   : asks to confirm, then saves all changes in one request and recalculates their hours in the background
               (see SaveStatus).

Applied overrides are the rows of the FastAPI Override table. Pending changes are only in the session, per well.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import pdu_ui as ui
from Page import Override
from Page.SubPage import SaveStatus, WellData
from PDU_Func import OverrideLogic as logic

SCALES = {"30 min": pd.Timedelta(minutes=30), "2 h": pd.Timedelta(hours=2), "6 h": pd.Timedelta(hours=6),
          "24 h": pd.Timedelta(hours=24), "48 h": pd.Timedelta(hours=48)}
MODE_NAMES = {"Range": "Window range", "SubActivity": "SubActivity", "Activity": "Activity"}
QUICK_REASONS = ["Wrong detection", "Matches DDR", "Sensor data gap", "Company man request"]
DRAFT_COLOR = "#F7B299"
ss = st.session_state


# ---------- data of the page: ss.ovr_data, set by setData() ----------
def drafts() -> list[logic.Draft]:
    """Override table rows not applied yet."""
    return ss.setdefault(f"ovr_draft_{ss.ovr_data['wid']}", [])


def removed_windows() -> list[tuple]:
    """Windows (start, end) of applied overrides that Apply will remove."""
    return ss.setdefault(f"ovr_removed_{ss.ovr_data['wid']}", [])


def effective(pending: bool | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(sensor data, Activity Summary) with the overrides. pending: None follows the Show pending switch."""
    d = ss.ovr_data
    if pending is None:
        pending = ss.get("ovr_show_draft", True)
    overrides = logic.combine(d["stored"], drafts(), removed_windows()) if pending else logic.combine(d["stored"])
    return WellData.applyOverrides(d["base"], overrides)


def _stores_reason() -> bool:
    """False with an older FastAPI, whose Override table has no Reason column."""
    return "Reason" in ss.ovr_data["stored"]


def _reason() -> str:
    """Reason for the new override: the quick choice, the note, or both."""
    return " · ".join(x for x in (ss.get("ovr_reason_quick"), (ss.get("ovr_note") or "").strip()) if x)


def _new_number() -> int:
    ss.ovr_number = ss.get("ovr_number", 0) + 1
    return ss.ovr_number


def clock(t) -> str:
    """Always with the date, so a row can be read without looking at the range of the page."""
    return f"{pd.Timestamp(t):%Y-%m-%d %H:%M:%S}"


def _duration(a, b) -> str:
    s = max(int((pd.Timestamp(b) - pd.Timestamp(a)).total_seconds()), 0)
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return " ".join(x for x in (f"{h} h" if h else "", f"{m} min" if m else "", f"{sec} s" if sec else "") if x) or "0 s"


def _say(text: str, icon: str) -> None:
    """A short message for the user. Not shown at once: in a fragment, what a callback shows
    replaces the elements at the top of the page. ActivityMapping shows it."""
    ss.setdefault("ovr_say", []).append((text, icon))


# ---------- key versions: changing a key drops a widget's old selection ----------
VERSION = ("clock", "editor", "history")


def _version(name: str) -> int:
    return ss.setdefault("ovr_version", dict.fromkeys(VERSION, 0)).setdefault(name, 0)


def _refresh(*name: str) -> None:
    if not name or "summary" in name:       # this table keeps its key, only its ticks are dropped
        ss.ovr_checked, ss.ovr_summary_span = [], None
    for k in [k for k in name or VERSION if k != "summary"]:
        number = _version(k) + 1
        ss["ovr_version"][k] = number


# ---------- log view: scale and position ----------
def _data_bounds() -> tuple[pd.Timestamp, pd.Timestamp]:
    base = ss.ovr_data["base"]
    return base["dt"].iloc[0], base["dt"].iloc[-1] + logic.STEP


def scales() -> list[str]:
    """The scales that make sense for this range."""
    names = list(SCALES)
    return names[:max(names.index(_full_scale()), 1) + 1]


def _full_scale() -> str:
    """The shortest scale that shows the whole range."""
    begin, finish = _data_bounds()
    return next((k for k, v in SCALES.items() if v >= finish - begin), list(SCALES)[-1])


def view_range() -> tuple[pd.Timestamp, pd.Timestamp]:
    begin, finish = _data_bounds()
    width = min(SCALES[ss.get("ovr_scale") or _full_scale()], finish - begin)
    center = ss.get("ovr_center") or finish - width / 2
    v0 = min(max(center - width / 2, begin), finish - width)
    return v0, v0 + width


def shift_view(direction: int) -> None:
    v0, v1 = view_range()
    ss.ovr_center = v0 + (v1 - v0) / 2 + (v1 - v0) / 2 * direction


def to_windows(zoom: bool = False) -> None:
    """Move the log to what is selected. zoom: also choose a scale that fits it."""
    if not windows():
        return
    a, b = windows()[0][0], windows()[-1][1]
    ss.ovr_center = a + (b - a) / 2
    if zoom:
        ss.ovr_scale = next((k for k in scales() if SCALES[k] >= (b - a) * 1.2), _full_scale())
    if zoom or b - a > SCALES[ss.ovr_scale]:
        ss.ovr_zoom = ss.get("ovr_zoom", 0) + 1     # drops the zoom made by scrolling


# ---------- what is selected: one source of truth ----------
def windows() -> list[tuple]:
    """The selected hours as [(start, end)], in order of time and without overlap."""
    return ss.setdefault("ovr_windows", [])


def _set_windows(new: list[tuple], source: str = "", snap: bool = False) -> None:
    """snap: widen to whole blocks of the Select by mode. Other windows are used as they are."""
    df, summary = effective()
    mode = ss.get("ovr_mode", "Range")
    ss.ovr_windows = logic.join(logic.snap(df, summary, a, b, mode) if snap else logic.tidy(a, b, df) for a, b in new)
    _refresh(*[k for k in ("summary", "clock") if k != source])
    if source in ("log", "summary"):  # new window: fill New activity with the most common label in it
        content = logic.fill_windows(df, windows())
        if len(content):
            main = content.iloc[0]
            ss.ovr_act = main["Activity"] if main["Activity"] in logic.ACTIVITIES else None
            choices = logic.subs_of(ss.ovr_act)
            ss.ovr_sub = main["SubActivity"] if main["SubActivity"] in choices else (choices[0] if choices else None)
    v0, v1 = view_range()
    if source != "log" and not (v0 <= windows()[0][0] and windows()[-1][1] <= v1):
        to_windows()  # move the log only when something selected is out of view


def _show(a, b) -> None:
    begin, finish = _data_bounds()
    if b <= begin or a >= finish:
        _say(f"{a:%d %b %Y, %H:%M} is outside the range of this page. Change Start and End first.", icon=":material/info:")
        return
    _set_windows([(a, b)])


def _clear_windows() -> None:
    ss.ovr_windows = []
    _refresh("summary", "clock")


def fromLog() -> None:
    """A box or a click in the log. Without the Override tab, the log is only for reading."""
    if not ss.get("ovr_edit"):
        return
    sel = ss.ovr_log.selection
    if sel.get("box"):
        y = sel["box"][0]["y"]
        _set_windows([(min(y), max(y))], "log", snap=True)
    elif sel.get("points"):
        # Only the column of the chosen mode has points to click, see ActivityMapping._click_points.
        block = [p["customdata"] for p in sel["points"] if isinstance(p.get("customdata"), list)
                 and len(p["customdata"]) == 7 and p["customdata"][6] in ("Activity", "SubActivity")]
        if block:
            _set_windows([(block[0][4], block[0][5])], "log", snap=True)


def fromSummary(rows: list[int]) -> None:
    """The ticked rows of the Activity summary, each with its own hours."""
    ss.ovr_checked = [ss.ovr_summary_span[i] for i in rows]
    if ss.ovr_checked:
        _set_windows(ss.ovr_checked, "summary")
    else:
        _clear_windows()


def _from_clock(edge: int, key: str) -> None:
    t = logic.parse_time(ss[key], windows()[0][edge])
    if t is None:
        _say("Type the time as HH:MM:SS, or YYYY-MM-DD HH:MM:SS", icon=":material/error:")
        _refresh("clock")
        return
    _move_edge(edge, t)


def _shift(edge: int, seconds: int) -> None:
    _move_edge(edge, windows()[0][edge] + pd.Timedelta(seconds=seconds))


def _move_edge(edge: int, t: pd.Timestamp) -> None:
    a, b = windows()[0]          # only one window can be typed
    a, b = (t, b) if edge == 0 else (a, t)
    if b <= a:
        _say("End must be after start", icon=":material/error:")
        _refresh("clock")
        return
    _set_windows([(a, b)])


def _change_activity() -> None:
    choices = logic.subs_of(ss.ovr_act)
    ss.ovr_sub = choices[0] if choices else None


# ---------- override table ----------
def _previous(a, b) -> str:
    """Labels in the window before any pending change, for the Was column."""
    begin, finish = _data_bounds()
    if b <= a or a < begin or b > finish:
        return "Not in the range of this page"
    content = logic.fill_windows(effective(False)[0], [(a, b)])
    return ", ".join(f"{r.Activity} / {r.SubActivity} ({r.minutes:.1f} min)" for r in content.itertuples())


def _add() -> None:
    # Check again when the button is pressed. A disabled button is only a hint.
    act, sub = ss.get("ovr_act"), ss.get("ovr_sub")
    if not windows() or not act or not sub:
        _say("Select a window and the new activity first", icon=":material/error:")
        return
    if _stores_reason() and not _reason():
        _say("Pick a reason or write a note first", icon=":material/error:")
        return
    df, _ = effective(True)
    new = []
    for a, b in windows():
        content = logic.fill_windows(df, [(a, b)])
        if not ((content["Activity"] == act) & (content["SubActivity"] == sub)).all():
            new.append(logic.Draft(_new_number(), a, b, act, sub, _previous(a, b), _reason()))
    if not new:
        _say("The window already has that label", icon=":material/info:")
        return
    drafts().extend(new)
    ss.ovr_reason_quick, ss.ovr_note, ss.ovr_show_draft = None, "", True
    _clear_windows()
    _refresh("editor")
    numbers = ", ".join(f"#{d.number}" for d in new)
    _say(f"Row{'s' * (len(new) > 1)} {numbers} added to the override table. Not applied yet.", icon=":material/playlist_add:")


def _edit_draft(number_per_row: list[int], key: str) -> None:
    """Copy edits, new rows and deleted rows in the Override table to the drafts."""
    changes = ss[key]
    for position, edit in changes.get("edited_rows", {}).items():
        d = next(d for d in drafts() if d.number == number_per_row[int(position)])
        for col, value in edit.items():
            if col in ("Start", "End"):
                t = logic.parse_time(value, d.start if col == "Start" else d.end)
                if t is None:
                    _say(f"Row #{d.number}: type the time as HH:MM:SS, or YYYY-MM-DD HH:MM:SS", icon=":material/error:")
                    continue
                d.start, d.end = (t, d.end) if col == "Start" else (d.start, t)
                d.previous = _previous(d.start, d.end)
            elif col == "Activity":
                d.activity = value or ""
                if "SubActivity" not in edit:
                    d.sub = (logic.subs_of(value) or [""])[0]
            elif col == "SubActivity":
                d.sub = value or ""
            elif col == "Reason":
                d.reason = value or ""
    delete = {number_per_row[int(i)] for i in changes.get("deleted_rows", [])}
    drafts()[:] = [d for d in drafts() if d.number not in delete]
    for row in changes.get("added_rows", []):  # row typed in by hand
        begin, _ = _data_bounds()
        a0, b0 = windows()[0] if windows() else (begin, begin)     # without a window End = Start, so Check asks for the end
        a = logic.parse_time(row.get("Start"), a0) or a0
        b = logic.parse_time(row.get("End"), b0) or b0
        act = row.get("Activity") or ""
        sub = row.get("SubActivity") or (logic.subs_of(act) or [""])[0]
        drafts().append(logic.Draft(_new_number(), a, b, act, sub, _previous(a, b), row.get("Reason") or ""))
    _refresh("editor")


def _draft_action(number_per_row: list[int]) -> None:
    click = ss.ovr_action_draft
    d = next(d for d in drafts() if d.number == number_per_row[click.row])
    if "Remove" in click.label:
        drafts().remove(d)
        _refresh("editor")
    else:
        _show(d.start, d.end)


def _discard_all() -> None:
    drafts().clear()
    removed_windows().clear()
    _refresh("editor", "history")


def _cancel(window: tuple) -> None:
    """Collect the removal of an applied override; a second click takes it back."""
    if window in removed_windows():
        removed_windows().remove(window)
    else:
        removed_windows().append(window)
        _say("The override will be removed when you press Apply.", icon=":material/undo:")
    _refresh("history")


def _history_action(windows: list[tuple]) -> None:
    click = ss.ovr_action
    window = windows[click.row]
    if "Show" in click.label:
        _show(*window)
    else:
        _cancel(window)


def _confirm_apply() -> None:
    d = ss.ovr_data
    wid, info = d["wid"], d["info"]
    pic = ss['UserAuthDict']['data']['user_id']
    plan = logic.plan(wid, d["stored"], drafts(), removed_windows(), pic)
    ranges = [] if plan["problems"] else Override.mergeRanges(plan["ranges"])
    SaveStatus.confirm(SaveStatus.Request(
        info, "Apply overrides", ranges,
        preview=lambda: Override.previewRecalculate(info, ranges),
        func=lambda: Override.saveOverrideChanges(info, plan, pic),
        changes=plan["changes"], problems=plan["problems"],
        clear_keys=(f"ovr_draft_{wid}", f"ovr_removed_{wid}", "OverrideActivityTable_df")))


# ---------- Override tab ----------
def marks() -> list[tuple]:
    """(start, end, name, color, line width) of the overrides, for a dotted box in the log."""
    pending = ss.ovr_show_draft
    hidden = removed_windows() if pending else []
    stored = ss.ovr_data["stored"]
    result = [(a, b, "", ui.colors()["text"], 1.5) for a, b in zip(stored["StartDateTime"], stored["EndDateTime"]) if (a, b) not in hidden]
    return result + ([(d.start, d.end, f"D{d.number}", DRAFT_COLOR, 2) for d in drafts()] if pending else [])


def _strip(before: pd.DataFrame, after: pd.DataFrame, a, b, column: str, clock: bool = True) -> go.Figure:
    """Two time lanes around the window for one column (Activity or SubActivity): now and after the override."""
    w = ui.colors()
    pad = max((b - a) * 0.6, pd.Timedelta(minutes=4))
    r0, r1 = a - pad, b + pad
    fig = go.Figure()
    for time, d in (("now", before), ("after", after)):
        g = logic.blocks(d[(d["dt"] >= r0) & (d["dt"] < r1)])
        if column == "Activity":
            g = logic.merge_activity(g)
        # names are only written on blocks wide enough, so there is no unreadable small text
        text = g[column].where((g["end"] - g["start"]) >= (r1 - r0) * 0.07, "")
        for k in ui.GROUPS:
            pick = g["Activity"].map(ui.activity_group) == k
            t = g[pick]
            if t.empty:
                continue
            fig.add_bar(y=[f"{column} · {time}"] * len(t), x=(t["end"] - t["start"]).dt.total_seconds() * 1000,
                        base=t["start"].dt.strftime("%Y-%m-%d %H:%M:%S"), orientation="h", width=0.7,
                        marker=dict(color=w[k], opacity=1 if column == "Activity" else 0.75,
                                    line=dict(color=w["panel"], width=1.5)),
                        text=text[pick], textposition="inside", insidetextanchor="middle", textangle=0,
                        textfont=dict(color="#1A1614", size=11),
                        customdata=list(zip(t[column], t["start"].dt.strftime("%H:%M:%S"),
                                            t["end"].dt.strftime("%H:%M:%S"))),
                        hovertemplate="%{customdata[0]}<br>%{customdata[1]} to %{customdata[2]}<extra></extra>")
    fig.add_vrect(x0=a, x1=b, fillcolor=ui.BRAND, opacity=0.12, line=dict(color=ui.BRAND, width=1.5, dash="dot"))
    fig.update_xaxes(type="date", range=[r0, r1], tickformat="%H:%M", nticks=6, fixedrange=True, showticklabels=clock)
    fig.update_yaxes(fixedrange=True, categoryorder="array", tickfont=dict(size=11),
                     categoryarray=[f"{column} · after", f"{column} · now"])
    fig.update_layout(height=110 + 22 * clock, barmode="overlay", showlegend=False, bargap=0.2,
                      margin=dict(l=8, r=8, t=4, b=4 + 18 * clock))
    return fig


def _change_text(content: pd.DataFrame, column: str, new: str) -> str:
    """One column: the current label in the window, an arrow, the new label. When unchanged, it says "(no change)"."""
    old = content[column].unique().tolist()
    before = ", ".join(old[:3]) + (f" +{len(old) - 3}" if len(old) > 3 else "")
    if old == [new]:
        return f"{column}  \n{before} :gray[(no change)]"
    return f"{column}  \n:gray[~~{before}~~] :material/arrow_forward: **{new}**"


def _window_fields() -> None:
    """Start and End of one window, or the list of several."""
    if len(windows()) > 1:
        st.markdown(f"**{len(windows())} windows**, each gets the new label: "
                    + ", ".join(f"{clock(a)}\u2013{b:%H:%M:%S}" for a, b in windows()))
        return
    v = _version("clock")
    with st.container(horizontal=True, gap="small"):
        for edge, name in enumerate(("Start", "End")):
            key = f"ovr_{name.lower()}_{v}"
            with st.container(horizontal=True, vertical_alignment="bottom", gap="xxsmall", width="content"):
                st.text_input(name, value=clock(windows()[0][edge]), key=key, on_change=_from_clock, args=(edge, key), max_chars=19,
                              width=165, help="HH:MM:SS, or YYYY-MM-DD HH:MM:SS. Typed times are used as they are, whatever the Select by mode.")
                st.button("", icon=":material/remove:", type="tertiary", key=f"ovr_{edge}_min", on_click=_shift, args=(edge, -30),
                          help=f"Move {name.lower()} 30 seconds earlier")
                st.button("", icon=":material/add:", type="tertiary", key=f"ovr_{edge}_plus", on_click=_shift, args=(edge, 30),
                          help=f"Move {name.lower()} 30 seconds later")


def _new_label() -> tuple[bool, str]:
    """The selected hours and the label they get. Returns (can it be added, why not)."""
    with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
        st.segmented_control("Select by", logic.MODE, format_func=MODE_NAMES.get, required=True, key="ovr_mode", persist_state="session",
                             label_visibility="collapsed", help="Window range: drag a box over the log. SubActivity or Activity: click a block in that column of "
                                  "the log to select the whole block. Ticked rows of the Activity summary are used as they are.")
        st.space("stretch")
        st.button("Clear selection", icon=":material/close:", type="tertiary", on_click=_clear_windows, key="ovr_delete",
                  disabled=not windows())
    if not windows():
        method = {"Range": "Drag a box over the log", "SubActivity": "Click a block in the SubActivity column of the log",
                  "Activity": "Click a block in the Activity column of the log"}[ss.ovr_mode]
        st.info(f"{method}, or tick rows in the Activity summary below.", icon=":material/touch_app:")
        return False, "Select hours first."
    _window_fields()
    all_rows, _ = effective(True)
    content = logic.fill_windows(all_rows, windows())
    minutes = sum(((b - a) for a, b in windows()), pd.Timedelta(0))
    now = [f"{r.Activity} / {r.SubActivity} {r.minutes:.1f} min" for r in content.itertuples()]
    st.caption(f":primary-badge[:material/schedule: {_duration(pd.Timestamp(0), pd.Timestamp(0) + minutes)}] Now: {now[0]}"
               + (f" and {len(now) - 1} more" if len(now) > 1 else ""),
               help="Labels in the selected hours now:\n" + "\n".join(f"- {t}" for t in now) if len(now) > 1 else None)
    cols = st.columns(2)
    cols[0].selectbox("New activity", logic.ACTIVITIES, placeholder="Choose activity", key="ovr_act", persist_state="session", on_change=_change_activity)
    cols[1].selectbox("New subactivity", logic.subs_of(ss.ovr_act), key="ovr_sub", persist_state="session", disabled=not ss.ovr_act,
                      placeholder="Choose subactivity", help="The usual choices for the activity come first.")
    cols = st.columns(2)
    cols[0].selectbox("Reason", QUICK_REASONS, index=None, key="ovr_reason_quick", persist_state="session", placeholder="Choose reason")
    cols[1].text_input("Note", key="ovr_note", persist_state="session", max_chars=160,
                       placeholder="Optional with a reason" if _stores_reason() else "Optional")
    act, sub = ss.get("ovr_act"), ss.get("ovr_sub")
    ready, hint = bool(act and sub), ""
    if not ready:
        hint = "Choose the new activity and subactivity."
    elif ((content["Activity"] == act) & (content["SubActivity"] == sub)).all():
        ready, hint = False, "This is the label the window has now. Change the activity or subactivity to override it."
    elif _stores_reason() and not _reason():
        ready, hint = False, "Pick a reason or write a note to add this override."
    if hint:
        st.caption(f":orange[:material/info:] {hint}")
    if not _stores_reason():
        st.caption(":orange[:material/info:] The server does not store reasons yet. The override is saved without it.")
    if act and sub and len(windows()) == 1:
        a, b = windows()[0]
        after = all_rows.copy()
        after.loc[logic.inside(after["dt"], windows()), ["Activity", "SubActivity"]] = act, sub
        for column, new, clock in (("Activity", act, False), ("SubActivity", sub, True)):
            st.markdown(_change_text(content, column, new))
            ui.chart(_strip(all_rows, after, a, b, column, clock), key=f"ovr_strip_{column}",
                     alt=f"{column} around the window, now and after the override")
    return ready, hint


def _pending() -> tuple[int, bool]:
    """(number of changes that are not applied yet, can they be applied)"""
    n = len(drafts()) + len(removed_windows())
    return n, n > 0 and not any(logic.check(d, _stores_reason()) for d in drafts())


def _apply_button(key: str) -> None:
    n, ok = _pending()
    if st.button(f"Apply {n} change{'s' * (n != 1)}" if n else "Apply", icon=":material/done_all:", type="primary",
                 disabled=not ok, key=key, help=None if ok or not n else "Rows with a problem in Check block Apply."):
        _confirm_apply()


def prepare() -> None:
    """Starting values of widgets that are used before they are on the screen. persist_state keeps them afterwards."""
    for key, first in (("ovr_mode", "Range"), ("ovr_scale", _full_scale()), ("ovr_show_draft", True)):
        if ss.get(key) is None:
            ss[key] = first


def panel() -> None:
    """The Override tab: select hours and choose their label. The buttons at the bottom stay in view."""
    with st.container(gap="small", key="ovr_form"):
        ready, hint = _new_label()
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        st.button("Add to override table", type="primary", icon=":material/playlist_add:", disabled=not ready, on_click=_add,
                  key="ovr_add", help=hint or "Nothing is applied until you press Apply.")
        st.space("stretch")
        _apply_button("ovr_apply")


# ---------- Override table tab ----------
def table() -> None:
    _draft_panel()
    n = len(ss.ovr_data["stored"].drop_duplicates(logic.COLUMNS))
    with st.expander(f"Applied overrides · {n}", icon=":material/history:"):
        _history_panel()


def _draft_panel() -> None:
    """What is not applied yet."""
    window = windows()[0] if windows() else None
    draft, removed = drafts(), removed_windows()
    problems = {d.number: logic.check(d, _stores_reason()) for d in draft}
    n = len(draft) + len(removed)
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown(f"**{n} pending** :gray[· not applied yet]")
        st.space("stretch")
        st.toggle("Show in log and summary", key="ovr_show_draft", persist_state="session", disabled=not n,
                  help="Turn off to see the log and Activity summary without the changes that are not applied yet.")
        st.button("Discard all", icon=":material/delete_sweep:", type="tertiary", disabled=not n, on_click=_discard_all,
                  key="ovr_discard")
        _apply_button("ovr_apply_table")
    number = [d.number for d in draft]
    key = f"ovr_editor_{_version('editor')}"
    new_a, new_b = (clock(window[0]), clock(window[1])) if window else (None, None)
    time_column = dict(validate=logic.TIME_FORMAT, help="HH:MM:SS, or YYYY-MM-DD HH:MM:SS")

    def text(values):
        return pd.Series(values, dtype=object)
    st.data_editor(
        pd.DataFrame({
            "Action": text([[":material/visibility: Show", ":material/delete: Remove"]] * len(draft)),
            "#": pd.Series(number, dtype="Int64"),
            "Start": text([clock(d.start) for d in draft]), "End": text([clock(d.end) for d in draft]),
            "Length": text([_duration(d.start, d.end) for d in draft]), "Was": text([d.previous for d in draft]),
            "Activity": text([d.activity or None for d in draft]), "SubActivity": text([d.sub or None for d in draft]),
            "Reason": text([d.reason for d in draft]),
            "Check": text([problems[i] or "OK" for i in number])}),
        key=key, on_change=_edit_draft, args=(number, key), hide_index=True, num_rows="dynamic",
        disabled=["#", "Length", "Was", "Check"], placeholder="", alt="Overrides that are not applied yet",
        column_config={
            "Action": st.column_config.ButtonColumn("", type="tertiary", pinned=True, width=40, key="ovr_action_draft",
                                                    on_click=_draft_action, args=(number,)),
            "Start": st.column_config.TextColumn(default=new_a, **time_column),
            "End": st.column_config.TextColumn(default=new_b, **time_column),
            "Activity": st.column_config.SelectboxColumn(options=logic.ACTIVITIES, default=ss.get("ovr_act")),
            "SubActivity": st.column_config.SelectboxColumn(options=logic.ALL_SUBS, default=ss.get("ovr_sub")),
            "Reason": st.column_config.TextColumn(max_chars=200),
            "Was": st.column_config.TextColumn(width="medium")})
    if removed:
        st.markdown(f":orange-badge[:material/undo: {len(removed)} applied override{'s' * (len(removed) != 1)} to remove] "
                    + ", ".join(f"{clock(a)} → {clock(b)}" for a, b in removed))
    st.caption("Add a row with + to type an override by hand. A new row starts with the current window, if any. "
               "Later rows win where windows overlap. Rows with a problem in Check block Apply.")


def _history_panel() -> None:
    """Applied overrides, newest on top."""
    history = ss.ovr_data["stored"].drop_duplicates(logic.COLUMNS).iloc[::-1].reset_index(drop=True)
    applied = list(zip(history["StartDateTime"], history["EndDateTime"]))
    reason = ["Reason"] if _stores_reason() else []
    removed = [w in removed_windows() for w in applied]
    with st.container(horizontal=True, vertical_alignment="center"):
        st.space("stretch")
        st.button("Undo last", icon=":material/undo:", type="tertiary", disabled=history.empty or removed[0],
                  on_click=lambda: _cancel(applied[0]), key="ovr_undo", help="Cancel the override that was added last")
        st.download_button("Export CSV", history[[*logic.COLUMNS, *reason]].to_csv(index=False), file_name="override_activity.csv",
                           mime="text/csv", icon=":material/download:", type="tertiary", on_click="ignore", disabled=history.empty)
    if history.empty:
        st.caption("Nothing applied yet.")
        return
    show, cancel, keep = ":material/visibility: Show", ":material/undo: Cancel", ":material/redo: Keep"
    st.dataframe(pd.DataFrame({
        "Action": [[show, keep if r else cancel] for r in removed],
        "Start": [clock(a) for a, _ in applied], "End": [clock(b) for _, b in applied],
        "Length": [_duration(a, b) for a, b in applied],
        "Now": history["LABEL_ACTIVITY"] + " / " + history["LABEL_SUBACTIVITY"], **{c: history[c] for c in reason},
        "PIC": history["PIC"],
        "Status": ["Removed with Apply" if r else "Applied" for r in removed]}),
        key=f"ovr_history_{_version('history')}", hide_index=True, alt="Applied overrides of this well, newest first",
        column_config={
            "Action": st.column_config.ButtonColumn("", type="tertiary", pinned=True, width=40, key="ovr_action",
                                                    on_click=_history_action, args=(applied,)),
            "Now": st.column_config.TextColumn(width="medium")})


def setData(WellInfoDict, base: pd.DataFrame, stored: pd.DataFrame) -> None:
    """The sensor data with its automatic labels, and the applied overrides, for everything on the page."""
    hours = (int(WellInfoDict["wid"]), *WellData.getRange(WellInfoDict))
    ss.ovr_data = dict(wid=hours[0], info=WellInfoDict, base=base, stored=stored)
    # somebody else can have removed them already
    stored_windows = set(zip(stored["StartDateTime"], stored["EndDateTime"]))
    removed_windows()[:] = [w for w in removed_windows() if w in stored_windows]
    if ss.get("ovr_hours") != hours:
        # New range: the scale adjusts so the whole range is visible
        ss.ovr_hours, ss.ovr_scale = hours, _full_scale()
        ss.ovr_center, ss.ovr_windows = None, []
        _refresh()
