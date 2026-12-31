import io

import numpy as np
import pytest
from PIL import Image

from mtgprint import calibration, config, imaging, layout, pdfgen


def test_default_grid_is_3x3_with_8_cuts():
    geo = layout.geometry({})
    assert (geo["cols"], geo["rows"]) == (3, 3)
    assert geo["num_cuts"] == 8
    assert geo["cuts_x"] == [10.5, 73.5, 136.5, 199.5]
    assert geo["cuts_y"] == [16.5, 104.5, 192.5, 280.5]
    assert geo["fits"]
    # Karten stoßen exakt aneinander
    s0, s1 = geo["slots"][0], geo["slots"][1]
    assert s0["x"] + s0["w"] == pytest.approx(s1["x"])
    assert s0["bleed"]["l"] == 3.0 and s0["bleed"]["r"] == 0.0


def test_gap_creates_double_cuts():
    geo = layout.geometry({"gap": 2})
    assert geo["num_cuts"] == 12
    assert geo["slots"][0]["bleed"]["r"] == 1.0


def test_reflow_keeps_order():
    pages = [["a", None, "b"], ["c", None, None]]
    assert layout.reflow(pages, 2) == [["a", None], ["b", "c"]]


def test_mpc_bleed_fractions_match_template():
    fx, fy = imaging.bleed_fractions("mpc", 822, 1122)
    assert fx * 822 == pytest.approx(36, abs=0.05)   # 0.12" * 300 dpi
    assert fy * 1122 == pytest.approx(36, abs=0.05)


def test_auto_detect():
    assert imaging.detect_bleed_inches(822, 1122) == pytest.approx(0.12, abs=0.001)
    assert imaging.suggest_mode(822, 1122) == "mpc"
    assert imaging.suggest_mode(745, 1040) == "none"
    assert imaging.bleed_fractions("auto", 745, 1040) == (0.0, 0.0)


@pytest.mark.parametrize("w,h", [(745, 1040), (672, 936), (1490, 2080), (488, 680), (750, 1050)])
def test_mpc_mode_detects_images_without_padding(w, h):
    """Bilder ohne Padding (Scryfall & Co.) dürfen im MPC-Modus nicht um 0,12" beschnitten werden."""
    assert imaging.bleed_fractions("mpc", w, h) == (0.0, 0.0)
    assert imaging.bleed_fractions("mpc", h, w) == (0.0, 0.0)  # quer


def test_mpc_mode_unknown_format_falls_back_to_template():
    fx, _ = imaging.bleed_fractions("mpc", 800, 1000)  # passt zu nichts
    assert fx == pytest.approx(0.12 / 2.74, rel=1e-6)


@pytest.mark.parametrize("w,h,name,bleed_px", [
    (3288, 4488, "MPC-Vorlage", 144.0),   # exakt 1200 DPI
    (2192, 2992, "MPC-Vorlage", 96.0),    # exakt 800 DPI (Horned Loch-Whale)
    (822, 1122, "MPC-Vorlage", 36.0),     # MPC-Template 300 DPI
    (2176, 2960, "63×88 mm + 1/8", 99.6),
    (2187, 2975, "63×88 mm + 1/8", 100.1),
    (2188, 2980, "MPC-Fill", 96.6),
])
def test_convention_detection_real_images(w, h, name, bleed_px):
    """Bildgrößen aus echten MPC-Fill-Downloads des Nutzers."""
    m = imaging.match_convention(w, h)
    assert m["name"].startswith(name) or name in m["name"]
    fx, fy = imaging.bleed_fractions("mpc", w, h)
    assert fx * w == pytest.approx(bleed_px, abs=0.5)
    # gleicher physischer Bleed auf beiden Achsen -> gleich viele Pixel
    assert fy * h == pytest.approx(fx * w, rel=0.005)


def _png(w, h, color=(200, 30, 30), alpha=False):
    im = Image.new("RGBA" if alpha else "RGB", (w, h), color + ((255,) if alpha else ()))
    if alpha:
        for x in range(10):
            for y in range(10):
                im.putpixel((x, y), (0, 0, 0, 0))
    return im


