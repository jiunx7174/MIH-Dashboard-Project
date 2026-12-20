"""Login, URL, dan perpindahan halaman."""
import datetime

import pytest

import fake_dome
from conftest import SUBMIT_DATE

START, END = "2024-02-15 08:00:00", "2024-02-15 14:00:00"


def test_home_opens(app):
    app.open(well=None)
    assert [app.at.button(key=k).label for k in ("Home", "Activity Mapping", "Activity Override", "Dashboard")]


def test_without_login_shows_page_not_found(app, dome):
    app.open(token=None, well=None)
    assert "Page Not Found" in app.text()
    assert len(app.at.button) == 0


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="Belum diperbaiki (v3 dan v4): URL berisi well tapi tanpa ID menampilkan "
                          "'server tidak merespons' setelah menunggu 15 detik, bukan Page Not Found")
def test_shared_link_without_login_shows_page_not_found(app):
    app.open(token=None)
    assert "Page Not Found" in app.text()


def test_unknown_login_shows_page_not_found(app):
    app.open(token="bukan-token")
    assert "Page Not Found" in app.text()


def test_shared_link_opens_the_same_well_and_dates(app):
    app.open(START, END).page("Dashboard")
    at = app.at
    assert at.selectbox(key="SYNC_SelComp").value == fake_dome.COMPANY
    assert at.selectbox(key="SYNC_SelWell").value == fake_dome.WELL
    assert at.date_input(key="SYNC_StrtDateRT").value == datetime.date(2024, 2, 15)
    assert at.time_input(key="SYNC_EndTimeRT").value == datetime.time(14, 0)


def test_changing_the_date_updates_the_url(app):
    app.open(START, END).page("Dashboard")
    app.at.time_input(key="SYNC_EndTimeRT").set_value(datetime.time(12, 0))
    app.click_key(SUBMIT_DATE)
    value = app.at.query_params["EndTimeRT"]
    assert (value if isinstance(value, str) else value[0]) == "12:00:00"


def test_end_before_start_is_refused(app):
    app.open(END, START)
    app.click_key("Dashboard")
    app.click_key(SUBMIT_DATE, check=False)
    assert "must be less than" in app.at.error[0].value
    assert not app.at.exception


def test_opening_pages_writes_nothing(app, dome):
    app.open(START, END).page("Dashboard").page("Activity Mapping").page("Activity Override")
    assert dome.writes == []
