"""Konfirmasi, status, dan penyimpanan yang tidak terputus oleh klik (Recalculate, Override, Remarks)."""
import threading

import pytest
import streamlit as st

from fake_dome import Response, USER_ID, WID, assert_no_gap_or_overlap

START, END = "2024-02-15 08:00:00", "2024-02-15 14:00:00"
OVERRIDE = "OverrideActivityTable_DataEditor"
SUBMIT_OVERRIDE = "FormSubmitter:OverrideActivityTable_Form-Submit"
SUBMIT_RECALCULATE = "FormSubmitter:RecalculateForm-Submit"
RIG_REPAIR = {"StartDateTime": "2024-02-15T10:30:00.000", "EndDateTime": "2024-02-15T11:00:00.000",
              "LABEL_ACTIVITY": "RIG REPAIR", "LABEL_SUBACTIVITY": "RIG REPAIR", "PIC": USER_ID}


def fill_recalculate(app, start, end):
    """Isi dan Submit form Recalculate, tanpa menekan tombol konfirmasi."""
    confirm, app.confirm = app.confirm, lambda check=True: app
    try:
        return app.recalculate(start, end)
    finally:
        app.confirm = confirm


def pause_at_create(dome, n):
    """DOME berhenti menjawab pada baris baru ke-n, sampai resume dipanggil."""
    paused, resume, original, count = threading.Event(), threading.Event(), dome.request, []

    def request(session, method, url, **kw):
        if url.endswith("ActivitySummary/create"):
            count.append(1)
            if len(count) == n:
                paused.set()
                assert resume.wait(30)
        return original(session, method, url, **kw)
    dome.request = request
    return paused, resume


def confirm_and_leave(app, monkeypatch):
    """Klik konfirmasi lalu tutup jendelanya, saat proses simpan masih berjalan."""
    from Page.SubPage import SaveStatus
    monkeypatch.setattr(SaveStatus, "follow", lambda job, container: None)
    app.at.button(key="SaveConfirm").click()
    app.run()


def fail_at_create(dome, n):
    original, count = dome.request, []

    def request(session, method, url, **kw):
        if url.endswith("ActivitySummary/create"):
            count.append(1)
            if len(count) >= n:
                return Response("Internal Server Error", 500)
        return original(session, method, url, **kw)
    dome.request = request


def open_recalculate(app):
    app.open(START, END).page("Dashboard")
    fill_recalculate(app, "2024-02-15 09:00:00", "2024-02-15 10:00:00")


def open_override(app):
    app.open(START, END).page("Activity Mapping")
    app.edit(OVERRIDE, added=[RIG_REPAIR]).click_key(SUBMIT_OVERRIDE)


# ---- konfirmasi -----------------------------------------------------------------
def test_recalculate_asks_first_and_shows_the_real_range(app, dome, monkeypatch):
    toasts = []
    monkeypatch.setattr(st, "toast", lambda body, **kw: toasts.append(body))
    open_recalculate(app)
    assert dome.writes == []
    text = app.text()
    rows = next(d.value for d in app.at.dataframe if list(d.value.columns) == [
        "StartDateTime", "EndDateTime", "LABEL_Activity", "LABEL_SubActivity"])
    assert "**2024-02-15 09:00:00** to **2024-02-15 10:00:00**" in text
    app.confirm()
    # tabel di jendela konfirmasi = baris yang benar-benar diganti
    assert rows["StartDateTime"].tolist() == sorted(w["time_start"] for w in dome.written("summary_delete"))
    assert f"**{len(rows)}** stored Activity Summary rows" in text
    assert "Recalculate finished." in [s.value for s in app.at.success]
    app.run()
    assert toasts == ["Recalculate finished. See the result at the bottom of the page."]      # hanya sekali


@pytest.mark.parametrize("open_dialog, title, submit", [
    (open_recalculate, "Recalculate", SUBMIT_RECALCULATE), (open_override, "Submit Override", SUBMIT_OVERRIDE)])
def test_result_is_shown_below_the_form(app, dome, open_dialog, title, submit):
    open_dialog(app)
    app.confirm()
    order = [getattr(e, "key", None) or getattr(e, "value", None) for e in app.at.main if e.type in ("button", "success")]
    assert order[order.index(submit):] == [submit, f"{title} finished.", "SaveStatusClose"]


def test_result_is_shown_without_rows_in_the_range(app, dome):
    open_recalculate(app)
    dome.summary[WID].clear()
    fail_at_create(dome, 1)
    app.confirm(check=False)
    assert "No data available" in app.at.warning[-1].value
    assert "Error code" in app.at.error[0].value


def test_closing_the_confirmation_writes_nothing(app, dome):
    open_recalculate(app)
    app.run()
    assert not [b for b in app.at.button if b.key == "SaveConfirm"]
    assert dome.writes == []


def test_recalculate_with_end_before_start_is_refused(app, dome):
    app.open(START, END).page("Dashboard")
    with pytest.raises(AssertionError):         # fill_recalculate menolak st.error di halaman
        fill_recalculate(app, "2024-02-15 10:00:00", "2024-02-15 09:00:00")
    assert "must be less than" in app.at.error[0].value
    assert not [b for b in app.at.button if b.key == "SaveConfirm"]


