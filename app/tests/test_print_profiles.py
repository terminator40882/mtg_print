"""Druckprofile: Drucker + Abstand + Papier + Kalibrierung + Bildqualität."""
import json

from fastapi.testclient import TestClient

from mtgprint import config, storage
from mtgprint.main import app


def test_migration_creates_profile_from_old_settings():
    config.SETTINGS_FILE.write_text(json.dumps({
        "mode": "foil", "spacing": "narrow",
        "profiles": [{"id": "default", "name": "Standard"},
                     {"id": "las1", "name": "Laser A4", "printer": "laser"}],
        "active_profile": {"inkjet": "default", "laser": "las1"},
    }))
    s = storage.get_settings()
    assert len(s["print_profiles"]) == 1
    p = s["print_profiles"][0]
    assert (p["mode"], p["spacing"], p["paper"], p["calibration"], p["quality"]) == ("foil", "narrow", "a4", "las1", "high")
    assert p["name"] == "Laserdrucker · Die Cutter · A4"
    assert s["active_print_profile"] == p["id"] and storage.get_settings()["active_print_profile"] == p["id"]


def test_profile_controls_mode_spacing_paper_quality_calibration():
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        las = c.post("/api/calibration/profiles", json={"name": "Laser", "printer": "laser", "activate": False}).json()
        s = c.post("/api/print-profiles", json={"name": "Folie Die Cutter"}).json()
        pp = s["active_print_profile"]
        assert len(s["print_profiles"]) == 2
        s = c.put(f"/api/print-profiles/{pp}", json={"mode": "foil", "spacing": "narrow", "paper": "13x18",
                                                    "quality": "standard", "calibration": las["id"]}).json()
        assert s["mode"] == "foil" and s["spacing"] == "narrow" and s["active_profile"]["laser"] == las["id"]
        p = c.get(f"/api/projects/{pid}").json()
        assert p["layout"]["paper"] == "13x18" and p["layout"]["rotate_cards"] and p["layout"]["quality"] == "standard"
        assert len(p["pages"][0]) == 2
        assert c.get("/api/calibration").json()["active"] == las["id"]
        # Kalibrierprofil des anderen Druckers wird abgewiesen
        r = c.put(f"/api/print-profiles/{pp}", json={"calibration": "nope"})
        assert r.status_code == 404
        ink = c.post("/api/calibration/profiles", json={"name": "Glossy", "printer": "inkjet", "activate": False}).json()
        assert c.put(f"/api/print-profiles/{pp}", json={"calibration": ink["id"]}).status_code == 400
        # zurück zum ersten Profil: Inkjet, A4, 9 Slots
        first = next(x["id"] for x in s["print_profiles"] if x["id"] != pp)
        s = c.post("/api/print-profiles/active", json={"id": first}).json()
        assert s["mode"] == "normal" and len(c.get(f"/api/projects/{pid}").json()["pages"][0]) == 9
        # Kalibrierung im Kalibrier-Workflow aktivieren -> landet im aktiven Druckprofil
        c.post("/api/calibration/active", json={"id": ink["id"], "printer": "inkjet"})
        s = c.get("/api/settings").json()
        assert next(x for x in s["print_profiles"] if x["id"] == first)["calibration"] == ink["id"]
        # Kalibrierprofil löschen -> Druckprofil unkalibriert
        c.delete(f"/api/calibration/profiles/{ink['id']}")
        s = c.get("/api/settings").json()
        assert next(x for x in s["print_profiles"] if x["id"] == first)["calibration"] == "default"
        # löschen; das letzte bleibt
        assert c.delete(f"/api/print-profiles/{pp}").status_code == 200
        assert c.delete(f"/api/print-profiles/{first}").status_code == 400


def test_mode_switch_changes_profile_printer_and_pdf_paper():
    import fitz
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        pp = c.get("/api/settings").json()["active_print_profile"]
        c.put(f"/api/print-profiles/{pp}", json={"paper": "13x18-borderless", "mode": "foil"})
        assert c.get("/api/calibration").json()["printer"] == "laser"
        r = c.post(f"/api/projects/{pid}/pdf", json={"include_empty": True}).json()   # Projekt ohne Karten
        doc = fitz.open(stream=c.get(r["url"]).content, filetype="pdf")
        w, h = doc[0].rect.width / 72 * 25.4, doc[0].rect.height / 72 * 25.4
        assert abs(w - 127.0) < 0.5 and abs(h - 177.8) < 0.5
        assert c.get("/api/info").json()["spacing_modes"]["narrow"] == "Die Cutter"


