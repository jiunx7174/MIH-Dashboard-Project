# Parama Data Unit · Digital brand guide

This proposed system translates [PDU’s public site](https://pduid.com/) into a working reference for the real-time drilling dashboard. It supplements the existing v5 theme. PDU has not formally approved these guidelines.

Open [the interactive specimen](index.html) to copy colors, switch display modes and inspect example readings. [tokens.css](tokens.css) supplies reusable custom properties for HTML prototypes. The Streamlit app continues to read [its shared TOML theme](../../Streamlit_App_v5/Config/pdu_theme.toml). Keep colors in sync when changing either file.

## Evidence from the public site

- [Core stylesheet](https://pduid.com/build/assets/app-CNhZug29.css) defines IBM Plex Sans, ink #212020, orange #EF5A2A, peach #FFB098, tint #FFF7F5, white #FFFFFF and neutral grays. Its supporting colors are teal #00A69E, blue #5689FF, red #FF5659 and yellow #FFCA3A.
- [Homepage styles](https://pduid.com/build/assets/index-CGUuA4Zg.css) use 32 px bold uppercase for the company name, 24 px bold for cards, 32 px semibold for statistics and 16 px regular for descriptions. [Navigation](https://pduid.com/build/assets/navbar-BTSElGm7.css) uses 14 px semibold. [Buttons](https://pduid.com/build/assets/button-Dc03rl3h.css) include rounded outlines and the variant #F35728 for selected controls.
- The [website symbol](https://pduid.com/icons/icon-default.svg) contains #EF5929. Preserve embedded artwork colors. Use the site's primary orange for UI accents.
- The site describes mudlogging, MWD, directional drilling and PLT work. Use the full name **Parama Data Unit** on first contact and **PDU** in compact areas. The cover description is proposed copy. The site’s placeholder motto and testimonial text are excluded.

## Proposed use

Use the [light-background logo](../../Streamlit_App_v5/assets/logo_on_light.png) or [dark-background logo](../../Streamlit_App_v5/assets/logo_on_dark.png) on quiet surfaces. Keep at least one quarter of the symbol width clear on each side. If the full name becomes hard to read, use the [symbol](../../Streamlit_App_v5/assets/symbol.png) with the product name in plain text. Preserve proportions. Use the contour illustration only on covers, away from data and labels.

For corporate communications, use ink on white with one orange accent. Use a field photograph with identifiable subject matter when suitable approved photography exists. Keep headings short and state the service, measurement or action directly. For example, write “Last sample 14:32 WIB” and “Connection lost” in place of vague status messages.

Use [local IBM Plex Sans](../../Streamlit_App_v5/static/ibm-plex-sans.woff2) with its [license](../../Streamlit_App_v5/static/ibm-plex-sans-LICENSE.txt). Use tabular digits, stable decimal precision and visible units. Reserve uppercase for short labels and corporate headlines. Use sentence case for dashboard navigation, controls and help. Start with an 8 px spacing rhythm, 4 px for close pairs, 16 px panel padding and 6 px corners.

## RTDC application

Use UI UX Pro Max's compact operations layout (density 8, variance 3) with the project's own type and colors. For new Streamlit pages, consult the bundled dashboard-metrics example for metric groups, and dense-dashboard for spacing. Adapt these patterns through [pdu_ui.py](../../Streamlit_App_v5/pdu_ui.py). Check the version-matched Streamlit references before changing widgets, chart rendering, fragments or themes.

1. Keep rig, well, activity, timezone and sample age visible. Label simulated and historical data. Use the data source's freshness policy. Mark stale readings with their last timestamp. Leave gaps for missing samples and never invent alarm limits.
2. Place the current value and unit above its trend. Align identical time windows. Keep zoom and selection stable on refresh. Give each chart a text summary and an accessible table.
3. Keep the existing activity colors and provide visible activity names.

| Activity | Light | Dark |
| --- | --- | --- |
| Drilling | #EF5A2A | #EF5A2A |
| Circulation | #257DE0 | #338CED |
| Tripping | #00937A | #00A888 |
| Other | #7B8890 | #8A979F |

4. Treat connection state as a separate concept. Use text plus an icon, with the proposed connected, delayed and offline colors in the stylesheet. Keep operational alarms separate from brand decoration and feed state.
5. Use the v5 surfaces, text, links and curves in `tokens.css`. The selection fill and connection colors are proposed additions. Use orange for accents. For small text, ink on orange measures 4.77:1 and white on orange measures 3.41:1. On white, use #B83A12 for links (5.75:1). On #1B2227, use #F58A66 (6.68:1).
6. Verify keyboard focus, touch targets, both appearances, long labels and narrow widths. Check text at 4.5:1 or better and meaningful chart marks at 3:1 or better against their immediate backgrounds. Add labels or outlines where adjoining fills are hard to separate.