def test_prepare_synthetic_bleed_and_corner_fill(tmp_path):
    p = tmp_path / "c.png"
    im = _png(745, 1040, (10, 10, 10), alpha=True)
    im.save(p)
    prep = imaging.prepare(p, {"bleed_mode": "none", "fill_corners": True})
    assert prep.synthetic
    w, h = prep.image.size
    card_w = w * (1 - 2 * prep.fx)
    assert card_w == pytest.approx(745, abs=1)
    # Transparente Ecke mit Randfarbe gefüllt (nicht weiß)
    px = prep.image.getpixel((round(prep.fx * w) + 2, round(prep.fy * h) + 2))
    assert max(px) < 40


def test_prepare_downscale(tmp_path):
    p = tmp_path / "big.png"
    _png(2192, 2992).save(p)  # ~800 DPI MPC
    prep = imaging.prepare(p, {"bleed_mode": "mpc"}, max_dpi=600)
    dpi = prep.card_px[0] / (63 / 25.4)
    assert dpi == pytest.approx(600, rel=0.01)


def test_calibration_roundtrip():
    # Drucker: 0.8 mm zu weit rechts, 1.2 mm zu weit oben, 99.5 % / 100.3 %
    S = {"x": 0.995, "y": 1.003}
    O = {"x": 0.8, "y": -1.2}
    ref = calibration.REF
    meas = lambda v, ax: S[ax] * v + O[ax]
    m = calibration.from_measurements(meas(ref["A"], "x"), meas(ref["B"], "x"),
                                      meas(ref["C"], "y"), meas(ref["D"], "y"))
    assert m["scale_x"] == pytest.approx(0.995)
    assert m["offset_y"] == pytest.approx(-1.2)
    # Zweite Runde: mit dem Profil gedruckt -> Restfehler 0 -> Ergebnis bleibt gleich
    prof = {**calibration.DEFAULT_PROFILE, **m}
    # Was der Drucker jetzt druckt: S * pdf + O, pdf = (t - o)/s
    meas2 = lambda t, ax: S[ax] * (t - prof[f"offset_{ax}"]) / prof[f"scale_{ax}"] + O[ax]
    m2 = calibration.from_measurements(meas2(ref["A"], "x"), meas2(ref["B"], "x"),
                                       meas2(ref["C"], "y"), meas2(ref["D"], "y"))
    assert m2["scale_x"] == pytest.approx(1.0, abs=1e-5)
    assert m2["offset_x"] == pytest.approx(0.0, abs=1e-3)
    total = calibration.combine(prof, m2)
    assert total["offset_x"] == pytest.approx(0.8, abs=1e-3)
    assert total["scale_y"] == pytest.approx(1.003, abs=1e-5)


def test_pdf_matrix_maps_targets():
    prof = {"offset_x": 1.0, "offset_y": -2.0, "scale_x": 1.01, "scale_y": 0.99}
    a, b, c, d, e, f = calibration.pdf_matrix(prof, 297)
    pt = 72 / 25.4
    # Soll-Punkt 50 mm von links / 100 mm von oben
    x_pdf = (a * 50 * pt + e) / pt
    y_pdf_top = 297 - (d * (297 - 100) * pt + f) / pt
    # Drucker: printed = s * pdf + o (von oben gemessen)
    assert 1.01 * x_pdf + 1.0 == pytest.approx(50)
    assert 0.99 * y_pdf_top - 2.0 == pytest.approx(100)


def test_unplausible_measurement():
    with pytest.raises(ValueError):
        calibration.from_measurements(20, 100, 20, 277)


def test_pdf_builds(tmp_path):
    from mtgprint import config
    p = config.CARDS_DIR / "x.png"
    _png(822, 1122).save(p)
    cards = {"x": {"id": "x", "file": "x.png", "bleed_mode": "mpc"}}
    project = {"name": "Test", "layout": {}, "pages": [["x"] * 9, ["x", None] + [None] * 7]}
    out = tmp_path / "o.pdf"
    res = pdfgen.build_project_pdf(project, cards, out, calibration.DEFAULT_PROFILE)
    assert res == {"pages": 2, "cards": 10, "missing": []}
    data = out.read_bytes()
    assert data.startswith(b"%PDF")
    # Bild nur einmal eingebettet
    assert data.count(b"/Subtype /Image") == 1
    pdfgen.build_calibration_pdf(tmp_path / "cal.pdf", None)
    pdfgen.build_cut_test_pdf(tmp_path / "cut.pdf", {}, None)


