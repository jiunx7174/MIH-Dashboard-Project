"""DOME dan FastAPI tiruan untuk pengujian. Tidak ada koneksi jaringan sama sekali.

Semua request lewat `requests` dijawab dari memori. Alamat yang tidak dikenal, atau
tulisan ke well selain well dummy, langsung membuat test gagal.
"""
import copy
import gzip
import json
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DATA = Path(__file__).parent / "data"
DOME_URL = "http://dome.test/dome_api/"
FASTAPI_URL = "http://fastapi.test/"

WID = 100
WID_OTHER = 101          # well kedua, tanpa override dan tanpa section params
COMPANY = "PT. Parama Data Unit"
WELL = "IJN 9-1 Dummy"
WELL_OTHER = "Well Lain Dummy"
USER_TOKEN = "token-uji"
USER_ID = "UJI"

RIG_ACTIVITY_NAMES = {0: "Undefined Status", 2: "Drilling", 11: "Rig Repair", 30: "Flow Check"}


class UnexpectedRequest(AssertionError):
    pass


class Response:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self.ok = status_code < 400
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")


def _load_sensor():
    with gzip.open(DATA / "sensor.csv.gz", "rt", encoding="utf-8") as f:
        header = f.readline().strip().split(",")
        # DOME mengirim semua nilai sebagai teks
        return [dict(zip(header, line.rstrip("\n").split(","))) for line in f]


SENSOR = _load_sensor()
SUMMARY = json.loads((DATA / "activity_summary.json").read_text(encoding="utf-8"))
RIG = json.loads((DATA / "rig_activity.json").read_text(encoding="utf-8"))


