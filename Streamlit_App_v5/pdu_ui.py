"""PDU look for Streamlit 1.68.

Use in an existing app:

    import pdu_ui as ui
    ui.setup_page(f"RTDC v{ui.VERSION}")      # once, replaces st.set_page_config
    with st.sidebar:
        ui.app_name("RTDC", "Trial version", beta=True)      # below the logo
        with st.container(key="pdu_menu"):    # wrap the existing menu buttons
            ...
    ui.header("Activity mapping", {"Rig": rig, "Well": well})
    with ui.panel("summary"):                 # content box
        ...
    ui.chart(fig, key="chart1")               # replaces st.plotly_chart
"""
import json
import re
from html import escape
from pathlib import Path
from urllib.parse import quote

import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

VERSION = "5.4.1"           # raise it with every release and describe the release in CHANGELOG.md
ASSETS = Path(__file__).parent / "assets"
BRAND = "#EF5A2A"
_DARK = dict(panel="#1B2227", track="#222B31", head="#2E3A42", line="#323E46", grid="#29333A", text="#E9EDEF", muted="#9FACB4", curve="#8CC8DC", phase1="#5C93A7", phase2="#477A8D", phase3="#A9D5E3", slide="#F7B299",
              Drilling=BRAND, Circulation="#338CED", Tripping="#00A888", Other="#8A979F")
_LIGHT = dict(panel="#FFFFFF", track="#F4F7F8", head="#E5EBEE", line="#CFD7DB", grid="#E6EBED", text="#212020", muted="#5C6A72", curve="#2B6F8C", phase1="#6FA9BD", phase2="#2B6F8C", phase3="#123F52", slide="#F08C68",
               Drilling=BRAND, Circulation="#257DE0", Tripping="#00937A", Other="#7B8890")
GROUPS = ["Drilling", "Circulation", "Tripping", "Other"]


def is_dark() -> bool:
    return st.context.theme.type != "light"


def colors() -> dict[str, str]:
    """Chart colors, following the dark or light theme the user picked."""
    return _DARK if is_dark() else _LIGHT


def activity_group(activity: str) -> str:
    """Group the Simple Activity so the number of colors stays small enough to tell apart."""
    a = activity.upper()
    if a.startswith(("DRILL", "CONNECTION")):
        return "Drilling"
    if a.startswith(("CIRC", "REAM", "WASH")):
        return "Circulation"
    if a.startswith(("TRIP", "WIPER", "RUN")):  # also RUNNING CASING IN
        return "Tripping"
    return "Other"


def _symbol_svg(live: bool = False) -> str:
    """The eight-ray PDU symbol. With live=True, the rays light up in turn."""
    rays = ("-84,-162 -50,-174 -17,-86 -17,-42 -49,-74", "84,-162 50,-174 17,-86 17,-42 49,-74")
    content = "".join(f'<polygon points="{rays[i % 2]}" transform="rotate({i // 2 * 90})" '
                  f'style="animation-delay:{i * 0.2 - 1.6:.1f}s"/>' for i in range(8))
    motion = ("<style>@media (prefers-reduced-motion:no-preference){polygon{animation:s 1.6s linear infinite}}"
             "@keyframes s{0%{opacity:1}70%,100%{opacity:.22}}</style>") if live else ""
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-180 -180 360 360" fill="{BRAND}">{motion}{content}</svg>'
    return f'url("data:image/svg+xml,{quote(svg)}")'


