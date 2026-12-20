"""Halaman Activity Mapping: data realtime, Section Params, dan Rig Activity. Tab Override: test_activity_override.py."""
import datetime

import pytest

import fake_dome
from conftest import APPLY_RANGE, SUBMIT_DATE
from fake_dome import Response, USER_ID, WID

START, END = "2024-02-15 08:00:00", "2024-02-15 14:00:00"
SECTION = "SectionParamsTable_DataEditor"
SUBMIT_SECTION = "FormSubmitter:SectionParamsTable_Form-Save thresholds"


@pytest.fixture
def mapping(app):
    return app.open(START, END).page("Activity Mapping")


def realtime_table(app):
    app.tab("Realtime data")
    return next(d.value for d in app.at.dataframe if "bitdepth" in d.value.columns)


def test_realtime_data(mapping):
    table = realtime_table(mapping)
    assert len(table) == 6 * 3600 / 5
    assert table["dt"].is_monotonic_increasing
    assert len(mapping.at.get("plotly_chart")) == 1


@pytest.mark.parametrize("page, submit", [("Activity Mapping", APPLY_RANGE), ("Dashboard", SUBMIT_DATE)])
def test_end_before_start_is_refused(app, dome, page, submit):
    app.open(END, START).click_key(page).click_key(submit, check=False)
    assert "must be less than" in app.at.error[0].value


def test_range_is_limited_to_48_hours(app, dome):
    app.open("2024-02-15 00:00:00", "2024-02-17 00:05:00").click_key("Activity Mapping").click_key(APPLY_RANGE, check=False)
    assert "48 hours" in app.at.error[0].value


def chart_titles(app):
    """Tulisan di kepala setiap track, dari kiri ke kanan."""
    import json
    layout = json.loads(app.at.get("plotly_chart")[0].proto.spec)["layout"]
    titles = {}
    for a in layout["annotations"]:
        if a["xref"].endswith(" domain"):
            titles.setdefault(int(a["xref"][1:-7] or 1), []).append(a["text"])
    return [" ".join(titles[k]).replace("Sub-<br>activity", "SubActivity") for k in sorted(titles)]


def test_hover_labels_and_borders_of_the_log(mapping):
    """Setiap saat hanya satu label: nama blok di track kategori, atau semua nilai di kanan."""
    import json
    fig = json.loads(mapping.at.get("plotly_chart")[0].proto.spec)
    layout = fig["layout"]
    assert layout["hovermode"] == "closest" and layout["yaxis"]["spikesnap"] == "cursor"
    with_label = {t["name"]: t for t in fig["data"] if t.get("hoverinfo") != "skip"}
    assert set(with_label) == {"Activity", "SubActivity", "pdu_hover"}
    assert "DRILLING FORMATION" in with_label["Activity"]["hovertext"][0]
    assert {t["mode"] for t in with_label.values()} == {"lines"}                # ribuan marker membuat zoom berat
    assert layout["dragmode"] == "pan" and not layout["yaxis"]["fixedrange"]    # scroll mengubah skala waktu
    width = [layout[f"xaxis{i or ''}"]["domain"] for i in ("", 2, 3)]
    assert (width[0][1] - width[0][0]) / (width[2][1] - width[2][0]) == pytest.approx(0.5)
    assert "Drilling" in layout["annotations"][-1]["text"]


def test_both_panels_have_the_same_height(mapping):
    """Log dan tab di kanan memakai satu aturan tinggi yang sama, dan grafik log mengikuti tinggi panelnya."""
    css = "\n".join(m.proto.body for m in mapping.at.get("html")) + "\n".join(m.value for m in mapping.at.markdown)
    rule = next(line for line in css.splitlines() if ".st-key-panel_chart" in line and "height:" in line)
    assert ".st-key-panel_tabs" in rule.split("{")[0]


def test_dates_of_another_well_count_after_apply_range(app):
    app.open(START, END).page("Activity Mapping")
    app.at.selectbox(key="SYNC_SelWell").select(fake_dome.WELL_OTHER)
    app.run(check=False)
    app.at.selectbox(key="SYNC_SelWell").select(fake_dome.WELL)
    app.run()
    assert "Apply range" in app.at.info[0].value and not app.at.get("plotly_chart")


def test_choose_the_tracks(mapping):
    """Activity dan SubActivity selalu ada; paling banyak 4 track log, satu track bisa berisi beberapa log."""
    titles = chart_titles(mapping)
    assert titles[:2] == ["Activity", "SubActivity"] and len(titles) == 6
    assert "Hookload" in titles[2] and "WOB" in titles[2]
    n = mapping.at.number_input(key="pdu_track_n")
    assert n.max == 4
    n.set_value(1)
    mapping.at.button_group(key="pdu_track_more").set_value(["Stand", "Connection"])
    mapping.run()
    titles = chart_titles(mapping)
    assert titles[:4] == ["Activity", "SubActivity", "Stand", "Connection"] and len(titles) == 5
    mapping.tab("Override")
    assert chart_titles(mapping)[:4] == ["Activity", "SubActivity", "Stand", "Connection"]


