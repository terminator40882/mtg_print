"""Kleine Schwarz-Weiß-Symbole unten rechts im schwarzen Rand.

Dort, wo ein Wasserzeichen (z.B. "mpcautofill.com") geschwärzt wurde, kann ein kleines
einfarbiges Symbol eingesetzt werden. Welches, bestimmt ein **Symbol-Profil**
(Einstellungen → Symbol); es gilt global für alle Karten (Vorschau, PDF, Druck).

Formen sind als Vektoren in einem eigenen Koordinatensystem (``VIEW``) beschrieben und
werden in genau der Auflösung des Kartenbildes gerastert (mit Kantenglättung) – das
Symbol bleibt so auch bei 2–3 mm Höhe scharf.
"""
from __future__ import annotations

import functools
import io

from PIL import Image, ImageDraw

# ---------------------------------------------------------------------------
# Formen: Liste von (Operation, Primitive). "add" = weiß (Symbol), "cut" = schwarz
# (ausgespart). Koordinaten im Rahmen VIEW = (Breite, Höhe), y nach unten.
# ---------------------------------------------------------------------------
def _mirror(points, width):
    return [(width - x, y) for x, y in points]


def _mx(ops, width):
    """Ops um eine an der senkrechten Mittelachse gespiegelte Kopie ergänzen (symmetrische Formen)."""
    out = []
    for op, kind, geo in ops:
        out.append((op, kind, geo))
        if kind == "polygon":
            out.append((op, kind, _mirror(geo, width)))
        elif kind == "ellipse":
            x0, y0, x1, y1 = geo
            out.append((op, kind, (width - x1, y0, width - x0, y1)))
    return out


_GW, _GH = 200, 112
_GOBLIN_LEFT_EAR = [(74, 40), (40, 30), (2, 6), (24, 40), (44, 60), (72, 70)]
_GOBLIN_LEFT_EAR_CUT = [(62, 52), (36, 38), (54, 57)]
_GOBLIN_LEFT_EYE = [(70, 56), (94, 64), (92, 71), (74, 68)]
_GOBLIN_MOUTH = [(74, 82), (126, 82), (116, 92), (84, 92)]
_GOBLIN_FANGS = [[(84, 82), (92, 82), (88, 89)], [(108, 82), (116, 82), (112, 89)]]

