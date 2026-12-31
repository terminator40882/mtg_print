"""Druckmodus (Inkjet / Laser), globaler Kartenabstand, Konfig-Export, Migration."""
import io
import json

import pytest

from fastapi.testclient import TestClient
from PIL import Image

from mtgprint import config, storage
from mtgprint.main import app


def _png(color=(200, 0, 0)):
    buf = io.BytesIO()
    Image.new("RGB", (822, 1122), color).save(buf, "PNG")
    return buf.getvalue()


def test_migrates_single_printer_settings():
    config.SETTINGS_FILE.write_text(json.dumps({
        "print": {"options": {"MediaType": "PhotographicGlossy"}, "use_calibration": True},
        "profiles": [{"id": "default", "name": "Standard"},
                     {"id": "abc12345", "name": "Glossy II", "offset_x": 0.4, "offset_y": 0.0,
                      "scale_x": 1.0, "scale_y": 1.0}],
        "active_profile": "abc12345",
    }))
    s = storage.get_settings()
    assert s["print"]["options_by_printer"]["inkjet"] == {"MediaType": "PhotographicGlossy"}
    assert s["print"]["options_by_printer"]["laser"] == {}
    assert "options" not in s["print"]
    assert s["active_profile"] == {"inkjet": "abc12345", "laser": "default"}
    assert next(p for p in s["profiles"] if p["id"] == "abc12345")["printer"] == "inkjet"
    assert s["mode"] == "normal" and s["spacing"] == "seamless"


def test_migrates_old_spacing_presets():
    config.SETTINGS_FILE.write_text(json.dumps({"spacing": {"active": "b", "presets": {"b": {"gap": 3}}}}))
    assert storage.get_settings()["spacing"] == "max"
    config.SETTINGS_FILE.write_text(json.dumps({"spacing": {"active": "a"}}))
    assert storage.get_settings()["spacing"] == "seamless"


def test_defaults_file_merged(tmp_path, monkeypatch):
    f = tmp_path / "defaults.json"
    f.write_text(json.dumps({"mode": "foil", "spacing": "max", "upload_defaults": {"bleed_mode": "none"},
                             "last_project": "xyz", "_meta": {"x": 1}}))
    monkeypatch.setattr(storage, "DEFAULTS_FILE", f)
    d = storage.load_defaults()
    assert d["mode"] == "foil" and d["spacing"] == "max"
    assert d["upload_defaults"]["bleed_mode"] == "none" and d["upload_defaults"]["fill_corners"] is True
    assert d["last_project"] is None and "_meta" not in d
    monkeypatch.setattr(storage, "DEFAULT_SETTINGS", d)
    s = storage.get_settings()  # keine settings.json -> Defaults gelten
    assert s["mode"] == "foil" and storage.spacing_mode(s) == "max"
    assert storage.mode_printer(s) == "laser"


def test_spacing_toggle_changes_geometry_and_pdf():
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        files = [("files", (f"K{i}.png", _png((i * 20, 0, 0)), "image/png")) for i in range(9)]
        c.post("/api/cards/upload", data={"project_id": pid, "quantity": "1"}, files=files)
        p = c.get(f"/api/projects/{pid}").json()
        assert p["geometry"]["num_cuts"] == 8 and p["layout"]["gap"] == 0
        assert p["max_gap"] == {"x": 7.0, "y": 11.0}
        s = c.patch("/api/settings", json={"spacing": "max"}).json()
        assert s["spacing"] == "max"
        p = c.get(f"/api/projects/{pid}").json()
        g = p["geometry"]
        assert p["layout"]["spread"] and g["num_cuts"] == 12
        assert (g["gap_x"], g["gap_y"]) == (7.0, 11.0)
        assert g["slots"][0]["x"] == pytest.approx(3.5) and g["slots"][0]["y"] == pytest.approx(5.5)
        assert len(p["pages"]) == 1 and sum(1 for x in p["pages"][0] if x) == 9
        r = c.post(f"/api/projects/{pid}/pdf", json={})
        assert r.status_code == 200 and r.json()["cards"] == 9
        # ungültige Werte werden ignoriert
        s = c.patch("/api/settings", json={"spacing": "x"}).json()
        assert s["spacing"] == "max"
        s = c.patch("/api/settings", json={"spacing": "seamless", "mode": "nope"}).json()
        assert s["mode"] == "normal"
        assert c.get(f"/api/projects/{pid}").json()["geometry"]["num_cuts"] == 8