class FakeDome:
    def __init__(self):
        self.summary = {WID: {r["time_start"]: dict(r) for r in SUMMARY}, WID_OTHER: {}}
        self.rig = {WID: copy.deepcopy(RIG), WID_OTHER: copy.deepcopy(RIG[:3])}
        self.sections = [dict(wid=WID, DateTime="2024-02-07 00:00:00", SectionSize='26"',
                              InSlipThreshold=63.0, InSlipRunCasingThreshold=-999999.0, PIC="MIH")]
        self.overrides = [dict(wid=WID, StartDateTime="2024-02-17 10:59:20", EndDateTime="2024-02-17 11:00:30",
                               LABEL_ACTIVITY="DRILLING FORMATION", LABEL_SUBACTIVITY="Reaming", PIC="MIH", Reason="")]
        self.stores_reason = True    # False: FastAPI versi lama, tanpa kolom Reason
        self.active = ("2024-01-01", "2024-03-31")      # tanggal aktif kedua well
        self.well_status = None      # None: FastAPI versi lama, tanpa /well-status/
        self.no_summary_table = set()                   # wid tanpa tabel Activity Summary di DOME
        self.rig_put_keeps_time = False      # True: DOME tidak mengganti jam saat update
        self.writes = []             # [(nama, isi)] sesuai urutan dikirim
        self.down = set()            # nama endpoint yang dibuat gagal (500)
        self.sensor_missing = []     # [(awal, akhir)] jam tanpa data sensor
        self.other_well_has_sensor = False
        self.duplicates = []         # baris summary yang dibuat dua kali

    # ---- alat bantu untuk test -------------------------------------------------
    def rows(self, start="", end="9999", wid=WID):
        return [r for k, r in sorted(self.summary[wid].items()) if start <= k < end]

    def snapshot(self):
        return copy.deepcopy(self.summary)

    def written(self, name):
        return [body for n, body in self.writes if n == name]

    # ---- pengganti requests.Session.request ------------------------------------
    def request(self, session, method, url, params=None, data=None, json=None, **kwargs):
        method = method.upper()
        body = json if json is not None else data
        if isinstance(body, (str, bytes)):
            body = __import__("json").loads(body)
        body = body or {}
        for base, handler in ((DOME_URL + "rtdc/", self._dome), (FASTAPI_URL, self._fastapi)):
            if url.startswith(base):
                return handler(method, url[len(base):], body)
        raise UnexpectedRequest(f"Alamat di luar DOME tiruan: {method} {url}")

    def _write(self, name, body):
        if str(body.get("wid")) != str(WID):
            raise UnexpectedRequest(f"{name} menulis ke well {body.get('wid')}, bukan {WID}")
        self.writes.append((name, dict(body)))

    def _dome(self, method, path, body):
        parts = urlparse(path)
        path, query = parts.path.rstrip("/"), parse_qs(parts.query)
        name = path.split("/")[0] if not path.startswith("ActivitySummary") else path
        if name in self.down or path in self.down:
            return Response("Internal Server Error", 500)

        if path.startswith("get_verifikasi/"):
            if path.split("/")[1] != USER_TOKEN:
                return Response({"status": 200, "data": [], "verification": "not verified"})
            return Response({"status": 200, "verification": "verified", "data": {
                "user_name": "Penguji", "user_id": USER_ID, "user_email": "uji@example.com",
                "user_company_name": "PDU", "user_cid": "1"}})
        if path.startswith("get_company"):
            return Response({"result": [{"cid": "1", "company_name": COMPANY}]})
        if path == "get_well":
            assert query["cid"] == ["1"]
            return Response({"result": [
                {"wid": str(wid), "cid": "1", "well_name": well, "rig_name": "EPI-9",
                 "active_date": self.active[0], "end_date": self.active[1]}
                for wid, well in ((WID, WELL), (WID_OTHER, WELL_OTHER))]})
        if path.endswith("/cek_table"):
            return Response({"status": 200, "table": 0 if int(body["wid"]) in self.no_summary_table else 1})
        if path == "get_data":
            return Response({"status": 200, "result": self._sensor(body)})
        if path == "ActivitySummary/get_data":
            # seperti DOME: hanya baris yang seluruhnya berada di dalam rentang
            return Response({"status": 200, "result": [
                r for r in self.rows(wid=int(body["wid"]))
                if r["time_start"] >= body["start"] and r["time_end"] <= body["end"]]})
        if path == "ActivitySummary/delete":
            self._write("summary_delete", body)
            self.summary[WID].pop(body["time_start"], None)
            return Response({"message": "ok"})
        if path == "ActivitySummary/create":
            self._write("summary_create", body)
            if body["time_start"] in self.summary[WID]:
                self.duplicates.append(body["time_start"])
            self.summary[WID][body["time_start"]] = {k: v for k, v in body.items() if k != "wid"}
            return Response({"message": "ok"})
        if path.startswith("drilling-activity"):
            return self._rig(method, path, body)
        raise UnexpectedRequest(f"Endpoint DOME belum ditiru: {method} {path}")

    def _sensor(self, body):
        if int(body["wid"]) != WID and not self.other_well_has_sensor:
            return []
        return [r for r in SENSOR if body["start"] <= r["dt"] <= body["end"]
                and not any(a <= r["dt"] < b for a, b in self.sensor_missing)]

    def _rig(self, method, path, body):
        wid = int(body["wid"])
        if method == "GET":
            return Response({"status": 200, "data": self.rig[wid]})
        if method == "POST":
            self._write("rig_insert", body)
            self.rig[WID].append(dict(id="9001", dt=body["DateTime"], actcode=str(body["ActCode"]),
                                      activity=RIG_ACTIVITY_NAMES[int(body["ActCode"])]))
            return Response({"status": 200})
        row_id = path.split("/")[1]
        if method == "DELETE":
            self._write("rig_delete", {**body, "id": row_id})
            self.rig[WID] = [r for r in self.rig[WID] if r["id"] != row_id]
            return Response({"status": 200})
        if method == "PUT":
            self._write("rig_update", {**body, "id": row_id})
            for r in self.rig[WID]:
                if r["id"] == row_id:      # seperti catatan endpoint DOME: DateTime mengganti jamnya
                    r.update(actcode=str(body["ActCode"]), activity=RIG_ACTIVITY_NAMES[int(body["ActCode"])])
                    if "DateTime" in body and not self.rig_put_keeps_time:
                        r["dt"] = body["DateTime"]
            return Response({"status": 200})
        raise UnexpectedRequest(f"{method} {path}")

    def _fastapi(self, method, path, body):
        table, action = path.strip("/").split("/")
        if table in self.down:
            return Response("Internal Server Error", 500)
        if table == "well-status":
            if self.well_status is None:
                return Response({"detail": "Not Found"}, 404)
            return Response([s for s in self.well_status if s["wid"] in body["wids"]])
        name, rows, columns, key = {
            "override-activity-table": (
                "override", self.overrides,
                ["wid", "StartDateTime", "EndDateTime", "LABEL_ACTIVITY", "LABEL_SUBACTIVITY", "PIC"],
                ["wid", "StartDateTime", "EndDateTime"]),
            "section-params-table": (
                "section", self.sections,
                ["wid", "DateTime", "SectionSize", "InSlipThreshold", "InSlipRunCasingThreshold", "PIC"],
                ["wid", "DateTime", "SectionSize", "InSlipThreshold", "InSlipRunCasingThreshold", "PIC"]),
        }[table]
        if action == "get":
            found = [r for r in rows if r["wid"] == int(body["wid"])]
            if name == "override":
                columns = [*columns, "Reason"] if self.stores_reason else columns
                found = [{c: r[c] for c in columns} for r in found]
            return Response(found or {c: [] for c in columns})
        if action == "change":          # semua perubahan sekaligus: hapus dulu, lalu tambah
            for what in ("delete", "insert"):
                for row in body[what]:
                    answer = self._fastapi(method, f"{table}/{what}/", row)
                    if not answer.ok:
                        return answer
            return Response({"message": "ok"})
        self._write(f"{name}_{action}", body)
        if action == "insert":
            missing = [c for c in columns if c not in body]
            if missing:
                return Response({"detail": f"kolom kosong: {missing}"}, 422)
            row = {c: float(body[c]) if "Threshold" in c else body[c] for c in columns}
            if name == "override":      # opsional: Streamlit versi lama tidak mengirimnya
                row["Reason"] = (body.get("Reason") or "") if self.stores_reason else ""
            if row not in rows:         # FastAPI tidak menyimpan baris yang persis sama dua kali
                rows.append(row)
        elif action == "delete":
            rows[:] = [r for r in rows if any(r[c] != body[c] for c in key)]
        else:
            raise UnexpectedRequest(path)
        return Response({"message": "ok"})


def dt(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")


def assert_no_gap_or_overlap(rows):
    """Baris summary harus sambung: tiap baris mulai 5 detik setelah baris sebelumnya selesai."""
    for a, b in zip(rows, rows[1:]):
        assert dt(b["time_start"]) - dt(a["time_end"]) == timedelta(seconds=5), (a["time_end"], b["time_start"])
