"""Halaman Welcome: well yang aktif hari ini, operasi terakhirnya, dan klik untuk memilih well."""
import json
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

import fake_dome
from conftest import ROOT
from fake_dome import COMPANY, WELL, WELL_OTHER, WID, WID_OTHER
from PDU_Func import AppLog, WellStatus

WIB = timezone(timedelta(hours=7))


@pytest.fixture
def today(monkeypatch, dome):
    """Pengganti jam sekarang: 10 menit setelah baris Activity Summary terakhir."""
    last = max(r["time_end"] for r in dome.summary[WID].values())
    now = datetime.fromisoformat(last).replace(tzinfo=WIB) + timedelta(minutes=10)
    monkeypatch.setattr(AppLog, "now", lambda: now)
    return now


def html(app):
    return "\n".join(str(getattr(h, "value", None) or h.proto.body) for h in app.at.get("html"))


def test_active_wells_are_listed_without_choosing_a_well(app, dome, today):
    app.open(well=None)
    assert [b.label for b in app.at.button if (b.key or "").startswith("OpenWell_")] == [WELL, WELL_OTHER]
    last = dome.rows()[-1]
    assert last["label_activity"] in html(app) and "10 min ago" in html(app)
    assert "No Activity Summary yet" in html(app)               # well kedua tidak punya baris
    assert "Welcome, Penguji" in html(app)
    assert dome.writes == []


def test_wells_outside_their_dates_are_not_listed(app, dome, today):
    dome.active = ("2024-01-01", "2024-01-31")
    app.open(well=None)
    assert "No well is active today" in app.at.info[0].value
    assert not [b for b in app.at.button if (b.key or "").startswith("OpenWell_")]


@pytest.mark.parametrize("before", [None, WELL_OTHER])
def test_click_opens_activity_mapping_of_the_well(app, dome, today, before):
    """Tanggalnya sudah terisi 24 jam terakhir, tetapi datanya baru dibaca setelah Apply range."""
    app.open(well=before).click_key(f"OpenWell_{WID}")
    assert app.at.session_state["AppName"] == "Activity Mapping"
    assert app.at.selectbox(key="SYNC_SelComp").value == COMPANY
    assert app.at.selectbox(key="SYNC_SelWell").value == WELL
    value = app.at.query_params["SelWell"]
    assert (value if isinstance(value, str) else value[0]) == WELL
    assert WELL in html(app)
    end = datetime.fromisoformat(max(r["time_end"] for r in dome.summary[WID].values()))
    start_shown, end_shown = (d.value.replace(second=0) for d in app.at.get("datetime_input"))
    assert end_shown == end.replace(second=0) and end_shown - start_shown == timedelta(hours=24)
    assert "Apply range" in app.at.info[0].value and not app.at.get("plotly_chart")


def test_click_on_the_selected_well_keeps_its_hours(app, dome, today):
    app.open("2024-02-15 08:00:00", "2024-02-15 14:00:00").page("Activity Mapping").click_key("Home")
    app.click_key(f"OpenWell_{WID}")
    assert app.at.get("datetime_input")[1].value == datetime(2024, 2, 15, 14, 0)
    assert len(app.at.get("plotly_chart")) == 1


def test_longest_running_well_first_and_wells_without_a_summary_last(app, dome, today):
    original = dome._dome

    def request(method, path, body):
        answer = original(method, path, body)
        if path.startswith("get_well"):
            base = dict(answer.json()["result"][0], cid="1")
            answer = fake_dome.Response({"result": [{**base, "wid": str(w), "well_name": n, "active_date": d} for w, n, d in (
                (WID_OTHER, "No summary", "2023-01-01"), (301, "Newest", "2024-02-10"), (302, "Oldest", "2023-12-01"))]})
        return answer
    dome._dome = request
    dome.well_status = [status(wid=w, UpdatedAt=f"{today:%Y-%m-%d %H:%M:%S}") for w in (301, 302)]
    app.open(well=None)
    assert [b.label for b in app.at.button if (b.key or "").startswith("OpenWell_")] == ["Oldest", "Newest", "No summary"]


def test_a_well_without_a_table_gets_no_new_table(app, dome, today):
    """Hanya melihat daftar tidak boleh membuat tabel di DOME (create_table tidak ditiru, jadi test gagal)."""
    dome.no_summary_table = {WID, WID_OTHER}
    app.open(well=None)
    assert html(app).count("No Activity Summary yet") == 2