def test_mpc_preset_matches_mpcfill_definition():
    """MPC-Fill (frontend/src/common/constants.ts): BleedEdgeMM = 0.12 in, Karte 63x88 mm.
    Unser Preset (MPC-Vorlage 2.74"x3.74") schneidet praktisch dieselbe Fläche aus."""
    w, h = 2192, 2992  # typisches MPC-Fill-Bild (~800 DPI)
    fx, fy = imaging.bleed_fractions("mpc", w, h)
    mpcfill_fx = 3.048 / (63 + 2 * 3.048)
    mpcfill_fy = 3.048 / (88 + 2 * 3.048)
    # Abweichung in mm auf der gedruckten Karte (63 mm Breite / 88 mm Höhe)
    assert abs(fx - mpcfill_fx) * 69.1 < 0.05
    assert abs(fy - mpcfill_fy) * 94.1 < 0.05


def test_pdf_image_passthrough_and_cache(tmp_path):
    from mtgprint import config
    p = config.CARDS_DIR / "j.jpg"
    _png(822, 1122).save(p, "JPEG", quality=90)
    card = {"bleed_mode": "mpc"}
    src, fx, fy = imaging.pdf_image(p, card, "high", 1200, 3.0, 63, 88)
    assert src == p  # Original-JPEG wird unverändert eingebettet
    # Drehung erzwingt Aufbereitung -> landet im Cache, zweiter Aufruf liefert dieselbe Datei
    card = {"bleed_mode": "mpc", "rotation": 180}
    src1, _, _ = imaging.pdf_image(p, card, "high", 1200, 3.0, 63, 88)
    src2, _, _ = imaging.pdf_image(p, card, "high", 1200, 3.0, 63, 88)
    assert src1 != p and src1 == src2 and src1.parent == config.CACHE_DIR
    # Druckauflösung kleiner als Bildauflösung -> herunterskaliert
    big = config.CARDS_DIR / "big.jpg"
    _png(3288, 4488).save(big, "JPEG")
    src3, _, _ = imaging.pdf_image(big, {"bleed_mode": "mpc"}, "high", 600, 3.0, 63, 88)
    from PIL import Image
    fx, _ = imaging.bleed_fractions("mpc", 3288, 4488)
    card_px = Image.open(src3).size[0] * (1 - 2 * fx)
    assert card_px / (63 / 25.4) == pytest.approx(600, abs=1)  # 600 DPI bezogen auf 63 mm


def test_13x18_layouts():
    g = layout.geometry(layout.PRESETS["13x18-borderless"]["layout"])
    assert (g["cols"], g["rows"]) == (2, 2) and g["fits"] and g["borderless"]
    assert g["cuts_x"] == [0.5, 63.5, 126.5]
    g = layout.geometry(layout.PRESETS["13x18"]["layout"])
    assert (g["cols"], g["rows"]) == (1, 2) and g["printable"]
    assert g["slots"][0]["w"] == 88 and g["slots"][0]["h"] == 63 and g["slots"][0]["rotated"]
    # 13x18 hochkant mit Rand: nur eine Karte passt
    g = layout.geometry({"paper": "13x18"})
    assert (g["cols"], g["rows"]) == (1, 1)


