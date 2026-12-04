import io

from fastapi.testclient import TestClient
from PIL import Image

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
