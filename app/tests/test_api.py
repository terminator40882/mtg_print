import io

from fastapi.testclient import TestClient
from PIL import Image

from mtgprint.layout import split_slot
from mtgprint.main import app, parse_pages


def _png(w=822, h=1122, color=(200, 0, 0)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def test_parse_pages():
    assert parse_pages("", 3) == [0, 1, 2]
    assert parse_pages("1-2, 3", 5) == [0, 1, 2]
    assert parse_pages("2-", 4) == [1, 2, 3]


def test_upload_place_pdf_flow():
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        files = [("files", (f"Karte {i}.png", _png(color=(i * 20, 0, 0)), "image/png")) for i in range(10)]
        r = c.post("/api/cards/upload", data={"bleed_mode": "mpc", "project_id": pid, "quantity": "1"}, files=files)
        body = r.json()
        assert len(body["added"]) == 10 and body["placed"] == 10
        # Duplikat wird erkannt
        r = c.post("/api/cards/upload", data={"bleed_mode": "mpc"}, files=[files[0]])
        assert r.json()["existing"] and not r.json()["added"]
        p = c.get(f"/api/projects/{pid}").json()
        assert len(p["pages"]) == 2 and p["geometry"]["num_cuts"] == 8
        # Ohne-Padding-Bild
        r = c.post("/api/cards/upload", data={"bleed_mode": "none"}, files=[("files", ("scry.png", _png(745, 1040), "image/png"))])
        cid = r.json()["added"][0]
        card = next(x for x in c.get("/api/cards").json() if x["id"] == cid)
        assert card["suggested_mode"] == "none" and card["synthetic_bleed"]
        # Papier im Druckprofil ändern -> Seiten werden umgebrochen (13×18 randlos: 2 × 2)
        pp = c.get("/api/settings").json()["active_print_profile"]
        c.put(f"/api/print-profiles/{pp}", json={"paper": "13x18-borderless"})
        p = c.get(f"/api/projects/{pid}").json()
        assert len(p["pages"]) == 3 and len(p["pages"][0]) == 4
        r = c.post(f"/api/projects/{pid}/pdf", json={"pages": "1-2"})
        assert r.status_code == 200 and r.json()["pages"] == 2
        pdf = c.get(r.json()["url"])
        assert pdf.content.startswith(b"%PDF")
        # Kalibrierung
        r = c.post("/api/calibration/compute", json={"a": 20.5, "b": 190.3, "c": 19.6, "d": 276.8})
        res = r.json()["result"]
        assert abs(res["offset_x"] - (20.5 - res["scale_x"] * 20)) < 1e-3
        r = c.post("/api/calibration/page", json={"action": "pdf"})
        assert r.status_code == 200
        # Drucken ohne konfigurierten Drucker -> sauberer Fehler, kein Crash
        r = c.post(f"/api/projects/{pid}/print", json={})
        assert r.status_code == 503 and "Drucker" in r.json()["detail"]


def test_index_links_assets_with_content_hash():
    """Nach einem Update darf der Browser kein altes app.js aus dem Cache nehmen."""
    import re
    with TestClient(app) as c:
        r = c.get("/")
        assert r.headers["cache-control"] == "no-cache"
        js = re.search(r'src="(/static/app\.js\?v=[0-9a-f]{10})"', r.text)
        css = re.search(r'href="(/static/style\.css\?v=[0-9a-f]{10})"', r.text)
        assert js and css
        a = c.get(js.group(1))
        assert a.status_code == 200 and a.headers["cache-control"] == "no-cache"


def _png_meta(color=(10, 120, 30), text=None, w=822, h=1122):
    from PIL import PngImagePlugin
    buf = io.BytesIO()
    info = PngImagePlugin.PngInfo()
    if text:
        info.add_text("Comment", text)
    Image.new("RGB", (w, h), color).save(buf, "PNG", pnginfo=info)
    return buf.getvalue()


def test_pixel_identical_upload_is_stored_once():
    """Gleiches Bild in anderer Datei (Metadaten, Name) wird nicht erneut gespeichert."""
    a, b = _png_meta(text="eins"), _png_meta(text="zwei")
    assert a != b
    with TestClient(app) as c:
        r = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                   files=[("files", ("Sol Ring.png", a, "image/png")), ("files", ("Sol Ring (2).png", b, "image/png"))])
        body = r.json()
        assert len(body["added"]) == 1 and not body["errors"]
        r = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                   files=[("files", ("kopie.png", _png_meta(text="drei"), "image/png"))])
        assert not r.json()["added"] and r.json()["existing"] == body["added"]
        assert len(c.get("/api/cards").json()) == 1


