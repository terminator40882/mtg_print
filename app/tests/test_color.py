"""Farbanpassung pro Drucker (C/M/Y/K verstärken)."""
import io

import fitz  # pymupdf
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from mtgprint import color, storage
from mtgprint.main import app


def _jpg(w=822, h=1122, rgb=(128, 128, 128)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), rgb).save(buf, "JPEG", quality=95)
    return buf.getvalue()


def test_neutral_is_identity_and_endpoints_fixed():
    rng = np.random.default_rng(0)
    a = rng.random((50, 3))
    assert np.allclose(color.apply_array(a, {}), a)
    # Papierweiß und volles Schwarz bleiben, egal wie stark verstärkt wird
    adj = {"cyan": 100, "magenta": 100, "yellow": 100, "black": 100}
    out = color.apply_array(np.array([[1, 1, 1], [0, 0, 0]], float), adj)
    assert np.allclose(out, [[1, 1, 1], [0, 0, 0]])


def test_channels_act_on_their_component():
    gray = np.array([[0.5, 0.5, 0.5]])
    assert np.all(color.apply_array(gray, {"black": 30}) < 0.5)      # dunkler
    assert np.all(color.apply_array(gray, {"black": -30}) > 0.5)     # heller
    # Grau hat kein Cyan -> Cyan-Regler ändert es nicht
    assert np.allclose(color.apply_array(gray, {"cyan": 80}), gray)
    light_cyan = np.array([[0.5, 1.0, 1.0]])
    out = color.apply_array(light_cyan, {"cyan": 50})[0]
    assert out[0] < 0.5 and np.allclose(out[1:], 1.0)              # mehr Cyan = weniger Rot
    light_yellow = np.array([[1.0, 1.0, 0.6]])
    out = color.apply_array(light_yellow, {"yellow": -40})[0]
    assert out[2] > 0.6 and np.allclose(out[:2], 1.0)


def test_lut_matches_exact_math():
    rng = np.random.default_rng(1)
    a = rng.integers(0, 256, (64, 64, 3), dtype=np.uint8)
    adj = {"cyan": -50, "magenta": 100, "yellow": 30, "black": -20}
    got = np.asarray(color.apply(Image.fromarray(a), adj)).astype(float)
    exp = color.apply_array(a / 255.0, adj) * 255
    assert np.abs(got - exp).mean() < 0.5 and np.abs(got - exp).max() <= 4


def test_normalize_clamps_and_ignores_unknown():
    n = color.normalize({"cyan": 500, "magenta": -99, "yellow": "12.6", "black": "x", "red": 5})
    assert n == {"cyan": color.MAX_PCT, "magenta": color.MIN_PCT, "yellow": 13, "black": 0}
    assert color.describe(n).startswith("C +100 %")


def test_color_saved_per_printer_and_persistent():
    with TestClient(app) as c:
        r = c.post("/api/printer/color", json={"printer": "inkjet", "color": {"cyan": 15, "black": 20}})
        assert r.status_code == 200 and r.json()["color"]["cyan"] == 15
        c.post("/api/printer/color", json={"printer": "laser", "color": {"black": 40}})
        # merge: nur einen Bestandteil ändern
        c.post("/api/printer/color", json={"printer": "inkjet", "color": {"magenta": -10}, "merge": True})
        assert c.get("/api/printer/color?printer=inkjet").json()["color"] == \
            {"cyan": 15, "magenta": -10, "yellow": 0, "black": 20}
        assert c.get("/api/printer/color?printer=laser").json()["color"]["black"] == 40
        assert c.get("/api/printer?printer=laser").json()["color"]["black"] == 40
        bad = c.post("/api/printer/color", json={"printer": "inkjet", "color": {"rot": 10}})
        assert bad.status_code == 400
    # aus der settings.json gelesen (persistent)
    s = storage.get_settings()
    assert s["print"]["color_by_printer"]["inkjet"]["cyan"] == 15
    assert s["print"]["color_by_printer"]["laser"] == {"cyan": 0, "magenta": 0, "yellow": 0, "black": 40}
    assert "color_by_printer" in TestClient(app).get("/api/config/export").json()["print"]


def test_preview_endpoint():
    with TestClient(app) as c:
        r = c.get("/api/printer/color/preview?printer=inkjet&black=50")
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        plain = np.asarray(Image.open(io.BytesIO(c.get("/api/printer/color/preview?black=0").content)))
        dark = np.asarray(Image.open(io.BytesIO(r.content)))
        assert dark.mean() < plain.mean()
        assert c.get("/api/printer/color/preview?card=gibtsnicht").status_code == 404


def _center_pixel(pdf_bytes):
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pix = doc[0].get_pixmap(dpi=30)
    # Mitte der ersten Karte (oben links)
    x, y = int(pix.width * 0.2), int(pix.height * 0.2)
    return pix.pixel(x, y)


def test_pdf_uses_printer_color_and_can_be_disabled():
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        c.post("/api/cards/upload", data={"bleed_mode": "mpc", "project_id": pid, "quantity": "1"},
               files=[("files", ("grau.jpg", _jpg(), "image/jpeg"))])
        c.post("/api/printer/color", json={"printer": "inkjet", "color": {"black": 60}})
        r = c.post(f"/api/projects/{pid}/pdf", json={"printer": "inkjet"}).json()
        assert r["color"] == "K +60 %"
        adjusted = _center_pixel(c.get(r["url"]).content)
        r = c.post(f"/api/projects/{pid}/pdf", json={"printer": "inkjet", "color_adjust": False}).json()
        assert r["color"] == ""
        plain = _center_pixel(c.get(r["url"]).content)
        # Laserdrucker hat eigene (neutrale) Werte
        r = c.post(f"/api/projects/{pid}/pdf", json={"printer": "laser"}).json()
        laser = _center_pixel(c.get(r["url"]).content)
    assert abs(plain[0] - 128) <= 3 and abs(laser[0] - 128) <= 3
    assert adjusted[0] < plain[0] - 20
