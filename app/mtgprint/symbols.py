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


_GW, _GH = 200, 112
_GOBLIN_LEFT_EAR = [(74, 40), (40, 30), (2, 6), (24, 40), (44, 60), (72, 70)]
_GOBLIN_LEFT_EAR_CUT = [(62, 52), (36, 38), (54, 57)]
_GOBLIN_LEFT_EYE = [(70, 56), (94, 64), (92, 71), (74, 68)]
_GOBLIN_MOUTH = [(74, 82), (126, 82), (116, 92), (84, 92)]
_GOBLIN_FANGS = [[(84, 82), (92, 82), (88, 89)], [(108, 82), (116, 82), (112, 89)]]

SHAPES: dict[str, dict] = {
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
}

# ---------------------------------------------------------------------------
# Vorgefertigte Profile (Auswahl in Einstellungen → Symbol)
# ---------------------------------------------------------------------------
PROFILES: dict[str, dict] = {
    "none": {"name": "Kein Symbol", "shape": None},
    "goblin": {
        "name": "Goblinkopf",
        "description": "Minimalistischer Goblinkopf mit großen spitzen Ohren, weiß auf dem schwarzen Rand.",
        "shape": "goblin",
        "height_mm": 2.4,    # Symbolhöhe auf der Karte (wird verkleinert, falls der Rand schmaler ist)
        "gray": 235,         # Helligkeit (255 = reines Weiß; MPC-Wasserzeichen sind ähnlich hellgrau)
        "align": "right",    # "right": rechtsbündig dort, wo das Wasserzeichen stand; "center": mittig darauf
    },
}
DEFAULT_PROFILE = "none"
SHAPE_VERSION = 1           # erhöhen, wenn sich eine Form ändert (PDF-Cache)
MIN_HEIGHT_MM = 1.4          # kleiner wird nichts gedruckt (nicht mehr erkennbar)
SIZE_RANGE_MM = (1.4, 4.0)   # erlaubte Höhe in den Einstellungen


def get_profile(symbol_settings: dict | None) -> dict | None:
    """Aktives Profil (mit Einstellungs-Overrides) oder None, wenn kein Symbol gewählt ist."""
    s = symbol_settings or {}
    prof = PROFILES.get(s.get("profile") or DEFAULT_PROFILE)
    if not prof or not prof.get("shape"):
        return None
    out = {"id": s.get("profile"), **prof}
    h = s.get("height_mm")
    if isinstance(h, (int, float)) and h > 0:
        out["height_mm"] = max(SIZE_RANGE_MM[0], min(float(h), SIZE_RANGE_MM[1]))
    return out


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
    return big.resize((width_px, height_px), Image.Resampling.LANCZOS)


def preview_png(profile_id: str, height_px: int = 120, pad: int = 16) -> bytes:
    """Symbol weiß auf Schwarz (wie auf der Karte) – für die Profil-Vorschau."""
    prof = PROFILES.get(profile_id)
    if not prof or not prof.get("shape"):
        raise KeyError(profile_id)
    m = render_mask(prof["shape"], height_px)
    im = Image.new("RGB", (m.width + 2 * pad, m.height + 2 * pad), (0, 0, 0))
    g = prof.get("gray", 255)
    im.paste(Image.new("RGB", m.size, (g, g, g)), (pad, pad), m)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def cache_key(profile: dict | None) -> list | None:
    """Was am Symbol das fertige Kartenbild verändert (für den PDF-Bildcache)."""
    if not profile:
        return None
    return [profile.get("shape"), round(float(profile.get("height_mm", 0)), 2), profile.get("gray"),
            profile.get("align"), SHAPE_VERSION]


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
