"""Tab Override di halaman Activity Mapping: pilih window, kumpulkan di Override table, lalu Apply."""
import pandas as pd
import pytest

import fake_dome
from conftest import APPLY_RANGE
from fake_dome import USER_ID, WID, assert_no_gap_or_overlap

START, END = "2024-02-15 08:00:00", "2024-02-15 14:00:00"
A, B = "2024-02-15 10:30:00", "2024-02-15 11:00:00"
STORED = ("2024-02-17 10:59:20", "2024-02-17 11:00:30")        # override bawaan DOME tiruan


@pytest.fixture
def page(app):
    return app.open(START, END).page("Activity Mapping").tab("Override")


def labels(dome, at):
    return [(r["label_activity"], r["label_subactivity"]) for r in dome.rows("2024-02-15", "2024-02-16")
            if r["time_start"] <= f"2024-02-15 {at}" <= r["time_end"]]


def summary(app):
    app.tab("Activity summary")
    return next(d.value for d in app.at.dataframe if "In window" in d.value.columns)


def applied(app):
    app.tab("Override table")
    return next(d.value for d in app.at.dataframe if "Status" in d.value.columns)


def stored_windows(dome):
    return [(o["StartDateTime"], o["LABEL_ACTIVITY"]) for o in dome.overrides[1:]]


def remove_stored(app, start, end):
    """Tombol Cancel di tabel Applied overrides (AppTest tidak bisa menekan tombol di dalam tabel)."""
    app.at.session_state[f"ovr_removed_{WID}"] = [(pd.Timestamp(start), pd.Timestamp(end))]
    return app.run()


def test_add_then_remove(page, dome):
    page.draft(A, B, "RIG REPAIR")
    assert dome.writes == []
    assert page.draft_table()["Check"].tolist() == ["OK"]
    assert "DRILLING FORMATION / " in page.draft_table()["Was"][0]
    page.apply_overrides()
    assert stored_windows(dome) == [(A, "RIG REPAIR")]
    assert dome.overrides[-1]["PIC"] == USER_ID
    assert labels(dome, "10:45:00") == [("RIG REPAIR", "RIG REPAIR")]
    assert labels(dome, "10:29:00") == [("DRILLING FORMATION", "Rotary Drilling")]
    assert_no_gap_or_overlap(dome.rows("2024-02-15 07:00:00", "2024-02-15 14:00:00"))
    assert page.draft_table().empty
    assert "Applied overrides · 2" in [e.label for e in page.at.expander]       # bukan tabel sebelum disimpan
    assert "RIG REPAIR" in summary(page)["Activity"].tolist()

    remove_stored(page, A, B).apply_overrides()
    assert len(dome.overrides) == 1
    assert labels(dome, "10:45:00") == [("DRILLING FORMATION", "Rotary Drilling")]
    assert_no_gap_or_overlap(dome.rows("2024-02-15 07:00:00", "2024-02-15 14:00:00"))


def test_preview_is_the_same_as_what_is_stored(page, dome):
    """Activity summary di layar memakai langkah yang sama dengan sinkronisasi."""
    page.draft(A, B, "RIG REPAIR")
    shown = summary(page)
    page.apply_overrides()
    stored = dome.rows("2024-02-15 10:00:00", "2024-02-15 12:00:00")
    on_screen = shown[(shown["End"] > "2024-02-15 10:20") & (shown["Start"] < "2024-02-15 12")]
    assert [(r["label_activity"], r["label_subactivity"]) for r in stored] == list(zip(on_screen["Activity"], on_screen["SubActivity"]))
    for row, start in zip(stored, on_screen["Start"]):      # batasnya bisa beda satu data (5 detik), dari unduhan per jam
        assert abs(pd.Timestamp(row["time_start"]) - pd.Timestamp(start)) <= pd.Timedelta("5s")


def test_every_time_has_its_date(page, dome):
    page.draft(A, B, "RIG REPAIR")
    for table in (summary(page), page.draft_table(), applied(page)):
        for column in ("Start", "End"):
            assert table[column].str.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}").all()


def test_draft_can_be_hidden_and_discarded(page, dome):
    page.draft(A, B, "RIG REPAIR")
    assert "RIG REPAIR" in summary(page)["Activity"].tolist()
    page.tab("Override table").at.toggle(key="ovr_show_draft").set_value(False)
    page.run()
    assert "RIG REPAIR" not in summary(page)["Activity"].tolist()
    page.tab("Override table").click_key("ovr_discard")
    assert page.draft_table().empty and dome.writes == []