SHAPES: dict[str, dict] = {
    # Frontal: runder Schädel, riesige spitze Ohren mit Ohrmuschel, böse Augen, Hauer
    "goblin": {
        "view": (_GW, _GH),
        "ops": [
            ("add", "ellipse", (62, 12, 138, 86)),                                   # Schädel
            ("add", "polygon", [(64, 60), (136, 60), (124, 96), (100, 110), (76, 96)]),  # Kiefer/Kinn
            ("add", "polygon", _GOBLIN_LEFT_EAR),                                    # große spitze Ohren
            ("add", "polygon", _mirror(_GOBLIN_LEFT_EAR, _GW)),
            ("cut", "polygon", _GOBLIN_LEFT_EAR_CUT),                                # Ohrmuschel
            ("cut", "polygon", _mirror(_GOBLIN_LEFT_EAR_CUT, _GW)),
            ("cut", "polygon", _GOBLIN_LEFT_EYE),                                    # böse, schräge Augen
            ("cut", "polygon", _mirror(_GOBLIN_LEFT_EYE, _GW)),
            ("cut", "polygon", _GOBLIN_MOUTH),                                       # Grinsen …
            ("add", "polygon", _GOBLIN_FANGS[0]),                                    # … mit Hauern
            ("add", "polygon", _GOBLIN_FANGS[1]),
        ],
    },
    # Seitenansicht nach links: lange Hakennase, ein großes nach hinten gerichtetes Ohr
    "goblin_side": {
        "view": (168, 112),
        "ops": [
            ("add", "ellipse", (52, 10, 132, 84)),                                   # Schädel
            ("add", "polygon", [(56, 56), (126, 60), (116, 96), (90, 108), (66, 102), (54, 84)]),  # Kiefer
            ("add", "polygon", [(64, 38), (34, 50), (2, 70), (30, 66), (60, 66)]),   # Hakennase
            ("add", "polygon", [(112, 30), (140, 18), (166, 2), (150, 34), (126, 66)]),  # Ohr nach hinten
            ("cut", "polygon", [(122, 40), (150, 18), (138, 40), (126, 54)]),        # Ohrmuschel
            ("cut", "polygon", [(64, 34), (88, 42), (86, 50), (68, 46)]),            # Auge
            ("cut", "polygon", [(58, 80), (92, 78), (86, 88), (62, 88)]),            # Maul
            ("add", "polygon", [(66, 80), (74, 80), (70, 88)]),                      # Hauer
        ],
    },
    # Mit Spitzhelm: Helm durch schmale schwarze Fuge vom Gesicht getrennt, Ohren darunter
    "goblin_helmet": {
        "view": (200, 124),
        "ops": _mx([
            ("add", "ellipse", (64, 24, 136, 98)),                                   # Kopf
            ("add", "polygon", [(66, 72), (100, 72), (100, 122), (90, 120), (78, 108)]),  # Kinn
            ("add", "polygon", [(72, 54), (40, 46), (2, 26), (26, 58), (48, 74), (72, 82)]),  # Ohr
            ("add", "ellipse", (58, 18, 142, 62)),                                   # Helm (breiter als der Kopf)
            ("cut", "polygon", [(56, 50), (100, 50), (100, 56), (60, 56)]),          # Helmfuge
            ("add", "polygon", [(91, 24), (100, 0), (100, 24)]),                     # Helmspitze
            ("cut", "polygon", [(72, 66), (94, 72), (92, 79), (76, 76)]),            # Augen
            ("cut", "polygon", [(78, 92), (100, 92), (100, 101), (86, 101)]),        # Maul
            ("add", "polygon", [(86, 92), (93, 92), (89.5, 99)]),                    # Hauer
        ], 200),
    },
    # Frecher Goblin: breites Grinsen voller Zähne, große runde Augen, hängende Ohren
    "goblin_grin": {
        "view": (200, 108),
        "ops": _mx([
            ("add", "ellipse", (58, 8, 142, 104)),                                   # Kopf
            ("add", "polygon", [(66, 46), (24, 50), (2, 78), (36, 72), (70, 70)]),   # hängendes Ohr
            ("cut", "polygon", [(58, 56), (30, 60), (18, 70), (40, 66), (60, 64)]),  # Ohrmuschel
            ("cut", "ellipse", (70, 30, 94, 54)),                                    # großes Auge
            ("add", "ellipse", (80, 38, 90, 48)),                                    # Pupille
            ("cut", "polygon", [(66, 64), (100, 70), (100, 94), (80, 90)]),          # breites Grinsen
            ("add", "polygon", [(74, 69), (82, 70), (78, 77)]),                      # Zähne oben
            ("add", "polygon", [(88, 71), (96, 72), (92, 79)]),
            ("add", "polygon", [(86, 90), (93, 92), (90, 85)]),                      # Zähne unten
        ], 200),
    },
    # Totenkopf
    "skull": {
        "view": (120, 128),
        "ops": _mx([
            ("add", "ellipse", (8, 2, 112, 98)),                                     # Schädel
            ("add", "polygon", [(30, 80), (60, 80), (60, 126), (36, 124), (30, 112)]),  # Kiefer
            ("cut", "ellipse", (22, 40, 54, 72)),                                    # Augenhöhle
            ("cut", "polygon", [(60, 74), (52, 92), (60, 92)]),                      # Nase
            ("cut", "polygon", [(41, 106), (47, 106), (47, 126), (41, 126)]),        # Zahnlücken
            ("cut", "polygon", [(57, 106), (60, 106), (60, 126), (57, 126)]),
        ], 120),
    },
    # Drachenkopf nach links: lange Schnauze, zwei geschwungene Hörner, Auge, Nüster
    "dragon": {
        "view": (184, 112),
        "ops": [
            ("add", "ellipse", (96, 30, 160, 92)),                                   # Hinterkopf
            ("add", "polygon", [(110, 34), (44, 44), (2, 56), (6, 68), (40, 70), (104, 84)]),  # Oberkiefer
            ("add", "polygon", [(104, 78), (64, 90), (28, 100), (50, 108), (112, 104), (140, 92)]),  # Unterkiefer
            ("cut", "polygon", [(6, 68), (40, 70), (104, 80), (64, 90), (28, 100), (10, 90)]),  # offenes Maul
            ("add", "polygon", [(24, 68), (32, 69), (28, 80)]),                      # Reißzähne
            ("add", "polygon", [(52, 72), (60, 73), (56, 84)]),
            ("add", "polygon", [(126, 36), (150, 10), (182, 0), (162, 20), (148, 46)]),  # Horn hinten
            ("add", "polygon", [(106, 38), (114, 14), (134, 2), (126, 22), (124, 42)]),  # Horn vorne
            ("add", "polygon", [(150, 54), (176, 46), (170, 60), (184, 66), (160, 76)]),  # Nackenzacken
            ("cut", "polygon", [(80, 54), (108, 48), (104, 58), (88, 60)]),          # böses Auge
            ("cut", "ellipse", (12, 52, 20, 58)),                                    # Nüster
        ],
    },
    # Flamme mit ausgesparter Innenflamme
    "flame": {
        "view": (100, 140),
        "ops": [
            ("add", "polygon", [(50, 0), (60, 26), (80, 40), (94, 70), (88, 106), (70, 132), (50, 140),
                                (30, 132), (10, 106), (6, 74), (20, 50), (30, 64), (34, 34)]),
            ("cut", "polygon", [(52, 62), (64, 86), (68, 110), (58, 126), (42, 126), (32, 110), (38, 88), (46, 96)]),
        ],
    },
    # Krone mit drei Zacken
    "crown": {
        "view": (150, 104),
        "ops": _mx([
            ("add", "polygon", [(6, 22), (36, 62), (75, 6), (75, 92), (14, 92)]),    # Zacken + Reif
            ("add", "ellipse", (0, 8, 16, 24)),                                      # Kugeln auf den Zacken
            ("add", "ellipse", (66, 0, 84, 18)),
            ("add", "polygon", [(14, 96), (75, 96), (75, 104), (14, 104)]),          # Sockel
            ("cut", "ellipse", (30, 72, 42, 84)),                                    # Edelsteine
            ("cut", "ellipse", (69, 70, 81, 82)),
        ], 150),
    },
}

