"""Stil 2: Niedlich / Chibi – runde Köpfe, große Augen, Kawaii-Goblins."""
from mtgprint.symbol_designs._util import mx, mirror  # noqa: F401

STYLE = "Niedlich"

_W = 200

DESIGNS = {
    # Kichernd: zugekniffene ^^-Augen, offenes D-Maul, Ohren schräg nach oben
    "g_cute_1": {
        "name": "Kicher-Goblin",
        "description": "Runder Chibi-Kopf mit zugekniffenen Lachaugen und offenem Kichermaul.",
        "view": (_W, 120),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(60, 42), (30, 28), (0, 12), (12, 42), (34, 66), (54, 86)]),
        ], _W) + [
            ("add", "ellipse", (44, 18, 156, 120)),
            # offenes Lachmaul (untere Halbellipse)
            ("cut", "ellipse", (74, 70, 126, 112)),
            ("add", "rect", (60, 60, 140, 88)),
        ] + mx([
            # ^-Lachaugen
            ("cut", "polygon", [(58, 72), (76, 50), (94, 72), (84, 78), (76, 68), (68, 78)]),
        ], _W),
    },
    # Zwinkernd: ein großes Glanzauge, ein Zwinker-Auge, schiefes Grinsen mit Zahn
    "g_cute_2": {
        "name": "Zwinker-Goblin",
        "description": "Frecher Chibi-Goblin, der mit einem Auge zwinkert und schief grinst.",
        "view": (_W, 120),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(62, 36), (36, 18), (6, 0), (16, 34), (36, 62), (52, 84)]),
        ], _W) + [
            ("add", "ellipse", (44, 18, 156, 120)),
            # linkes Auge offen mit Glanzpunkt
            ("cut", "ellipse", (60, 42, 96, 84)),
            ("add", "ellipse", (65, 49, 79, 63)),
            # rechtes Auge zwinkert (>)
            ("cut", "polygon", [(106, 46), (142, 63), (106, 80), (106, 68), (122, 63), (106, 58)]),
            # schiefes Grinsen
            ("cut", "ellipse", (74, 78, 134, 112)),
            ("add", "ellipse", (70, 70, 138, 98)),
        ],
    },
    # Staunend: Ohren hoch aufgestellt, riesige runde Augen, kleiner o-Mund
    "g_cute_3": {
        "name": "Staun-Goblin",
        "description": "Staunender Chibi-Goblin mit hochgestellten Ohren, Kulleraugen und rundem O-Mund.",
        "view": (180, 130),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(60, 48), (30, 22), (0, 0), (6, 42), (24, 74), (46, 96)]),
            ("cut", "polygon", [(44, 60), (26, 40), (18, 30), (22, 54), (34, 72)]),
        ], 180) + [
            ("add", "ellipse", (36, 30, 144, 130)),
        ] + mx([
            ("cut", "ellipse", (52, 56, 86, 98)),
            ("add", "ellipse", (58, 62, 70, 76)),
        ], 180) + [
            ("cut", "ellipse", (78, 98, 102, 122)),
        ],
    },
    # Schelmisch: waagrecht abstehende Ohren, schräge Lider, schiefes Grinsen mit Zahn
    "g_cute_4": {
        "name": "Schelm-Goblin",
        "description": "Schelmischer Chibi-Goblin mit waagrecht abstehenden Ohren, verschmitztem Blick und schiefem Zahngrinsen.",
        "view": (_W, 116),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(56, 44), (24, 40), (0, 36), (14, 58), (36, 76), (52, 90)]),
        ], _W) + [
            ("add", "ellipse", (44, 12, 156, 116)),
        ] + mx([
            # verschmitzte Augen: Ellipse, oben von schrägem Lid überdeckt
            ("cut", "ellipse", (60, 38, 96, 74)),
            ("add", "polygon", [(56, 30), (100, 30), (100, 60), (56, 50)]),
        ], _W) + [
            # schiefes Grinsen nach rechts mit Zahn
            ("cut", "ellipse", (74, 74, 138, 110)),
            ("add", "ellipse", (64, 66, 128, 92)),
            ("add", "polygon", [(106, 88), (126, 82), (122, 102)]),
        ],
    },
}