def test_draft_with_the_same_window_replaces_the_stored_one_in_one_request(page, dome):
    """Dulu hapus dan tambah dikirim terpisah: FastAPI mati di antaranya = override lama hilang."""
    page.draft(A, B, "RIG REPAIR").apply_overrides()
    sent, original = [], dome.request

    def request(session, method, url, **kw):
        if "override-activity-table" in url and not url.endswith("/get/"):
            sent.append(url.rstrip("/").rsplit("/", 1)[1])
        return original(session, method, url, **kw)
    dome.request = request
    page.draft(A, B, "TRIP OUT", "Circulation").click_key("ovr_apply")
    assert f"Change: RIG REPAIR / RIG REPAIR to TRIP OUT / Circulation, {A} - {B}" in page.text()
    page.confirm()
    assert sent == ["change"]
    assert stored_windows(dome) == [(A, "TRIP OUT")]


def test_moved_override_restores_the_old_hours(page, dome):
    page.draft(A, B, "RIG REPAIR").apply_overrides()
    remove_stored(page, A, B).draft("2024-02-15 11:10:00", "2024-02-15 11:40:00", "RIG REPAIR").apply_overrides()
    assert labels(dome, "10:45:00") == [("DRILLING FORMATION", "Rotary Drilling")]
    assert labels(dome, "11:20:00") == [("RIG REPAIR", "RIG REPAIR")]


def test_override_works_while_the_sensors_are_off(app, dome):
    """Saat rig repair sensor sering mati: override tetap harus bisa dipasang dan dihapus."""
    dome.sensor_missing.append(("2024-02-15 10:00:00", "2024-02-15 11:30:00"))
    app.open(START, END).page("Activity Mapping").tab("Override")
    app.draft(A, B, "RIG REPAIR").apply_overrides()
    assert labels(dome, "10:45:00") == [("RIG REPAIR", "RIG REPAIR")]
    remove_stored(app, A, B).apply_overrides()
    assert labels(dome, "10:45:00")[0][0] == "DRILLING FORMATION"
    assert_no_gap_or_overlap(dome.rows("2024-02-15 07:00:00", "2024-02-15 14:00:00"))


def test_page_follows_the_selected_well(app, dome):
    """Override dan draft milik well lama tidak boleh muncul di well lain."""
    dome.sections.append({**dome.sections[0], "wid": fake_dome.WID_OTHER})
    dome.other_well_has_sensor = True
    app.open(START, END).page("Activity Mapping").tab("Override").draft(A, B, "RIG REPAIR")
    app.at.selectbox(key="SYNC_SelWell").select(fake_dome.WELL_OTHER)
    app.run(check=False)
    for i, value in enumerate((pd.Timestamp(START), pd.Timestamp(END))):
        app.at.get("datetime_input")[i].set_value(value.to_pydatetime())
    app.click_key(APPLY_RANGE)
    assert app.draft_table().empty
    assert "Applied overrides · 0" in [e.label for e in app.at.expander]


def test_clicks_do_not_download_again(page, dome):
    """Setiap klik menjalankan ulang halaman; data sensornya harus dari cache."""
    sent, original = [], dome.request
    dome.request = lambda session, method, url, **kw: (sent.append(url), original(session, method, url, **kw))[1]
    page.at.segmented_control(key="ovr_scale").set_value("2 h")
    page.run().click_key("ovr_up")
    assert not [u for u in sent if u.endswith("get_data")]
    assert len(summary(page)) > 0


# ---- tabel yang diisi langsung ----------------------------------------------------
class State(dict):
    __getattr__, __setattr__ = dict.__getitem__, dict.__setitem__


@pytest.fixture
def module(page, monkeypatch):
    """Fungsi halaman dengan isi session dari halaman yang terbuka (AppTest tidak bisa mengedit tabel)."""
    from Page import ActivityOverride
    monkeypatch.setattr(ActivityOverride, "ss", State(page.at.session_state._state.filtered_state))
    return ActivityOverride


def edit(module, numbers, **changes):
    module.ss["editor"] = {"edited_rows": {}, "added_rows": [], "deleted_rows": [], **changes}
    module._edit_draft(numbers, "editor")
    return module.drafts()


