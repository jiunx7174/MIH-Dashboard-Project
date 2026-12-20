"""Pengujian otomatis RTDC App v5 dengan streamlit.testing.v1.AppTest.

Cara menjalankan, dari folder Streamlit_App_v5:
    python -m pip install -r requirements-dev.txt
    python -m pytest
(v5 memakai paket yang sama dengan v4, jadi ..\\Streamlit_App_v4\\.venv bisa dipakai)

Aman dijalankan kapan saja: DOME dan FastAPI diganti tiruan (fake_dome.py), dan aplikasi
berjalan di folder sementara dengan app_config.json yang menunjuk ke alamat palsu.
"""
import datetime
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(Path(__file__).parent)]
# AppLog dan MemLogger membaca folder log saat di-import
os.environ["PDU_LOG_DIR"] = os.environ["PDU_MEMLOG_DIR"] = tempfile.mkdtemp(prefix="rtdc_test_logs_")

import pandas as pd
import pytest
import requests
import streamlit as st
from streamlit.testing.v1 import AppTest

import fake_dome


@pytest.fixture
def dome(monkeypatch, tmp_path):
    """DOME tiruan yang baru untuk tiap test, dan folder kerja sementara (cache sensor ikut ke sana)."""
    fake = fake_dome.FakeDome()
    monkeypatch.setattr(requests.sessions.Session, "request",
                        lambda session, method, url, **kw: fake.request(session, method, url, **kw))
    shutil.copytree(ROOT / "Data" / "lottie-files", tmp_path / "Data" / "lottie-files")
    (tmp_path / "app_config.json").write_text(json.dumps(
        {"url_pdu_api": fake_dome.DOME_URL, "url_pdu_fastapi": fake_dome.FASTAPI_URL}))
    monkeypatch.chdir(tmp_path)
    # jeda coba-ulang (5 detik) dan jeda pesan toast tidak perlu ditunggu saat pengujian
    real_sleep = time.sleep
    monkeypatch.setattr(time, "sleep", lambda seconds: real_sleep(min(seconds, 0.01)))
    st.cache_data.clear()
    from PDU_Func import SaveJob, WellLock
    SaveJob._NEWEST.clear()
    monkeypatch.setattr(WellLock, "DIR", str(tmp_path / "WellLock"))      # bukan folder yang dipakai FastAPI
    yield fake
    assert fake.duplicates == [], "baris Activity Summary dobel"


class App:
    """Pembungkus AppTest dengan langkah-langkah yang dilakukan user."""

    def __init__(self):
        self.at = AppTest.from_file(str(ROOT / "Main.py"), default_timeout=120)

    def open(self, start=None, end=None, well=fake_dome.WELL, token=fake_dome.USER_TOKEN):
        """Buka aplikasi lewat URL, seperti link yang dibagikan. start/end: '2024-02-15 08:00:00'."""
        if token:
            self.at.query_params["ID"] = token
        if well:
            self.at.query_params["SelComp"] = fake_dome.COMPANY
            self.at.query_params["SelWell"] = well
        if start:
            for name, value in (("Strt", start), ("End", end)):
                self.at.query_params[f"{name}DateRT"], self.at.query_params[f"{name}TimeRT"] = value.split(" ")
        return self.run()

    def run(self, check=True):
        self.at.run()
        if check:
            self.assert_no_error()
        return self

    def assert_no_error(self):
        assert [e.value for e in self.at.exception] == []
        assert [e.value for e in self.at.error] == []

    def click(self, label, nth=0, check=True):
        """Klik tombol berdasarkan tulisannya; nth dipakai kalau ada beberapa yang sama."""
        found = [b for b in self.at.button if b.label == label]
        assert found, f"tombol {label!r} tidak ada; yang ada: {[b.label for b in self.at.button]}"
        found[nth].click()
        return self.run(check)

    def click_key(self, key, check=True):
        self.at.button(key=key).click()
        return self.run(check)

    def page(self, name):
        """Pindah halaman lalu Submit rentang tanggal."""
        self.click_key(name)
        return self.click_key(SUBMIT_DATE if name == "Dashboard" else APPLY_RANGE)

    def confirm(self, check=True):
        """Klik 'Yes, recalculate' di jendela konfirmasi, lalu tunggu sampai selesai disimpan."""
        self.at.button(key="SaveConfirm").click()
        self.at.run()
        self.wait_saved()
        return self.run(check)

    def wait_saved(self):
        from PDU_Func import SaveJob
        for job in list(SaveJob._NEWEST.values()):
            assert job.wait(60), "proses simpan tidak selesai"

    def tab(self, name):
        """Buka tab di halaman Activity Mapping: di panel kanan atau di bawah."""
        self.at.session_state["map_panel" if name in ("Rig activity", "Section params", "Override") else "map_table"] = name
        return self.run()

    def draft(self, start, end, activity, sub=None, reason="Matches DDR"):
        """Pilih window di tab Override, lalu Add to override table."""
        self.tab("Override")
        self.at.session_state["ovr_windows"] = [(pd.Timestamp(start), pd.Timestamp(end))]
        self.at.session_state["ovr_act"], self.at.session_state["ovr_sub"] = activity, sub or activity
        self.at.session_state["ovr_reason_quick"] = reason
        return self.run().click_key("ovr_add")

    def draft_table(self):
        self.tab("Override table")
        return next(d.value for d in self.at.dataframe if "Check" in d.value.columns)

    def apply_overrides(self, check=True):
        return self.click_key("ovr_apply").confirm(check)

    def edit(self, key, edited=None, added=None, deleted=None):
        """Ubah tabel seperti user: edited = {nomor baris: {kolom: nilai}}."""
        self.at.session_state[key] = {
            "edited_rows": edited or {}, "added_rows": added or [], "deleted_rows": deleted or []}
        return self

    def recalculate(self, start, end, check=True):
        """Isi form Recalculate di Dashboard lalu klik Submit."""
        for name, value in (("Strt", start), ("End", end)):
            value = datetime.datetime.fromisoformat(value)
            self.at.date_input(key=f"Recalculate{name}DateRT").set_value(value.date())
            self.at.time_input(key=f"Recalculate{name}TimeRT").set_value(value.time())
        return self.click_key("FormSubmitter:RecalculateForm-Submit").confirm(check)

    def table(self, key):
        return next(d.value for d in self.at.dataframe if d.key == key)

    def text(self):
        return "\n".join(str(m.value) for m in self.at.markdown)


SUBMIT_DATE = "FormSubmitter:DateForm-Submit"              # Dashboard
APPLY_RANGE = "FormSubmitter:DateForm-Apply range"        # Activity Mapping


@pytest.fixture
def app(dome):
    return App()