def test_profile_layout_values_migrate_and_apply():
    # bisheriges Projekt-Layout (keine Schnittmarken, 2 mm Außen-Bleed) wird ins Druckprofil übernommen
    proj = storage.create_project("Alt", {"cut_marks": False, "outer_bleed": 2.0, "card_w": 63.5})
    s = storage.get_settings()
    s["last_project"] = proj["id"]
    for p in s["print_profiles"]:
        p.pop("layout")
    config.SETTINGS_FILE.write_text(json.dumps(s))
    lay = storage.active_print_profile()["layout"]
    assert set(lay) == set(storage.PROFILE_LAYOUT_KEYS)
    assert lay["cut_marks"] is False and lay["outer_bleed"] == 2.0 and lay["card_w"] == 63.5
    with TestClient(app) as c:
        pp = c.get("/api/settings").json()["active_print_profile"]
        assert c.put(f"/api/print-profiles/{pp}", json={"layout": {"paper": "A5"}}).status_code == 400
        s = c.put(f"/api/print-profiles/{pp}", json={"layout": {"cut_marks": True, "outer_bleed": 99,
                                                                "page_label": False}}).json()
        lay = s["print_profiles"][0]["layout"]
        assert lay["cut_marks"] and lay["outer_bleed"] == 10.0 and not lay["page_label"] and lay["card_w"] == 63.5
        # gilt für jedes Projekt, unabhängig vom gespeicherten Projekt-Layout
        other = c.post("/api/projects", json={"name": "Neu"}).json()
        for p in (c.get(f"/api/projects/{proj['id']}").json(), other):
            assert p["layout"]["cut_marks"] and p["layout"]["outer_bleed"] == 10.0 and p["layout"]["card_w"] == 63.5
        # neues Druckprofil kopiert die Werte (unabhängig vom Original)
        s = c.post("/api/print-profiles", json={"name": "B"}).json()
        new = s["active_print_profile"]
        c.put(f"/api/print-profiles/{new}", json={"layout": {"cut_marks": False}})
        s = c.get("/api/settings").json()
        assert [p["layout"]["cut_marks"] for p in s["print_profiles"]] == [True, False]
        assert c.get(f"/api/projects/{other['id']}").json()["layout"]["cut_marks"] is False


def test_print_options_belong_to_profile():
    config.SETTINGS_FILE.write_text(json.dumps({
        "mode": "normal", "print": {"options_by_printer": {"inkjet": {"MediaType": "PhotographicGlossy"}, "laser": {}}},
    }))
    s = storage.get_settings()
    assert s["print_profiles"][0]["options"] == {"MediaType": "PhotographicGlossy"}   # Migration
    with TestClient(app) as c:
        pp = s["active_print_profile"]
        assert c.get("/api/printer").json()["saved"] == {"MediaType": "PhotographicGlossy"}
        s = c.put(f"/api/print-profiles/{pp}", json={"options": {"cupsPrintQuality": "High", "InputSlot": 3}}).json()
        assert s["print_profiles"][0]["options"] == {"cupsPrintQuality": "High", "InputSlot": "3"}
        assert c.put(f"/api/print-profiles/{pp}", json={"options": "x"}).status_code == 400
        # zweites Profil hat eigene Optionen (Kopie), unabhängig änderbar
        new = c.post("/api/print-profiles", json={"name": "B"}).json()["active_print_profile"]
        c.post("/api/printer/options", json={"printer": "inkjet", "options": {"MediaType": "Stationery"}})
        s = c.get("/api/settings").json()
        assert {p["id"]: p["options"] for p in s["print_profiles"]} == {
            pp: {"cupsPrintQuality": "High", "InputSlot": "3"}, new: {"MediaType": "Stationery"}}
        assert c.get("/api/printer?printer=inkjet").json()["saved"] == {"MediaType": "Stationery"}
        # Druckerwechsel leert die Optionen; Optionen eines fremden Druckers -> Rückfall je Drucker
        s = c.put(f"/api/print-profiles/{new}", json={"mode": "foil"}).json()
        assert next(p for p in s["print_profiles"] if p["id"] == new)["options"] == {}
        c.post("/api/printer/options", json={"printer": "inkjet", "options": {"MediaType": "X"}})
        s = c.get("/api/settings").json()
        assert s["print"]["options_by_printer"]["inkjet"] == {"MediaType": "X"}
        assert next(p for p in s["print_profiles"] if p["id"] == pp)["options"]["cupsPrintQuality"] == "High"