def test_type_edit_and_delete_a_row(module):
    d, = edit(module, [], added_rows=[{"Start": "10:30", "End": "2024-02-15 11:00:00", "Activity": "RIG REPAIR"}])
    assert (str(d.start), str(d.end), d.sub) == (A, B, "RIG REPAIR")
    edit(module, [d.number], edited_rows={0: {"End": "11:15:00", "Activity": "TRIP IN"}})
    assert str(d.end) == "2024-02-15 11:15:00" and d.activity == "TRIP IN" and d.sub != "RIG REPAIR"
    edit(module, [d.number], edited_rows={0: {"End": "05/02/2024"}})          # bisa Februari atau Mei: ditolak
    assert str(d.end) == "2024-02-15 11:15:00"
    assert edit(module, [d.number], deleted_rows=[0]) == []


def open_window(page):
    page.at.session_state["ovr_windows"] = [(pd.Timestamp(A), pd.Timestamp(B))]
    page.at.session_state["ovr_act"] = page.at.session_state["ovr_sub"] = "RIG REPAIR"
    return page.run()


def test_reason_is_required_and_stored(page, dome):
    open_window(page)
    assert page.at.button(key="ovr_add").disabled
    page.at.text_input(key="ovr_note").set_value("pump  repair ")
    assert not page.run().at.button(key="ovr_add").disabled     # catatan saja sudah cukup
    page.at.selectbox(key="ovr_reason_quick").set_value("Matches DDR")
    page.run().click_key("ovr_add")
    assert page.draft_table()["Reason"].tolist() == ["Matches DDR · pump  repair"]
    assert not page.at.session_state["ovr_note"]            # kosong lagi untuk override berikutnya
    page.click_key("ovr_apply")
    assert "Reason: Matches DDR · pump  repair" in page.text()
    page.confirm()
    assert dome.overrides[-1]["Reason"] == "Matches DDR · pump  repair"
    assert applied(page)["Reason"].tolist() == ["Matches DDR · pump  repair", ""]


def test_server_without_reason_column(app, dome):
    """FastAPI yang belum diperbarui: override tetap bisa disimpan, dan halaman memberi tahu."""
    dome.stores_reason = False
    page = app.open(START, END).page("Activity Mapping").tab("Override")
    open_window(page)
    assert "The server does not store reasons yet" in " ".join(c.value for c in page.at.caption)
    page.click_key("ovr_add")
    assert page.draft_table()["Check"].tolist() == ["OK"]
    page.apply_overrides()
    assert stored_windows(dome) == [(A, "RIG REPAIR")]
    assert labels(dome, "10:45:00") == [("RIG REPAIR", "RIG REPAIR")]
    assert "Reason" not in applied(page).columns


def test_message_of_a_click_is_shown_once(page, monkeypatch):
    """Ditampilkan oleh halaman, bukan callback: callback di dalam fragment menimpa elemen teratas."""
    import streamlit as st
    shown = []
    monkeypatch.setattr(st, "toast", lambda text, **kw: shown.append(text))
    page.draft(A, B, "RIG REPAIR").run()
    assert [t for t in shown if "added to the override table" in t] == ["Row #1 added to the override table. Not applied yet."]


def test_typed_row_without_an_end_is_refused(module):
    from PDU_Func import OverrideLogic
    d, = edit(module, [], added_rows=[{"Activity": "RIG REPAIR"}])
    assert OverrideLogic.check(d) == "End must be after start"
    d, = edit(module, [d.number], edited_rows={0: {"End": "11:00:00"}})
    assert OverrideLogic.check(d, need_reason=True) == "Reason is empty"
    d, = edit(module, [d.number], edited_rows={0: {"Reason": "Matches DDR"}})
    assert OverrideLogic.check(d, need_reason=True) == ""


@pytest.mark.parametrize("mode, column", [("SubActivity", ["Activity", "SubActivity"]), ("Activity", ["Activity"])])
def test_click_selects_the_whole_block(module, mode, column):
    module.ss.update(ovr_mode=mode, ovr_edit=True)
    at = pd.Timestamp("2024-02-15 10:45:00")
    module._set_windows([(at, at + pd.Timedelta("5s"))], "log", snap=True)
    (a, b), = module.ss.ovr_windows
    rows, _ = module.effective()
    inside = rows[(rows["dt"] >= a) & (rows["dt"] < b)]
    assert a <= at < b and len(inside[column].drop_duplicates()) == 1
    before = rows[rows["dt"] < a]
    assert before.empty or (before[column].iloc[-1] != inside[column].iloc[0]).any()
    assert module.ss.ovr_act == inside["Activity"].iloc[0]


