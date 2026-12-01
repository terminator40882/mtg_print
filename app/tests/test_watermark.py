"""Wasserzeichen im schwarzen Rand (MPC-Fill) erkennen und schwärzen."""
import io

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from mtgprint import imaging

# MPC-Vorlage 822 x 1122 px @ 300 DPI: 36 px Bleed, Karte 750 x 1050 px
W, H, B = 822, 1122, 36
FRAME_BOTTOM = 1010
COLLECTOR = (75, 1025, 260, 1036)     # Set / Nummer / Künstler links
WATERMARK = (560, 1025, 740, 1037)    # z.B. "Playtest Card – Not For Sale" rechts
LOGO = (395, 1040, 427, 1062)         # Logo in der Mitte (z.B. JohnPrime)


def _card(watermark=True, logo=False, border=(0, 0, 0), art_to_edge=False) -> Image.Image:
    im = Image.new("RGB", (W, H), border)
    d = ImageDraw.Draw(im)
    if art_to_edge:  # Vollbild-Karte: Motiv bis an den Rand
        d.rectangle((0, 0, W, H), fill=(40, 90, 160))
    d.rectangle((B + 25, B + 25, W - B - 25, FRAME_BOTTOM), fill=(200, 205, 210))  # Rahmen/Textbox
    for i in range(0, COLLECTOR[2] - COLLECTOR[0], 9):  # "Schrift": schmale helle Striche
        d.rectangle((COLLECTOR[0] + i, COLLECTOR[1], COLLECTOR[0] + i + 4, COLLECTOR[3]), fill=(235, 235, 235))
    if watermark:
        for i in range(0, WATERMARK[2] - WATERMARK[0], 8):
            d.rectangle((WATERMARK[0] + i, WATERMARK[1], WATERMARK[0] + i + 3, WATERMARK[3]), fill=(220, 220, 220))
    if logo:
        d.ellipse(LOGO, outline=(240, 240, 240), width=3)
    return im


def _save(im, path, fmt="PNG"):
    im.save(path, fmt, quality=95)
    return path


def _region(im, box):
    return np.asarray(im.convert("L"))[box[1]:box[3] + 1, box[0]:box[2] + 1]


