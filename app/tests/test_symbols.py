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


def _overlap(a, b):
    """Überlappen sich zwei Pixel-Boxen (x0, y0, x1, y1)?"""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def test_text_on_the_slot_is_never_painted_over(tmp_path):
    """Steht (nicht geschwärzte) Schrift auf dem Platz, weicht das Symbol aus."""
    im = _card(watermark=False)
    text = (700, 1060, 745, 1070)
    ImageDraw.Draw(im).rectangle(text, fill=(220, 220, 220))
    out = imaging.prepare(_save(im, tmp_path / "c.png"), {"bleed_mode": "mpc", "watermark": "off"}, symbol=GOBLIN)
    assert out.symbol and not out.badge
    assert _hgap(_px(out.symbol, out.image.size), text) >= _half_width_px(out) - 1   # ≥ halbe Symbolbreite
    assert np.asarray(out.image.convert("L"))[1062:1068, 705:740].min() > 200


@pytest.mark.parametrize("kw,ink", [({"border": (255, 255, 255)}, "dark"), ({"border": (40, 60, 120)}, "light"),
                                    ({"art_to_edge": True}, "light")])
def test_symbol_on_uniform_border_with_contrast(tmp_path, kw, ink):
    """Gleichmäßiger Rand in jeder Farbe: Symbol am festen Platz, hell auf Dunkel, schwarz auf Hell."""
    ref = imaging.prepare(_save(_card(), tmp_path / "r.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    out = imaging.prepare(_save(_card(watermark=False, **kw), tmp_path / "c.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    assert out.symbol == ref.symbol and not out.badge
    assert out.symbol_ink == {"left": ink, "right": ink, "split": None, "badge": False}
    x0, y0, x1, y1 = _px(out.symbol, out.image.size)
    sym = np.asarray(out.image.convert("L"))[int(y0):int(y1) + 1, int(x0):int(x1) + 1]
    if ink == "dark":
        assert sym.min() < 20
    else:
        assert sym.max() >= GOBLIN["gray"] - 5


def _white_card_with_dots():
    """Weißer Rand mit feinem grauem Punktraster (z.B. alte Karten, „White Border“-Printings)."""
    im = _card(watermark=False, border=(246, 244, 238))
    d = ImageDraw.Draw(im)
    for y in range(FRAME_BOTTOM + 3, H, 4):
        for x in range((y // 4) % 2 * 2, W, 4):
            d.point((x, y), fill=(150, 150, 150))
    return im


def test_dotted_white_border_counts_as_uniform(tmp_path):
    out = imaging.prepare(_save(_white_card_with_dots(), tmp_path / "c.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    r, btm, _, _ = _mm_box(out)
    assert abs(r - symbols.SLOT_RIGHT_MM) < 0.1 and abs(btm - symbols.SLOT_BOTTOM_MM) < 0.1
    assert out.symbol_ink["left"] == "dark" and not out.badge
    x0, y0, x1, y1 = _px(out.symbol, out.image.size)
    assert np.asarray(out.image.convert("L"))[int(y0):int(y1) + 1, int(x0):int(x1) + 1].min() < 20


def test_symbol_moves_away_from_power_toughness_box(tmp_path):
    """Liegt eine Box auf dem Platz, rückt das Symbol zur näheren freien Stelle – die Box bleibt."""
    for bottom, moved in ((1040, False), (1070, True)):   # Box endet 3,9 mm bzw. 1,3 mm über der Kante
        im = _card()
        pt = (640, 990, 760, bottom)
        ImageDraw.Draw(im).rectangle(pt, fill=(220, 210, 190))
        out = imaging.prepare(_save(im, tmp_path / f"c{bottom}.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
        assert out.symbol and not out.badge
        r, btm, _, _ = _mm_box(out)
        assert abs(btm - symbols.SLOT_BOTTOM_MM) < 0.1                     # gleiche Höhe
        assert (abs(r - symbols.SLOT_RIGHT_MM) > 0.5) is moved
        assert not _overlap(_px(out.symbol, out.image.size), pt)
        if moved:
            assert _hgap(_px(out.symbol, out.image.size), pt) >= _half_width_px(out) - 1
        assert np.asarray(out.image)[pt[1] + 5:pt[3] - 2, pt[0] + 2:pt[2] - 2].min() > 150  # Box unverändert


def _hgap(sym, el):
    """Waagerechter Abstand (px) zwischen Symbol-Box und Element-Box."""
    return max(el[0] - sym[2], sym[0] - el[2])


def _half_width_px(out):
    x0, _, x1, _ = _px(out.symbol, out.image.size)
    return (x1 - x0) / 2


@pytest.mark.parametrize("obstacle,right", [((-6, -2), True), ((-2, 3), False)])
def test_shift_takes_the_shorter_way_and_stays_out_of_the_corner(tmp_path, obstacle, right):
    """Hindernis links am Platz: Symbol rückt zur Seite, auf der der Mindestabstand (halbe
    Symbolbreite) mit der kürzeren Strecke erreicht wird – nie in die runde Ecke.
    Ragt das Hindernis in den Platz, reicht der Raum bis zur Ecke nicht: dann nach links."""
    ref = imaging.prepare(_save(_card(), tmp_path / "r.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    rx0, _, rx1, _ = _px(ref.symbol, ref.image.size)
    im = _card()
    el = (round(rx0) + obstacle[0], 1050, round(rx0) + obstacle[1], 1075)
    ImageDraw.Draw(im).rectangle(el, fill=(230, 230, 230))
    out = imaging.prepare(_save(im, tmp_path / "c.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    x0, _, x1, _ = _px(out.symbol, out.image.size)
    assert (x0 > rx0) is right and not out.badge
    assert _hgap((x0, 0, x1, 0), el) >= _half_width_px(out) - 1
    r, btm, _, _ = _mm_box(out)
    # rechte untere Ecke samt Rand liegt innerhalb der Kartenkontur (Radius 3 mm)
    m = symbols.SLOT_MARGIN_MM
    assert r - m >= 3 or np.hypot(3 - (r - m), 3 - (btm - m)) <= 3 + 1e-6


def test_split_symbol_on_vertical_edge(tmp_path):
    """Links schwarz, rechts weiß (Kante über die ganze Höhe): Symbol zweigeteilt, nur zwei Farben."""
    ref = imaging.prepare(_save(_card(), tmp_path / "r.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    rx0, _, rx1, _ = _px(ref.symbol, ref.image.size)
    edge = round((rx0 + rx1) / 2)
    im = _card(watermark=False)
    ImageDraw.Draw(im).rectangle((edge, FRAME_BOTTOM + 1, W, H), fill=(255, 255, 255))
    out = imaging.prepare(_save(im, tmp_path / "c.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    assert out.symbol == ref.symbol and not out.badge
    ink = out.symbol_ink
    assert (ink["left"], ink["right"]) == ("light", "dark") and 0.3 < ink["split"] < 0.7
    x0, y0, x1, y1 = (round(v) for v in _px(out.symbol, out.image.size))
    a = np.asarray(out.image.convert("L")).astype(int)
    left, right = a[y0:y1, x0:edge - 1], a[y0:y1, edge + 1:x1]
    assert left.max() >= GOBLIN["gray"] - 5 and right.min() < 20
    # an der Trennlinie keine Zwischentöne zwischen den beiden Symbolfarben: links nur Schwarz/Hell,
    # rechts nur Weiß/Schwarz (plus Kantenglättung zum jeweiligen Hintergrund)
    assert ((left < 40) | (left > 200)).mean() > 0.8 and ((right < 40) | (right > 200)).mean() > 0.8


def test_edge_near_a_shifted_symbol_keeps_half_width_away(tmp_path):
    """Muss das Symbol ausweichen, zählt auch eine Farbkante als Element: sie liegt danach
    mindestens eine halbe Symbolbreite entfernt (oder teilt das Symbol)."""
    im = _card()
    pt = (640, 990, 760, 1070)                      # P/T-Box zwingt nach links
    ImageDraw.Draw(im).rectangle(pt, fill=(220, 210, 190))
    ImageDraw.Draw(im).rectangle((560, FRAME_BOTTOM + 1, 600, H), fill=(255, 255, 255))   # weißes Feld links
    out = imaging.prepare(_save(im, tmp_path / "c.png"), {"bleed_mode": "mpc", "watermark": "off"}, symbol=GOBLIN)
    box = _px(out.symbol, out.image.size)
    half = _half_width_px(out)
    assert not out.badge
    for el in (pt, (560, FRAME_BOTTOM + 1, 600, H)):
        assert _hgap(box, el) >= half - 1 or out.symbol_ink["split"] is not None


def test_ellipse_has_equal_distance_to_the_outermost_points():
    """Ohrspitzen und Kinn liegen gleich weit von der Ellipse entfernt (= BADGE_PAD_MM), der Rest weiter."""
    import math
    from mtgprint import symbol_place as sp
    h = GOBLIN["height_mm"]
    cx, cy, a, b = sp._badge_ellipse("goblin", round(sp.BADGE_PAD_MM / h, 5))
    t = np.linspace(0, 2 * math.pi, 20000)
    ell = np.stack([cx + a * np.cos(t), cy + b * np.sin(t)], 1)

    def dist(p):
        return np.hypot(*(ell - p).T).min() * h
    vw, vh = symbols.SHAPES["goblin"]["view"]
    tips = [(2 / vh, 6 / vh), ((vw - 2) / vh, 6 / vh), (vw / 2 / vh, 110 / vh)]   # Ohren, Kinn
    d = [dist(np.array(p)) for p in tips]
    assert max(d) - min(d) < 0.03 and abs(np.mean(d) - sp.BADGE_PAD_MM) < 0.03
    m = np.asarray(symbols.render_mask("goblin", 120)) > 127
    ys, xs = np.nonzero(m)
    pts = np.stack([(xs + 0.5) / 120, (ys + 0.5) / 120], 1)[::5]
    assert (((pts[:, 0] - cx) / a) ** 2 + ((pts[:, 1] - cy) / b) ** 2).max() < 1
    assert min(dist(p) for p in pts[::3]) > sp.BADGE_PAD_MM - 0.03


def test_slanted_edge_is_not_split(tmp_path):
    im = _card(watermark=False)
    ImageDraw.Draw(im).polygon([(640, FRAME_BOTTOM + 1), (W, FRAME_BOTTOM + 1), (W, H), (720, H)], fill=(255, 255, 255))
    out = imaging.prepare(_save(im, tmp_path / "c.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    assert out.symbol and out.symbol_ink["split"] is None


def test_busy_background_gets_white_symbol_on_black_ellipse(tmp_path):
    """Verlauf/Bild bis in den Rand: weißes Symbol auf schwarzer Ellipse, nicht auf der Schrift."""
    im = _card(watermark=False)
    a = np.asarray(im).copy()
    yy, xx = np.mgrid[0:H, 0:W]
    a[FRAME_BOTTOM + 1:] = np.stack([(xx * 0.3) % 256, (yy * 2.1 + xx * 0.7) % 256, 180 - (xx * 0.2) % 120], -1)[FRAME_BOTTOM + 1:]
    text = (590, 1048, 700, 1072)
    d = Image.fromarray(a.astype(np.uint8))
    ImageDraw.Draw(d).rectangle(text, fill=(255, 255, 255))
    for i in range(text[0], text[2], 6):
        ImageDraw.Draw(d).rectangle((i, text[1], i + 2, text[3]), fill=(0, 0, 0))
    out = imaging.prepare(_save(d, tmp_path / "c.png"), {"bleed_mode": "mpc"}, symbol=GOBLIN)
    assert out.symbol and out.badge and out.symbol_ink["badge"]
    bx0, by0, bx1, by1 = _px(out.badge, out.image.size)
    assert not _overlap((bx0, by0, bx1, by1), text)
    assert by1 < H - B                                          # Ellipse bleibt auf der Karte
    g = np.asarray(out.image.convert("L")).astype(int)
    cx, cy = round((bx0 + bx1) / 2), round((by0 + by1) / 2)
    rim = g[cy - 1:cy + 2, round(bx0) + 2:round(bx0) + 5]    # innen am linken Rand der Ellipse
    assert rim.size and rim.max() < 40
    x0, y0, x1, y1 = _px(out.symbol, out.image.size)
    assert g[round(y0):round(y1), round(x0):round(x1)].max() >= GOBLIN["gray"] - 5
    assert 0 < cx < W and 0 < cy < H


@pytest.mark.parametrize("draw", [False, True])
def test_preview_and_print_agree(tmp_path, draw):
    """Vorschau (niedrige Auflösung) und Druck (volle Auflösung) treffen dieselbe Entscheidung."""
    im = _card()
    ImageDraw.Draw(im).rectangle((640, 990, 760, 1070), fill=(220, 210, 190))
    p = _save(im, tmp_path / "c.png")
    meta = imaging.make_thumbnail(p, {"bleed_mode": "mpc"}, tmp_path / "t.jpg", places=symbols.PLACEMENT_PROFILES)
    for key, prof in symbols.PLACEMENT_PROFILES.items():
        big = imaging.prepare(p, {"bleed_mode": "mpc"}, symbol=prof, draw_symbol=draw)
        assert np.allclose(meta["symbol_places"][key]["box"], big.symbol, atol=0.003)
        assert meta["symbol_places"][key]["ink"] == big.symbol_ink


@pytest.mark.parametrize("key", ["skull", "izzet"])
def test_narrow_symbols_keep_their_own_width_and_place(tmp_path, key):
    """Totenkopf und Flamme sind schmaler als der Goblin: gleicher Platz rechtsbündig, eigenes Seitenverhältnis."""
    p = _save(_card(), tmp_path / "c.png")
    places = imaging.make_thumbnail(p, {"bleed_mode": "mpc"}, tmp_path / "t.jpg",
                                    places=symbols.PLACEMENT_PROFILES)["symbol_places"]
    (gx0, gy0, gx1, gy1), (x0, y0, x1, y1) = places["goblin"]["box"], places[key]["box"]
    assert abs(x1 - gx1) < 0.003 and abs(y0 - gy0) < 0.003 and abs(y1 - gy1) < 0.003
    assert ((x1 - x0) * W) / ((y1 - y0) * H) == pytest.approx(symbols.aspect(key), abs=0.05)
    out = imaging.prepare(p, {"bleed_mode": "mpc"}, symbol=symbols.project_symbol(key))
    bx = [round(v) for v in _px(out.symbol, out.image.size)]
    sym = np.asarray(out.image.convert("L"))[bx[1]:bx[3], bx[0]:bx[2]]
    m = np.asarray(symbols.render_mask(key, sym.shape[0]))
    h, w = min(sym.shape[0], m.shape[0]), min(sym.shape[1], m.shape[1])
    assert np.corrcoef(sym[:h, :w].ravel(), m[:h, :w].ravel())[0, 1] > 0.8


def test_no_symbol_without_profile(tmp_path):
    assert imaging.prepare(_save(_card(), tmp_path / "d.png"), {"bleed_mode": "mpc"}).symbol is None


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
        assert info["symbol_options"] == {"none": "Nichts", "goblin": "Goblin", "skull": "Totenkopf", "izzet": "Izzet"}
        cid = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                     files=[("files", ("wm.png", buf.getvalue(), "image/png"))]).json()["added"][0]
        card = next(x for x in c.get("/api/cards").json() if x["id"] == cid)
        assert card["watermark_box"] and card["symbol_places"]["goblin"]   # Platz frei -> Einblendung möglich
        # Vorschau ohne eingebranntes Symbol: an der Symbolstelle bleibt es schwarz
        thumb = Image.open(config.THUMBS_DIR / f"{cid}.jpg").convert("L")
        x0, y0, x1, y1 = _px(card["symbol_places"]["goblin"]["box"], thumb.size)
        assert np.asarray(thumb)[round(y0):round(y1), round(x0):round(x1)].max() < 60

        pid = c.post("/api/projects", json={"name": "S"}).json()["id"]
        p = c.get(f"/api/projects/{pid}").json()
        assert p["symbol"] == "none"                     # standardmäßig kein Symbol
        assert card["symbol_places"]["goblin"]["ink"]["left"] == "light"
        assert card["symbol_places"]["goblin"]["badge"] is None
        assert c.put(f"/api/projects/{pid}", json={"symbol": "goblin"}).json()["symbol"] == "goblin"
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
        for key in ("skull", "izzet"):
            assert c.put(f"/api/projects/{pid}", json={"symbol": key}).json()["symbol"] == key
            assert symbol_brightness() > 150
        assert c.put(f"/api/projects/{pid}", json={"symbol": "none"}).json()["symbol"] == "none"
        assert symbol_brightness() < 80
        # neue Projekte starten immer ohne Symbol, Duplikate übernehmen das des Originals
        c.put(f"/api/projects/{pid}", json={"symbol": "goblin"})
        assert c.post("/api/projects", json={"name": "T"}).json()["symbol"] == "none"
        assert c.post("/api/projects", json={"copy_from": pid}).json()["symbol"] == "goblin"
        assert c.get("/api/symbols/goblin/preview.png").headers["content-type"] == "image/png"
        ov = Image.open(io.BytesIO(c.get("/api/symbols/goblin/preview.png", params={"transparent": 1}).content))
        assert ov.mode == "RGBA" and ov.getextrema()[3][0] == 0
        dark = Image.open(io.BytesIO(c.get("/api/symbols/goblin/preview.png",
                                           params={"transparent": 1, "ink": "dark"}).content))
        assert dark.getextrema()[0] == (0, 0) and ov.getextrema()[0][0] > 200
        assert c.get("/api/symbols/goblin/preview.png", params={"transparent": 1, "ink": "rot"}).status_code == 422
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
        cards[cid].pop("symbol_places")
        storage.save_cards(cards)
        card = next(x for x in c.get("/api/cards").json() if x["id"] == cid)
        assert set(card["symbol_places"]) == {"goblin", "skull", "izzet"} and all(card["symbol_places"].values())