def test_log_has_click_points_only_with_edit(app):
    """Titik untuk klik membuat zoom berat, jadi hanya ada selama tab Override terbuka."""
    import json

    def big_markers():
        fig = json.loads(app.at.get("plotly_chart")[0].proto.spec)
        return [t for t in fig["data"] if t.get("mode") == "markers" and t.get("marker", {}).get("opacity") == 0]
    app.open(A, B).page("Activity Mapping")
    app.at.session_state["ovr_mode"] = "SubActivity"
    app.run()
    assert not big_markers()
    app.at.session_state["ovr_mode"] = "Range"
    app.tab("Override")
    assert not big_markers()                # Window range: menggambar kotak, bukan klik
    for mode in ("SubActivity", "Activity"):
        app.at.session_state["ovr_mode"] = mode
        app.run()
        points, = big_markers()
        assert points["customdata"][0][6] == mode and len(points["customdata"]) < 700


def test_plan_of_two_drafts_with_one_window():
    """Yang terakhir menang; FastAPI mencari baris berdasarkan jam mulai dan selesai."""
    from PDU_Func import OverrideLogic as logic
    a, b = pd.Timestamp(A), pd.Timestamp(B)
    stored = pd.DataFrame([[a, b, "TRIP IN", "Moving", "MIH"]], columns=logic.COLUMNS)
    drafts = [logic.Draft(1, a, b, "RIG REPAIR", "RIG REPAIR", ""), logic.Draft(2, a, b, "TRIP OUT", "Moving", "")]
    plan = logic.plan(WID, stored, drafts, [(a, b)], USER_ID)
    assert plan["delete"] == [{"wid": WID, "StartDateTime": A, "EndDateTime": B}]
    assert [r["LABEL_ACTIVITY"] for r in plan["insert"]] == ["TRIP OUT"]


# ---- baris Activity summary yang dicentang -------------------------------------------
def test_ticked_rows_are_windows_of_their_own(module):
    """Baris 1 dan 4 dicentang: jam di antaranya tidak ikut. Baris 4 dan 5 bersebelahan: satu window."""
    rows, table = module.effective()
    span = module.ss["ovr_summary_span"] = list(zip(table["start"], table["end"]))
    module.fromSummary([1, 4])
    assert module.windows() == [span[1], span[4]]
    cov = module.logic.coverage(table, module.windows())
    assert cov[cov != ""].index.tolist() == [1, 4] and set(cov[cov != ""]) == {"Full"}
    module.fromSummary([4, 1, 5])
    assert module.windows() == [span[1], (span[4][0], span[5][1])]
    module.fromSummary([])
    assert module.windows() == []


def boxes(app):
    """Jam yang disorot di log: (mulai, selesai)."""
    import json
    import pdu_ui as ui
    shapes = json.loads(app.at.get("plotly_chart")[0].proto.spec)["layout"]["shapes"]
    return sorted({(s["y0"].replace("T", " ")[:19], s["y1"].replace("T", " ")[:19]) for s in shapes if s.get("fillcolor") == ui.BRAND})


def test_selected_windows_are_marked_in_the_log_with_any_tab_open(page):
    a, b = ("2024-02-15 09:00:00", "2024-02-15 09:30:00"), (A, B)
    page.at.session_state["ovr_windows"] = [tuple(map(pd.Timestamp, w)) for w in (a, b)]
    assert boxes(page.run()) == [a, b]
    assert boxes(page.tab("Rig activity")) == [a, b]
    assert page.at.session_state["ovr_windows"]


def test_one_override_for_every_ticked_row(page, dome):
    second = ("2024-02-15 11:20:00", "2024-02-15 11:40:00")
    page.at.session_state["ovr_windows"] = [tuple(map(pd.Timestamp, w)) for w in ((A, B), second)]
    page.at.session_state["ovr_act"] = page.at.session_state["ovr_sub"] = "RIG REPAIR"
    page.at.session_state["ovr_reason_quick"] = "Matches DDR"
    page.run().click_key("ovr_add")
    assert list(zip(page.draft_table()["Start"], page.draft_table()["End"])) == [(A, B), second]
    page.apply_overrides()
    assert stored_windows(dome) == [(A, "RIG REPAIR"), (second[0], "RIG REPAIR")]
    assert labels(dome, "11:10:00")[0][0] == "DRILLING FORMATION"          # jam di antaranya tidak berubah
    assert_no_gap_or_overlap(dome.rows("2024-02-15 07:00:00", "2024-02-15 14:00:00"))


def test_choices_stay_when_another_tab_is_opened(page):
    open_window(page)
    page.at.text_input(key="ovr_note").set_value("pump repair")
    page.run().tab("Rig activity").tab("Override")
    assert page.at.text_input(key="ovr_note").value == "pump repair"
    assert page.at.selectbox(key="ovr_act").value == "RIG REPAIR"
