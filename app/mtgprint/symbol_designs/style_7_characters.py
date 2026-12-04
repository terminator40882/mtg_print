"""Stil 7: Goblin-Charaktere mit markantem Accessoire (Tüftler, König, Zauberer, Pirat)."""
from mtgprint.symbol_designs._util import mx, mirror  # noqa: F401

W = 200  # alle Designs sind 200 breit, Mittelachse x = 100


def _tf(ops, oy, s=1.0):
    """Ops vertikal verschieben/skalieren (y' = oy + y*s, x um Mitte skaliert)."""
    out = []
    for op, kind, geo in ops:
        if kind == "polygon":
            geo = [(100 + (x - 100) * s, oy + y * s) for x, y in geo]
        else:
            x0, y0, x1, y1 = geo
            geo = (100 + (x0 - 100) * s, oy + y0 * s, 100 + (x1 - 100) * s, oy + y1 * s)
        out.append((op, kind, geo))
    return out


def _head(eyes=True, mouth=True):
    """Goblinkopf in lokalen Koordinaten: Schädel y 0..84, Kinn bei y 100, Ohrspitzen bei y 14."""
    ops = [
        ("add", "ellipse", (56, 0, 144, 84)),
        ("add", "polygon", [(58, 42), (100, 42), (100, 102), (86, 100), (64, 80)]),
        ("add", "polygon", [(66, 26), (0, 12), (10, 26), (24, 40), (40, 54), (64, 62)]),
    ]
    if eyes:
        ops.append(("cut", "polygon", [(68, 40), (93, 50), (91, 62), (72, 56)]))
    if mouth:
        ops.append(("cut", "polygon", [(74, 72), (100, 76), (100, 86), (86, 85)]))
    return mx(ops, W)


# 1 – Tüftler mit Schutzbrille auf der Stirn
_tinker = _tf(_head(), 22) + mx([
    ("cut", "rect", (50, 16, 100, 52)),                  # Stirn frei für die Brille
    ("add", "rect", (44, 18, 100, 34)),                  # Brillenband
    ("cut", "ellipse", (54, 0, 106, 52)),                # Fuge um die Gläser
    ("add", "ellipse", (60, 4, 100, 44)),                # Brillenfassung
    ("cut", "ellipse", (70, 14, 90, 34)),                # Glas
], W)

# 2 – König mit Zackenkrone
_king = _tf(_head(), 30, 0.94) + mx([
    ("cut", "rect", (50, 26, 100, 50)),                  # Fuge unter der Krone
    ("add", "polygon", [(62, 40), (60, 0), (78, 18), (92, 0), (100, 12), (100, 40)]),
], W)

# 3 – Zauberer mit Spitzhut
_wizard = _tf(_head(), 50, 1.0) + [
    ("cut", "rect", (44, 44, 156, 64)),                   # Fuge unter der Krempe
    ("add", "ellipse", (32, 36, 168, 54)),                # Krempe
    ("add", "polygon", [(66, 44), (134, 44), (124, 16), (158, 0), (104, 4), (84, 22)]),
]

# 4 – Pirat mit Kopftuch und Augenklappe (asymmetrisch)
_pirate = _tf(_head(eyes=False), 22) + [
    ("cut", "rect", (56, 0, 144, 54)),                    # Stirn frei, Fuge unter dem Tuch
    ("add", "polygon", [(56, 41), (62, 18), (82, 4), (118, 4), (138, 18), (144, 41)]),
    ("add", "polygon", [(128, 12), (166, 0), (156, 14), (172, 24), (140, 30)]),  # Knoten-Zipfel
    ("cut", "polygon", [(132, 62), (107, 72), (109, 84), (128, 78)]),            # rechtes Auge
    ("cut", "polygon", [(52, 54), (64, 50), (88, 66), (76, 74)]),                # Klappen-Band
    ("cut", "ellipse", (64, 58, 96, 88)),                                        # Augenklappe
]

STYLE = "Charaktere"
DESIGNS = {
    "g_char_1": {
        "name": "Tüftler",
        "description": "Goblinkopf mit großer Schutzbrille auf der Stirn.",
        "view": (200, 124),
        "height_mm": 2.4,
        "ops": _tinker,
    },
    "g_char_2": {
        "name": "Goblin-König",
        "description": "Goblinkopf mit dreizackiger Krone.",
        "view": (200, 128),
        "height_mm": 2.4,
        "ops": _king,
    },
    "g_char_3": {
        "name": "Zauberer",
        "description": "Goblinkopf mit breitkrempigem, geknicktem Spitzhut.",
        "view": (200, 152),
        "height_mm": 2.4,
        "ops": _wizard,
    },
    "g_char_4": {
        "name": "Pirat",
        "description": "Goblinkopf mit Kopftuch und Augenklappe.",
        "view": (200, 124),
        "height_mm": 2.4,
        "ops": _pirate,
    },
}