def test_existing_duplicates_are_merged_and_projects_rewritten():
    from mtgprint import storage
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        ids = []
        for i, txt in enumerate(("x", "y")):
            r = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                       files=[("files", (f"k{i}.png", _png_meta(color=(1, 2, 3 + i), text=txt), "image/png"))])
            ids.append(r.json()["added"][0])
        # Altbestand simulieren: zweite Karte hat dieselben Pixel wie die erste, ohne Pixel-Hash
        cards = storage.get_cards()
        (storage.config.CARDS_DIR / cards[ids[1]]["file"]).write_bytes(_png_meta(color=(1, 2, 3), text="z"))
        for cid in ids:
            cards[cid].pop("phash")
        cards[ids[1]]["created"] = cards[ids[0]]["created"] + 1
        storage.save_cards(cards)
        c.put(f"/api/projects/{pid}", json={"pages": [[ids[1], ids[0], ids[1]]]})
        listed = c.get("/api/cards").json()
        assert [x["id"] for x in listed] == [ids[0]]
        assert c.get(f"/api/projects/{pid}").json()["pages"][0][:3] == [ids[0]] * 3
        assert c.post("/api/cards/dedupe").json()["merged"] == 0


MPC_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<order><details><quantity>4</quantity><bracket>18</bracket><stock>(S30) Standard Smooth</stock><foil>false</foil></details>
<fronts>
 <card><id>AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA</id><slots>1,2</slots><name>Alpha.png</name><query>alpha</query></card>
 <card><id>BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB</id><slots></slots><name>Beta.png</name><query>beta</query></card>
 <card><id>CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC</id><slots>0</slots><name>Gamma.png</name><query>gamma</query></card>
</fronts><cardback>ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ</cardback></order>"""


def test_mpcfill_import_order_and_errors():
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        names = {"Alpha": (200, 0, 0), "Beta": (0, 200, 0), "Gamma": (0, 0, 200)}
        files = [("files", (f"{n}.png", _png(color=col), "image/png")) for n, col in names.items()]
        c.post("/api/cards/upload", data={"bleed_mode": "mpc"}, files=files)
        by_name = {x["name"]: x["id"] for x in c.get("/api/cards").json()}
        r = c.post(f"/api/projects/{pid}/import-mpcfill", files={"file": ("order.xml", MPC_XML, "text/xml")})
        assert r.status_code == 200, r.text
        assert r.json()["placed"] == 4 and not r.json()["missing"]
        first = r.json()["project"]["pages"][0][:4]
        assert first == [by_name["Gamma"], by_name["Alpha"], by_name["Alpha"], by_name["Beta"]]
        r = c.post(f"/api/projects/{pid}/import-mpcfill", files={"file": ("x.xml", b"<order><broken>", "text/xml")})
        assert r.status_code == 400 and "XML" in r.json()["detail"]


def test_duplicate_file_name_kept_as_alias_for_mpc_import():
    """Wird eine bitgleiche Kopie verworfen, findet der MPC-Import die Karte trotzdem über deren Namen."""
    xml = (b"<order><fronts><card><id>QQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQ</id><slots>0</slots>"
           b"<name>Sol Ring.png</name></card></fronts></order>")
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
               files=[("files", ("Ring Kopie.png", _png_meta(text="a"), "image/png"))])
        r = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                   files=[("files", ("Sol Ring.png", _png_meta(text="b"), "image/png"))])
        assert not r.json()["added"]
        r = c.post(f"/api/projects/{pid}/import-mpcfill", files={"file": ("o.xml", xml, "text/xml")})
        assert r.json()["placed"] == 1 and not r.json()["missing"]


# ---------------------------------------------------------------------------
# MPC-Fill: alle Vorderseiten laden (Hintergrund-Vorgang mit Fortschritt, neues Projekt)
# ---------------------------------------------------------------------------
MPC_XML_DL = b"""<?xml version="1.0" encoding="UTF-8"?>
<order><details><quantity>5</quantity></details>
<fronts>
 <card><id>AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA</id><slots>1,2</slots><name>Alpha.png</name></card>
 <card><id>DDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDD</id><slots>3</slots><name>Delta.png</name></card>
 <card><id>EEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEE</id><slots>4</slots><name>Kaputt.png</name></card>
 <card><id>CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC</id><slots>0</slots><name>Gamma.png</name></card>
