"""Kunci per well yang dipakai bersama oleh aplikasi v4 dan sinkronisasi 15 menit di FastAPI v3."""
import subprocess
import sys
import threading

import pytest

from conftest import ROOT
from fake_dome import WID, assert_no_gap_or_overlap
from PDU_Func import SaveJob, WellLock
from test_save_job import confirm_and_leave, open_override, open_recalculate, pause_at_create

SYNC = "the automatic sync"
# program lain yang memegang kunci sampai stdin-nya ditutup, seperti container FastAPI
OTHER_PROGRAM = """
import sys
sys.path.insert(0, sys.argv[1])
from PDU_Func import WellLock
WellLock.DIR = sys.argv[2]
try:
    lock = WellLock.acquire(int(sys.argv[3]), "the automatic sync")
except WellLock.Busy as busy:
    print("busy: " + busy.by, flush=True)
else:
    print("locked", flush=True)
    sys.stdin.read()
    lock.release()
"""


def other_program(wid=WID):
    p = subprocess.Popen([sys.executable, "-c", OTHER_PROGRAM, str(ROOT), WellLock.DIR, str(wid)],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    return p, p.stdout.readline().strip()


def wait_for_text(app, text):
    for _ in range(200):
        if text in app.run().text():
            return
    raise AssertionError(f"{text!r} tidak muncul")


# ---- kunci ----------------------------------------------------------------------
def test_v3_and_v4_have_the_same_lock():
    v3 = ROOT.parent / "Streamlit_App_v3" / "PDU_Func" / "WellLock.py"
    assert v3.read_bytes() == (ROOT / "PDU_Func" / "WellLock.py").read_bytes()


def test_v3_and_v4_use_the_same_folder():
    show = "import sys; sys.path.insert(0, sys.argv[1]); from PDU_Func import WellLock; print(WellLock.DIR)"
    import os
    env = {k: v for k, v in os.environ.items() if k != "PDU_WELL_LOCK_DIR"}
    found = [subprocess.run([sys.executable, "-c", show, str(ROOT.parent / app)], env=env,
                            capture_output=True, text=True, check=True).stdout.strip()
             for app in ("Streamlit_App_v3", "Streamlit_App_v4")]
    assert found[0] == found[1] == str(ROOT.parent / "Streamlit_App_v3" / "Data" / "WellLock")


def test_lock_works_between_programs(dome):
    p, answer = other_program()
    assert answer == "locked"
    with pytest.raises(WellLock.Busy) as busy:
        WellLock.acquire(WID, "a save")
    assert busy.value.by == SYNC
    assert WellLock.held()[WID]["by"] == SYNC
    WellLock.acquire(WID + 1, "a save").release()           # well lain tidak ikut terkunci
    p.communicate()
    assert WellLock.held() == {}
    with WellLock.acquire(WID, "a save"):
        assert other_program()[1] == "busy: a save"


def test_lock_is_free_after_a_crash(dome):
    p, _ = other_program()
    p.kill()
    p.wait()
    assert WellLock.held() == {}
    WellLock.acquire(WID, "a save").release()


# ---- menyimpan di aplikasi ------------------------------------------------------
@pytest.mark.parametrize("open_dialog", [open_recalculate, open_override])
def test_save_waits_for_the_sync(app, dome, monkeypatch, open_dialog):
    sync = WellLock.acquire(WID, SYNC)
    open_dialog(app)
    confirm_and_leave(app, monkeypatch)
    wait_for_text(app, f"Waiting until {SYNC} of this well is finished")
    assert dome.writes == []
    sync.release()
    app.wait_saved()
    app.run()
    assert any("finished" in s.value for s in app.at.success)
    assert len(dome.written("summary_create")) > 5
    assert_no_gap_or_overlap(dome.rows("2024-02-15 04", "2024-02-15 16"))


def test_sync_is_kept_out_until_the_save_is_finished(app, dome, monkeypatch):
    open_recalculate(app)
    paused, resume = pause_at_create(dome, 5)
    confirm_and_leave(app, monkeypatch)
    assert paused.wait(30)
    assert other_program()[1] == "busy: a save in the app (Recalculate)"
    resume.set()
    app.wait_saved()
    assert WellLock.held() == {}


def test_lock_is_free_after_a_failed_save(dome):
    job = SaveJob.start(WID, "gagal", lambda: 1 / 0)
    assert job.wait(30) and "ZeroDivisionError" in job.error
    assert WellLock.held() == {}


def test_save_gives_up_when_the_sync_takes_too_long(app, dome, monkeypatch):
    monkeypatch.setattr(SaveJob, "LOCK_WAIT_S", 0.2)
    with WellLock.acquire(WID, SYNC):
        open_override(app)
        app.confirm(check=False)
    error = app.at.error[0].value
    assert "No data has been changed" in error and "Please try again later" in error
    assert app.at.session_state["OverrideActivityTable_DataEditor"]["added_rows"]       # isian user tetap ada
    assert dome.writes == []


def test_save_goes_on_with_a_warning_without_the_shared_folder(app, dome, monkeypatch, tmp_path):
    monkeypatch.setattr(WellLock, "DIR", str(tmp_path / "tidak ada" / "WellLock"))
    open_recalculate(app)
    app.confirm()
    assert any("could not be paused" in w.value for w in app.at.warning)
    assert len(dome.written("summary_create")) > 5


def test_sync_and_save_at_the_same_time_give_no_double_rows(app, dome, monkeypatch):
    """Sinkronisasi menghapus dan menulis baris yang sama persis saat user menyimpan."""
    rows = dome.rows("2024-02-15 08", "2024-02-15 12")
    started, go_on = threading.Event(), threading.Event()

    def sync():
        with WellLock.acquire(WID, SYNC):
            for row in rows:
                dome.summary[WID].pop(row["time_start"])
            started.set()
            assert go_on.wait(30)
            for row in rows:
                dome.summary[WID][row["time_start"]] = row
    thread = threading.Thread(target=sync)
    open_recalculate(app)
    thread.start()
    assert started.wait(30)
    confirm_and_leave(app, monkeypatch)
    wait_for_text(app, "Waiting until")
    go_on.set()
    thread.join()
    app.wait_saved()
    assert_no_gap_or_overlap(dome.rows("2024-02-15 04", "2024-02-15 16"))