def test_13x18_pdfs(tmp_path):
    from mtgprint import config
    import pymupdf
    p = config.CARDS_DIR / "x.png"
    Image.new("RGB", (822, 1122), (200, 0, 0)).save(p)
    cards = {"x": {"id": "x", "file": "x.png", "bleed_mode": "mpc"}}
    for key, n in (("13x18-borderless", 4), ("13x18", 2)):
        proj = {"name": "T", "layout": layout.PRESETS[key]["layout"], "pages": [["x"] * n]}
        out = tmp_path / f"{key}.pdf"
        assert pdfgen.build_project_pdf(proj, cards, out, None)["cards"] == n
        page = pymupdf.open(out)[0]
        assert round(page.rect.width / 72 * 25.4, 1) == 127.0
        if key == "13x18":
            # gedrehte Karte: Bild liegt quer (Breite > Höhe) und deckt Slot + Bleed ab
            r = page.get_image_rects(page.get_images()[0][0])[0]
            assert r.width > r.height
            assert round(r.width / 72 * 25.4, 1) == pytest.approx(94.0, abs=0.3)
    pdfgen.build_calibration_pdf(tmp_path / "cal.pdf", None, "13x18", True)
    pdfgen.build_cut_test_pdf(tmp_path / "cut.pdf", layout.PRESETS["13x18"]["layout"], None)
    assert calibration.ref_for("13x18") == {"A": 15.0, "B": 112.0, "C": 15.0, "D": 162.8}


def _rounded_card(bg, frame=(0, 0, 0), w=745, h=1040, r=35):
    from PIL import ImageDraw
    im = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, w - 1, h - 1], r, fill=frame)
    d.rectangle([30, 30, w - 31, h - 31], fill=(0, 0, 255))
    return im


@pytest.mark.parametrize("bg,frame", [((255, 255, 255), (0, 0, 0)), ((200, 200, 200), (0, 0, 0)),
                                      ((0, 0, 0), (250, 250, 250))])
def test_baked_round_corners_get_border_color(tmp_path, bg, frame):
    """Scryfall-JPGs: Hintergrund außerhalb der Rundung wird mit der Randfarbe gefüllt."""
    p = tmp_path / "c.jpg"
    _rounded_card(bg, frame).save(p, "JPEG", quality=92)
    r = imaging.prepare(p, {"bleed_mode": "none", "fill_corners": True})
    w, h = r.image.size
    px = round(r.fx * w)
    for x, y in ((px + 1, px + 1), (w - px - 2, px + 1), (px + 1, h - px - 2), (w - px - 2, h - px - 2), (1, 1)):
        assert max(abs(a - b) for a, b in zip(r.image.getpixel((x, y)), frame)) < 30
    assert r.image.getpixel((px + 100, px + 100))[2] > 200  # Bildinhalt bleibt
    # abschaltbar
    r = imaging.prepare(p, {"bleed_mode": "none", "fill_corners": False})
    assert max(abs(a - b) for a, b in zip(r.image.getpixel((px + 1, px + 1)), bg)) < 30


def test_corner_fill_leaves_image_content_alone(tmp_path):
    rng = np.random.default_rng(1)
    noise = Image.fromarray(rng.integers(0, 255, (1040, 745, 3), dtype=np.uint8))
    p = tmp_path / "n.png"
    noise.save(p)
    r = imaging.prepare(p, {"bleed_mode": "none", "fill_corners": True})
    px = round(r.fx * r.image.size[0])
    assert np.array_equal(np.asarray(r.image.crop((px, px, px + 745, px + 1040))), np.asarray(noise))


def test_max_spacing_divides_paper_into_equal_fields():
    """Maximaler Abstand: A4 in 3×3 Felder à 70×99 mm, Karte mittig je Feld."""
    g = layout.geometry(layout.apply_spacing({}, "max"))
    assert (g["cols"], g["rows"]) == (3, 3)
    assert (g["gap_x"], g["gap_y"]) == (7.0, 11.0)
    xs = sorted({s["x"] for s in g["slots"]})
    ys = sorted({s["y"] for s in g["slots"]})
    assert xs == pytest.approx([3.5, 73.5, 143.5]) and ys == pytest.approx([5.5, 104.5, 203.5])
    assert g["margins"]["l"] == pytest.approx(3.5) and g["margins"]["b"] == pytest.approx(5.5)
    mid = g["slots"][4]["bleed"]
    assert (mid["l"], mid["t"]) == (3.5, 5.5)
    assert g["num_cuts"] == 12
    # gleiche Kartenzahl wie nahtlos -> beim Umschalten bricht nichts um
    assert layout.slots_per_page(layout.apply_spacing({}, "max")) == layout.slots_per_page(layout.normalize_layout({}))
    assert layout.geometry(layout.apply_spacing({}, "seamless"))["gap_x"] == 0.0
    # 13x18 randlos 2x2
    g = layout.geometry(layout.apply_spacing(layout.PRESETS["13x18-borderless"]["layout"], "max"))
    assert g["gap_x"] == pytest.approx(0.5) and g["gap_y"] == pytest.approx(0.9, abs=1e-3)


