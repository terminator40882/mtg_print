"""Stil "Linie": Goblinköpfe als kräftige Linien-Icons (Kontur) und als Negativraum/Scherenschnitt.

Konturen entstehen durch "add" der äußeren Form und "cut" derselben Form, nach innen versetzt
(``_inset``). Linienstärke ≥ 8 % der view-Höhe, Stege/Aussparungen ≥ 6 %.
"""
from mtgprint.symbol_designs._util import mx, mirror

STYLE = "Linie"


def _inset(pts, d):
    """Konvexes Polygon um d (Zahl oder Liste je Kante pts[i]->pts[i+1]) nach innen versetzen."""
    n = len(pts)
    ds = d if isinstance(d, (list, tuple)) else [d] * n
    area = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    sgn = 1 if area > 0 else -1
    lines = []
    for i in range(n):
        (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % n]
        ex, ey = x1 - x0, y1 - y0
        ln = (ex * ex + ey * ey) ** 0.5
        nx, ny = -ey / ln * sgn, ex / ln * sgn          # Normale nach innen
        lines.append(((x0 + nx * ds[i], y0 + ny * ds[i]), (ex, ey)))
    out = []
    for i in range(n):
        (p, r), (q, s) = lines[i - 1], lines[i]
        den = r[0] * s[1] - r[1] * s[0]
        t = ((q[0] - p[0]) * s[1] - (q[1] - p[1]) * s[0]) / den
        out.append((round(p[0] + t * r[0], 1), round(p[1] + t * r[1], 1)))
    return out


def _sym(left):
    """Linke Hälfte (von oben auf der Mittelachse bis unten auf der Mittelachse) zu vollem Polygon."""
    right = mirror(left[1:-1], W)[::-1]
    return list(left) + right


W, H = 200, 112

# --- 1: durchgehende Kontur – runder Kopf + große Ohren als eine Umrisslinie -------------------
T1 = 12
_E1_OUT = [(2, 2), (92, 26), (80, 100)]                    # Ohr (Basis reicht in den Kopf hinein)
_E1_IN = _inset(_E1_OUT, [T1, 0, T1])
_D1 = [
    ("add", "ellipse", (62, 8, 138, 110)),
    ("add", "polygon", _E1_OUT),
    ("cut", "ellipse", (62 + T1, 8 + T1, 138 - T1, 110 - T1)),
    ("cut", "polygon", _E1_IN),
    ("add", "polygon", [(80, 48), (97, 57), (97, 67), (82, 61)]),     # schräge Augen (gefüllt)
    ("add", "polygon", [(84, 80), (100, 80), (100, 88), (90, 88)]),   # Mund-Strich
]

# --- 2: kantige Kontur – Schild-Kopf als Linie, Ohren als gefüllte Dreiecke ---------------------
T2 = 12
_H2 = _sym([(100, 4), (66, 12), (56, 46), (72, 92), (100, 110)])
_D2 = [
    ("add", "polygon", [(66, 14), (2, 2), (58, 56)]),                 # Ohr (gefüllt)
    ("add", "polygon", _H2),
    ("cut", "polygon", _inset(_H2, T2)),
    ("add", "polygon", [(76, 40), (98, 50), (98, 62), (82, 54)]),     # Auge
    ("add", "rect", (86, 74, 100, 82)),                               # Mund
]

# --- 3: Plakette – Goblin als schwarzer Scherenschnitt in weißer Ellipse -----------------------
_D3 = [
    ("add", "rect", (24, 0, 100, 112)),                               # abgerundetes Rechteck
    ("add", "rect", (0, 24, 100, 88)),
    ("add", "ellipse", (0, 0, 48, 48)),
    ("add", "ellipse", (0, 64, 48, 112)),
    ("cut", "ellipse", (64, 16, 136, 104)),                           # Kopf
    ("cut", "polygon", [(12, 12), (84, 36), (76, 78)]),               # Ohr
    ("add", "polygon", [(76, 50), (96, 58), (96, 68), (80, 62)]),     # Augen weiß
    ("add", "polygon", [(84, 82), (100, 82), (100, 90)]),             # Hauer
]

# --- 4: Scherenschnitt – Silhouette, Ohren durch Schnittfugen abgesetzt, Zackengrinsen ----------
_D4 = [
    ("add", "polygon", _sym([(100, 4), (74, 10), (62, 40), (68, 80), (100, 110)])),
    ("add", "polygon", [(66, 16), (2, 4), (60, 66)]),                 # Ohr
    ("cut", "polygon", [(64, 30), (24, 12), (58, 48)]),               # Ohrmuschel (Kerbe)
    ("cut", "polygon", [(74, 44), (98, 56), (96, 66), (78, 60)]),     # Auge
    ("cut", "polygon", [(74, 78), (100, 82), (100, 96), (84, 92)]),   # Grinsen
    ("add", "polygon", [(84, 79), (94, 80.5), (89, 89)]),             # Zahn
]

DESIGNS = {
    "g_line_1": {
        "name": "Konturkopf",
        "description": "Runder Kopf und große Ohren als eine durchgehende, kräftige Umrisslinie.",
        "view": (W, H), "height_mm": 2.4, "ops": mx(_D1, W),
    },
    "g_line_2": {
        "name": "Schildkontur",
        "description": "Kantiger Schild-Kopf als Linie, die spitzen Ohren als gefüllte Dreiecke.",
        "view": (W, H), "height_mm": 2.4, "ops": mx(_D2, W),
    },
    "g_line_3": {
        "name": "Plakette",
        "description": "Weiße Plakette, aus der der Goblinkopf schwarz ausgeschnitten ist.",
        "view": (W, H), "height_mm": 2.4, "ops": mx(_D3, W),
    },
    "g_line_4": {
        "name": "Scherenschnitt",
        "description": "Silhouette, deren Gesicht nur aus Kerben und Aussparungen entsteht.",
        "view": (W, H), "height_mm": 2.4, "ops": mx(_D4, W),
    },
}
