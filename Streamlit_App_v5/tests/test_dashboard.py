"""Halaman Dashboard: grafik, filter, Remarks, dan Recalculate."""
import numpy as np
import pandas as pd
import pytest

import fake_dome
from fake_dome import USER_ID, assert_no_gap_or_overlap

START, END = "2024-02-15 08:00:00", "2024-02-15 14:00:00"
REMARKS = "RemarksActSumTable_DataEditor"


@pytest.fixture
def dashboard(app):
    return app.open(START, END).page("Dashboard")


def two_sections(dome):
    """Baris mulai jam 11:00 diberi section lain supaya Section Filter punya pilihan."""
    for row in dome.rows("2024-02-15 11:00:00"):
        row["section"] = '17-1/2"'


def test_charts_and_table(dashboard):
    assert len(dashboard.at.get("plotly_chart")) == 10
    table = dashboard.table(REMARKS)
    assert len(table) == 26
    # baris yang mulai di dalam rentang tampil walaupun selesainya lewat dari jam akhir
    assert str(table["StartDateTime"].iloc[-1]) == "2024-02-15 13:11:50"


def test_time_vs_depth_is_one_line_per_activity():
    """Dulu satu trace per baris: 14 detik untuk satu well penuh."""
    from PDU_Func import Viz_Data
    rows = pd.DataFrame(
        [("2024-02-15 08:40:00", "2024-02-15 09:00:00", "TRIP IN", "300"),        # sengaja tidak urut
         ("2024-02-15 08:00:00", "2024-02-15 08:20:00", "TRIP IN", "100"),
         ("2024-02-15 08:20:00", "2024-02-15 08:40:00", "CIRCULATION", "200")],
        columns=["StartDateTime", "EndDateTime", "LABEL_Activity", "Bit_Depth_avg"])
    fig = Viz_Data.getTimeVsDepthChart(rows)
    assert [(t.name, t.showlegend) for t in fig.data] == [("TRIP IN", True), ("CIRCULATION", True)]

    def points(trace):
        return [(str(x)[11:16], None if np.isnan(y) else y) for x, y in zip(trace.x, trace.y)]
    # mulai dari kedalaman baris sebelumnya, titik tiap 15 menit, waktu selesai, lalu garis diputus
    assert points(fig.data[0]) == [
        ("08:00", 100), ("08:00", 100), ("08:15", 100), ("08:20", 100), ("08:20", None),
        ("08:40", 200), ("08:40", 300), ("08:55", 300), ("09:00", 300), ("09:00", None)]
    assert points(fig.data[1]) == [
        ("08:20", 100), ("08:20", 200), ("08:35", 200), ("08:40", 200), ("08:40", None)]
    assert len(Viz_Data.getTimeVsDepthChart(rows.head(0)).data) == 0


def test_chart_checkboxes(dashboard):
    dashboard.at.checkbox(key="DrillingCheckbox").uncheck()
    dashboard.run()
    assert len(dashboard.at.get("plotly_chart")) < 10


def test_well_without_data_shows_a_message(app):
    app.open(START, END, well=fake_dome.WELL_OTHER).page("Dashboard")
    assert "No data available for the selected date range." in [w.value for w in app.at.warning]


def test_dome_down_shows_a_clear_error(app, dome):
    dome.down.add("ActivitySummary/get_data")
    app.open(START, END)
    app.click_key("Dashboard")
    app.click_key("FormSubmitter:DateForm-Submit", check=False)
    assert not app.at.exception
    assert "Error code" in app.at.error[0].value


def test_section_filter(app, dome):
    two_sections(dome)
    app.open(START, END).page("Dashboard")
    app.at.selectbox(key="SectionFilter").select('17-1/2"')
    app.run()
    table = app.table(REMARKS)
    assert set(table["Section"]) == {'17-1/2"'}
    assert 0 < len(table) < 26


def changed_rows(before, after, wid=fake_dome.WID):
    a, b = before[wid], after[wid]
    return {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}