# Colors in this CSS are derived from the theme text color, so they suit both dark and light themes.
_CSS = f"""<style>
:root {{ --pdu: {BRAND}; --pdu-line: color-mix(in srgb, currentColor 17%, transparent); }}
[data-testid="stHeader"] {{ background: transparent; }}
[data-testid="stMainBlockContainer"] {{ padding: 3.4rem 2.2rem 3rem; max-width: 120rem; }}

.st-key-pdu_theme {{ display: none; }}

/* Logo */
[data-testid="stSidebarHeader"] {{ height: auto; padding: 1.4rem 1.2rem .6rem; align-items: flex-start; }}
[data-testid="stSidebarHeader"] img {{ height: 5.6rem; max-width: none; margin: 0; }}
/* the name of the app starts at the left edge of the letters in the logo */
.pdu-app {{ display: flex; flex-wrap: wrap; align-items: center; gap: .1rem .6rem; padding: 0 0 .4rem 1rem; line-height: 1.3; }}
.pdu-app b {{ font-size: 1.25rem; font-weight: 600; letter-spacing: .06em; }}
.pdu-app span {{ font-size: .8rem; font-weight: 600; padding: .1rem .45rem; border-radius: 4px; background: color-mix(in srgb, var(--pdu) 16%, transparent); }}
.pdu-app small {{ flex-basis: 100%; font-size: .82rem; color: color-mix(in srgb, currentColor 68%, transparent); }}

/* The built-in menu (st.navigation) and the old menu buttons (pdu_menu container) share one marker:
   a pointed end like the rays in the logo. */
[data-testid="stSidebarNavLink"] {{ position: relative; min-height: 2.5rem; padding-left: 1.1rem; }}
[data-testid="stSidebarNavLink"][aria-current="page"], .st-key-pdu_menu button[kind="primary"] {{
  background: color-mix(in srgb, var(--pdu) 16%, transparent); color: inherit; font-weight: 600; }}
[data-testid="stSidebarNavLink"][aria-current="page"]::before, .st-key-pdu_menu button[kind="primary"]::before {{
  content: ""; position: absolute; left: 0; top: 18%; bottom: 18%; width: .5rem;
  background: var(--pdu); clip-path: polygon(0 0, 45% 0, 100% 50%, 45% 100%, 0 100%); }}
.st-key-pdu_menu {{ gap: .15rem; }}
.st-key-pdu_menu .stButton, .st-key-pdu_menu button, .st-key-pdu_menu button > div {{ width: 100%; justify-content: flex-start; }}
.st-key-pdu_menu button {{ position: relative; min-height: 2.5rem; padding-left: 1.1rem; border: 0; background: transparent; }}

/* Primary buttons: dark text on orange for enough contrast */
[data-testid="stMain"] button[kind^="primary"]:enabled, [data-testid="stDialog"] button[kind^="primary"]:enabled {{ color: #1A1614; font-weight: 600; }}
[data-testid="stMain"] button[kind^="primary"]:enabled:hover, [data-testid="stDialog"] button[kind^="primary"]:enabled:hover {{
  background: #FF7243; border-color: #FF7243; color: #1A1614; }}

/* Panel */
[class*="st-key-panel_"] {{
  background: light-dark(#FFFFFF, #1B2227); border: 1px solid var(--pdu-line); border-radius: 6px; padding: 1rem 1.15rem 1.1rem; }}

/* Header page */
.pdu-header {{ display: flex; flex-wrap: wrap; align-items: flex-end; gap: .9rem 2.4rem; }}
.pdu-header h1 {{ font-size: 1.9rem; font-weight: 600; line-height: 1.15; padding: 0; margin: 0 .6rem 0 0; }}
.pdu-header dl {{ display: flex; flex-wrap: wrap; gap: .6rem 2rem; margin: 0; }}
.pdu-header dt, .pdu-status small, .pdu-legend, .pdu-account {{ color: color-mix(in srgb, currentColor 68%, transparent); }}
.pdu-header dt {{ font-size: .82rem; }}
.pdu-header dd {{ margin: 0; font-size: 1.05rem; font-weight: 600; }}
.pdu-status {{ margin-left: auto; display: flex; align-items: center; gap: .65rem; font-size: .9rem; line-height: 1.3; }}
.pdu-status small {{ display: block; font-size: .82rem; }}
.pdu-legend {{ display: flex; flex-wrap: wrap; gap: .3rem 1.1rem; font-size: .85rem; }}
.pdu-legend i {{ display: inline-block; width: .7rem; height: .7rem; border-radius: 2px; margin-right: .4rem; }}
.pdu-account {{ font-size: .87rem; line-height: 1.5; border-top: 1px solid var(--pdu-line); padding-top: .9rem; }}
/* These tables show their toolbar (show or hide columns, download, search) all the time, above the table
   instead of over its header. See table_with_columns(). */
[class*="st-key-columns_"] [data-testid="stCaptionContainer"] {{ padding-right: 7.5rem; min-height: 2.6rem; }}
[class*="st-key-columns_"] [data-testid="stElementToolbar"] {{
  opacity: 1; top: -2.6rem; z-index: 2; }}

/* Activity mapping: on narrow screens the two panels are stacked, each over the whole width */
.st-key-mapping_grid {{ container-type: inline-size; }}
@container (max-width: 1030px) {{ .st-key-mapping_grid [data-testid="stGridCell"] {{ grid-column: 1 / -1; }} }}
/* Both panels have the same height, higher when there is a log to read. They do not move when the page scrolls. */
.st-key-panel_chart, .st-key-panel_tabs {{ flex: none !important; height: clamp(24rem, 100vh - 30.5rem, 40rem) !important; }}
.st-key-mapping_grid:has(.st-key-ovr_log) :is(.st-key-panel_chart, .st-key-panel_tabs) {{ height: clamp(42rem, 150vh - 46rem, 60rem) !important; }}
/* the fields of the Override tab scroll when they do not fit, its buttons stay in view */
[data-testid="stLayoutWrapper"]:has(> .st-key-ovr_form) {{ flex: 0 1 auto; min-height: 0; }}
.st-key-ovr_form {{ overflow-y: auto; min-height: 0; }}
/* smaller letters in the tables beside the log, so all columns fit. The text is drawn on a canvas, so font-size has no effect. */
.st-key-map_panel [data-testid="stDataFrame"] {{ zoom: .83; }}
/* Streamlit measures the box around the table to size it, so that box is wider by the same factor */
.st-key-map_panel [data-testid="stElementContainer"]:has([data-testid="stDataFrame"]) {{ width: calc(100% / .83) !important; max-width: none; }}
.st-key-map_panel [role="tabpanel"] {{ overflow-x: hidden; }}
/* Edit rig activity: the toolbar of the table would cover the Update button above it */
.st-key-RigEditAction ~ div [data-testid="stElementToolbar"] {{ display: none; }}
/* the toolbar of these tables is beside the names of the tabs */
.st-key-map_table [class*="st-key-columns_"] [data-testid="stElementToolbar"] {{ top: -3.5rem; }}

/* Welcome page: one row per well. The button is invisible and covers the whole row. */
.st-key-wells {{ container-type: inline-size; background: light-dark(#FFFFFF, #1B2227); border: 1px solid var(--pdu-line); border-radius: 6px; overflow: hidden; }}
[class*="st-key-wellrow_"] {{ position: relative; border-top: 1px solid var(--pdu-line); }}
[class*="st-key-wellrow_"]:hover {{ background: color-mix(in srgb, var(--pdu) 9%, transparent); }}
[class*="st-key-wellrow_selected_"] {{ box-shadow: inset .25rem 0 var(--pdu); }}
[class*="st-key-OpenWell_"] {{ position: absolute; inset: 0; z-index: 1; width: 100%; height: 100%; }}
[class*="st-key-OpenWell_"] :is(div, span, button) {{ width: 100%; height: 100%; }}
[class*="st-key-OpenWell_"] button, [class*="st-key-OpenWell_"] button:is(:hover, :active, :focus) {{
  background: transparent; border: 0; color: transparent; box-shadow: none; }}
/* the tooltip lies over the rows above it: let the pointer go through */
body:has(.st-key-wells) [data-testid="stTooltipContent"], body:has(.st-key-wells) [data-testid="stTooltipContent"] * {{ pointer-events: none; }}
[class*="st-key-OpenWell_"] button:focus-visible {{ outline: 2px solid var(--pdu); outline-offset: -2px; }}
.pdu-row {{ display: grid; align-items: center; gap: 0 1rem; padding: .45rem 1rem; font-size: .88rem; line-height: 1.35;
  grid-template-columns: minmax(0, 1.5fr) 4.6rem 6.4rem minmax(0, 1.9fr) 5.4rem 3.6rem 4.2rem 4.4rem 5.4rem minmax(0, 1fr); }}
.pdu-row > div {{ min-width: 0; font-variant-numeric: tabular-nums; }}
.pdu-row b {{ font-weight: 600; }}
.pdu-row small {{ display: block; font-size: .8rem; }}
.pdu-row small, .pdu-row.names {{ color: color-mix(in srgb, currentColor 68%, transparent); }}
.pdu-row.names {{ font-size: .8rem; padding: .5rem 1rem; align-items: end; }}
.pdu-row .one {{ display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
.pdu-row .late b::before {{ content: ""; display: inline-block; width: .5rem; height: .5rem; border-radius: 50%; margin-right: .35rem; background: var(--pdu); }}
.pdu-row .now {{ border-left: .25rem solid; padding-left: .6rem; }}
.pdu-row .note {{ grid-column: 4 / -1; color: color-mix(in srgb, currentColor 68%, transparent); }}
.pdu-row .bar {{ display: flex; gap: 2px; height: .6rem; }}
.pdu-row .bar i {{ min-width: 2px; border-radius: 1px; }}
@container (max-width: 62rem) {{
  .pdu-row {{ grid-template-columns: minmax(0, 1.5fr) 4.6rem 6.4rem minmax(0, 1.9fr) 5.4rem 4.2rem; }}
  .pdu-row .extra {{ display: none; }} }}
@container (max-width: 52rem) {{
  .pdu-row {{ grid-template-columns: minmax(0, 1.2fr) 6rem minmax(0, 1.7fr) 4.8rem; }}
  .pdu-row .wide {{ display: none; }} .pdu-row .note {{ grid-column: 3 / -1; }} }}
@container (max-width: 34rem) {{
  .pdu-row {{ grid-template-columns: minmax(0, 1fr) minmax(0, 1.3fr); gap: .3rem 1rem; }}
  .pdu-row .more {{ display: none; }} .pdu-row .note {{ grid-column: 2; }} }}
.pdu-symbol {{ width: 2rem; height: 2rem; flex: none; background: {_symbol_svg()} center / contain no-repeat; }}
.pdu-symbol.live {{ background-image: {_symbol_svg(True)}; }}
</style>"""


