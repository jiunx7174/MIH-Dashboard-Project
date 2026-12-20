"""DOME gagal di tengah penyimpanan: tidak boleh ada baris Activity Summary yang hilang atau dobel."""
import datetime

import pandas as pd
import pytest
import requests

from fake_dome import Response, USER_ID, WID, assert_no_gap_or_overlap
from test_save_job import START, END, open_override, open_recalculate

WELL = {"wid": WID, "cid": 1}
DOWN = lambda: Response("Internal Server Error", 500)


def lost():
    raise requests.exceptions.ReadTimeout("Read timed out. (read timeout=60)")


def break_dome(dome, action, calls, answer=DOWN, stored=False):
    """Jawaban DOME untuk create/delete ke-n (n di calls) diganti answer().
    stored: DOME sebenarnya sudah mengerjakannya, hanya jawabannya yang hilang."""
    original, count = dome.request, []

    def request(session, method, url, **kw):
        if url.endswith(f"ActivitySummary/{action}"):
            count.append(1)
            if len(count) in calls:
                if stored:
                    original(session, method, url, **kw)
                return answer()
        return original(session, method, url, **kw)
    dome.request = request
    return lambda: setattr(dome, "request", original)       # DOME normal lagi


def dome_down_after(dome, n_create):
    """DOME mati total (baca dan tulis) mulai create ke-n."""
    original, count = dome.request, []

    def request(session, method, url, **kw):
        if url.endswith("ActivitySummary/create"):
            count.append(1)
        if len(count) >= n_create and "dome.test" in url and not url.split("rtdc/")[1].startswith("get_"):
            return DOWN()
        return original(session, method, url, **kw)
    dome.request = request
    return lambda: setattr(dome, "request", original)


def core(rows):
    return [{k: v for k, v in r.items() if k != "stand_on_bottom"} for r in rows]


def recovery_files(tmp_path):
    return list((tmp_path / "Data" / "SaveRecovery").glob("*"))


@pytest.mark.parametrize("action", ["create", "delete"])
@pytest.mark.parametrize("answer, stored", [(DOWN, False), (DOWN, True), (lost, False), (lost, True)])
def test_one_failed_request_is_repaired(app, dome, tmp_path, action, answer, stored):
    """Termasuk jawaban yang hilang: DOME sudah menyimpan, jadi tidak boleh dikirim dua kali."""
    open_recalculate(app)
    n = len(dome.rows())
    break_dome(dome, action, {3}, answer, stored)
    app.confirm()
    assert len(dome.rows()) == n
    assert_no_gap_or_overlap(dome.rows("2024-02-15 04", "2024-02-15 16"))
    sent = [w["time_start"] for w in dome.written(f"summary_{action}")]
    assert len(sent) == len(set(sent))
    assert recovery_files(tmp_path) == []


def test_failed_delete_stops_before_anything_is_saved(app, dome, tmp_path):
    """Dulu penghapusan yang gagal diabaikan, dan baris baru ditulis di atas baris lama."""
    before = core(dome.rows())
    open_recalculate(app)
    break_dome(dome, "delete", range(5, 99))
    app.confirm(check=False)
    assert "Deleting the old rows" in app.at.error[0].value and "No data has been changed" in app.at.error[0].value
    assert core(dome.rows()) == before
    assert recovery_files(tmp_path) == []


def test_delete_that_does_nothing_is_noticed(app, dome):
    """DOME menjawab OK, tetapi barisnya masih ada."""
    before = core(dome.rows())
    open_recalculate(app)
    break_dome(dome, "delete", {4}, lambda: Response({"message": "ok"}))
    app.confirm(check=False)
    assert "still there" in app.at.error[0].value
    assert core(dome.rows()) == before


def test_old_rows_come_back_when_saving_fails(app, dome, tmp_path):
    before = core(dome.rows())
    open_recalculate(app)
    break_dome(dome, "create", {5, 6, 7})                   # baris ke-5 gagal tiga kali
    app.confirm(check=False)
    error = app.at.error[0].value
    assert "Saving the new rows" in error and "No data has been changed" in error
    assert core(dome.rows()) == before
    assert recovery_files(tmp_path) == []


def test_override_says_the_rows_came_back(app, dome):
    before = core(dome.rows())
    open_override(app)
    break_dome(dome, "create", {5, 6, 7})
    app.confirm(check=False)
    error = app.at.error[0].value
    assert "old rows were put back" in error and "**Recalculate**" in error
    assert core(dome.rows()) == before


