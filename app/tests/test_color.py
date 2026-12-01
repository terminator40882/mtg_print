"""Farbanpassung pro Drucker (C/M/Y/K verstärken)."""
import io
import json
import shutil
import subprocess
from pathlib import Path

import fitz  # pymupdf
import numpy as np
from fastapi.testclient import TestClient
import pytest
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
    n = color.normalize({"cyan": 500, "magenta": -99, "yellow": "12.6", "black": "x", "red": 5,
                         "contrast_black": -300, "contrast_color": 40})
    assert n == {"cyan": color.MAX_PCT, "magenta": color.MIN_PCT, "yellow": 13, "black": 0,
                 "contrast_color": 40, "contrast_black": color.MIN_CONTRAST}
    assert color.describe(n).startswith("C +100 %")


def test_color_saved_per_printer_and_persistent():
    with TestClient(app) as c:
        r = c.post("/api/printer/color", json={"printer": "inkjet", "color": {"cyan": 15, "black": 20}})
        assert r.status_code == 200 and r.json()["color"]["cyan"] == 15
        c.post("/api/printer/color", json={"printer": "laser", "color": {"black": 40}})
        # merge: nur einen Bestandteil ändern
        c.post("/api/printer/color", json={"printer": "inkjet", "color": {"magenta": -10}, "merge": True})
        assert c.get("/api/printer/color?printer=inkjet").json()["color"] == \
            {"cyan": 15, "magenta": -10, "yellow": 0, "black": 20, "contrast_color": 0, "contrast_black": 0}
        assert c.get("/api/printer/color?printer=laser").json()["color"]["black"] == 40
        assert c.get("/api/printer?printer=laser").json()["color"]["black"] == 40
        bad = c.post("/api/printer/color", json={"printer": "inkjet", "color": {"rot": 10}})
        assert bad.status_code == 400
    # aus der settings.json gelesen (persistent)
    s = storage.get_settings()
    assert s["print"]["color_by_printer"]["inkjet"]["cyan"] == 15
    assert s["print"]["color_by_printer"]["laser"] == {**color.NEUTRAL, "black": 40}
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


def test_contrast_s_curve():
    v = np.linspace(0, 1, 101)
    for pct in (-100, -40, 30, 100):
        out = color._contrast(v, pct)
        assert out[0] == 0 and out[-1] == 1 and abs(out[50] - 0.5) < 1e-12
        assert np.all(np.diff(out) >= 0)   # monoton: keine Tonwertumkehr
    light_gray, dark_gray = np.array([[0.7] * 3]), np.array([[0.3] * 3])
    adj = {"contrast_black": 60}
    assert color.apply_array(light_gray, adj)[0, 0] > 0.7     # Helles heller
    assert color.apply_array(dark_gray, adj)[0, 0] < 0.3      # Dunkles dunkler
    # Kontrast Farbe lässt Grau unberührt, Kontrast Schwarz reine Farben
    assert np.allclose(color.apply_array(dark_gray, {"contrast_color": 80}), dark_gray)
    red = np.array([[1.0, 0.2, 0.2]])
    assert np.allclose(color.apply_array(red, {"contrast_black": 80}), red)
    assert color.apply_array(red, {"contrast_color": 80})[0, 1] < 0.2


def test_params_endpoint_mono_only_black():
    with TestClient(app) as c:
        ink = c.get("/api/printer/color?printer=inkjet").json()["params"]
        assert set(ink) == set(color.PARAMS) and ink["contrast_black"]["min"] == color.MIN_CONTRAST
        laser = c.get("/api/printer/color?printer=laser").json()
        assert laser["monochrome"] and set(laser["params"]) == {"black", "contrast_black"}


def test_source_is_unadjusted_and_preview_matches_math():
    with TestClient(app) as c:
        c.post("/api/printer/color", json={"printer": "inkjet", "color": {"black": 50}})
        src = c.get("/api/printer/color/source?width=300")
        assert src.status_code == 200
        im = Image.open(io.BytesIO(src.content))
        assert im.width == 300
        assert src.headers["content-type"] == "image/png"   # verlustfrei
        assert np.array_equal(np.asarray(im), np.asarray(color.test_chart(300, 210)))
        prev = c.get("/api/printer/color/preview?printer=inkjet&width=300&contrast_black=50")
        assert prev.status_code == 200
        pid = c.get("/api/projects").json()[0]["id"]
        cid = c.post("/api/cards/upload", data={"bleed_mode": "mpc", "project_id": pid},
                     files=[("files", ("g.jpg", _jpg(), "image/jpeg"))]).json()["added"][0]
        card = Image.open(io.BytesIO(c.get(f"/api/printer/color/source?card={cid}&width=400").content))
        assert card.width <= 400 and abs(card.height / card.width - 1122 / 822) < 0.01


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js nicht installiert")
def test_browser_preview_formula_matches_print():
    """static/color.js (Live-Vorschau) muss pixelgenau dasselbe liefern wie der Druck."""
    js_file = Path(color.__file__).parent / "static" / "color.js"
    rng = np.random.default_rng(3)
    a = rng.integers(0, 256, (60, 80, 3), dtype=np.uint8)
    adj = {"cyan": 35, "magenta": -40, "yellow": 80, "black": 25, "contrast_color": 60, "contrast_black": -70}
    expected = np.asarray(color.apply(Image.fromarray(a), adj))
    script = """
    const C = require(process.argv[1]);
    const d = JSON.parse(require('fs').readFileSync(0));
    const src = new Uint8Array(d.px.length / 3 * 4);
    for (let i = 0, j = 0; i < d.px.length; i += 3, j += 4) { src[j] = d.px[i]; src[j + 1] = d.px[i + 1]; src[j + 2] = d.px[i + 2]; }
    const dst = new Uint8ClampedArray(src.length);
    C.applyImageData(src, dst, d.adj, false);
    const out = []; for (let j = 0; j < dst.length; j += 4) out.push(dst[j], dst[j + 1], dst[j + 2]);
    process.stdout.write(JSON.stringify(out));
    """
    r = subprocess.run(["node", "-e", script, str(js_file)], input=json.dumps({"px": a.ravel().tolist(), "adj": adj}),
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    got = np.array(json.loads(r.stdout), dtype=np.uint8).reshape(a.shape)
    assert np.array_equal(got, expected)