# ---------------------------------------------------------------------------
# Vorgefertigte Profile (Auswahl in Einstellungen → Symbol)
# height_mm: Symbolhöhe auf der Karte (wird verkleinert, falls der Rand schmaler ist)
# gray: Helligkeit (255 = reines Weiß; MPC-Wasserzeichen sind ähnlich hellgrau)
# align: "right" = rechtsbündig dort, wo das Wasserzeichen stand; "center" = mittig darauf
# ---------------------------------------------------------------------------
def _p(name: str, description: str, shape: str, height_mm: float, gray: int = 235, align: str = "right") -> dict:
    return {"name": name, "description": description, "shape": shape, "height_mm": height_mm,
            "gray": gray, "align": align}


PROFILES: dict[str, dict] = {
    "none": {"name": "Kein Symbol", "shape": None},
    "goblin": _p("Goblinkopf", "Frontal, große spitze Ohren, böse Augen und Hauer.", "goblin", 2.4),
    "goblin_side": _p("Goblin seitlich", "Profil mit Hakennase und langem, nach hinten gerichtetem Ohr.",
                      "goblin_side", 2.4),
    "goblin_helmet": _p("Goblin mit Helm", "Spitzhelm, darunter die großen Ohren.", "goblin_helmet", 2.6),
    "goblin_grin": _p("Goblin grinsend", "Große runde Augen, breites Grinsen, hängende Ohren.", "goblin_grin", 2.4),
    "skull": _p("Totenkopf", "Schlichter Schädel.", "skull", 2.4),
    "dragon": _p("Drachenkopf", "Seitlich, lange Schnauze und zwei Hörner.", "dragon", 2.6),
    "flame": _p("Flamme", "Flamme mit ausgesparter Innenflamme.", "flame", 2.6),
    "crown": _p("Krone", "Drei Zacken mit Kugeln.", "crown", 2.2),
}
for _k, _v in PROFILES.items():  # Gruppierung in der Auswahl
    _v.setdefault("style", "Klassisch" if _k.startswith("goblin") else ("" if _k == "none" else "Weitere Motive"))