# Streamlit does not rerun the page when the user switches between dark and light themes, but the logo and
# chart colors are set in Python. This invisible component triggers the rerun.
_theme_watcher = st.components.v2.component("pdu_theme_watcher", html="<span></span>", js="""
export default function ({ parentElement, setTriggerValue }) {
  const read = () => getComputedStyle(parentElement.querySelector('span')).getPropertyValue('--st-background-color').trim();
  let old = read();
  const t = setInterval(() => { const b = read(); if (b && b !== old) { old = b; setTriggerValue('change', b); } }, 400);
  return () => clearInterval(t);
}""")


def setup_page(title: str) -> None:
    """Call once at the very top, in place of st.set_page_config."""
    st.set_page_config(title, str(ASSETS / "symbol.png"), layout="wide")
    st.logo(str(ASSETS / f"logo_on_{'dark' if is_dark() else 'light'}.png"), size="large", icon_image=str(ASSETS / "symbol.png"))
    with st.container(key="pdu_theme"):
        # The empty <i> keeps the CSS here: HTML with only <style> goes to the container of st.toast,
        # and a toast from a fragment then replaces it, so the page loses its look.
        st.html(f"<i></i>{_CSS}<style>[data-testid='stMetricChart'] {{mix-blend-mode: {'lighten' if is_dark() else 'darken'};}}</style>")
        _theme_watcher(key="theme_watcher", on_change_change=lambda: None)


def panel(name: str, **kw):
    """Content box. The name must be unique within a page."""
    return st.container(key=f"panel_{name}", **kw)


def table_with_columns(name: str, text: str | None = ""):
    """Put one st.dataframe or st.data_editor in this container. The user can show or hide its columns in the
    browser, without a rerun; column_order of the table tells which ones are visible at first. text None: no line above
    the table."""
    box = st.container(key=f"columns_{name}", gap="small")
    if text is not None:
        box.caption(f"{text} Show or hide columns with :material/visibility: on the right.".strip())
    return box


def header(title: str, info: dict[str, str] | None = None, status: str = "", note: str = "", live: bool = False) -> None:
    items = "".join(f"<div><dt>{escape(k)}</dt><dd>{escape(str(v))}</dd></div>" for k, v in (info or {}).items())
    right = (f'<div class="pdu-status"><span class="pdu-symbol{" live" if live else ""}"></span><span>{escape(status)}'
             f"<small>{escape(note)}</small></span></div>") if status else ""
    st.html(f'<div class="pdu-header"><h1>{escape(title)}</h1><dl>{items}</dl>{right}</div>')


def app_name(name: str, note: str = "", beta: bool = False) -> None:
    """The name and version of the app, for the top of the sidebar, below the logo."""
    st.html(f'<div class="pdu-app"><b>{escape(name)}</b><span>{"BETA " if beta else ""}v{VERSION}</span>'
            f'<small>{escape(note)}</small></div>')


def account(name: str, email: str, company: str) -> None:
    name, email, company = (str(x or "") for x in (name, email, company))
    st.html(f'<div class="pdu-account"><b>{escape(name)}</b><br>{escape(email)}<br>{escape(company)}</div>')