def test_narrow_spacing_pdf_without_dashed_lines():
    import pymupdf

    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        files = [("files", (f"K{i}.png", _png((i * 20, 0, 0)), "image/png")) for i in range(9)]
        c.post("/api/cards/upload", data={"project_id": pid, "quantity": "1"}, files=files)
        assert c.patch("/api/settings", json={"spacing": "narrow"}).json()["spacing"] == "narrow"
        p = c.get(f"/api/projects/{pid}").json()
        g = p["geometry"]
        assert (g["cols"], g["rows"], g["gap_x"], g["gap_y"]) == (3, 3, 2.4, 9.6)
        assert [sum(1 for x in pg if x) for pg in p["pages"]] == [9]
        r = c.post(f"/api/projects/{pid}/pdf", json={})
        assert r.status_code == 200 and r.json()["cards"] == 9
        doc = pymupdf.open(stream=c.get(r.json()["url"]).content, filetype="pdf")
        assert doc.page_count == 1
        assert not [d for d in doc[0].get_drawings() if d.get("dashes") and d["dashes"] != "[] 0"]


def test_old_guides_spacing_setting_migrates_to_narrow():
    config.SETTINGS_FILE.write_text(json.dumps({"spacing": "guides"}))
    assert storage.get_settings()["spacing"] == "narrow"


def test_calibration_profiles_per_printer():
    with TestClient(app) as c:
        inkjet = c.post("/api/calibration/profiles", json={"name": "Glossy II", "printer": "inkjet"}).json()
        laser = c.post("/api/calibration/profiles", json={"name": "Laser A4", "printer": "laser"}).json()
        assert laser["printer"] == "laser"
        cal = c.get("/api/calibration?printer=laser").json()
        assert {p["id"] for p in cal["profiles"]} == {"default", laser["id"]}
        assert cal["active"] == laser["id"]
        cal = c.get("/api/calibration?printer=inkjet").json()
        assert {p["id"] for p in cal["profiles"]} == {"default", inkjet["id"]}
        assert cal["active"] == inkjet["id"]
        # Laser-Profil kann nicht für den Inkjet aktiviert werden
        r = c.post("/api/calibration/active", json={"id": laser["id"], "printer": "inkjet"})
        assert r.status_code == 400
        # Ohne Angabe gilt der Drucker des gespeicherten Modus
        c.patch("/api/settings", json={"mode": "foil"})
        assert c.get("/api/calibration").json()["printer"] == "laser"
        c.delete(f"/api/calibration/profiles/{laser['id']}")
        assert c.get("/api/calibration").json()["active"] == "default"


def test_foil_print_without_laser_is_clean_error(monkeypatch):
    monkeypatch.setitem(config.PRINTERS["laser"], "ip", "")
    monkeypatch.setitem(config.PRINTERS["laser"], "uri", "")
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        c.post("/api/cards/upload", data={"project_id": pid, "quantity": "1"},
               files=[("files", ("a.png", _png(), "image/png"))])
        r = c.post(f"/api/projects/{pid}/print", json={"printer": "laser"})
        assert r.status_code == 503 and "Laserdrucker" in r.json()["detail"]
        st = c.get("/api/printer?printer=laser").json()
        assert st["printer"] == "laser" and st["label"] == "Laserdrucker" and not st["configured"]


def test_config_export():
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        c.get(f"/api/projects/{pid}")  # setzt last_project
        c.patch("/api/settings", json={"mode": "foil", "ui": {"zoom": 1.4}})
        c.post("/api/printer/options", json={"printer": "laser", "options": {"ColorModel": "Gray"}})
        e = c.get("/api/config/export").json()
        assert e["mode"] == "foil" and e["ui"] == {"zoom": 1.4}
        # Druckoptionen gehören zum aktiven Druckprofil (dessen Drucker jetzt der Laser ist)
        act = next(p for p in e["print_profiles"] if p["id"] == e["active_print_profile"])
        assert act["options"] == {"ColorModel": "Gray"}
        assert "spacing" in e and "profiles" in e and "default_layout" in e
        assert "last_project" not in e and "laser" in e["_meta"]["printers"]
        info = c.get("/api/info").json()
        assert info["modes"] == {"normal": "inkjet", "foil": "laser"}
        assert info["printers"]["laser"]["label"] == "Laserdrucker"


