"""Symbol-Profile: kleines Schwarz-Weiß-Symbol dort, wo das Wasserzeichen geschwärzt wurde."""
import io

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from mtgprint import imaging, symbols
from test_watermark import COLLECTOR, FRAME_BOTTOM, H, W, B, WATERMARK, _card, _save

GOBLIN = symbols.get_profile({"profile": "goblin"})


def _px(box, size):
    w, h = size
    return box[0] * w, box[1] * h, box[2] * w, box[3] * h


def test_profiles():
    assert symbols.get_profile(None) is None
    assert symbols.get_profile({"profile": "none"}) is None
    assert symbols.get_profile({"profile": "gibtsnicht"}) is None
    assert GOBLIN["shape"] == "goblin" and GOBLIN["height_mm"] == symbols.DEFAULT_HEIGHT_MM
    assert symbols.get_profile({"profile": "goblin", "height_mm": 99})["height_mm"] == symbols.SIZE_RANGE_MM[1]
    # alle Profile haben dieselbe Standardhöhe (fester Platz)
    assert {symbols.get_profile({"profile": k})["height_mm"] for k, v in symbols.PROFILES.items() if v.get("shape")} == {1.8}


@pytest.mark.parametrize("height", [12, 28, 120])
def test_mask_is_black_and_white_and_recognisable(height):
    m = np.asarray(symbols.render_mask("goblin", height))
    assert m.shape[0] == height and m.shape[1] > 1.5 * height     # breit wegen der großen Ohren
    assert m.max() == 255 and m.min() == 0
    # Ohren: an den äußeren Rändern oben ist Symbol, unten in den Ecken nicht
    assert m[: height // 3, : m.shape[1] // 8].max() > 128
    assert m[-height // 4:, : m.shape[1] // 8].max() < 64


@pytest.mark.parametrize("pid", [k for k, v in symbols.PROFILES.items() if v.get("shape")])
def test_every_profile_renders_and_is_placed(tmp_path, pid):
    prof = symbols.get_profile({"profile": pid})
    assert prof["shape"] in symbols.SHAPES and prof["name"] and prof["description"]
    for h in (14, 28):   # ≈ 2,4 mm bei 150 / 300 DPI
        m = np.asarray(symbols.render_mask(prof["shape"], h))
        assert m.shape[0] == h and m.max() > 200 and m.min() == 0
        assert 0.2 < (m > 128).mean() < 0.8          # weder leer noch ein Klotz
    assert Image.open(io.BytesIO(symbols.preview_png(pid))).size[0] > 30
    p = _save(_card(), tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc"}, symbol=prof)
    x0, y0, x1, y1 = _px(out.symbol, out.image.size)
    assert y0 > FRAME_BOTTOM and y1 < H - B and x0 > COLLECTOR[2]


def test_symbol_replaces_watermark(tmp_path):
    p = _save(_card(), tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc"}, symbol=GOBLIN)
    assert out.watermark and out.symbol
    x0, y0, x1, y1 = _px(out.symbol, out.image.size)
    assert y0 > FRAME_BOTTOM and y1 < H - B                    # im Rand, auf der Karte
    assert x0 > COLLECTOR[2] and x1 <= WATERMARK[2] + 15        # rechts, wo das Wasserzeichen war
    px_mm = (W - 2 * B) / 63
    assert abs((y1 - y0) / px_mm - GOBLIN["height_mm"]) < 0.05
    sym = np.asarray(out.image.convert("L"))[int(y0):int(y1) + 1, int(x0):int(x1) + 1]
    assert sym.max() >= GOBLIN["gray"] - 5 and (sym < 20).mean() > 0.2    # weiß auf Schwarz
    assert np.asarray(out.image.convert("L"))[COLLECTOR[1]:COLLECTOR[3], COLLECTOR[0]:COLLECTOR[2]].max() > 200


def _mm_box(out):
    """Symbol-Box in mm ab rechter / unterer Schnittkante: (rechts, unten, Breite, Höhe)."""
    w, h = out.image.size
    x0, y0, x1, y1 = _px(out.symbol, out.image.size)
    mm = w * (1 - 2 * out.fx) / 63
    return ((w - w * out.fx - x1) / mm, (h - h * out.fy - y1) / mm, (x1 - x0) / mm, (y1 - y0) / mm)


def test_symbol_on_every_card_at_the_same_place(tmp_path):
    """Fester Platz: mit und ohne Wasserzeichen, gleiche Position und Größe."""
    a = imaging.prepare(_save(_card(), tmp_path / "a.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    b = imaging.prepare(_save(_card(watermark=False), tmp_path / "b.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    assert a.symbol and b.symbol and a.symbol == b.symbol
    r, btm, w, h = _mm_box(a)
    assert abs(r - symbols.SLOT_RIGHT_MM) < 0.1 and abs(btm - symbols.SLOT_BOTTOM_MM) < 0.1
    assert abs(h - symbols.DEFAULT_HEIGHT_MM) < 0.1


def test_text_on_the_slot_is_never_painted_over(tmp_path):
    """Steht (nicht geschwärzte) Schrift auf dem Platz, entfällt das Symbol."""
    im = _card(watermark=False)
    ImageDraw.Draw(im).rectangle((700, 1060, 745, 1070), fill=(220, 220, 220))
    out = imaging.prepare(_save(im, tmp_path / "c.png"), {"bleed_mode": "mpc", "watermark": "off"}, symbol=GOBLIN)
    assert out.symbol is None and np.asarray(out.image.convert("L"))[1062:1068, 705:740].min() > 200


@pytest.mark.parametrize("kw", [{"border": (255, 255, 255)}, {"border": (40, 60, 120)}, {"art_to_edge": True}])
def test_no_symbol_without_black_border(tmp_path, kw):
    out = imaging.prepare(_save(_card(watermark=False, **kw), tmp_path / "c.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    assert out.symbol is None


def test_no_symbol_without_profile(tmp_path):
    assert imaging.prepare(_save(_card(), tmp_path / "d.png"), {"bleed_mode": "mpc"}).symbol is None


def test_symbol_never_touches_power_toughness_box(tmp_path):
    for bottom, expect in ((1040, True), (1070, False)):   # Box endet 3,9 mm bzw. 1,3 mm über der Kante
        im = _card()
        pt = (640, 990, 760, bottom)
        ImageDraw.Draw(im).rectangle(pt, fill=(220, 210, 190))
        out = imaging.prepare(_save(im, tmp_path / f"c{bottom}.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
        assert bool(out.symbol) is expect
        assert np.asarray(out.image)[pt[1] + 5:pt[3] - 2, pt[0] + 2:pt[2] - 2].min() > 150  # Box unverändert


def test_rotated_180_gets_symbol_at_same_place(tmp_path):
    p = _save(_card(), tmp_path / "c.png")
    ref = imaging.prepare(p, {"bleed_mode": "mpc"}, symbol=GOBLIN)
    out = imaging.prepare(p, {"bleed_mode": "mpc", "rotation": 180}, symbol=GOBLIN)
    back = np.asarray(out.image.transpose(Image.Transpose.ROTATE_180).convert("L")).astype(int)
    assert np.abs(back - np.asarray(ref.image.convert("L")).astype(int)).max() < 40


@pytest.mark.parametrize("rotation", [90, 270])
def test_rotated_90_symbol_turns_with_card(tmp_path, rotation):
    """Bei 90°/270° dreht das Symbol mit (Ohren liegen dann senkrecht)."""
    p = _save(_card(), tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc", "rotation": rotation}, symbol=GOBLIN)
    x0, y0, x1, y1 = _px(out.symbol, out.image.size)
    assert (y1 - y0) > 1.5 * (x1 - x0)
    sym = np.asarray(out.image.convert("L"))[round(y0):round(y1), round(x0):round(x1)]
    m = np.asarray(symbols.render_mask("goblin", sym.shape[1]).transpose(
        Image.Transpose.ROTATE_270 if rotation == 90 else Image.Transpose.ROTATE_90))
    h, w = min(sym.shape[0], m.shape[0]), min(sym.shape[1], m.shape[1])
    assert np.corrcoef(sym[:h, :w].ravel(), m[:h, :w].ravel())[0, 1] > 0.8


def test_pdf_cache_depends_on_symbol(tmp_path):
    p = _save(_card(), tmp_path / "c.jpg", "JPEG")
    a, _, _ = imaging.pdf_image(p, {"bleed_mode": "mpc"}, "high", 600, 3.0, 63, 88)
    b, _, _ = imaging.pdf_image(p, {"bleed_mode": "mpc"}, "high", 600, 3.0, 63, 88, symbol=GOBLIN)
    assert a != b


def test_demo_crop():
    im = Image.open(io.BytesIO(symbols.demo_png({"profile": "goblin"})))
    assert im.width == 760 and im.height > 300


def test_api_symbol_per_project(tmp_path):
    """Symbol wird pro Projekt gewählt (Nichts / Goblin); Vorschau ohne Symbol, PDF mit."""
    import fitz
    from mtgprint import config
    from mtgprint.main import app

    buf = io.BytesIO()
    _card().save(buf, "PNG")
    with TestClient(app) as c:
        info = c.get("/api/info").json()
        assert info["symbol_options"] == {"none": "Nichts", "goblin": "Goblin"}
        assert c.get("/api/settings").json()["default_symbol"] == "goblin"   # defaults.json
        cid = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                     files=[("files", ("wm.png", buf.getvalue(), "image/png"))]).json()["added"][0]
        card = next(x for x in c.get("/api/cards").json() if x["id"] == cid)
        assert card["watermark_box"] and card["symbol_box"]   # Platz frei -> Einblendung möglich
        # Vorschau ohne eingebranntes Symbol: an der Symbolstelle bleibt es schwarz
        thumb = Image.open(config.THUMBS_DIR / f"{cid}.jpg").convert("L")
        x0, y0, x1, y1 = _px(card["symbol_box"], thumb.size)
        assert np.asarray(thumb)[round(y0):round(y1), round(x0):round(x1)].max() < 60

        pid = c.post("/api/projects", json={"name": "S"}).json()["id"]
        p = c.get(f"/api/projects/{pid}").json()
        assert p["symbol"] == "goblin"
        c.put(f"/api/projects/{pid}", json={"pages": [[cid] + [None] * 8]})
        assert c.put(f"/api/projects/{pid}", json={"symbol": "drache"}).status_code == 400

        def symbol_brightness():
            r = c.post(f"/api/projects/{pid}/pdf", json={}).json()
            doc = fitz.open(config.EXPORTS_DIR / r["file"])
            pix = doc[0].get_pixmap(dpi=300)
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
            g = c.get(f"/api/projects/{pid}").json()["geometry"]["slots"][0]
            k = 300 / 25.4
            # Symbolbereich: rechtsbündig 3,2 mm vor der rechten, 0,7 mm über der unteren Kante
            x1, y1 = (g["x"] + g["w"] - 3.2) * k, (g["y"] + g["h"] - 0.7) * k
            box = np.asarray(im)[round(y1 - 1.8 * k):round(y1), round(x1 - 2.5 * k):round(x1)]
            return box.max()

        assert symbol_brightness() > 150
        assert c.put(f"/api/projects/{pid}", json={"symbol": "none"}).json()["symbol"] == "none"
        assert symbol_brightness() < 80
        # neue Projekte übernehmen die letzte Wahl, Duplikate das Symbol des Originals
        assert c.get("/api/settings").json()["default_symbol"] == "none"
        assert c.post("/api/projects", json={"name": "T"}).json()["symbol"] == "none"
        c.put(f"/api/projects/{pid}", json={"symbol": "goblin"})
        assert c.post("/api/projects", json={"copy_from": pid}).json()["symbol"] == "goblin"
        assert c.get("/api/symbols/goblin/preview.png").headers["content-type"] == "image/png"
        ov = Image.open(io.BytesIO(c.get("/api/symbols/goblin/preview.png", params={"transparent": 1}).content))
        assert ov.mode == "RGBA" and ov.getextrema()[3][0] == 0
        assert c.get("/api/symbols/drache/preview.png").status_code == 404
        assert c.put("/api/symbol", json={"profile": "goblin"}).status_code in (404, 405)


def test_old_global_symbol_migrates_to_projects():
    import json
    from mtgprint import config, storage

    pid = storage.create_project("Alt")["id"]
    path = config.PROJECTS_DIR / f"{pid}.json"
    data = json.loads(path.read_text())
    data.pop("symbol")
    path.write_text(json.dumps(data))
    s = storage.get_settings()
    s.pop("default_symbol")
    s["symbol"] = {"profile": "g_war_3", "height_mm": 2.2}   # frühere globale Einstellung
    config.SETTINGS_FILE.write_text(json.dumps(s))
    s = storage.get_settings()
    assert "symbol" not in s and s["default_symbol"] == "goblin"
    assert storage.get_project(pid)["symbol"] == "goblin"
    s["symbol"] = {"profile": "none"}
    config.SETTINGS_FILE.write_text(json.dumps(s))
    assert storage.get_settings()["default_symbol"] == "none"
    assert storage.get_project(pid)["symbol"] == "goblin"   # festgeschrieben


def test_existing_cards_get_symbol_thumbnail_without_saving_settings(tmp_path):
    """Karten aus der Zeit vor dem Symbol (oder mit anderem Profil) bekommen die Vorschau
    automatisch neu, sobald die Kartenliste geladen wird."""
    from mtgprint import storage
    from mtgprint.main import app

    buf = io.BytesIO()
    _card().save(buf, "PNG")
    with TestClient(app) as c:
        cid = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                     files=[("files", ("wm.png", buf.getvalue(), "image/png"))]).json()["added"][0]
        cards = storage.get_cards()
        cards[cid].pop("symbol_key")         # wie eine Karte aus einer älteren Version
        cards[cid]["symbol_box"] = None
        storage.save_cards(cards)
        card = next(x for x in c.get("/api/cards").json() if x["id"] == cid)
        assert card["symbol_box"] and card["symbol_key"]