def legend(used=None, in_slip: bool = False, line: str = "") -> None:
    w = colors()
    st.html('<div class="pdu-legend">' + "".join(
        f'<span><i style="background:{w[k]}"></i>{k}</span>' for k in GROUPS if used is None or k in used)
        + ('<span><i style="background:currentColor;border-radius:50%;width:.4rem;height:.4rem;vertical-align:middle"></i>'
           "Hookload below in-slip threshold</span>" if in_slip else "")
        + (f'<span><i style="height:0;width:1rem;border-top:2px dotted currentColor;border-radius:0;vertical-align:middle"></i>{escape(line)}</span>' if line else "") + "</div>")


def length(a, b) -> str:
    """Time between a and b in at most two units: "2 d 4 h", "3 h 20 min", "12 min"."""
    m = max(int((pd.Timestamp(b) - pd.Timestamp(a)).total_seconds() // 60), 0)
    d, h, m = m // 1440, m % 1440 // 60, m % 60
    parts = [f"{d} d" if d else "", f"{h} h" if h else "", f"{m} min" if m and not d else ""]
    return " ".join(x for x in parts if x) or "less than 1 min"


def well_row_names() -> None:
    """The names above the rows of well_row()."""
    st.html('<div class="pdu-row names"><div>Well</div><div class="more wide">Active since</div><div class="more">Last update</div>'
            '<div>Current activity</div><div class="more">Hole depth<br>Bit depth</div><div class="extra">Section</div>'
            '<div class="more wide">Drilled<br>in 24 h</div><div class="extra">On-bottom ROP</div><div class="extra">Connections<br>in 24 h</div>'
            '<div class="extra">Last 24 h of data</div></div>')


def well_row(name: str, owner: str, active_date: str, s: dict | None, now, fresh, note: str = "") -> None:
    """One well with what it is doing, from PDU_Func/WellStatus.py. Older than fresh: marked as late. s None: only the note."""
    w = colors()
    html = (f'<div class="pdu-row"><div><b class="one">{escape(name)}</b><small class="one">{escape(owner)}</small></div>'
            f'<div class="more wide">{pd.Timestamp(active_date):%d %b}<small>{pd.Timestamp(active_date):%Y}</small></div>')
    if s is None:
        st.html(f'{html}<div class="more">-</div><div class="note">{escape(note)}</div></div>')
        return
    update, activity, sub = pd.Timestamp(s["LastUpdate"]), s["Activity"], s["SubActivity"]
    doing = escape(activity) + (f" · {escape(sub)}" if sub and sub.upper() != activity.upper() else "")
    since = f"for {'' if s['IsStartKnown'] else 'more than '}{length(s['ActivityStart'], s['LastUpdate'])}"
    remarks = f" · {escape(s['Remarks'])}" if s["Remarks"] else ""
    minutes: dict[str, float] = {}
    for a, m in json.loads(s["Minutes"]).items():
        minutes[activity_group(a)] = minutes.get(activity_group(a), 0) + m
    total = sum(minutes.values()) or 1
    bar = "".join(f'<i style="width:{minutes[k] / total * 100:.2f}%;background:{w[k]}"></i>' for k in GROUPS if k in minutes)
    hours = " · ".join(f"{k} {minutes[k] / 60:.1f} h" for k in GROUPS if k in minutes)
    rop = f"{s['Meterage'] / s['OnBottomMinutes'] * 60:,.1f} m/h" if s["OnBottomMinutes"] >= 1 else "-"
    connections = f"{s['Connections']} × {s['ConnectionMinutes'] / s['Connections']:.1f} min" if s["Connections"] else "-"
    st.html(f'{html}<div class="more{" late" if now - update > fresh else ""}"><b>{length(update, now)} ago</b>'
            f'<small>{update:%d %b %H:%M}</small></div>'
            f'<div class="now" style="border-color:{w[activity_group(activity)]}"><b class="one">{doing}</b>'
            f'<small class="one">{since}{remarks}</small></div>'
            f'<div class="more">{s["HoleDepth"]:,.1f} m<small>{s["BitDepth"]:,.1f} m</small></div>'
            f'<div class="extra">{escape(s["Section"]) or "-"}</div><div class="more wide">{s["Meterage"]:,.1f} m</div>'
            f'<div class="extra">{rop}</div><div class="extra">{connections}</div>'
            f'<div class="extra"><div class="bar" role="img" aria-label="{hours}">{bar}</div></div></div>')


def well_operations(s: dict) -> str:
    """Text for the tooltip of a row: the latest operations and the hours per activity group."""
    plain = lambda text: re.sub(r"([\\`*_{}\[\]<>$#|~:])", r"\\\1", str(text)).replace("\n", " ")
    lines = [f"{pd.Timestamp(a):%d %b %H:%M} — {plain(name)}, {length(a, b)}" for a, b, name in json.loads(s["Recent"])]
    return "  \n".join((["**Remarks**", plain(s["Remarks"])] if s["Remarks"] else []) + ["**Latest operations**", *lines,
                        "Click to open Activity mapping"])


def color_activity(df: pd.DataFrame, column: str):
    """Give the activity column a light background by activity group. The text keeps its normal color."""
    w = colors()
    return df.style.map(lambda v: f"background-color: {w[activity_group(str(v))]}33", subset=[column])


def plotly_template() -> go.layout.Template:
    w = colors()
    axis = dict(gridcolor=w["grid"], linecolor=w["line"], zeroline=False, automargin=True, tickfont=dict(color=w["muted"], size=11))
    return go.layout.Template(layout=dict(
        font=dict(family="IBM Plex Sans, sans-serif", color=w["text"], size=12),
        colorway=[w[k] for k in GROUPS], xaxis=axis, yaxis=axis,
        hoverlabel=dict(bgcolor=w["panel"], bordercolor=w["line"], font=dict(color=w["text"])),
        margin=dict(l=8, r=8, t=40, b=8)))


def thin(df: pd.DataFrame, max_rows: int = 2500, blocks=("Activity", "SubActivity")) -> pd.DataFrame:
    """Fewer rows for log_tracks(): the sensor data has a row every 5 seconds, 17,280 a day.

    Every n-th row, plus the first row of each block and the last row, so the category tracks stay exact."""
    if len(df) <= max_rows:
        return df
    keep = pd.Series(False, index=df.index)
    for name in blocks:
        keep |= df[name] != df[name].shift()
    keep.iloc[::-(-len(df) // max_rows)] = True
    keep.iloc[-1] = True
    return df[keep]


def chart(fig: go.Figure, key: str, config: dict | None = None, **kw):
    """Replaces st.plotly_chart. Works for any Plotly chart."""
    fig.update_layout(template=plotly_template(), paper_bgcolor=fig.layout.paper_bgcolor or "rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    return st.plotly_chart(fig, theme=None, key=key, config={"displaylogo": False, **(config or {})}, **kw)


def _block_track(fig: go.Figure, df: pd.DataFrame, name: str, col: int, time: str, activity: str) -> None:
    """One track with the blocks of a category column: Activity, SubActivity, Stand or Connection."""
    w = colors()
    change = df[name] != df[name].shift()
    if name == "SubActivity":
        change |= df[activity] != df[activity].shift()
    r = df.groupby(change.cumsum()).agg(start=(time, "first"), end=(time, "last"), act=(activity, "first"), name=(name, "first"))
    r["end"] = r["start"].shift(-1).fillna(r["end"])
    r["name"] = r["name"].fillna("").astype(str)
    r = r[r["name"] != ""].copy()
    if r.empty:
        return
    r["color"], r["alpha"], r["text"] = r["act"].map(activity_group).map(w), .88, r["name"]
    if name == "SubActivity":       # paler for each next SubActivity within the same Activity
        order = {a: list(dict.fromkeys(df.loc[df[activity] == a, name])) for a in r["act"].unique()}
        r["alpha"] = [(.72, .46, .26)[order[a].index(b) % 3] for a, b in zip(r["act"], r["name"])]
    elif name == "Stand":           # "Drilling Stand-1707991230": two shades in turn, the number is in the hover label
        r["color"], r["text"] = [(w["phase1"], w["phase2"])[i % 2] for i in range(len(r))], r["name"].str.rsplit("-", n=1).str[0]
    elif name == "Connection":      # "Pre Connection-1707991230", "Connection-...", "Post Connection-..."
        r["text"] = r["name"].str.rsplit("-", n=1).str[0]
        r["color"] = r["text"].map({"Pre Connection": w["phase1"], "Connection": w["phase3"], "Post Connection": w["phase2"]}).fillna(w["Other"])
    upright = name in ("Activity", "Stand")     # long blocks in a narrow track: the name is written upwards
    if not upright:
        r["text"] = r["text"].map(lambda t: "<br>".join(t.rsplit(" ", 1)) if len(t) > 8 else t)
    fig.add_bar(x=[name] * len(r), y=(r["end"] - r["start"]).dt.total_seconds() * 1000,
                base=r["start"].dt.strftime("%Y-%m-%d %H:%M:%S"), width=1,
                marker=dict(color=r["color"], opacity=r["alpha"], line=dict(color=w["track"], width=1), cornerradius=3),
                text=r["text"], textposition="inside", insidetextanchor="middle", textangle=-90 if upright else 0, constraintext="inside",
                textfont=dict(color=["#FFFFFF" if c == _LIGHT["phase3"] or (is_dark() and a < .6) else "#1A1614"
                                     for c, a in zip(r["color"], r["alpha"])], size=10),
                customdata=list(zip(r["name"], r["start"].dt.strftime("%H:%M"), r["end"].dt.strftime("%H:%M"), r["act"])),
                hovertemplate=("%{customdata[3]} / " if name == "SubActivity" else "")
                + "%{customdata[0]}<br>%{customdata[1]} to %{customdata[2]}<extra></extra>", row=1, col=col)


def log_tracks(df: pd.DataFrame, tracks: list[list[dict]], blocks=("Activity", "SubActivity"), time: str = "dt",
               activity: str = "Activity", threshold: str = "In-Slip Threshold", height: int = 600) -> go.Figure:
    """Category tracks and log curves side by side, with time running downwards. The background of a track runs
    from the min to the max of its logs. BLOCK_WIDTH: the category tracks are narrower than a log track.

    tracks: from track_settings(): [[{"col": "hklda", "label": "Hookload", "min": 0, "max": 150}, ...], ...]. Each log
            is drawn on its own min to max scale; a min larger than the max reverses the scale. The "hklda" column
            also gets the in-slip threshold line.
    blocks: category columns, one track each, on the left. An empty text in a column is a gap in its track.
    """
    w = colors()
    n = len(blocks)
    fig = make_subplots(rows=1, cols=n + len(tracks), shared_yaxes=True, horizontal_spacing=0.008,
                        column_widths=[BLOCK_WIDTH[name] for name in blocks] + [1] * len(tracks))
    for i, name in enumerate(blocks, start=1):
        _block_track(fig, df, name, i, time, activity)
    palette = curve_colors()
    for i, curve in enumerate(tracks, start=1 + n):
        for j, c in enumerate(curve):
            col, label, color_c = c["col"], c["label"], palette[j % len(palette)]
            span = (c["max"] - c["min"]) or 1.0
            to_track = lambda s, c=c, span=span: (s - c["min"]) / span  # log scale to 0..1 of the track width
            fig.add_scatter(x=to_track(df[col]), y=df[time], mode="lines", line=dict(color=color_c, width=1.3),
                            customdata=df[col], hovertemplate="%{y|%H:%M:%S}<br>" + label + " %{customdata:.1f}<extra></extra>",
                            row=1, col=i)
            if col == "hklda" and threshold in df:
                fig.add_scatter(x=to_track(df[col].where(df[col] < df[threshold])), y=df[time], mode="lines+markers", hoverinfo="skip",
                                line=dict(color=w["text"], width=3.5),      # hours in slips: one line, not thousands of dots
                                marker=dict(color=w["text"], size=3.5, maxdisplayed=400), row=1, col=i)
                fig.add_scatter(x=to_track(df[threshold]), y=df[time], mode="lines", hoverinfo="skip",
                                line=dict(color=w["text"], width=1, dash="dot"), row=1, col=i)
    fig.update_xaxes(range=[0, 1], visible=False, fixedrange=True)
    for c in range(1, n + 1):
        fig.update_xaxes(range=[-0.5, 0.5], row=1, col=c)
    first, last = df[time].iloc[0], df[time].iloc[-1]
    one_day = first.date() == last.date()
    head = _track_heads(fig, tracks, blocks)
    top, bottom = head + 4, 8
    fig.update_yaxes(type="date", range=[last, first], tickformat="%H:%M" if one_day else "%H:%M\n%d %b", nticks=24, showline=False)
    # a name that does not fit in its block is left out; it is always in the hover label
    # paper_bgcolor: Plotly draws the edge of the hover line in this color
    fig.update_layout(height=height, showlegend=False, barmode="overlay", bargap=0, paper_bgcolor=w["panel"],
                      modebar=dict(orientation="v", bgcolor="rgba(0,0,0,0)", color=w["muted"], activecolor=BRAND), uniformtext=dict(minsize=8, mode="hide"),
                      margin=dict(l=46, r=8, t=top, b=bottom))
    return fig


def _short_num(x: float) -> str:
    """1500 as 1.5k, for the head of a narrow track."""
    return f"{x / 1000:g}k" if abs(x) >= 1000 else fmt_num(x)


def _track_heads(fig: go.Figure, tracks, blocks) -> int:
    """The background and the head of each track: its name, or one line for each log with the min at the left edge and
    the max at the right edge. A head lies above its track, so it never hides samples. Returns its height in pixels."""
    w = colors()
    line = 15
    rows = max([len(curve) for curve in tracks] + [2])
    upright = [name for name in blocks if BLOCK_WIDTH[name] < 0.4]          # too narrow for a name on one line
    height = max(rows * line + 6, 62 if upright else 0)
    for i in range(1, len(blocks) + len(tracks) + 1):
        x = f"x{'' if i == 1 else i} domain"
        fig.add_shape(type="rect", xref=x, yref="paper", x0=0, x1=1, y0=0, y1=1, fillcolor=w["track"], line_width=0, layer="below")
        fig.add_shape(type="rect", xref=x, yref="paper", x0=0, x1=1, ysizemode="pixel", yanchor=1, y0=0, y1=height,
                      fillcolor=w["head"], line_width=0, layer="above")

        def write(text, at, row, n_rows, color, size=10, **kw):
            fig.add_annotation(text=text, xref=x, yref="paper", x=at, y=1, showarrow=False, font=dict(size=size, color=color),
                               xanchor=("left", "center", "right")[int(at * 2)], xshift=(2, 0, -2)[int(at * 2)], yanchor="middle",
                               yshift=height / 2 + (n_rows / 2 - row - 0.5) * line, **kw)
        if i <= len(blocks):
            name = blocks[i - 1]
            if name in upright:
                write(name, 0.5, 0, 1, w["text"], textangle=-90)
            else:
                write(name.replace("SubActivity", "Sub-<br>activity"), 0.5, 0, 1, w["text"])
            continue
        curve = tracks[i - 1 - len(blocks)]
        for j, c in enumerate(curve):
            write(escape(c["label"]), 0.5, j, len(curve), curve_colors()[j % len(curve_colors())], 9.5)
            write(_short_num(c["min"]), 0, j, len(curve), w["muted"], 8)
            write(_short_num(c["max"]), 1, j, len(curve), w["muted"], 8)
    return height


# An invisible trace that only answers the pointer. A line is one element for the browser, however many points it has;
# markers are one element for each point, and thousands of them make zooming slow.
UNSEEN = dict(mode="lines", line=dict(color="rgba(0,0,0,0)", width=1), showlegend=False)
HOVER_NAME = "pdu_hover"  # name of the invisible trace that holds the hover label in the right column


def _one_time_axis(fig: go.Figure, width: float) -> int:
    """Move all tracks of log_tracks() to one y axis, and keep the right part of the chart (width) free for the hover
    label. No trace takes part in hover any more. Returns the number of tracks."""
    for tr in fig.data:
        tr.yaxis = "y"
        tr.hovertemplate = None  # hovertemplate overrides hoverinfo, so remove it first
        tr.hoverinfo = "skip"
    for item in list(fig.layout.shapes) + list(fig.layout.annotations):
        if item.yref and item.yref.startswith("y"):
            item.yref = "y domain" if item.yref.endswith("domain") else "y"
    layout_json = fig.layout.to_plotly_json()
    for name in [k for k in layout_json if k.startswith("yaxis") and k != "yaxis"]:
        fig.layout[name] = None
    x_axes = sorted((k for k in layout_json if k.startswith("xaxis")), key=lambda k: int(k[5:] or 1))
    scale = 1 - width
    for k in x_axes:  # squeeze the tracks to the left, leave room on the right
        d0, d1 = layout_json[k]["domain"]
        fig.layout[k].domain = [d0 * scale, d1 * scale]
    return len(x_axes)


def _without_number(name) -> str:
    """ "Drilling Stand-1707991230" without the number of the stand or connection."""
    return re.sub(r"-\d{9,}$", "", str(name))


def _hover_values(df: pd.DataFrame, tracks, time: str, blocks) -> tuple[list, str]:
    """(customdata, hovertemplate) with the time, the categories and the value of each log on show."""
    logs = list(dict.fromkeys((c["col"], c["label"]) for curve in tracks for c in curve))   # without duplicates
    names = ["<br>".join(escape(_without_number(x)) for x in row if x) for row in zip(*[df[k].fillna("") for k in blocks])]
    value = "".join(f"<br>{label}: %{{customdata[{i}]:.1f}}" for i, (_, label) in enumerate(logs, start=1))
    clock = "%H:%M:%S" if df[time].iloc[0].date() == df[time].iloc[-1].date() else "%d %b %H:%M:%S"
    return (list(zip(names, *[df[k] for k, _ in logs])),
            f"<b>%{{y|{clock}}}</b><br>%{{customdata[0]}}" + value + "<extra></extra>")


def track_hover(fig: go.Figure, df: pd.DataFrame, tracks, legend_lines: list[str], width: float = 0.24, time: str = "dt",
                blocks=("Activity", "SubActivity")) -> None:
    """For a chart from log_tracks(): a straight line at the pointer across all tracks. On a log track the time and the
    values of all logs show in the free part on the right. On a category track the name of the block pops out beside the
    pointer. legend_lines (from legend_text) are written at the bottom of the free part.

    The logs get one transparent plot on top, with one invisible trace at the right edge of the last track. So there is
    always one label only, and Plotly writes it straight.
    """
    w = colors()
    for tr in fig.data:
        if tr.type == "scatter":
            tr.customdata = None            # the values are in the invisible trace
    tracks_n = _one_time_axis(fig, width)
    n, right = len(blocks), 1 - width
    style = dict(align="left", bgcolor=w["panel"], bordercolor=w["line"],
                 font=dict(size=12, color=w["text"], family="IBM Plex Sans, sans-serif"))
    hidden = dict(UNSEEN, yaxis="y")
    edges = pd.concat([(df[b] != df[b].shift()) | (df[b] != df[b].shift(-1)) for b in blocks], axis=1).any(axis=1)
    edges.iloc[::-(-len(df) // 700)] = True
    points = df[edges]                      # about one for each pixel of the height, and both ends of every block
    for i, name in enumerate(blocks, start=1):
        block = (points[name].fillna("").astype(str) if name != "SubActivity" else points["Activity"] + points[name].astype(str))
        number = (block != block.shift()).cumsum()
        start = points[time].groupby(number).transform("first")
        end = start.groupby(number).first().shift(-1).fillna(points[time].iloc[-1]).reindex(number).to_numpy()
        show = (points[name].fillna("") != "").to_numpy()
        text = [f"<b>{escape(_without_number(v))}</b>" + (f"<br>{escape(str(act))}" if name == "SubActivity" else "")
                + f"<br>{a:%H:%M} to {pd.Timestamp(b):%H:%M} ({length(a, b)})"
                for v, act, a, b in zip(points[name], points["Activity"], start, end)]
        fig.add_scatter(x=[name] * int(show.sum()), y=points[time][show], xaxis="x" if i == 1 else f"x{i}",
                        hovertext=[t for t, k in zip(text, show) if k], hovertemplate="%{hovertext}<extra></extra>",
                        hoverlabel=style, name=name, **hidden)
    first = fig.layout["xaxis" if n == 0 else f"xaxis{n + 1}"].domain[0]
    top = f"x{tracks_n + 1}"
    fig.layout[f"xaxis{tracks_n + 1}"] = dict(domain=[first, 1], anchor="y", range=[first, 1], visible=False, fixedrange=True)
    values, template = _hover_values(df, tracks, time, blocks)
    fig.add_scatter(x=[right + 0.004] * len(df), y=df[time], xaxis=top, customdata=values, hovertemplate=template,
                    hoverlabel=style, name=HOVER_NAME, **hidden)
    # the lines of the time grid stop at the last track
    fig.add_shape(type="rect", xref="paper", yref="paper", x0=right + 0.002, x1=1, y0=0, y1=1, layer="above",
                  fillcolor=w["panel"], line=dict(width=0))
    fig.add_annotation(xref="paper", yref="paper", x=right + 0.03, y=0, xanchor="left", yanchor="bottom", align="left",
                       showarrow=False, text="<br>".join(legend_lines), font=dict(size=11, color=w["muted"]))
    fig.update_layout(hovermode="closest", hoverdistance=-1, spikedistance=-1,
                      # scrolling stretches or squeezes the time, dragging moves it, never beyond the data
                      dragmode="pan", uirevision=f"{df[time].iloc[0]}|{df[time].iloc[-1]}|{len(blocks)}",
                      yaxis=dict(gridcolor="rgba(127,140,148,.14)", fixedrange=False, minallowed=fig.layout.yaxis.range[1],
                                 maxallowed=fig.layout.yaxis.range[0], showspikes=True, spikemode="across", spikesnap="cursor",
                                 spikethickness=1, spikedash="solid", spikecolor=BRAND))


def legend_text(used, in_slip: bool) -> list[str]:
    """legend() as lines for inside a chart."""
    w = colors()
    return [f'<span style="color:{w[k]}">■</span> {k}' for k in GROUPS if k in used] + (
        ["● Hookload below<br>    in-slip threshold", "┈ In-slip threshold"] if in_slip else [])


# Realtime logs that can be picked in the track settings: {column name: label}
LOG_RTDC = {"hklda": "Hookload", "blockpos": "Block pos", "rop": "ROP", "stppress": "SPP", "woba": "WOB",
            "torqa": "Torque", "rpm": "RPM", "mudflowin": "Flow in", "bitdepth": "Bit depth", "md": "MD",
            "speeddown": "Speed down", "speedup": "Speed up"}
DEFAULT_TRACKS = [["hklda", "woba"], ["blockpos"], ["rop", "rpm"], ["stppress", "mudflowin"]]
MAX_TRACKS = 4
BLOCK_WIDTH = {"Activity": 0.5, "SubActivity": 0.5, "Stand": 0.25, "Connection": 0.25}     # a log track is 1
BLOCKS = ["Activity", "SubActivity"]        # always on show
MORE_BLOCKS = ["Stand", "Connection"]       # can be added


def curve_colors() -> list[str]:
    """Log colors within one track, in order: first log, second log, and so on."""
    w = colors()
    return [w["curve"], BRAND, w["Tripping"], w["Other"]]


def fmt_num(x: float) -> str:
    return f"{x:,.0f}" if abs(x) >= 100 or float(x).is_integer() else f"{x:,.1f}"


def log_scale(s: pd.Series) -> tuple[float, float]:
    """Min and max rounded from the data, as the starting scale of one log."""
    a, b = float(s.min()), float(s.max())
    if not (math.isfinite(a) and math.isfinite(b)) or a == b:
        return (a - 1, b + 1) if math.isfinite(a) else (0.0, 1.0)
    step = 10 ** math.floor(math.log10(b - a)) / 2
    return math.floor(a / step) * step, math.ceil(b / step) * step


def apply_track_edits(table: pd.DataFrame, e: dict, df: pd.DataFrame, label_to_col: dict[str, str]) -> pd.DataFrame:
    """Apply st.data_editor edits to the track table. A changed log without a new min and max uses its data scale."""
    t = table.copy()
    for i, changes in e.get("edited_rows", {}).items():
        for col, value in changes.items():
            t.at[int(i), col] = value
        if "Log" in changes and changes["Log"] in label_to_col and not {"Min", "Max"} & set(changes):
            t.at[int(i), "Min"], t.at[int(i), "Max"] = log_scale(df[label_to_col[changes["Log"]]])
    t = t.drop(index=[int(i) for i in e.get("deleted_rows", [])])
    new = []
    for b in e.get("added_rows", []):
        mn, mx = log_scale(df[label_to_col[b["Log"]]]) if b.get("Log") in label_to_col else (None, None)
        new.append(dict(Track=b.get("Track", 1), Log=b.get("Log"),
                         Min=mn if b.get("Min") is None else b["Min"], Max=mx if b.get("Max") is None else b["Max"]))
    return pd.concat([t, pd.DataFrame(new, columns=t.columns)], ignore_index=True) if new else t.reset_index(drop=True)


def track_settings(df: pd.DataFrame, available: dict[str, str], default: list[list[str]], key: str = "pdu_track",
                   max_n: int = MAX_TRACKS) -> tuple[list[str], list[list[dict]]]:
    """A "Tracks" button holding the log plot settings: the number of tracks, the logs in each track, and each log's min
    and max. Returns (category tracks, log tracks), for log_tracks().

    available: {column name: label} of the logs that can be picked. default: the starting tracks, each a list of
    column names. One track can hold several logs. A category is never put in a log track: Activity and SubActivity
    always have a track of their own on the left, Stand and Connection can be added there. The settings are kept in
    st.session_state[key], so other pages that use the same key share them.
    """
    label_to_col = {v: k for k, v in available.items()}

    def initial() -> dict:
        rows = [dict(Track=i + 1, Log=available[k], Min=log_scale(df[k])[0], Max=log_scale(df[k])[1])
                 for i, cols in enumerate(default) for k in cols if k in available]
        return dict(n=len(default), table=pd.DataFrame(rows, columns=["Track", "Log", "Min", "Max"]), version=0,
                    data=data, edited=False, more=[])

    data = (len(df), df["dt"].iloc[0], df["dt"].iloc[-1])
    if key not in st.session_state:
        st.session_state[key] = initial()
    setup = st.session_state[key]
    if setup["data"] != data:  # other hours or another well: new scales, unless the user set them
        if not setup["edited"]:
            setup.update(table=initial()["table"], version=setup["version"] + 1)
        setup["data"] = data
    k_n, k_more, k_ed = f"{key}_n", f"{key}_more", f"{key}_ed_{setup['version']}"

    def change_n() -> None:
        setup["n"] = st.session_state[k_n]

    def change_more() -> None:
        setup["more"] = [b for b in MORE_BLOCKS if b in st.session_state[k_more]]

    def edit() -> None:  # apply the edits to the stored table, then build a new editor on top of it
        setup["table"] = apply_track_edits(setup["table"], st.session_state[k_ed], df, label_to_col)
        setup["version"] += 1
        setup["edited"] = True

    def restore() -> None:
        st.session_state[key] = {**initial(), "version": setup["version"] + 1}
        for k in (k_n, k_more):  # these are rebuilt from the default settings
            st.session_state.pop(k, None)

    with st.popover("Tracks", icon=":material/tune:", type="tertiary", help="Plot parameters for the log"):
        st.pills("Also show", MORE_BLOCKS, selection_mode="multi", default=setup["more"], key=k_more, on_change=change_more,
                 help="Activity and SubActivity always have their own track on the left. Stand and Connection are added beside them.")
        st.number_input("Log tracks", 1, max_n, value=setup["n"], key=k_n, on_change=change_n, help="One track can hold several logs.")
        st.data_editor(setup["table"], key=k_ed, on_change=edit, num_rows="dynamic", hide_index=True, width="stretch",
                       column_config={
                           "Track": st.column_config.SelectboxColumn(options=list(range(1, max_n + 1)), required=True,
                                                                     default=1, width="small"),
                           "Log": st.column_config.SelectboxColumn(options=list(available.values()), required=True),
                           "Min": st.column_config.NumberColumn(help="Left edge of the track. Larger than Max flips the scale."),
                           "Max": st.column_config.NumberColumn(help="Right edge of the track")})
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption("Add a row with + to put another log in a track. Min and Max start from the data.")
            st.button("Reset", icon=":material/restart_alt:", type="tertiary", on_click=restore, key=f"{key}_reset")
    tracks = [[] for _ in range(setup["n"])]
    for b in setup["table"].itertuples():
        if b.Log in label_to_col and pd.notna(b.Track) and int(b.Track) <= setup["n"] and pd.notna(b.Min) and pd.notna(b.Max):
            tracks[int(b.Track) - 1].append(dict(col=label_to_col[b.Log], label=b.Log, min=float(b.Min), max=float(b.Max)))
    return [*BLOCKS, *setup["more"]], tracks
