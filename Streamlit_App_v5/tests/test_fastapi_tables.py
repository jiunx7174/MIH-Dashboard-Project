"""Tabel Override dan Section Params di FastAPI v3 (Streamlit_App_v3/PDU_Func/TableFile.py).

Hanya kelas penyimpannya yang diuji, dengan file di folder sementara: FastAPI tidak dijalankan.
"""
import importlib.util
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import pytest

from conftest import ROOT
from fake_dome import Response
from test_save_job import open_override

_spec = importlib.util.spec_from_file_location(
    "TableFile", ROOT.parent / "Streamlit_App_v3" / "PDU_Func" / "TableFile.py")
TableFile = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(TableFile)


def row(i):
    return pd.DataFrame([{"wid": 1, "DateTime": f"2024-02-15 00:{i:02d}:00", "InSlipThreshold": 50.0}])


@pytest.fixture
def table(tmp_path):
    table = TableFile.TableFile(str(tmp_path / "Data" / "T.parquet"), columns=["wid", "DateTime", "InSlipThreshold"])
    assert table.read().empty
    table.change(insert_df=row(0))
    return table


def test_changes_at_the_same_time_are_all_kept(table):
    def change(i):
        if i % 2:
            assert len(table.read()) >= 1
        return table.change(insert_df=row(i))
    with ThreadPoolExecutor(10) as pool:
        assert set(pool.map(change, range(1, 40))) == {(0, 1)}
    assert sorted(table.read()["DateTime"]) == [row(i)["DateTime"][0] for i in range(40)]


def test_table_survives_a_kill_while_writing(table, monkeypatch):
    class Killed(BaseException):
        pass

    def half(df, file, **kw):
        (file if hasattr(file, "write") else open(file, "wb")).write(b"PAR1 half")
        raise Killed
    with monkeypatch.context() as m:
        m.setattr(pd.DataFrame, "to_parquet", half)
        with pytest.raises(Killed):
            table.change([{"wid": 1}], row(1))
    assert len(table.read()) == 1
    assert table.change(insert_df=row(1)) == (0, 1) and len(table.read()) == 2


def test_same_row_is_stored_once(table):
    assert table.change(insert_df=row(1)) == (0, 1)
    assert table.change(insert_df=row(1)) == (0, 0)
    assert len(table.read()) == 2


def test_column_added_later(tmp_path):
    """Kolom Reason: file lama dan Streamlit v3/v4 tidak punya. Nilai NaN membuat FastAPI gagal menjawab."""
    path = str(tmp_path / "T.parquet")
    row(0).to_parquet(path, index=False)
    table = TableFile.TableFile(path, defaults={"Reason": ""})
    assert table.read()["Reason"].tolist() == [""]
    assert table.change(insert_df=row(0)) == (0, 0)                         # baris lama tetap dikenali
    table.change(insert_df=row(1))                                          # dikirim tanpa kolomnya
    table.change(insert_df=row(2).assign(Reason=None))
    table.change(insert_df=row(3).assign(Reason="Matches DDR"))
    assert table.read()["Reason"].tolist() == ["", "", "", "Matches DDR"]
    table.change([{"wid": 1, "DateTime": "2024-02-15 00:00:00"}])
    assert table.read()["Reason"].tolist() == ["", "", "Matches DDR"]


def test_delete_only_removes_the_row_with_that_key(table):
    table.change(insert_df=row(1))
    assert table.change([{"wid": 1, "DateTime": "2024-02-15 00:05:00"}]) == (0, 0)
    assert table.change([{"wid": 1, "DateTime": "2024-02-15 00:01:00"}]) == (1, 0)
    assert table.read()["DateTime"].tolist() == ["2024-02-15 00:00:00"]


def test_changed_row_can_be_sent_twice(table):
    """Mengganti nilai baris dengan jam yang sama; pengiriman kedua tidak mengubah hasilnya."""
    table.change(insert_df=row(1))
    key, new = {"wid": 1, "DateTime": "2024-02-15 00:00:00"}, row(0).assign(InSlipThreshold=70.0)
    for _ in range(2):
        assert table.change([key], new) == (1, 1)
        assert sorted(table.read()["InSlipThreshold"]) == [50.0, 70.0]


def test_override_is_not_doubled_when_the_answer_is_lost(app, dome):
    """FastAPI sudah menyimpan, tetapi jawabannya hilang: aplikasi mengirim ulang."""
    original, lost = dome.request, []

    def request(session, method, url, **kw):
        answer = original(session, method, url, **kw)
        if url.endswith("override-activity-table/change/") and not lost:
            lost.append(1)
            return Response("Bad Gateway", 502)
        return answer
    dome.request = request
    before = len(dome.overrides)
    open_override(app)
    app.confirm()
    assert len(dome.written("override_insert")) == 2
    assert len(dome.overrides) == before + 1
