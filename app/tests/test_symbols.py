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
    assert GOBLIN["shape"] == "goblin" and GOBLIN["height_mm"] == symbols.PROFILES["goblin"]["height_mm"]
    assert symbols.get_profile({"profile": "goblin", "height_mm": 99})["height_mm"] == symbols.SIZE_RANGE_MM[1]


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


def test_no_symbol_without_watermark_or_profile(tmp_path):
    p = _save(_card(watermark=False), tmp_path / "c.png")
    assert imaging.prepare(p, {"bleed_mode": "mpc"}, symbol=GOBLIN).symbol is None
    p2 = _save(_card(), tmp_path / "d.png")
    assert imaging.prepare(p2, {"bleed_mode": "mpc"}).symbol is None
    assert imaging.prepare(p2, {"bleed_mode": "mpc", "watermark": "off"}, symbol=GOBLIN).symbol is None


def test_symbol_avoids_power_toughness_box(tmp_path):
    im = _card()
    pt = (640, 990, 760, 1040)   # Stärke/Widerstand-Box ragt rechts in den Rand, über dem Wasserzeichen
    ImageDraw.Draw(im).rectangle(pt, fill=(220, 210, 190))
    p = _save(im, tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc"}, symbol=GOBLIN)
    assert out.symbol
    x0, y0, x1, y1 = _px(out.symbol, out.image.size)
    assert x1 < pt[0] or y0 > pt[3] or x0 > pt[2]            # keine Überschneidung
    assert np.asarray(out.image)[pt[1] + 5:pt[3] - 2, pt[0] + 2:pt[2] - 2].min() > 150  # Box unverändert


def test_symbol_shrinks_or_is_skipped_on_narrow_border(tmp_path):
    big = symbols.get_profile({"profile": "goblin", "height_mm": 4.0})
    p = _save(_card(), tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc"}, symbol=big)
    _, y0, _, y1 = _px(out.symbol, out.image.size)
    assert y0 > FRAME_BOTTOM and y1 < H - B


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


def test_api_symbol_profile_applies_to_cards(tmp_path):
    from mtgprint.main import app

    buf = io.BytesIO()
    _card().save(buf, "PNG")
    with TestClient(app) as c:
        info = c.get("/api/info").json()
        assert "goblin" in info["symbol_profiles"] and info["symbol_profiles"]["goblin"]["has_shape"]
        # Standard: klassischer Goblinkopf (defaults.json)
        assert c.get("/api/settings").json()["symbol"]["profile"] == "goblin"
        cid = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                     files=[("files", ("wm.png", buf.getvalue(), "image/png"))]).json()["added"][0]
        card = next(x for x in c.get("/api/cards").json() if x["id"] == cid)
        assert card["watermark_box"] and card["symbol_box"]
        assert c.put("/api/symbol", json={"profile": "drache"}).status_code == 400
        assert c.put("/api/symbol", json={"profile": "goblin", "height_mm": 10}).status_code == 400
        r = c.put("/api/symbol", json={"profile": "none"}).json()
        card2 = next(x for x in c.get("/api/cards").json() if x["id"] == cid)
        assert r["refreshed"] == 1 and not card2["symbol_box"] and card2["thumb"] != card["thumb"]
        r = c.put("/api/symbol", json={"profile": "g_war_3", "height_mm": 2.2}).json()
        assert r["settings"]["symbol"] == {"profile": "g_war_3", "height_mm": 2.2} and r["refreshed"] == 1
        assert next(x for x in c.get("/api/cards").json() if x["id"] == cid)["symbol_box"]
        assert c.get("/api/symbols/goblin/preview.png").headers["content-type"] == "image/png"
        assert c.get("/api/symbols/demo.png", params={"profile": "goblin"}).status_code == 200
        assert c.get("/api/symbols/drache/preview.png").status_code == 404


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
