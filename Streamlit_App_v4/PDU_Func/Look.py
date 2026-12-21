"""The look of v5 (PDU design) for v4: logo, colors, font and the sidebar menu.

Only how the app looks. The pages, buttons and what they do stay as they are.
The theme (colors and font) is in Config/pdu_theme.toml, the same file as v5.
"""
from html import escape
from pathlib import Path

import streamlit as st

ASSETS = Path(__file__).parent.parent / "assets"
BRAND = "#EF5A2A"

# The general part of the v5 CSS (Streamlit_App_v5/pdu_ui.py). Colors come from the theme text color,
# so they suit both dark and light themes.
_CSS = f"""<style>
:root {{ --pdu: {BRAND}; --pdu-line: color-mix(in srgb, currentColor 17%, transparent); }}
[data-testid="stHeader"] {{ background: transparent; }}
[data-testid="stMainBlockContainer"] {{ padding: 3.4rem 2.2rem 3rem; max-width: 120rem; }}

.st-key-pdu_look {{ display: none; }}

/* Logo */
[data-testid="stSidebarHeader"] {{ height: auto; padding: 1.4rem 1.2rem .6rem; align-items: flex-start; }}
[data-testid="stSidebarHeader"] img {{ height: 5.6rem; max-width: none; margin: 0; }}
/* the name of the app starts at the left edge of the letters in the logo */
.pdu-app {{ display: flex; flex-wrap: wrap; align-items: center; gap: .1rem .6rem; padding: 0 0 .4rem 1rem; line-height: 1.3; }}
.pdu-app b {{ font-size: 1.25rem; font-weight: 600; letter-spacing: .06em; }}
.pdu-app span {{ font-size: .8rem; font-weight: 600; padding: .1rem .45rem; border-radius: 4px; background: color-mix(in srgb, var(--pdu) 16%, transparent); }}

/* Menu buttons: the page that is open has a pointed marker like the rays in the logo */
.st-key-pdu_menu {{ gap: .15rem; }}
.st-key-pdu_menu .stButton, .st-key-pdu_menu button, .st-key-pdu_menu button > div {{ width: 100%; justify-content: flex-start; }}
.st-key-pdu_menu button {{ position: relative; min-height: 2.5rem; padding-left: 1.1rem; border: 0; background: transparent; }}
.st-key-pdu_menu button[kind="primary"] {{ background: color-mix(in srgb, var(--pdu) 16%, transparent); color: inherit; font-weight: 600; }}
.st-key-pdu_menu button[kind="primary"]::before {{
  content: ""; position: absolute; left: 0; top: 18%; bottom: 18%; width: .5rem;
  background: var(--pdu); clip-path: polygon(0 0, 45% 0, 100% 50%, 45% 100%, 0 100%); }}

/* Primary buttons: dark text on orange for enough contrast */
[data-testid="stMain"] button[kind^="primary"]:enabled, [data-testid="stDialog"] button[kind^="primary"]:enabled {{ color: #1A1614; font-weight: 600; }}
[data-testid="stMain"] button[kind^="primary"]:enabled:hover, [data-testid="stDialog"] button[kind^="primary"]:enabled:hover {{
  background: #FF7243; border-color: #FF7243; color: #1A1614; }}

.pdu-account {{ font-size: .87rem; line-height: 1.5; border-top: 1px solid var(--pdu-line); padding-top: .9rem;
  color: color-mix(in srgb, currentColor 68%, transparent); }}
</style>"""

# Streamlit does not rerun the page when the user switches between dark and light themes, but the logo is
# picked in Python. This invisible component triggers the rerun.
_theme_watcher = st.components.v2.component("pdu_theme_watcher", html="<span></span>", js="""
export default function ({ parentElement, setTriggerValue }) {
  const read = () => getComputedStyle(parentElement.querySelector('span')).getPropertyValue('--st-background-color').trim();
  let old = read();
  const t = setInterval(() => { const b = read(); if (b && b !== old) { old = b; setTriggerValue('change', b); } }, 400);
  return () => clearInterval(t);
}""")


def is_dark() -> bool:
    return st.context.theme.type != "light"


def setup_page(title: str) -> None:
    """Call once at the top, in place of st.set_page_config."""
    st.set_page_config(title, str(ASSETS / "symbol.png"), layout="wide")
    st.logo(str(ASSETS / f"logo_on_{'dark' if is_dark() else 'light'}.png"), size="large", icon_image=str(ASSETS / "symbol.png"))
    with st.container(key="pdu_look"):
        # The empty <i> keeps the CSS here: HTML with only <style> goes to the container of st.toast,
        # and a toast from a fragment then replaces it, so the page loses its look.
        st.html(f"<i></i>{_CSS}")
        _theme_watcher(key="theme_watcher", on_change_change=lambda: None)


def app_name(name: str, version: str) -> str:
    return f'<div class="pdu-app"><b>{escape(name)}</b><span>{escape(version)}</span></div>'


def account(lines: list[str]) -> str:
    return '<div class="pdu-account">' + "<br>".join(escape(str(x)) for x in lines) + "</div>"