def test_dome_without_an_answer(app, dome, today):
    dome.down = {"ActivitySummary/get_data"}
    app.open(well=None)
    assert "DOME did not answer" in html(app)


def status(**changes):
    return {"wid": WID, "UpdatedAt": "", "LastUpdate": "2024-02-16 10:00:00", "Activity": "TRIP IN", "SubActivity": "Moving",
            "ActivityStart": "2024-02-16 08:00:00", "IsStartKnown": True, "HoleDepth": 1234.5, "BitDepth": 900.0,
            "Section": '26"', "Remarks": "<b>stuck</b>", "Meterage": 60.0, "OnBottomMinutes": 120.0, "Connections": 4,
            "ConnectionMinutes": 30.0, "Minutes": '{"TRIP IN": 120.0}',
            "Recent": '[["2024-02-16 08:00:00", "2024-02-16 10:00:00", "TRIP IN"]]', **changes}


def test_status_of_the_fastapi_is_used_when_it_is_fresh(app, dome, today):
    dome.well_status = [status(UpdatedAt=f"{today:%Y-%m-%d %H:%M:%S}", LastUpdate=f"{today - timedelta(hours=3):%Y-%m-%d %H:%M:%S}")]
    app.open(well=None)
    page = html(app)
    assert "1,234.5 m" in page and "30.0 m/h" in page and "4 × 7.5 min" in page
    assert "late" in page and "3 h ago" in page
    assert "&lt;b&gt;stuck" in page


def test_old_status_of_the_fastapi_is_made_again(app, dome, today):
    dome.well_status = [status(UpdatedAt=f"{today - timedelta(hours=2):%Y-%m-%d %H:%M:%S}")]
    app.open(well=None)
    assert "1,234.5 m" not in html(app) and "10 min ago" in html(app)


# ---- PDU_Func/WellStatus.py -------------------------------------------------------
def rows(*items):
    table = pd.DataFrame([dict(zip(("StartDateTime", "EndDateTime", "LABEL_Activity", "LABEL_SubActivity", "DrillingMeterage",
                                    "RotateDrillingDuration"), i)) for i in items])
    return table.assign(SlideDrillingDuration="0.0", Hole_Depth_max="500.00", Bit_Depth_avg="400.00", Section='26"', Remarks="",
                        start=pd.to_datetime(table["StartDateTime"]), end=pd.to_datetime(table["EndDateTime"]))


def test_totals_only_count_the_last_24_hours():
    s = WellStatus.summarize(rows(
        ("2024-02-14 08:00:00", "2024-02-14 16:00:00", "DRILLING FORMATION", "Rotary Drilling", "80.0", "480.0"),   # separuhnya
        ("2024-02-14 16:00:00", "2024-02-14 16:10:00", "DRILLING FORMATION", "Connection", "0.0", "0.0"),
        ("2024-02-14 16:10:00", "2024-02-15 12:00:00", "TRIP OUT", "Moving", "0.0", "0.0")))
    assert (s["Meterage"], s["OnBottomMinutes"], s["Connections"], s["ConnectionMinutes"]) == (40.0, 240.0, 1, 10.0)
    assert json.loads(s["Minutes"]) == {"DRILLING FORMATION": 250.0, "TRIP OUT": 1190.0}
    assert (s["Activity"], s["ActivityStart"], s["IsStartKnown"]) == ("TRIP OUT", "2024-02-14 16:10:00", True)
    assert [r[2] for r in json.loads(s["Recent"])] == ["TRIP OUT", "DRILLING FORMATION"]


def test_operation_of_several_days_is_found(dome):
    """DOME hanya mengirim baris yang seluruhnya ada di dalam rentang, jadi 24 jam saja tidak cukup."""
    stored = dome.summary[WID]
    base = dict(next(iter(stored.values())))
    stored.clear()
    stored["2024-02-12 00:00:00"] = {**base, "time_start": "2024-02-12 00:00:00", "time_end": "2024-02-15 12:00:00",
                                     "label_activity": "WAIT ON CEMENT", "label_subactivity": "WAIT ON CEMENT"}
    s = WellStatus.make(WID, datetime(2024, 2, 15, 12, 10), "2024-01-01")
    assert s["Activity"] == "WAIT ON CEMENT" and json.loads(s["Minutes"]) == {"WAIT ON CEMENT": 1440.0}


def test_v3_and_v5_make_the_same_status():
    v3 = ROOT.parent / "Streamlit_App_v3" / "PDU_Func" / "WellStatus.py"
    assert v3.read_bytes() == (ROOT / "PDU_Func" / "WellStatus.py").read_bytes()