</fronts>
<backs><card><id>BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB</id><slots>1</slots><name>Back.png</name></card></backs>
<cardback>ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ</cardback></order>"""

COLORS = {"A": (200, 0, 0), "C": (0, 0, 200), "D": (0, 150, 0), "B": (90, 90, 90), "Z": (10, 10, 10)}


def _fake_drive(calls, block=None):
    def fake(drive_id, dest_dir, timeout=60):
        calls.append(drive_id)
        if block is not None:
            block.wait(5)
        if drive_id.startswith("E"):
            raise RuntimeError("Google Drive lieferte kein Bild (Limit erreicht oder Datei privat?)")
        dest_dir.mkdir(parents=True, exist_ok=True)
        p = dest_dir / f"{drive_id}.png"
        p.write_bytes(_png(color=COLORS[drive_id[0]]))
        return p
    return fake


def _wait_job(c, jid, timeout=20):
    import time
    end = time.time() + timeout
    while time.time() < end:
        j = c.get(f"/api/jobs/{jid}").json()
        if j["state"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError("Vorgang wurde nicht fertig")


def test_mpcfill_import_job_loads_fronts_and_own_backs_into_new_project(monkeypatch):
    from mtgprint import mpcfill
    calls = []
    monkeypatch.setattr(mpcfill, "download_drive_image", _fake_drive(calls))
    with TestClient(app) as c:
        # Gamma liegt schon in der Bibliothek (Padding "auto") -> übernommen, nicht geladen, aber MPC-Format
        c.post("/api/cards/upload", data={"bleed_mode": "auto"},
               files=[("files", ("Gamma.png", _png(color=COLORS["C"]), "image/png"))])
        before = {p["id"] for p in c.get("/api/projects").json()}
        r = c.post("/api/mpcfill/import", files={"file": ("Meine Bestellung.xml", MPC_XML_DL, "text/xml")})
        assert r.status_code == 200, r.text
        assert r.json()["total"] == 5 and r.json()["name"] == "Meine Bestellung"
        j = _wait_job(c, r.json()["job_id"])
        assert j["state"] == "done", j
        assert j["done"] == j["total"] == 5 and j["reused"] == 1 and j["downloaded"] == 3
        assert j["steps_done"] == j["steps_total"] == 1 + 2 * 4      # je Download 2 Schritte
        assert [f["name"] for f in j["failed"]] == ["Kaputt"] and "kein Bild" in j["failed"][0]["error"]
        assert sorted(calls) == ["A" * 33, "B" * 33, "D" * 33, "E" * 33]      # kein Cardback, Gamma nicht
        res = j["result"]
        assert res["project_id"] not in before and res["project_name"] == "Meine Bestellung"
        assert res["placed"] == 4 and res["missing"] == ["Kaputt"]
        p = c.get(f"/api/projects/{res['project_id']}").json()
        cards = {x["id"]: x for x in c.get("/api/cards").json()}
        sides = [split_slot(i) for i in p["pages"][0] if i]
        # doppelseitige Karte (Slot 1) zuerst, danach Slot-Reihenfolge
        assert [cards[f]["name"].split(" (")[0] for f, _ in sides] == ["Alpha", "Gamma", "Alpha", "Delta"]
        assert [cards[b]["name"] if b else None for _, b in sides] == ["Back", None, None, None]
        assert res["double_sided"] == 1
        assert cards[sides[0][0]]["drive_id"] == "A" * 33 and cards[sides[0][1]]["drive_id"] == "B" * 33
        assert {cards[i]["bleed_mode"] for s in sides for i in s if i} == {"mpc"}   # MPC-Fill: immer MPC-Padding
        # zweiter Import derselben Bestellung: alles aus der Bibliothek
        calls.clear()
        j = _wait_job(c, c.post("/api/mpcfill/import", files={"file": ("x.xml", MPC_XML_DL, "text/xml")}).json()["job_id"])
        assert calls == ["E" * 33] and j["reused"] == 4


def test_mpcfill_import_job_cancel_creates_no_project(monkeypatch):
    import threading
    import time
    from mtgprint import mpcfill
    calls, gate = [], threading.Event()
    monkeypatch.setattr(mpcfill, "download_drive_image", _fake_drive(calls, gate))
    with TestClient(app) as c:
        before = len(c.get("/api/projects").json())
        jid = c.post("/api/mpcfill/import", files={"file": ("o.xml", MPC_XML_DL, "text/xml")}).json()["job_id"]
        end = time.time() + 5
        while not {"A" * 33, "D" * 33} <= set(calls) and time.time() < end:   # erst abbrechen, wenn beide laufen
            time.sleep(0.01)
        assert c.post(f"/api/jobs/{jid}/cancel").json()["cancel"] is True
        gate.set()
        j = _wait_job(c, jid)
        assert j["state"] == "cancelled" and j["result"] is None
        assert len(c.get("/api/projects").json()) == before
        # schon laufende Downloads werden fertig geladen und bleiben in der Bibliothek
        saved = {x.get("drive_id") for x in c.get("/api/cards").json()}
        assert {"A" * 33, "D" * 33} <= saved
        assert c.get("/api/jobs/gibtsnicht").status_code == 404


def test_mpcfill_import_job_rejects_bad_xml():
    with TestClient(app) as c:
        r = c.post("/api/mpcfill/import", files={"file": ("x.xml", b"<order><broken>", "text/xml")})
        assert r.status_code == 400 and "XML" in r.json()["detail"]
        r = c.post("/api/mpcfill/import", files={"file": ("x.xml", b"<order><fronts/></order>", "text/xml")})
        assert r.status_code == 400 and "Vorderseiten" in r.json()["detail"]


class _Resp:
    def __init__(self, ctype, data, disp=""):
        self.headers = {"Content-Type": ctype, "Content-Disposition": disp}
        self._data = data

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_drive_download_follows_confirm_page(monkeypatch, tmp_path):
    from mtgprint import mpcfill
    monkeypatch.setattr(mpcfill, "DRIVE_RETRY_WAIT", 0)
    urls = []
    page = (b'<form action="https://drive.usercontent.google.com/download"><input type="hidden" name="confirm" value="t">'
            b'<input type="hidden" name="uuid" value="abc-123"></form>')

    def fake_open(req, timeout=60):
        urls.append(req.full_url)
        if "uuid=" in req.full_url:
            return _Resp("image/png", _png(), 'attachment; filename="Sol Ring.PNG"')
        return _Resp("text/html; charset=utf-8", page)
    monkeypatch.setattr(mpcfill.urllib.request, "urlopen", fake_open)
    p = mpcfill.download_drive_image("A" * 33, tmp_path)
    assert p.suffix == ".png" and p.read_bytes()[:4] == b"\x89PNG"
    assert len(urls) == 2 and "uuid=abc-123" in urls[1] and "confirm=t" in urls[1]


def test_drive_download_reports_non_image(monkeypatch, tmp_path):
    import pytest
    from mtgprint import mpcfill
    monkeypatch.setattr(mpcfill, "DRIVE_RETRY_WAIT", 0)
    urls = []

    def fake_open(req, timeout=60):
        urls.append(req.full_url)
        return _Resp("text/html", b"<html>Quota exceeded</html>")
    monkeypatch.setattr(mpcfill.urllib.request, "urlopen", fake_open)
    with pytest.raises(RuntimeError, match="kein Bild"):
        mpcfill.download_drive_image("A" * 33, tmp_path)
    assert len(urls) == 2 * mpcfill.DRIVE_TRIES          # beide Adressen, je mit Wiederholung
    with pytest.raises(ValueError):
        mpcfill.download_drive_image("../etc", tmp_path)