def test_remark_changes_only_the_edited_row(dashboard, dome):
    before = dome.snapshot()
    row = 5
    start = str(dashboard.table(REMARKS)["StartDateTime"].iloc[row])
    dashboard.edit(REMARKS, edited={row: {"Remarks": "catatan uji"}}).run()
    dashboard.click("Update Remarks")
    assert "Remarks Updated!" in [s.value for s in dashboard.at.success]
    assert dome.summary[fake_dome.WID][start]["remark"] == "catatan uji"
    assert dome.summary[fake_dome.WID][start]["pic"] == USER_ID
    assert changed_rows(before, dome.summary) == {start}


def test_remark_with_section_filter_goes_to_the_row_on_screen(app, dome):
    """Dulu remark masuk ke baris yang salah kalau Section Filter aktif."""
    two_sections(dome)
    app.open(START, END).page("Dashboard")
    app.at.selectbox(key="SectionFilter").select('17-1/2"')
    app.run()
    start = str(app.table(REMARKS)["StartDateTime"].iloc[2])
    app.edit(REMARKS, edited={2: {"Remarks": "catatan section"}}).run().click("Update Remarks")
    assert [k for k, r in dome.summary[fake_dome.WID].items() if r["remark"] == "catatan section"] == [start]


def test_table_data_is_not_changed_by_the_charts(dashboard, monkeypatch):
    """Kalau grafik ikut mengubah data tabel, Streamlit menganggapnya tabel baru dan edit
    Remarks yang pertama hilang. Di browser itu terlihat; di sini dicek dari datanya."""
    import Page.SubPage.ActSumTableViz as table_page
    seen = []
    original = table_page.App
    monkeypatch.setattr(table_page, "App", lambda df, *a, **kw: (seen.append((df, df.copy())), original(df, *a, **kw))[1])
    dashboard.run()
    assert seen
    for used, at_display in seen:
        assert used.dtypes.equals(at_display.dtypes)
        assert used.equals(at_display)


def test_recalculate_keeps_remarks_and_sets_pic(dashboard, dome):
    rows = dome.summary[fake_dome.WID]
    rows["2024-02-15 09:08:25"].update(remark="catatan lama", pic="MIH")
    rows["2024-02-15 12:01:35"].update(remark="di luar rentang", pic="MIH")
    before = dome.snapshot()

    # Jam penuh: rentang Recalculate selalu dibulatkan ke jam penuh oleh splitDateTime
    dashboard.recalculate("2024-02-15 09:00:00", "2024-02-15 10:00:00")

    # Hitungan melebar ke stand yang utuh; baris di luar yang dihapus tidak boleh berubah
    touched = {w["time_start"] for n in ("summary_delete", "summary_create") for w in dome.written(n)}
    assert touched
    assert changed_rows(before, dome.summary) <= touched
    assert min(touched) < "2024-02-15 09:00:00" and max(touched) > "2024-02-15 12:01:35"

    after = dome.rows()
    assert_no_gap_or_overlap([r for r in after if min(touched) <= r["time_start"] <= "2024-02-15 14:00:00"])
    assert [r["remark"] for r in after if r["remark"]] == ["catatan lama", "di luar rentang"]
    for r in after:
        in_range = r["time_start"] < "2024-02-15 10:00:00" and r["time_end"] >= "2024-02-15 09:00:00"
        assert (r["pic"] == USER_ID) == in_range, (r["time_start"], r["pic"])
    assert next(r for r in after if r["remark"] == "di luar rentang")["pic"] == "MIH"


NOTE = "Recalculate failed: realtime data unavailable, contact admin."


def test_recalculate_where_nothing_exists_writes_nothing(dashboard, dome):
    dashboard.recalculate("2024-02-25 08:00:00", "2024-02-25 10:00:00")
    assert any("No data found" in w.value for w in dashboard.at.warning)
    assert dome.writes == []


def without_notes(rows):
    """Baris tanpa catatannya, untuk memastikan isi lainnya tidak berubah (stand_on_bottom
    selalu ditulis 0 oleh aplikasi, di DOME terbaca 0.00)."""
    return {r["time_start"]: {**r, "remark": (r["remark"] or "").replace(NOTE, "").strip(" |"), "pic": r["pic"] or "",
                             "stand_on_bottom": 0}
            for r in rows}