def test_override_lists_the_changes_first(app, dome):
    open_override(app)
    assert dome.writes == []
    assert "Add: RIG REPAIR / RIG REPAIR, 2024-02-15 10:30:00 - 2024-02-15 11:00:00" in app.text()


def test_override_with_end_before_start_is_refused(app, dome):
    app.open(START, END).page("Activity Mapping")
    app.edit(OVERRIDE, added=[{**RIG_REPAIR, "EndDateTime": "2024-02-15T10:00:00.000"}])
    app.click_key(SUBMIT_OVERRIDE, check=False)
    assert "must be earlier" in app.at.error[0].value
    assert not [b for b in app.at.button if b.key == "SaveConfirm"]
    assert dome.writes == []


# ---- klik saat menyimpan --------------------------------------------------------
@pytest.mark.parametrize("open_dialog", [open_recalculate, open_override])
def test_clicks_while_saving_do_not_lose_rows(app, dome, monkeypatch, open_dialog):
    """Dulu klik saat menyimpan menghentikan proses: 22 baris terhapus, 5 kembali."""
    open_dialog(app)
    paused, resume = pause_at_create(dome, 5)
    confirm_and_leave(app, monkeypatch)
    assert paused.wait(30)
    app.click_key("Home").click_key("Dashboard")        # pindah halaman saat masih menyimpan
    assert "is running" in app.text()
    resume.set()
    app.wait_saved()
    app.run()
    assert len(dome.written("summary_create")) > 5
    assert_no_gap_or_overlap(dome.rows("2024-02-15 04", "2024-02-15 16"))
    assert any("finished" in s.value for s in app.at.success)


def test_second_save_of_the_same_well_waits(app, dome, monkeypatch):
    from PDU_Func import SaveJob
    open_recalculate(app)
    paused, resume = pause_at_create(dome, 5)
    confirm_and_leave(app, monkeypatch)
    assert paused.wait(30)
    with pytest.raises(SaveJob.Busy):
        SaveJob.start(WID, "kedua", lambda: None)
    fill_recalculate(app, "2024-02-15 09:00:00", "2024-02-15 10:00:00")
    assert any("is being saved" in w.value for w in app.at.warning)
    resume.set()
    app.wait_saved()


# ---- gagal ----------------------------------------------------------------------
def test_failure_while_saving_tells_the_stage(app, dome):
    open_recalculate(app)
    fail_at_create(dome, 5)
    app.confirm(check=False)
    assert not app.at.exception
    error = app.at.error[0].value
    assert "Saving the new rows" in error and "Error code" in error and "may already have changed" in error
    app.at.button(key="SaveStatusClose").click()
    app.run()
    assert not app.at.error


def test_override_edits_are_kept_when_fastapi_is_down(app, dome):
    open_override(app)
    dome.down.add("override-activity-table")
    app.confirm(check=False)
    assert "No data has been changed" in app.at.error[0].value
    assert app.at.session_state[OVERRIDE]["added_rows"] == [RIG_REPAIR]
    assert dome.writes == []


def test_remark_is_saved_even_if_the_user_clicks_on(app, dome):
    from PDU_Func import SaveJob
    from Page import Override
    import pandas as pd
    start, end = "2024-02-15 09:08:25", dome.summary[WID]["2024-02-15 09:08:25"]["time_end"]
    paused, resume = pause_at_create(dome, 1)
    edited = pd.DataFrame([dict(Remarks="catatan", StartDate=start[:10], StartTime=start[11:], EndDate=end[:10], EndTime=end[11:])])
    app.open(START, END).page("Dashboard")
    job = SaveJob.start(WID, "Update Remarks", lambda: Override.saveRemarks(edited, {"wid": WID, "cid": 1}, USER_ID))
    assert paused.wait(30)
    app.run()                                           # baris sedang terhapus, belum ditulis lagi
    resume.set()
    assert job.wait(30) and job.error is None
    assert dome.summary[WID][start]["remark"] == "catatan"


def test_status_names_the_hours_and_the_activity(app, dome, monkeypatch):
    from Page.SubPage import SaveStatus
    seen, lines = {}, SaveStatus._atText
    monkeypatch.setattr(SaveStatus, "_atText", lambda job, at: seen.setdefault(at, lines(job, at)))
    open_recalculate(app)
    paused, resume = pause_at_create(dome, 3)
    confirm_and_leave(app, monkeypatch)
    assert paused.wait(30)
    row = dome.written("summary_create")[-1]            # baris ke-2; yang ke-3 sedang dikirim
    text = app.run().text()
    assert "Saving the new rows 2/" in text
    now = next(reversed(seen.values()))
    assert row["time_end"][:10] in now and " / " in now and now in text
    from PDU_Func import SaveJob
    job = SaveJob.newest(WID)
    # unduhan 30 menit: activity diambil dari baris tersimpan di jam itu
    assert lines(job, ("2024-02-15 09:30:00", "2024-02-15 10:00:00", None)) == (
        "2024-02-15 09:30:00 - 10:00:00: DRILLING FORMATION / Slide Drilling")
    # baris yang dihapus
    assert lines(job, ("2024-02-15 09:08:25", None, None)) == (
        "2024-02-15 09:08:25 - 10:18:00: DRILLING FORMATION / Slide Drilling")
    resume.set()
    app.wait_saved()
