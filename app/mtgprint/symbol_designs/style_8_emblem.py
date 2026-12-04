"""Stil 8: Emblem / Siegel / Wappen – Goblinkopf in einer Rahmenform."""
import math

from mtgprint.symbol_designs._util import mx, mirror  # noqa: F401

# Goblinkopf in Einheitskoordinaten (Kopfmitte = 0,0; Kopf ca. 1,0 breit, 1,3 hoch), linke Hälfte.
_HEAD = [(0, -0.60), (-0.30, -0.56), (-0.50, -0.38), (-0.56, -0.08), (-0.50, 0.22),
         (-0.32, 0.46), (-0.10, 0.62), (0, 0.64)]
_EAR = [(-0.40, -0.40), (-1.14, -1.00), (-0.54, 0.10)]
_EYE = [(-0.46, -0.22), (-0.05, -0.04), (-0.08, 0.14), (-0.42, 0.06)]
_MOUTH = [(-0.32, 0.28), (0, 0.28), (0, 0.46), (-0.18, 0.46)]


def _t(pts, cx, cy, s, ex=1.0):
    return [(cx + x * s * ex, cy + y * s) for x, y in pts]


def _goblin(W, cx, cy, s, head_op, face_op, ears=True, ear_x=1.0, face=True, mouth=True):
    ops = [(head_op, "polygon", _t(_HEAD, cx, cy, s))]
    if ears:
        ops.append((head_op, "polygon", _t(_EAR, cx, cy, s, ear_x)))
    if face:
        ops.append((face_op, "polygon", _t(_EYE, cx, cy, s)))
        if mouth:
            ops.append((face_op, "polygon", _t(_MOUTH, cx, cy, s)))
    return mx(ops, W)


def _star(cx, cy, r_out, r_in, n, rot=-math.pi / 2):
    pts = []
    for i in range(2 * n):
        r = r_out if i % 2 == 0 else r_in
        a = rot + i * math.pi / n
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


# 1 – Medaille: weiße Scheibe, schwarzer Goblin, Ohren kerben den Rand ein
_W1, _H1 = 120, 120
_D1 = [("add", "ellipse", (0, 0, 120, 120))] + _goblin(_W1, 60, 70, 50, "cut", "add")

# 2 – Wappenschild: Schildumriss, weißer Goblin, Ohren ragen seitlich heraus
_W2, _H2 = 150, 130
_SHIELD_O = [(75, 0), (26, 0), (26, 72), (38, 102), (75, 130)]
_SHIELD_I = [(75, 12), (38, 12), (38, 70), (48, 94), (75, 114)]
_D2 = mx([("add", "polygon", _SHIELD_O), ("cut", "polygon", _SHIELD_I)], _W2) \
    + _goblin(_W2, 75, 60, 50, "add", "cut", ear_x=1.3)

# 3 – Raute: Rauten-Umriss, weißer Goblin, Ohren stoßen schräg nach oben durch den Rahmen
_W3, _H3 = 130, 130
_D3 = mx([("add", "polygon", [(65, 0), (0, 65), (65, 130)]),
          ("cut", "polygon", [(65, 16), (16, 65), (65, 114)])], _W3) \
    + _goblin(_W3, 65, 70, 44, "add", "cut", ear_x=1.3)

# 4 – Siegel: Zackenrand, schwarzes Innenfeld, weißer Goblin, Ohren stoßen in den Rand
_W4, _H4 = 120, 120
_D4 = [("add", "polygon", _star(60, 60, 60, 53, 14)),
       ("cut", "ellipse", (15, 15, 105, 105))] \
    + _goblin(_W4, 60, 66, 42, "add", "cut", ear_x=1.1, mouth=False)

STYLE = "Emblem"
DESIGNS = {
    "g_emblem_1": {
        "name": "Goblin-Medaille",
        "description": "Weiße Münze mit schwarzem Goblin-Scherenschnitt, dessen Ohren den Rand einkerben.",
        "view": (_W1, _H1), "height_mm": 2.3, "ops": _D1,
    },
    "g_emblem_2": {
        "name": "Goblin-Wappenschild",
        "description": "Weißer Goblinkopf in einem Wappenschild-Umriss, die Ohren stechen seitlich hinaus.",
        "view": (_W2, _H2), "height_mm": 2.3, "ops": _D2,
    },
    "g_emblem_3": {
        "name": "Goblin-Raute",
        "description": "Weißer Goblinkopf in einem Rauten-Umriss, die spitzen Ohren stoßen schräg nach oben durch den Rahmen.",
        "view": (_W3, _H3), "height_mm": 2.3, "ops": _D3,
    },
    "g_emblem_4": {
        "name": "Goblin-Siegel",
        "description": "Gezacktes Siegel mit schwarzem Innenfeld, darin ein weißer Goblin, dessen Ohren in den Rand stoßen.",
        "view": (_W4, _H4), "height_mm": 2.3, "ops": _D4,
    },
}