def test_watermark_detected_and_blacked_out(tmp_path):
    p = _save(_card(), tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc"})
    assert out.watermark is not None
    x0, y0, x1, y1 = out.watermark
    assert x0 * W < WATERMARK[0] and x1 * W > WATERMARK[2] and y0 * H > FRAME_BOTTOM
    assert _region(out.image, WATERMARK).max() < 10          # Wasserzeichen weg
    assert _region(out.image, COLLECTOR).max() > 200         # Sammlerinfos bleiben
    assert np.asarray(out.image)[FRAME_BOTTOM - 5, 400].mean() > 150  # Rahmen unverändert


def test_centered_logo_is_removed_too(tmp_path):
    p = _save(_card(watermark=False, logo=True), tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc"})
    assert out.watermark and _region(out.image, LOGO).max() < 10
    assert _region(out.image, COLLECTOR).max() > 200


def test_nothing_to_do_without_watermark(tmp_path):
    p = _save(_card(watermark=False), tmp_path / "c.png")
    assert imaging.prepare(p, {"bleed_mode": "mpc"}).watermark is None


@pytest.mark.parametrize("kw", [{"border": (255, 255, 255)}, {"border": (120, 70, 40)}, {"art_to_edge": True}])
def test_no_detection_without_black_border(tmp_path, kw):
    p = _save(_card(**kw), tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc"})
    assert out.watermark is None
    assert _region(out.image, WATERMARK).max() > 200


def test_mode_off_keeps_watermark(tmp_path):
    p = _save(_card(), tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc", "watermark": "off"})
    assert out.watermark is None and _region(out.image, WATERMARK).max() > 200


@pytest.mark.parametrize("rotation,undo", [(90, Image.Transpose.ROTATE_90), (180, Image.Transpose.ROTATE_180),
                                            (270, Image.Transpose.ROTATE_270)])
def test_rotated_card(tmp_path, rotation, undo):
    """Gedrehte Karte: erkannt wird in der Originalausrichtung, geschwärzt an der gedrehten Stelle."""
    p = _save(_card(), tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc", "rotation": rotation})
    assert out.watermark is not None
    back = out.image.transpose(undo)
    assert back.size == (W, H)
    assert _region(back, WATERMARK).max() < 10 and _region(back, COLLECTOR).max() > 200


def test_no_padding_image_gets_watermark_removed_before_synthetic_bleed(tmp_path):
    card = _card().crop((B, B, W - B, H - B))  # wie Scryfall: ohne Padding
    p = _save(card.resize((745, 1043)), tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc"})
    assert out.synthetic and out.watermark is not None
    w, h = out.image.size
    x0, y0, x1, y1 = out.watermark
    assert np.asarray(out.image.convert("L"))[int(y0 * h) + 2:int(y1 * h) - 2, int(x0 * w) + 2:int(x1 * w) - 2].max() < 10


def test_jpeg_with_watermark_is_not_passed_through(tmp_path):
    with_wm = _save(_card(), tmp_path / "a.jpg", "JPEG")
    without = _save(_card(watermark=False), tmp_path / "b.jpg", "JPEG")
    assert imaging._passthrough(with_wm, {"bleed_mode": "mpc"}, None, 63, 88) is None
    assert imaging._passthrough(with_wm, {"bleed_mode": "mpc", "watermark": "off"}, None, 63, 88)
    assert imaging._passthrough(without, {"bleed_mode": "mpc"}, None, 63, 88)
    src, _, _ = imaging.pdf_image(with_wm, {"bleed_mode": "mpc"}, "high", 1200, 3.0, 63, 88)
    assert src != with_wm
    assert _region(Image.open(src), WATERMARK).max() < 30  # JPEG-Rauschen


def test_api_watermark_setting(tmp_path):
    from mtgprint.main import app
    buf = io.BytesIO()
    _card().save(buf, "PNG")
    with TestClient(app) as c:
        r = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                   files=[("files", ("wm.png", buf.getvalue(), "image/png"))])
        cid = r.json()["added"][0]
        card = next(x for x in c.get("/api/cards").json() if x["id"] == cid)
        assert card["watermark"] == "auto" and card["watermark_box"]
        assert "watermark_modes" in c.get("/api/info").json()
        card = c.patch(f"/api/cards/{cid}", json={"watermark": "off"}).json()
        assert card["watermark"] == "off" and card["watermark_box"] is None
        assert c.patch(f"/api/cards/{cid}", json={"watermark": "bogus"}).status_code == 400
        # Upload-Standard "aus"
        c.patch("/api/settings", json={"upload_defaults": {"watermark": "off"}})
        assert c.get("/api/settings").json()["upload_defaults"]["watermark"] == "off"
        buf2 = io.BytesIO()
        _card(logo=True).save(buf2, "PNG")
        r = c.post("/api/cards/upload", data={"bleed_mode": "mpc", "watermark": "off"},
                   files=[("files", ("wm2.png", buf2.getvalue(), "image/png"))])
        card = next(x for x in c.get("/api/cards").json() if x["id"] == r.json()["added"][0])
        assert card["watermark"] == "off" and not card["watermark_box"]


# --- nur das Wasserzeichen, keine anderen Kartenelemente ------------------------------
PT_BOX = (640, 985, 755, 1030)        # Stärke/Widerstand-Box: ragt vom Rahmen in den Rand


def _lum(im, box):
    return np.asarray(im.convert("L"))[box[1]:box[3] + 1, box[0]:box[2] + 1]


def test_power_toughness_box_is_untouched(tmp_path):
    """Kreaturen: die P/T-Box überlappt Rahmen und Rand – nur das Wasserzeichen daneben geht."""
    im = _card()
    d = ImageDraw.Draw(im)
    d.rectangle(PT_BOX, fill=(225, 225, 215), outline=(120, 120, 120), width=3)
    d.text((680, 998), "2/2", fill=(0, 0, 0))
    p = _save(im, tmp_path / "c.png")
    off = imaging.prepare(p, {"bleed_mode": "mpc", "watermark": "off"}).image
    out = imaging.prepare(p, {"bleed_mode": "mpc"})
    assert out.watermark is not None
    a, b = np.asarray(off).astype(int), np.asarray(out.image).astype(int)
    changed = np.abs(a - b).sum(axis=2) > 0
    ys, xs = np.nonzero(changed)
    # alle Änderungen liegen beim Wasserzeichen (inkl. Saum), keine in der P/T-Box
    assert not changed[PT_BOX[1]:PT_BOX[3] + 1, PT_BOX[0]:PT_BOX[2] + 1].any()
    assert ys.min() >= WATERMARK[1] - 8 and ys.max() <= WATERMARK[3] + 8
    assert _lum(out.image, (560, 1025, 635, 1037)).max() < 10  # Wasserzeichen links der Box weg


def test_colored_icons_and_loyalty_shield_in_border_stay(tmp_path):
    """Farbige P/T-Icons oder ein großes Loyalitäts-Schild frei im Rand sind kein Wasserzeichen."""
    im = _card(watermark=False)
    d = ImageDraw.Draw(im)
    d.text((600, 1030), "2", fill=(255, 255, 255))
    d.rectangle((580, 1028, 596, 1046), fill=(60, 140, 230))    # blaues Schwert-Icon
    d.rectangle((640, 1028, 656, 1046), fill=(70, 200, 90))     # grünes Schild-Icon
    d.polygon([(700, 1020), (750, 1020), (745, 1070), (725, 1080), (705, 1070)], outline=(240, 240, 240), width=3)
    p = _save(im, tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc"})
    off = imaging.prepare(p, {"bleed_mode": "mpc", "watermark": "off"}).image
    assert out.watermark is None
    assert np.array_equal(np.asarray(out.image), np.asarray(off))


@pytest.mark.parametrize("bg", ["navy", "texture"])
def test_only_on_black_background(tmp_path, bg):
    """Wasserzeichen auf dunkelblauem Rand oder dunklem Bild (nicht schwarz) bleibt unverändert."""
    rng = np.random.default_rng(1)
    im = _card(border=(10, 18, 60) if bg == "navy" else (0, 0, 0))
    if bg == "texture":  # dunkles Motiv reicht in den unteren Rand
        a = np.asarray(im).copy()
        # grobe Struktur (≈20 px), wie dunkle Kunst – feines Rauschen wäre nach dem Verkleinern einfarbig
        coarse = rng.integers(0, 32, size=((H - FRAME_BOTTOM) // 20 + 1, W // 20 + 1)).astype(np.uint8)
        blobs = np.asarray(Image.fromarray(coarse).resize((W, H - FRAME_BOTTOM - 1), Image.Resampling.NEAREST))
        noise = blobs[..., None] * np.array([1.0, 0.3, 0.4])
        band = a[FRAME_BOTTOM + 1:].astype(int)
        dark = band.max(axis=2, keepdims=True) < 40
        a[FRAME_BOTTOM + 1:] = np.where(dark, noise.astype(int), band).astype(np.uint8)
        im = Image.fromarray(a)
    p = _save(im, tmp_path / "c.png")
    out = imaging.prepare(p, {"bleed_mode": "mpc"})
    assert out.watermark is None
    assert _region(out.image, WATERMARK).max() > 200