def test_new_range_is_kept_in_the_url(mapping):
    mapping.at.get("datetime_input")[1].set_value(datetime.datetime(2024, 2, 15, 12, 0))
    mapping.click_key(APPLY_RANGE)
    assert realtime_table(mapping)["dt"].iloc[-1] == datetime.datetime(2024, 2, 15, 12, 0)
    value = mapping.at.query_params["EndTimeRT"]
    assert (value if isinstance(value, str) else value[0]) == "12:00:00"


def test_fastapi_down_shows_a_clear_error(app, dome):
    dome.down.add("section-params-table")
    app.open(START, END)
    app.click_key("Activity Mapping", check=False)
    assert not app.at.exception
    assert "FastAPI" in app.at.error[0].value


def test_well_without_section_params_asks_for_them_first(app):
    """Tabel thresholds tetap bisa diisi; grafik baru muncul setelah terisi."""
    app.open(START, END, well=fake_dome.WELL_OTHER).click_key("Activity Mapping", check=False)
    assert not app.at.exception
    assert "No thresholds yet" in app.at.error[0].value
    assert "no in-slip threshold" in app.at.info[0].value
    assert len(app.table(SECTION)) == 0
    assert not app.at.get("plotly_chart")


# ---- Section Params -------------------------------------------------------------
def test_section_params_blank_casing_threshold(mapping, dome):
    mapping.edit(SECTION, added=[{"DateTime": "2024-02-15T10:00:00.000", "Section Size": '17-1/2"',
                                  "In-Slip Threshold": 55, "PIC": USER_ID}])
    mapping.click_key(SUBMIT_SECTION)
    assert dome.sections[1:] == [dict(wid=WID, DateTime="2024-02-15 10:00:00", SectionSize='17-1/2"',
                                      InSlipThreshold=55.0, InSlipRunCasingThreshold=-999999.0, PIC=USER_ID)]
    table = mapping.table(SECTION)
    assert table["In-Slip Run Casing Threshold"].isna().all()      # di layar tetap kosong

    row = table["Section Size"].tolist().index('17-1/2"')
    mapping.edit(SECTION, deleted=[row]).click_key(SUBMIT_SECTION)
    assert [s["SectionSize"] for s in dome.sections] == ['26"']


def test_section_params_change_one_value(mapping, dome):
    mapping.edit(SECTION, edited={0: {"In-Slip Threshold": 70}}).click_key(SUBMIT_SECTION)
    assert dome.sections == [dict(wid=WID, DateTime="2024-02-07 00:00:00", SectionSize='26"', InSlipThreshold=70.0,
                                  InSlipRunCasingThreshold=-999999.0, PIC="MIH")]


def test_section_params_incomplete_row_is_refused(mapping, dome):
    mapping.edit(SECTION, added=[{"DateTime": "2024-02-15T10:00:00.000", "PIC": USER_ID}])
    mapping.click_key(SUBMIT_SECTION, check=False)
    assert not mapping.at.exception
    assert mapping.at.error[0].value == "The new row is incomplete. Fill in: Section Size, In-Slip Threshold."
    assert dome.writes == []


def test_section_params_edits_are_kept_when_fastapi_is_down(mapping, dome):
    fail(dome, "section-params-table/change")
    mapping.edit(SECTION, edited={0: {"In-Slip Threshold": 70}}).click_key(SUBMIT_SECTION, check=False)
    assert not mapping.at.exception
    assert "could not be saved" in mapping.at.error[0].value and "Error code" in mapping.at.error[0].value
    assert mapping.at.session_state[SECTION]["edited_rows"] == {0: {"In-Slip Threshold": 70}}
    assert dome.sections[0]["InSlipThreshold"] == 63.0


# ---- Rig Activity ---------------------------------------------------------------
def fail(dome, path, method=None, answer=None, after=0):
    """DOME / FastAPI menolak permintaan ke path ini, setelah beberapa yang berhasil."""
    original, count = dome.request, []

    def request(session, m, url, **kw):
        if path in url and (method is None or m.upper() == method):
            count.append(1)
            if len(count) > after:
                return answer or Response("Internal Server Error", 500)
        return original(session, m, url, **kw)
    dome.request = request


