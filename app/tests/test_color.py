"""Farbanpassung pro Drucker: Farbprofile, Tiefen/Sättigung, C/M/Y/K, Kontrast, Testblatt."""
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
    assert n == {**color.NEUTRAL, "cyan": color.MAX_PCT, "magenta": color.MIN_PCT, "yellow": 13,
                 "contrast_color": 40, "contrast_black": color.MIN_CONTRAST}
    assert color.describe(n).startswith("C +100 %")
    assert color.normalize({"shadows": 500, "saturation": -500}) == \
        {**color.NEUTRAL, "shadows": 100, "saturation": -100}


def test_color_profiles_per_printer_and_persistent():
    with TestClient(app) as c:
        st = c.get("/api/printer/color?printer=inkjet").json()
        assert st["color_active"] == "original" and [p["id"] for p in st["color_profiles"]] == ["original"]
        # legacy: Werte setzen, wenn "Original" aktiv ist -> neues Profil
        r = c.post("/api/printer/color", json={"printer": "inkjet", "color": {"cyan": 15, "black": 20}}).json()
        assert r["color"]["cyan"] == 15 and r["color_active"] != "original"
        own = r["color_active"]
        c.post("/api/printer/color", json={"printer": "inkjet", "color": {"magenta": -10}, "merge": True})
        assert c.get("/api/printer/color?printer=inkjet").json()["color"] == \
            {**color.NEUTRAL, "cyan": 15, "magenta": -10, "black": 20}
        # zweites Profil anlegen, aktivieren, umbenennen
        holo = c.post("/api/printer/color/profiles", json={"printer": "inkjet", "name": "Holo-Papier",
                                                             "color": {"shadows": 40, "saturation": 30}}).json()
        hid = holo["profile"]["id"]
        assert holo["color_active"] == hid and holo["color"]["shadows"] == 40
        c.put(f"/api/printer/color/profiles/{hid}", json={"name": "Holo glänzend", "color": {"shadows": 50}, "merge": True})
        # Laser hat eigene Profile
        c.post("/api/printer/color/profiles", json={"printer": "laser", "name": "Folie", "color": {"black": 40}})
        assert c.get("/api/printer?printer=laser").json()["color"]["black"] == 40
        names = [p["name"] for p in c.get("/api/printer/color?printer=inkjet").json()["color_profiles"]]
        assert names == ["Original (keine Anpassung)", "Eigene Einstellung", "Holo glänzend"]
        # Profil eines anderen Druckers lässt sich nicht aktivieren
        laser_prof = c.get("/api/printer/color?printer=laser").json()["color_active"]
        assert c.post("/api/printer/color/active", json={"printer": "inkjet", "profile_id": laser_prof}).status_code == 404
        # Original ist nicht änderbar
        assert c.put("/api/printer/color/profiles/original", json={"name": "x"}).status_code == 400
        assert c.post("/api/printer/color", json={"printer": "inkjet", "color": {"rot": 10}}).status_code == 400
        # Umschalten
        assert c.post("/api/printer/color/active", json={"printer": "inkjet", "profile_id": own}).json()["color"]["cyan"] == 15
        c.post("/api/printer/color/active", json={"printer": "inkjet", "profile_id": hid})
    # persistent in settings.json
    s = storage.get_settings()
    assert s["active_color_profile"]["inkjet"] == hid
    assert storage.color_profile("inkjet", s=s)["values"] == {**color.NEUTRAL, "shadows": 50, "saturation": 30}
    assert storage.color_profile("laser", s=s)["values"]["black"] == 40
    export = TestClient(app).get("/api/config/export").json()
    assert len(export["color_profiles"]) == 3 and export["active_color_profile"]["inkjet"] == hid
    # Löschen des aktiven Profils -> zurück auf Original
    with TestClient(app) as c:
        r = c.delete(f"/api/printer/color/profiles/{hid}").json()
        assert r["color_active"] == "original"


def test_old_color_settings_migrate_to_profile():
    import json
    from mtgprint import config
    config.SETTINGS_FILE.write_text(json.dumps({"print": {"color_by_printer": {
        "inkjet": {"cyan": 20, "black": 10}, "laser": {"cyan": 0}}}}))
    s = storage.get_settings()
    assert "color_by_printer" not in s["print"]
    assert s["active_color_profile"] == {"inkjet": "inkjet-standard", "laser": "original"}
    assert storage.color_profile("inkjet", s=s)["values"]["cyan"] == 20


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
        assert r["color"] == "K +60 %" and r["color_profile"] == "Eigene Einstellung"
        # explizit gewähltes Profil (Druckdialog): Original
        r2 = c.post(f"/api/projects/{pid}/pdf", json={"printer": "inkjet", "color_profile_id": "original"}).json()
        assert r2["color"] == "" and abs(_center_pixel(c.get(r2["url"]).content)[0] - 128) <= 3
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
        assert laser["monochrome"] and set(laser["params"]) == {"shadows", "black", "contrast_black"}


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
    adj = {"cyan": 35, "magenta": -40, "yellow": 80, "black": 25, "contrast_color": 60, "contrast_black": -70,
           "shadows": 70, "saturation": 45}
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