@pytest.mark.parametrize("n_create", [1, 5, 22])
def test_rows_are_restored_with_the_button(app, dome, tmp_path, n_create):
    """DOME mati terus: mengembalikan baris juga gagal. Barisnya disimpan di server aplikasi."""
    n = len(dome.rows())
    open_recalculate(app)
    dome_up = dome_down_after(dome, n_create)
    app.confirm(check=False)
    assert len(dome.rows()) < n and len(recovery_files(tmp_path)) == 1
    assert "rows can be missing" in app.at.error[0].value
    dome_up()
    app.at.button(key="SaveRestore").click()
    app.at.run()
    app.wait_saved()
    app.run()
    assert "Restore rows finished." in [s.value for s in app.at.success]
    assert len(dome.rows()) == n
    assert_no_gap_or_overlap(dome.rows("2024-02-15 04", "2024-02-15 16"))
    assert recovery_files(tmp_path) == [] and not [b for b in app.at.button if b.key == "SaveRestore"]


def test_next_recalculate_restores_first(app, dome, tmp_path):
    n = len(dome.rows())
    open_recalculate(app)
    dome_up = dome_down_after(dome, 5)
    app.confirm(check=False)
    dome_up()
    app.at.button(key="SaveStatusClose").click()
    app.run()
    app.recalculate("2024-02-15 12:00:00", "2024-02-15 13:00:00")
    assert len(dome.rows()) == n
    assert_no_gap_or_overlap(dome.rows("2024-02-15 04", "2024-02-15 16"))
    assert recovery_files(tmp_path) == []


def test_restore_offered_after_a_server_restart(app, dome):
    """Server berhenti di tengah penyimpanan: job hilang dari memori, filenya masih ada."""
    from PDU_Func import SaveJob
    open_recalculate(app)
    dome_up = dome_down_after(dome, 5)
    app.confirm(check=False)
    dome_up()
    SaveJob._NEWEST.clear()
    app.run()
    assert [b for b in app.at.button if b.key == "SaveRestore"]


def test_restore_leaves_rows_that_are_there_now(app, dome, tmp_path):
    """Sinkronisasi 15 menit sudah mengisi jam itu: baris lama tidak ditulis di atasnya."""
    from PDU_Func import IO_Data
    full = dome.snapshot()
    open_recalculate(app)
    dome_up = dome_down_after(dome, 5)
    app.confirm(check=False)
    dome_up()
    dome.summary.update(full)
    dome.writes.clear()
    IO_Data.restoreSummaryRows(WELL)
    assert dome.writes == [] and recovery_files(tmp_path) == []


def edited_remark(dome, text):
    start = "2024-02-15 09:08:25"
    end = dome.summary[WID][start]["time_end"]
    return pd.DataFrame([dict(Remarks=text, StartDate=start[:10], StartTime=start[11:], EndDate=end[:10], EndTime=end[11:])])


def test_failed_remark_keeps_the_row(dome):
    from PDU_Func import SaveJob
    from Page import Override
    before = core(dome.rows())
    break_dome(dome, "create", {1, 2, 3})
    job = SaveJob.start(WID, "Update Remarks", lambda: Override.saveRemarks(edited_remark(dome, "baru"), WELL, USER_ID))
    assert job.wait(30) and job.error and not job.changed
    assert core(dome.rows()) == before


def test_row_that_starts_at_midnight_keeps_its_time(dome):
    """Sebagai teks, tengah malam saja menjadi '2024-02-16', dan tidak cocok dengan baris di DOME."""
    from PDU_Func import IO_Data
    row = IO_Data.DomeGetActivitySummaryByStart(WELL, {
        "StartDate": datetime.date(2024, 2, 15), "StartTime": datetime.time(9),
        "EndDate": datetime.date(2024, 2, 15), "EndTime": datetime.time(10)}).iloc[[0]]
    row = row.assign(StartDateTime=pd.Timestamp("2024-02-16"), EndDateTime=pd.Timestamp("2024-02-17"))
    body = IO_Data._summaryRowBodies(WELL, row)[0]
    assert (body["time_start"], body["time_end"]) == ("2024-02-16 00:00:00", "2024-02-17 00:00:00")


def test_remark_with_unreadable_row_is_an_error(dome):
    """Dulu catatan hilang tanpa pesan kalau DOME gagal dibaca."""
    from PDU_Func import SaveJob
    from Page import Override
    dome.down.add("ActivitySummary/get_data")
    job = SaveJob.start(WID, "Update Remarks", lambda: Override.saveRemarks(edited_remark(dome, "baru"), WELL, USER_ID))
    assert job.wait(30) and job.error and dome.writes == []