def _register_designs() -> None:
    """Goblin-Designs aus symbol_designs/ als Formen und Profile übernehmen."""
    from . import symbol_designs
    for style, designs in symbol_designs.load():
        for did, d in designs.items():
            if did in SHAPES or did in PROFILES:
                continue
            SHAPES[did] = {"view": tuple(d["view"]), "ops": d["ops"]}
            PROFILES[did] = {**_p(d["name"], d.get("description", ""), did, float(d.get("height_mm", 2.4))),
                             "style": style}


_register_designs()
DEFAULT_PROFILE = "none"
SHAPE_VERSION = 1           # erhöhen, wenn sich eine Form ändert (PDF-Cache)
SIZE_RANGE_MM = (1.4, 3.0)   # erlaubte Höhe in den Einstellungen

# Fester Platz auf JEDER Karte (Originalausrichtung, ab Schnittkante gemessen): Das Symbol steht
# rechtsbündig 3,2 mm vor der rechten Kante (bündig unter dem rechten Rahmenrand) und 0,7 mm über
# der unteren Kante, 1,8 mm hoch. Gemessen an 41 MPC-Fill-Bildern verschiedener Ersteller: Bei
# 1,8 mm bleibt es bei allen üblichen Rahmen unter der Stärke/Widerstand-Box bzw. dem
# Loyalitäts-Schild (deren Unterkante liegt ≥ 2,8 mm über der Schnittkante).
SLOT_RIGHT_MM = 3.2
SLOT_BOTTOM_MM = 0.7
DEFAULT_HEIGHT_MM = 1.8
SLOT_MARGIN_MM = 0.25        # so viel Rand rings um das Symbol muss ebenfalls frei sein


def get_profile(symbol_settings: dict | None) -> dict | None:
    """Aktives Profil (mit Einstellungs-Overrides) oder None, wenn kein Symbol gewählt ist."""
    s = symbol_settings or {}
    prof = PROFILES.get(s.get("profile") or DEFAULT_PROFILE)
    if not prof or not prof.get("shape"):
        return None
    out = {"id": s.get("profile"), **prof, "height_mm": DEFAULT_HEIGHT_MM}
    h = s.get("height_mm")
    if isinstance(h, (int, float)) and h > 0:
        out["height_mm"] = max(SIZE_RANGE_MM[0], min(float(h), SIZE_RANGE_MM[1]))
    return out


# Im Reiter "Layout" pro Projekt wählbar (vorerst nur diese beiden; "goblin" = Klassisch · Goblinkopf)
SELECTABLE = {"none": "Nichts", "goblin": "Goblin"}


def project_symbol(key: str | None) -> dict | None:
    """Symbol-Profil für ein Projekt (feste Standardhöhe) oder None für "Nichts"."""
    return get_profile({"profile": key}) if key in PROFILES else None


def slot_box(profile: dict, fx: float, fy: float, card_w_mm: float, card_h_mm: float) -> tuple:
    """Fester Platz des Symbols als Bildanteile (x0, y0, x1, y1) – auf allen Karten gleich.

    ``fx``/``fy``: Bleed-Anteile, ``card_*_mm``: Kartenmaße, beides in derselben Ausrichtung."""
    mx = (1 - 2 * fx) / card_w_mm      # Bildanteil je mm
    my = (1 - 2 * fy) / card_h_mm
    h = float(profile["height_mm"])
    w = h * aspect(profile["shape"])
    x1 = 1 - fx - SLOT_RIGHT_MM * mx
    y1 = 1 - fy - SLOT_BOTTOM_MM * my
    return (x1 - w * mx, y1 - h * my, x1, y1)


def aspect(shape: str) -> float:
    """Breite / Höhe der Form."""
    w, h = SHAPES[shape]["view"]
    return w / h