def test_narrow_spacing_bleed_and_gaps():
    """Die Cutter: 0,4 mm Bleed, 1,6 mm weiß waagerecht zwischen den Bildern, 9,6 mm senkrecht."""
    g = layout.geometry(layout.apply_spacing({}, "narrow"))
    assert (g["gap_x"], g["gap_y"]) == (2.4, 9.6)
    assert (g["cols"], g["rows"]) == (3, 3)
    xs = sorted({s["x"] for s in g["slots"]})
    ys = sorted({s["y"] for s in g["slots"]})
    assert xs == pytest.approx([8.1, 73.5, 138.9]) and ys == pytest.approx([6.5, 104.1, 201.7])
    assert g["margins"]["t"] == pytest.approx(6.5) and g["margins"]["b"] == pytest.approx(7.3)
    assert g["outer_bleed"] == pytest.approx(0.4)
    for s in g["slots"]:
        assert s["bleed"] == {"l": 0.4, "r": 0.4, "t": 0.4, "b": 0.4}
    # weißer Abstand zwischen den Bildern (ohne Bleed)
    assert xs[1] - 0.4 - (xs[0] + 63.0 + 0.4) == pytest.approx(1.6)
    assert "guides_y" not in g
    assert g["printable"] and g["fits"]
    assert layout.geometry(layout.apply_spacing({}, "narrow"), config.LASER_MARGINS_MM)["printable"]
    # Projekt-Außenbleed bleibt erhalten und gilt wieder in den anderen Modi
    lay = layout.apply_spacing({"outer_bleed": 2.0}, "narrow")
    assert lay["outer_bleed"] == 2.0
    g = layout.geometry(layout.apply_spacing(lay, "seamless"))
    assert g["outer_bleed"] == 2.0 and g["gap_y"] == 0.0
    assert g["grid"]["y"] == pytest.approx((297 - 264) / 2)


def test_narrow_spacing_rounds_bleed_corners(tmp_path):
    """Die Cutter: Bild samt Bleed mit runden Ecken (Kartenradius 3 mm + 0,4 mm Bleed)."""
    import pymupdf

    g = layout.geometry(layout.apply_spacing({}, "narrow"))
    assert all(s["corner_radius"] == config.CARD_CORNER_RADIUS_MM for s in g["slots"])
    assert pdfgen.bleed_radius(g["slots"][0], g["slots"][0]["bleed"].values()) == pytest.approx(3.4)
    assert all(s["corner_radius"] == 0 for s in layout.geometry(layout.apply_spacing({}, "seamless"))["slots"])

    out = tmp_path / "cut.pdf"
    pdfgen.build_cut_test_pdf(out, layout.apply_spacing({}, "narrow"), None)
    dpi = 600
    pix = pymupdf.open(out)[0].get_pixmap(dpi=dpi)
    s = g["slots"][0]

    def px(x_mm, y_mm):
        return pix.pixel(round(x_mm / 25.4 * dpi), round(y_mm / 25.4 * dpi))

    assert px(s["x"] - 0.2, s["y"] - 0.2) == (255, 255, 255)        # äußerste Ecke: weiß (gerundet)
    assert px(s["x"] + 1.0, s["y"] + 1.0) != (255, 255, 255)        # in der Rundung: Farbe
    assert px(s["x"] + 10, s["y"] - 0.2) != (255, 255, 255)         # gerade Kante: Bleed gedruckt
    # keine Schnittmarken: über der ersten Karte bis zum Blattrand alles weiß
    assert all(px(s["x"], y) == (255, 255, 255) for y in (0.5, 2.0, 4.0))
    lay = layout.apply_spacing({"cut_marks": True}, "narrow")
    assert lay["cut_marks"] and lay["hide_cut_marks"]
    assert not layout.apply_spacing(lay, "seamless")["hide_cut_marks"]
