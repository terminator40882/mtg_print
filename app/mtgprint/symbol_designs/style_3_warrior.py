"""Symbol-Designs Stil 3: Grimmige Goblin-Krieger."""
from mtgprint.symbol_designs._util import mx, mirror  # noqa: F401

W = 200

STYLE = "Krieger"
DESIGNS = {
    "g_war_1": {
        "name": "Hauer-Grimm",
        "description": "Kantiger Goblinkopf mit schwerem Kinn, eingekerbten Spitzohren, schräg-bösen Augen und zwei Hauern im Maul.",
        "view": (200, 112),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(72, 34), (0, 8), (24, 38), (12, 46), (66, 76)]),
            ("add", "polygon", [(100, 6), (76, 10), (60, 26), (54, 52), (60, 82), (78, 106), (100, 112)]),
            ("cut", "polygon", [(64, 44), (96, 56), (93, 66), (68, 60)]),
            ("cut", "polygon", [(68, 78), (100, 84), (100, 102), (78, 98)]),
            ("add", "polygon", [(74, 100), (88, 100), (76, 74)]),
        ], W),
    },
    "g_war_2": {
        "name": "Irokesen-Krieger",
        "description": "Goblin mit gezacktem Irokesenkamm, gekerbten Ohren, Kriegsbemalung über den Augen und Reißzähnen.",
        "view": (200, 112),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(78, 36), (82, 8), (90, 22), (96, 0), (100, 12), (100, 36)]),
            ("add", "polygon", [(68, 46), (0, 12), (64, 86)]),
            ("cut", "polygon", [(14, 8), (28, 35), (42, 14)]),
            ("add", "ellipse", (56, 22, 144, 112)),
            ("cut", "polygon", [(66, 52), (100, 52), (100, 76), (68, 72)]),
            ("add", "polygon", [(72, 58), (96, 64), (94, 70), (74, 66)]),
            ("cut", "polygon", [(72, 84), (100, 88), (100, 102), (80, 98)]),
            ("add", "polygon", [(82, 85), (92, 87), (88, 98)]),
        ], W),
    },
    "g_war_3": {
        "name": "Hörnerhelm",
        "description": "Goblin unter einem breiten Hörnerhelm mit Nasenschutz, darunter weit abstehende Ohren und ein fletschendes Maul.",
        "view": (200, 112),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(56, 30), (28, 20), (12, 0), (28, 4), (44, 12), (64, 16)]),
            ("add", "ellipse", (44, 4, 156, 90)),
            ("cut", "rect", (30, 46, 170, 112)),
            ("add", "polygon", [(70, 64), (0, 52), (66, 94)]),
            ("add", "ellipse", (62, 54, 138, 112)),
            ("add", "rect", (93, 44, 100, 70)),
            ("cut", "polygon", [(68, 60), (92, 66), (90, 76), (70, 70)]),
            ("cut", "polygon", [(76, 86), (100, 88), (100, 104), (82, 102)]),
            ("add", "polygon", [(80, 103), (91, 103), (84, 86)]),
        ], W),
    },
    "g_war_4": {
        "name": "Einaug",
        "description": "Einäugiger Goblin mit Augenklappe samt Riemen, zerfetzten Ohren, wütendem Auge und Hauer-Grinsen.",
        "view": (200, 112),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(70, 40), (0, 20), (18, 38), (6, 46), (28, 54), (20, 62), (66, 86)]),
            ("add", "ellipse", (54, 6, 146, 112)),
            ("cut", "polygon", [(68, 82), (100, 86), (100, 102), (76, 98)]),
            ("add", "polygon", [(72, 99), (84, 99), (76, 78)]),
        ], W) + [
            ("cut", "polygon", [(56, 66), (62, 74), (142, 22), (132, 14)]),
            ("cut", "ellipse", (64, 48, 98, 76)),
            ("cut", "polygon", [(106, 50), (134, 58), (131, 68), (108, 64)]),
        ],
    },
}