def _bordered_png(w, h):
    """Bild ohne Padding: 1-px-grüner Rand außen, sonst blau – zum Nachmessen im PDF."""
    from PIL import ImageDraw
    im = Image.new("RGB", (w, h), (0, 0, 255))
    ImageDraw.Draw(im).rectangle([0, 0, w - 1, h - 1], outline=(0, 200, 0), width=3)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _green_extent_mm(pdf_bytes, slot):
    import fitz
    import numpy as np
    pix = fitz.open(stream=pdf_bytes, filetype="pdf")[0].get_pixmap(dpi=254)  # 10 px/mm
    a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[..., :3].astype(int)
    row = a[int((slot["y"] + 44) * 10)]
    blue = np.where((row[:, 2] > 150) & (row[:, 0] < 80) & (row[:, 1] < 80))[0]
    blue = blue[blue < (slot["x"] + 70) * 10]
    return blue[0] / 10 - slot["x"], blue[-1] / 10 - slot["x"]


def test_no_padding_image_not_cropped_and_reupload_updates_mode():
    data = _bordered_png(745, 1040)
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        # Upload mit Standard "MPC-Fill": wird als "ohne Padding" erkannt, nicht beschnitten
        r = c.post("/api/cards/upload", data={"bleed_mode": "mpc", "project_id": pid, "quantity": "1"},
                   files=[("files", ("scry.png", data, "image/png"))]).json()
        cid = r["added"][0]
        card = next(x for x in c.get("/api/cards").json() if x["id"] == cid)
        assert card["synthetic_bleed"] and card["bleed_mode"] == "mpc"
        p = c.get(f"/api/projects/{pid}").json()
        pdf = c.get(c.post(f"/api/projects/{pid}/pdf", json={}).json()["url"]).content
        left, right = _green_extent_mm(pdf, p["geometry"]["slots"][0])
        assert left == pytest.approx(0.3, abs=0.25) and right == pytest.approx(62.7, abs=0.25)
        # Erneuter Upload mit "Kein Padding" übernimmt die Einstellung
        r = c.post("/api/cards/upload", data={"bleed_mode": "none"},
                   files=[("files", ("scry.png", data, "image/png"))]).json()
        assert r["existing"] == [cid] and r["updated"] == [cid]
        card = next(x for x in c.get("/api/cards").json() if x["id"] == cid)
        assert card["bleed_mode"] == "none"
        # nochmal gleich -> nichts zu aktualisieren
        r = c.post("/api/cards/upload", data={"bleed_mode": "none"},
                   files=[("files", ("scry.png", data, "image/png"))]).json()
        assert r["updated"] == []


def test_upload_default_bleed_is_auto_and_old_mpc_default_migrates():
    from mtgprint import config
    assert storage.get_settings()["upload_defaults"]["bleed_mode"] == "auto"
    # alte settings.json: "mpc" war der frühere Standard -> einmalig "Automatisch"
    config.SETTINGS_FILE.write_text(json.dumps({"upload_defaults": {"bleed_mode": "mpc", "fill_corners": False}}))
    ud = storage.get_settings()["upload_defaults"]
    assert ud["bleed_mode"] == "auto" and ud["fill_corners"] is False and ud["v"] == 2
    # eine danach bewusst gewählte Einstellung bleibt
    storage.update_settings({"upload_defaults": {"bleed_mode": "mpc"}})
    assert storage.get_settings()["upload_defaults"]["bleed_mode"] == "mpc"
    # andere alte Werte bleiben unverändert
    config.SETTINGS_FILE.write_text(json.dumps({"upload_defaults": {"bleed_mode": "none"}}))
    assert storage.get_settings()["upload_defaults"]["bleed_mode"] == "none"