def test_shadows_darken_darks_keep_lights():
    v = np.linspace(0, 1, 101)
    for pct in (-50, 30, 100):
        out = color._shadows(v, pct)
        assert out[0] == 0 and out[-1] == 1 and np.all(np.diff(out) > -1e-12)
    out = color._shadows(v, 80)
    assert out[20] < 0.2 * 0.5           # dunkles Grau deutlich dunkler
    assert out[90] > 0.9 - 0.01          # Helles praktisch unverändert
    assert np.all(out <= v + 1e-12)


def test_saturation_keeps_gray_and_luma():
    gray = np.array([[0.4, 0.4, 0.4]])
    assert np.allclose(color.apply_array(gray, {"saturation": 80}), gray)
    beige = np.array([[0.9, 0.85, 0.75]])
    out = color.apply_array(beige, {"saturation": 60})[0]
    luma = lambda c: c[0] * 0.299 + c[1] * 0.587 + c[2] * 0.114
    assert abs(luma(out) - luma(beige[0])) < 1e-9          # nicht dunkler
    assert (out.max() - out.min()) > (beige.max() - beige.min())  # kräftiger


def test_a6_only_for_test_sheet_not_layout():
    with TestClient(app) as c:
        assert "A6" not in c.get("/api/info").json()["papers"]
        pid = c.get("/api/projects").json()[0]["id"]
        lay = c.put(f"/api/projects/{pid}", json={"layout": {"paper": "A6"}}).json()["layout"]
        assert lay["paper"] != "A6"


def test_color_test_sheet_pdf_and_variants():
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        cid = c.post("/api/cards/upload", data={"bleed_mode": "mpc", "project_id": pid},
                     files=[("files", ("g.jpg", _jpg(rgb=(110, 110, 110)), "image/jpeg"))]).json()["added"][0]
        base = c.post("/api/printer/color/profiles", json={"printer": "inkjet", "name": "Basis",
                                                             "color": {"contrast_black": 10}}).json()["profile"]
        r = c.post("/api/printer/color/test", json={
            "printer": "inkjet", "card": cid, "crop": "text", "base_profile_id": base["id"], "title": "Runde 1",
            "rows": {"param": "shadows", "center": 40, "step": 40},
            "cols": {"param": "saturation", "center": 80, "step": 30}})
        assert r.status_code == 200, r.text
        v = r.json()["variants"]
        assert list(v) == ["A1", "A2", "A3", "B1", "B2", "B3", "C1", "C2", "C3"]
        assert v["A1"]["shadows"] == 0 and v["C3"]["shadows"] == 80
        assert [v[f"B{i}"]["saturation"] for i in (1, 2, 3)] == [50, 80, 100]   # auf Bereich begrenzt
        assert all(x["contrast_black"] == 10 for x in v.values())               # Basisprofil bleibt drin
        pdf = c.get(r.json()["url"]).content
        doc = fitz.open(stream=pdf, filetype="pdf")
        assert len(doc) == 1
        assert abs(doc[0].rect.width / 72 * 25.4 - 105) < 0.1 and abs(doc[0].rect.height / 72 * 25.4 - 148) < 0.1
        text = doc[0].get_text()
        assert "Runde 1" in text and "C3" in text and "Basis" in text
        # Mit stärkeren Tiefen wird die (graue) Karte im Druck dunkler: A1 vs. C1
        pix = doc[0].get_pixmap(dpi=60)
        def px(col, row):  # Mitte der Zelle
            return pix.pixel(int(pix.width * (0.22 + col * 0.29)), int(pix.height * (0.40 + row * 0.20)))[0]
        assert px(0, 2) < px(0, 0) - 15
        # gespeichert zum Übernehmen
        st = c.get("/api/printer/color?printer=inkjet").json()["color_test"]
        assert st["title"] == "Runde 1" and st["variants"]["B2"] == v["B2"]
        # ohne Karte: Farbtafel; ungültige Achsen sauber abgelehnt
        assert c.post("/api/printer/color/test", json={"printer": "inkjet"}).status_code == 200
        bad = c.post("/api/printer/color/test", json={"rows": {"param": "saturation"}, "cols": {"param": "saturation"}})
        assert bad.status_code == 400
        # Drucken ohne konfigurierten Drucker -> klare Meldung
        r = c.post("/api/printer/color/test", json={"printer": "inkjet", "action": "print"})
        assert r.status_code == 503 and "nicht konfiguriert" in r.json()["detail"]