def test_recalculate_without_any_sensor_data_keeps_rows_and_adds_note(dashboard, dome):
    """16 Februari: Activity Summary ada, data sensornya tidak ada di server."""
    dome.summary[fake_dome.WID]["2024-02-15 10:25:20"]["remark"] = "bukan rentang ini"
    in_range = [r["time_start"] for r in dome.rows("2024-02-16 00:00:00", "2024-02-16 10:00:00")
                if r["time_end"] >= "2024-02-16 08:00:00"]
    assert len(in_range) > 2
    dome.summary[fake_dome.WID][in_range[1]]["remark"] = "catatan engineer"
    before = without_notes(dome.rows())

    for _ in range(2):      # dijalankan dua kali: catatannya tidak boleh dobel
        dashboard.recalculate("2024-02-16 08:00:00", "2024-02-16 10:00:00")
        assert any("Not recalculated" in w.value for w in dashboard.at.warning)
        rows = dome.summary[fake_dome.WID]
        assert [k for k, r in sorted(rows.items()) if NOTE in (r["remark"] or "")] == in_range
        assert rows[in_range[0]]["remark"] == NOTE
        assert rows[in_range[1]]["remark"] == f"catatan engineer | {NOTE}"
        assert without_notes(dome.rows()) == before
    assert len(dome.written("summary_create")) == len(in_range)      # kali kedua tidak menulis apa pun


@pytest.mark.parametrize("missing", [
    ("2024-02-15 00:00:00", "2024-02-15 09:30:00"),      # hilang di awal rentang
    ("2024-02-15 05:00:00", "2024-02-15 09:30:00"),      # hilang di tengah
    ("2024-02-15 09:30:00", "2024-02-15 23:00:00"),      # hilang di akhir
])
def test_recalculate_with_partial_sensor_data_keeps_the_rows_without_data(dashboard, dome, missing):
    dome.sensor_missing.append(missing)
    stored = dome.rows()
    lost = {r["time_start"]: r for r in stored if r["time_start"] >= missing[0] and r["time_end"] < missing[1]}
    before = without_notes(stored)
    dashboard.recalculate("2024-02-15 09:00:00", "2024-02-15 10:00:00")
    after = dome.rows()
    assert dome.written("summary_create")
    assert {k: v for k, v in without_notes(after).items() if k in lost} == {k: before[k] for k in lost}
    assert_no_gap_or_overlap([r for r in after if "2024-02-15 00" <= r["time_start"] < "2024-02-15 16"])
    # catatan hanya di jam yang diminta user
    noted = [r for r in after if NOTE in (r["remark"] or "")]
    assert all(r["time_start"] < "2024-02-15 10:00:00" and r["time_end"] >= "2024-02-15 09:00:00" for r in noted)
    assert any("Not recalculated" in w.value for w in dashboard.at.warning)


def test_note_disappears_after_the_dataset_is_redeployed(dashboard, dome):
    dome.summary[fake_dome.WID]["2024-02-15 09:08:25"]["remark"] = "catatan engineer"
    dome.sensor_missing.append(("2024-02-15 00:00:00", "2024-02-15 23:00:00"))
    dashboard.recalculate("2024-02-15 09:00:00", "2024-02-15 10:00:00")
    assert dome.summary[fake_dome.WID]["2024-02-15 09:08:25"]["remark"] == f"catatan engineer | {NOTE}"
    dome.sensor_missing.clear()
    dashboard.recalculate("2024-02-15 09:00:00", "2024-02-15 10:00:00")
    assert [r["remark"] for r in dome.rows() if r["remark"]] == ["catatan engineer"]


def test_short_sensor_gap_is_calculated_as_usual(dashboard, dome):
    dome.sensor_missing.append(("2024-02-15 09:20:00", "2024-02-15 09:40:00"))
    dashboard.recalculate("2024-02-15 09:00:00", "2024-02-15 10:00:00")
    assert not [r for r in dome.rows() if NOTE in (r["remark"] or "")]
    assert not any("Not recalculated" in w.value for w in dashboard.at.warning)
