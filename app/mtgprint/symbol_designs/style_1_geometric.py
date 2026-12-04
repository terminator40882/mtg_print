"""Goblinkopf-Symbole im Stil "Geometrisch / Low-Poly": nur gerade Kanten, Facetten durch Fugen getrennt."""
from mtgprint.symbol_designs._util import mx, mirror  # noqa: F401

STYLE = "Geometrisch"

_W1 = 200
_W2 = 200
_W3 = 184
_W4 = 196

DESIGNS = {
    "g_geo_1": {
        "name": "Facetten-Goblin",
        "description": "Sechseckiger Kopf mit waagerecht abstehenden, Dreiecksohren, durch Fugen getrennt, schräge Augen und gezacktes Maul.",
        "view": (_W1, 112),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(54, 26), (0, 4), (52, 70)]),                     # Ohr
            ("add", "polygon", [(100, 4), (72, 12), (60, 44), (68, 82), (86, 104), (100, 110)]),  # Kopf
            ("cut", "polygon", [(61, 14), (69, 14), (56, 44), (64, 84), (56, 84), (48, 44)]),     # Fuge Ohr/Kopf
            ("cut", "polygon", [(70, 44), (94, 54), (92, 64), (74, 60)]),         # Auge
            ("cut", "polygon", [(74, 78), (100, 84), (100, 96), (88, 90), (82, 94)]),  # Maul
        ], _W1),
    },
    "g_geo_2": {
        "name": "Kristall-Goblin",
        "description": "Rautenförmiger Kristallkopf mit V-förmiger Stirnfuge, schlaff hängenden Ohren, großen Dreiecksaugen und Keilmaul.",
        "view": (_W2, 112),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(66, 20), (4, 78), (64, 64)]),                    # hängendes Ohr
            ("add", "polygon", [(100, 0), (70, 10), (62, 64), (100, 112)]),       # Kopf
            ("cut", "polygon", [(74, 26), (100, 37), (100, 46), (74, 35)]),       # Stirnfuge (V-Braue)
            ("cut", "polygon", [(70, 44), (96, 54), (80, 66)]),                   # Auge
            ("cut", "polygon", [(76, 80), (100, 80), (100, 94)]),                 # Maul
        ], _W2),
    },
    "g_geo_3": {
        "name": "Keil-Grinser",
        "description": "Breiter Keilkopf mit schräg hochgestellten Dreiecksohren und einem großen Zickzack-Grinsen.",
        "view": (_W3, 116),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(62, 26), (0, 2), (47, 70)]),                     # Ohr
            ("add", "polygon", [(92, 26), (56, 30), (46, 66), (62, 100), (92, 116)]),  # Kopf
            ("cut", "polygon", [(56, 46), (84, 56), (80, 66), (58, 60)]),         # Auge
            ("cut", "polygon", [(54, 76), (92, 82), (92, 98), (82, 88), (72, 96), (64, 86)]),  # Grinsen
        ], _W3),
    },
    "g_geo_4": {
        "name": "Minimal-Goblin",
        "description": "Reduzierte Silhouette aus einem Stück: Fünfeckkopf mit Kerbe zu den Dreiecksohren, nur zwei schräge Dreiecksaugen.",
        "view": (_W4, 108),
        "height_mm": 2.4,
        "ops": mx([
            ("add", "polygon", [(98, 14), (70, 16), (62, 30), (0, 2), (56, 64), (72, 96), (98, 108)]),
            ("cut", "polygon", [(64, 42), (94, 54), (74, 66)]),                   # Auge
        ], _W4),
    },
}