@functools.lru_cache(maxsize=64)
def render_mask(shape: str, height_px: int, supersample: int = 4) -> Image.Image:
    """Form als Graustufen-Maske ("L", 255 = Symbol) in ``height_px`` Höhe, kantengeglättet."""
    spec = SHAPES[shape]
    vw, vh = spec["view"]
    height_px = max(4, int(height_px))
    width_px = max(4, round(height_px * vw / vh))
    k = height_px * supersample / vh
    big = Image.new("L", (width_px * supersample, height_px * supersample), 0)
    d = ImageDraw.Draw(big)
    for op, kind, geo in spec["ops"]:
        fill = 255 if op == "add" else 0
        if kind == "polygon":
            d.polygon([(x * k, y * k) for x, y in geo], fill=fill)
        elif kind == "ellipse":
            x0, y0, x1, y1 = geo
            d.ellipse((x0 * k, y0 * k, x1 * k, y1 * k), fill=fill)
        elif kind == "rect":
            x0, y0, x1, y1 = geo
            d.rectangle((x0 * k, y0 * k, x1 * k - 1, y1 * k - 1), fill=fill)
    return big.resize((width_px, height_px), Image.Resampling.LANCZOS)


def preview_png(profile_id: str, height_px: int = 120, pad: int = 16) -> bytes:
    """Symbol weiß auf Schwarz (wie auf der Karte) – für die Profil-Vorschau."""
    prof = PROFILES.get(profile_id)
    if not prof or not prof.get("shape"):
        raise KeyError(profile_id)
    return preview_png_shape(prof["shape"], height_px, prof.get("gray", 255), pad)


def preview_png_shape(shape: str, height_px: int, gray: int = 235, pad: int = 16) -> bytes:
    m = render_mask(shape, height_px)
    im = Image.new("RGB", (m.width + 2 * pad, m.height + 2 * pad), (0, 0, 0))
    im.paste(Image.new("RGB", m.size, (gray, gray, gray)), (pad, pad), m)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def cache_key(profile: dict | None) -> list | None:
    """Was am Symbol das fertige Kartenbild verändert (für den PDF-Bildcache)."""
    if not profile:
        return None
    return [profile.get("shape"), round(float(profile.get("height_mm", 0)), 2), profile.get("gray"),
            SLOT_RIGHT_MM, SLOT_BOTTOM_MM, SLOT_MARGIN_MM, SHAPE_VERSION, "fest"]


# ---------------------------------------------------------------------------
# Beispiel: Kartenausschnitt unten rechts (vorher / nachher) für die Profil-Vorschau
# ---------------------------------------------------------------------------
def demo_card() -> Image.Image:
    """Beispielkarte im MPC-Format (600 DPI, schwarzer Rand) mit "mpcautofill.com" unten rechts."""
    from PIL import ImageFont

    W, H, B = 1644, 2244, 72          # 63 × 88 mm + 0,12" Bleed bei 600 DPI
    frame_bottom = 2062                # Unterkante Rahmen, darunter ≈ 4,6 mm schwarzer Rand
    im = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((143, 143, 1501, frame_bottom), 18, fill=(158, 52, 34))         # roter Rahmen
    d.rectangle((182, 300, 1462, 1380), fill=(92, 70, 52))                              # Bild
    d.rectangle((182, 1410, 1462, 1480), fill=(214, 168, 140))                          # Typzeile
    d.rectangle((182, 1505, 1462, 2025), fill=(234, 224, 200))                          # Textbox
    f_rule, f_small = ImageFont.load_default(size=46), ImageFont.load_default(size=27)
    d.text((215, 1418), "Creature — Goblin Warrior", fill=(20, 20, 20), font=f_rule)
    d.text((215, 1540), "Haste", fill=(20, 20, 20), font=f_rule)
    d.text((215, 1610), "When this creature enters, it deals", fill=(20, 20, 20), font=f_rule)
    d.text((215, 1665), "1 damage to any target.", fill=(20, 20, 20), font=f_rule)
    d.rounded_rectangle((1290, 1988, 1478, 2086), 22, fill=(234, 224, 200), outline=(158, 52, 34), width=8)
    d.text((1384, 2038), "2/1", fill=(10, 10, 10), font=ImageFont.load_default(size=58), anchor="mm",
           stroke_width=2, stroke_fill=(10, 10, 10))                                   # Stärke/Widerstand
    d.text((215, 2078), "0145 C", fill=(236, 236, 236), font=f_small)                   # Sammlerinfos
    d.text((215, 2110), "M21 • EN  Jane Doe", fill=(236, 236, 236), font=f_small)
    d.text((1462, 2128), "mpcautofill.com", fill=(205, 205, 205), font=f_small, anchor="rs")  # Wasserzeichen
    return im


