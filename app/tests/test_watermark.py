"""Wasserzeichen im schwarzen Rand (MPC-Fill) erkennen und schwärzen."""
import io

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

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


# --- Zusätze im Sammlerinfo-Block unten links ("WillieTanner Proxy • NOT FOR SALE") ---
FONT = ImageFont.load_default(size=19)   # eingebaute skalierbare Schrift (Pillow ≥ 10.1)
LINE1, LINE2, LINE3 = 1020, 1042, 1064


def _block_card(top, second, third=None):
    """Karte mit Sammlerinfos aus echter Schrift. ``top``: [(Text, Abstand davor, fett)] – "•" wird
    als Kreis gezeichnet (die eingebaute Schrift hat keinen Mittelpunkt). Liefert Bild und die
    Boxen der Abschnitte der oberen Zeile."""
    im = _card(watermark=False)
    d = ImageDraw.Draw(im)
    d.rectangle((COLLECTOR[0], COLLECTOR[1] - 6, COLLECTOR[2] + 260, H - B), fill=(0, 0, 0))
    x, boxes = COLLECTOR[0], []
    for text, gap, bold in top:
        x += gap
        if text == "•":
            box = (x, LINE1 + 9, x + 5, LINE1 + 14)
            d.ellipse(box, fill=(235, 235, 235))
        else:
            sw = 1 if bold else 0       # fett: dickere Striche
            box = d.textbbox((x, LINE1), text, font=FONT, stroke_width=sw)
            d.text((x, LINE1), text, font=FONT, fill=(235, 235, 235), stroke_width=sw, stroke_fill=(235, 235, 235))
        boxes.append(box)
        x = box[2]
    d.text((COLLECTOR[0], LINE2), second, font=FONT, fill=(235, 235, 235))
    if third:
        d.text((COLLECTOR[0], LINE3), third, font=FONT, fill=(235, 235, 235))
    return im, boxes


def _line(n):
    return (COLLECTOR[0], (LINE1, LINE2, LINE3)[n] + 3, COLLECTOR[2] + 240, (LINE1, LINE2, LINE3)[n] + 21)


def _run(tmp_path, im, name="c.png"):
    return imaging.prepare(_save(im, tmp_path / name), {"bleed_mode": "mpc"})


def _brush(im, x, y, h=14):
    """Pinsel-Symbol „✑“ vor dem Künstlernamen (Vorlage aus glyphs.npz)."""
    a = np.load(imaging.GLYPH_FILE)["brush"]
    b = Image.fromarray(a).resize((round(h * 22 / 14), h), Image.Resampling.BICUBIC)
    im.paste(Image.new("RGB", b.size, (235, 235, 235)), (x, y), b)
    return (x, y, x + b.width, y + h)


def _kept(out, boxes):
    return [bool(_region(out.image, b).max() > 200) for b in boxes]


def test_left_block_proxy_line_without_number_is_removed(tmp_path):
    """„WillieTanner Proxy • NOT FOR SALE“: keine Nummer, keine Seltenheit – die ganze Zeile geht."""
    im, boxes = _block_card([("WillieTanner Proxy", 0, False), ("•", 6, False),
                             ("NOT FOR SALE", 6, True)], "> COSMIN PODAR")
    out = _run(tmp_path, im)
    assert out.watermark is not None
    assert _kept(out, boxes) == [False, False, False]
    assert _region(out.image, _line(1)).max() > 200        # Künstlerzeile bleibt


@pytest.mark.parametrize("top,second,kept", [
    ([("2021", 0, False), ("PROXY", 60, False)], "EDH * EN  > MATT BURDETTE", [True, False]),
    ([("C 0129", 0, False), ("Esax's Proxy", 30, True)], "SOC • EN > CONSTANTIN MARIN", [True, False]),
    ([("R 2467", 0, False), ("SLIVER'S PROXY", 8, True)], "SLD * EN > CHRIS SEAMAN", [True, False]),
    ([("M 0696", 0, False), ("PROXY", 50, False), ("|", 8, False), ("Not for Sale", 8, False)],
     "CMM • EN > DONATO GIANCOLA", [True, False, False, False]),
    ([("004/010 P", 0, False), ("Judge", 8, False)], "J20 * EN > ANNA STEINBAUER", [True, False]),
    ([("2026", 0, False), ("U", 60, False), ("40K", 8, False), ("Not For Sale", 60, False)],
     "MTG • EN > EDFX", [True, True, False, False]),
])
def test_left_block_number_line_keeps_only_number_and_rarity(tmp_path, top, second, kept):
    im, boxes = _block_card(top, second)
    out = _run(tmp_path, im)
    assert out.watermark is not None
    assert _kept(out, boxes) == kept
    assert _region(out.image, _line(1)).max() > 200


def test_left_block_number_with_custom_text_keeps_number(tmp_path):
    """„2021 Custom Proxy NOT FOR SALE“: nur „2021“ bleibt."""
    im, (num, text, extra) = _block_card([("2021", 0, False), ("Custom Proxy", 10, False),
                                          ("NOT FOR SALE", 10, True)], "C21 • EN > JESPER EJSING")
    out = _run(tmp_path, im)
    assert _kept(out, [num, text, extra]) == [True, False, False]