def fill_insert(app, time="10:15:30"):
    rig_mode(app, "Insert")
    app.at.date_input(key="RigEditDate").set_value(datetime.date(2024, 2, 15))
    app.at.text_input(key="RigEditTime").set_value(time)
    app.at.selectbox(key="RigInsertActivityWidget").select("Rig Repair")
    return app.run(check=False)


@pytest.fixture
def toasts(monkeypatch):
    import streamlit as st
    shown = []
    monkeypatch.setattr(st, "toast", lambda body, **kw: shown.append(body))
    return shown


def rig_mode(app, mode):
    app.at.toggle(key="IsRigActivityEdit").set_value(True)
    app.run()
    app.at.segmented_control(key="RigEditAction").set_value(mode)
    return app.run()


def test_rig_activity_insert(mapping, dome):
    rig_mode(mapping, "Insert")
    assert mapping.at.button(key="RigEditSubmit").disabled
    mapping.at.date_input(key="RigEditDate").set_value(datetime.date(2024, 2, 15))
    mapping.at.text_input(key="RigEditTime").set_value("10:15:30")
    mapping.at.selectbox(key="RigInsertActivityWidget").select("Rig Repair")
    mapping.run().click_key("RigEditSubmit")
    assert dome.writes == [("rig_insert", {"wid": WID, "DateTime": "2024-02-15 10:15:30", "ActCode": 11})]


@pytest.mark.parametrize("answer", [
    Response("Internal Server Error", 500), Response({"status": 404, "message": "well not found"})])
def test_rig_activity_not_saved_is_not_shown_as_saved(mapping, dome, toasts, answer):
    """Dulu selalu muncul "is inserted", juga kalau DOME menolak."""
    fail(dome, "drilling-activity", "POST", answer)
    fill_insert(mapping).click_key("RigEditSubmit", check=False)
    assert not mapping.at.exception
    error = mapping.at.error[0].value
    assert "not saved" in error and "Insert 2024-02-15 10:15:30: Rig Repair" in error and "Error code" in error
    assert toasts == []


def test_rig_activity_wrong_time_cannot_be_sent(mapping, dome):
    fill_insert(mapping, time="25:00")
    assert "Invalid time" in mapping.at.error[0].value
    assert mapping.at.button(key="RigEditSubmit").disabled


def test_rig_activity_tells_which_rows_are_saved(mapping, dome, toasts):
    rig_mode(mapping, "Update")
    fail(dome, "drilling-activity", "PUT", after=1)
    mapping.edit("RigUpdateActivityWidget", edited={i: {"Detail Rig Activity": "Flow Check"} for i in range(3)})
    mapping.run().click("Update", check=False)
    assert len(dome.written("rig_update")) == 1
    assert toasts[0].count("Update ") == 1 and mapping.at.error[0].value.count("- Update ") == 2


def test_rig_activity_unreachable_is_not_an_empty_table(app, dome):
    """Dulu halaman menampilkan "No Rig Activity" saat DOME tidak menjawab."""
    fail(dome, "drilling-activity", "GET")
    app.open(START, END).click_key("Activity Mapping", check=False)
    assert not app.at.exception
    assert "Loading the Rig Activity from DOME" in app.at.error[0].value


def test_recalculate_stops_without_rig_activity(app, dome):
    fail(dome, "drilling-activity", "GET")
    app.open(START, END).page("Dashboard")
    app.recalculate("2024-02-15 09:00:00", "2024-02-15 10:00:00", check=False)
    assert "No data has been changed" in app.at.error[0].value
    assert dome.writes == []


def test_rig_activity_update(mapping, dome, toasts):
    rig_mode(mapping, "Update")
    newest = max(dome.rig[WID], key=lambda r: r["dt"])["id"]
    mapping.edit("RigUpdateActivityWidget", edited={0: {"Detail Rig Activity": "Flow Check"}})
    mapping.run().click("Update")
    assert dome.writes == [("rig_update", {"wid": WID, "ActCode": 30, "id": newest})]
    assert len(toasts) == 1 and "Flow Check" in toasts[0]


def test_rig_activity_remove(mapping, dome):
    """AppTest tidak bisa memilih baris di tabel Remove (tabelnya tanpa key), jadi tombolnya
    dicek nonaktif dan fungsi hapusnya dipanggil langsung."""
    rig_mode(mapping, "Remove")
    button = next(b for b in mapping.at.button if b.label == "Remove Selected Rows")
    assert button.disabled
    from PDU_Func import IO_Data
    n = len(dome.rig[WID])
    IO_Data.deleteRigActivity({"wid": WID}, row_id="26")
    assert dome.writes == [("rig_delete", {"wid": WID, "id": "26"})]
    assert len(dome.rig[WID]) == n - 1