def demo_png(symbol_settings: dict | None, width: int = 760) -> bytes:
    """Kartenausschnitt unten rechts der Beispielkarte: vorher / nachher (Schwärzen + Symbol)."""
    import tempfile
    from pathlib import Path

    from . import imaging

    card = demo_card()
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "demo.png"
        card.save(p)
        after = imaging.prepare(p, {"bleed_mode": "mpc"}, symbol=get_profile(symbol_settings)).image
    W, H = card.size
    box = (round(W * 0.48), round(H * 0.855), W, H)
    crops = []
    for im in (card, after):
        im = im.copy()
        # Schnittkante (63 × 88 mm, Ecken 3 mm Radius) dünn gestrichelt markieren
        _dashed_round_rect(ImageDraw.Draw(im), (72, 72, W - 73, H - 73), 71, (110, 110, 110), 3)
        crops.append(im.crop(box))
    scale = width / crops[0].width
    crops = [c.resize((width, round(c.height * scale)), Image.Resampling.LANCZOS) for c in crops]
    font = _font(18)
    label_h, gap = 30, 10
    out = Image.new("RGB", (width, 2 * (crops[0].height + label_h) + gap), (245, 245, 245))
    d = ImageDraw.Draw(out)
    y = 0
    name = (get_profile(symbol_settings) or {}).get("name", "kein Symbol")
    for title, c in (("Vorher: Wasserzeichen „mpcautofill.com“ (gestrichelt = Schnittkante)", crops[0]),
                     (f"Nachher: geschwärzt + Symbol-Profil „{name}“", crops[1])):
        d.text((6, y + 6), title, fill=(40, 40, 40), font=font)
        out.paste(c, (0, y + label_h))
        y += label_h + c.height + gap
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def _font(size: int):
    """Schrift mit Umlauten, falls vorhanden (DejaVu), sonst Pillows eingebaute Schrift."""
    from PIL import ImageFont
    for name in ("DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def _dashed_round_rect(d: ImageDraw.ImageDraw, box, r: int, color, width: int, dash: int = 14) -> None:
    """Gestrichelte Linie entlang eines Rechtecks mit runden Ecken."""
    import math
    x0, y0, x1, y1 = box
    pts = []
    for cx, cy, a0 in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
        pts += [(cx + r * math.cos(math.radians(a0 + t)), cy + r * math.sin(math.radians(a0 + t))) for t in range(0, 91, 5)]
    pts.append(pts[0])
    on, acc = True, 0.0
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        seg = math.hypot(bx - ax, by - ay)
        pos = 0.0
        while pos < seg:
            step = min(dash - acc, seg - pos)
            if on:
                t0, t1 = pos / seg, (pos + step) / seg
                d.line((ax + (bx - ax) * t0, ay + (by - ay) * t0, ax + (bx - ax) * t1, ay + (by - ay) * t1),
                       fill=color, width=width)
            pos += step
            acc += step
            if acc >= dash:
                on, acc = not on, 0.0


# Mit diesem Profil wird je Karte geprüft, ob unten rechts Platz für das Symbol ist (Vorschau-Overlay)
PLACEMENT_PROFILE = project_symbol("goblin")


def overlay_png(profile_id: str, height_px: int = 96) -> bytes:
    """Symbol als transparentes PNG (ohne Rand) – für die Einblendung in der Vorschau."""
    prof = PROFILES.get(profile_id)
    if not prof or not prof.get("shape"):
        raise KeyError(profile_id)
    m = render_mask(prof["shape"], height_px)
    g = int(prof.get("gray", 255))
    im = Image.new("RGBA", m.size, (g, g, g, 0))
    im.putalpha(m)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()