def test_left_block_third_line_is_removed(tmp_path):
    im, (num, proxy) = _block_card([("2021", 0, False), ("PROXY", 60, False)], "EDH * EN  > MATT BURDETTE",
                                   "NOT FOR SALE")
    out = _run(tmp_path, im)
    assert _region(out.image, _line(2)).max() < 30
    assert _kept(out, [num, proxy]) == [True, False]
    assert _region(out.image, _line(1)).max() > 200


@pytest.mark.parametrize("top,second", [
    ([("190/050 U", 0, False)], "CMM • EN > RK POST"),                        # nur Nummer + Seltenheit
    ([("29", 0, False), ("P", 80, False)], "PLST • EN > SIMON DOMINIC"),
    ([("U 0012", 0, False)], "DEL • EN > FAN2GOLD"),
    ([("MTG Proxy - Not for resale", 0, False), ("•", 6, False), ("EN > UNKNOWN", 6, False)], ""),  # einzeilig
])
def test_left_block_without_extras_stays(tmp_path, top, second):
    im, boxes = _block_card(top, second)
    out = _run(tmp_path, im)
    assert out.watermark is None
    assert all(_kept(out, boxes))


def test_left_block_artist_on_top_keeps_round_ten_rule(tmp_path):
    """„✑ ERIC BLAIR“ oben, „MPC • EN Proxy“ darunter: keine Nummernzeile – nichts wird entfernt."""
    im, (name,) = _block_card([("ERIC BLAIR", 24, True)], "MPC • EN  Proxy")
    brush = _brush(im, COLLECTOR[0], LINE1 + 4)
    out = _run(tmp_path, im)
    assert out.watermark is None
    assert _kept(out, [brush, name]) == [True, True]


def test_glyph_classification_digits_and_letters():
    """Ziffern und Buchstaben in einer anderen Größe und fett werden richtig eingeordnet."""
    font = ImageFont.load_default(size=27)
    for ch, digit in [(c, True) for c in "23456789"] + [(c, False) for c in "PRXYKEWNAH"]:
        im = Image.new("L", (60, 60))
        ImageDraw.Draw(im).text((10, 5), ch, font=font, fill=255, stroke_width=1, stroke_fill=255)
        a = np.asarray(im, np.float32) / 255
        ys, xs = np.nonzero(a > 0.3)
        _, d, l, br = imaging._glyph(a[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
        assert (d > l) is digit, ch
        assert br < max(d, l), ch


def test_creator_logo_off_center_is_removed_colored_stays(tmp_path):
    """Ersteller-Logo (z.B. Kreis mit Initialen) etwas rechts der Mitte: weg; ein farbiges Symbol bleibt."""
    logo = (LOGO[0] + 45, LOGO[1], LOGO[2] + 45, LOGO[3])
    for color, removed in (((240, 240, 240), True), ((60, 140, 230), False)):
        im = _card(watermark=False)
        ImageDraw.Draw(im).ellipse(logo, outline=color, width=3)
        out = _run(tmp_path, im, f"{removed}.png")
        assert bool(_region(out.image, logo).max() < 10) is removed
        assert _region(out.image, COLLECTOR).max() > 200


def test_dark_painting_reaching_into_border_is_left_alone(tmp_path):
    """Fast schwarzes Gemälde bis in den Rand: helle Flecken unter dem Text = kein leerer Rand."""
    a = np.asarray(_card()).copy()
    rng = np.random.default_rng(1)
    y0, y1, x0, x1 = 1045, 1086, 480, 790
    blobs = np.kron(rng.random(((y1 - y0) // 6 + 1, (x1 - x0) // 6 + 1)) < 0.3, np.ones((6, 6), bool))
    a[y0:y1, x0:x1][blobs[:y1 - y0, :x1 - x0]] = (110, 85, 60)
    out = _run(tmp_path, Image.fromarray(a))
    assert out.watermark is None
    assert _region(out.image, WATERMARK).max() > 200


def test_marked_parts_leave_kept_collector_info_out(tmp_path):
    """Zum Anzeigen je Fund eine Box: Zusatz links und Wasserzeichen rechts getrennt."""
    im, (num, proxy, dot, extra) = _block_card([("2021", 0, False), ("PROXY", 60, False), ("•", 6, False),
                                                ("NOT FOR SALE", 6, True)], "EDH * EN  > MATT BURDETTE")
    d = ImageDraw.Draw(im)
    for i in range(0, WATERMARK[2] - WATERMARK[0], 8):
        d.rectangle((WATERMARK[0] + i, WATERMARK[1], WATERMARK[0] + i + 3, WATERMARK[3]), fill=(220, 220, 220))
    out = _run(tmp_path, im)
    parts = sorted(out.watermark_parts)
    assert len(parts) == 2
    (ax0, ay0, ax1, ay1), (bx0, _, bx1, _) = [(p[0] * W, p[1] * H, p[2] * W, p[3] * H) for p in parts]
    assert ax0 <= proxy[0] + 1 and ax1 >= extra[2] - 2 and ax0 > num[2] - 4     # nur der Zusatz …
    assert ay1 < LINE2 + 6                                                   # … ohne Künstlerzeile
    assert bx0 <= WATERMARK[0] and bx1 >= WATERMARK[2]
    thumb = imaging.make_thumbnail(_save(im, tmp_path / "t.png"), {"bleed_mode": "mpc"}, tmp_path / "t.jpg")
    assert len(thumb["watermark_parts"]) == 2
