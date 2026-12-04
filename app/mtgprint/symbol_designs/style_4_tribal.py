from mtgprint.symbol_designs._util import mx, mirror  # noqa: F401

STYLE = "Tribal"

# Alle Designs: nur die linke Hälfte wird beschrieben, mx() ergänzt die gespiegelte rechte Hälfte.

_W1 = 200
_D1 = mx([
    # Ohr: lange, leicht nach oben gezogene Spitze
    ("add", "polygon", [(0, 14), (64, 34), (64, 72), (44, 66)]),
    # Kopf: geschnitztes Schild mit spitzem Kinn
    ("add", "polygon", [(100, 2), (72, 8), (58, 28), (58, 80), (76, 102), (100, 112)]),
    # Kerbe im Ohr
    ("cut", "polygon", [(16, 22), (54, 36), (54, 48), (32, 40)]),
    # schräge Augenschlitze
    ("cut", "polygon", [(66, 40), (96, 50), (96, 62), (70, 54)]),
    # Zackenmund
    ("cut", "polygon", [(70, 72), (100, 78), (100, 96), (93, 86), (86, 94), (79, 84), (72, 88)]),
], _W1) + [
    # Raute auf der Stirn
    ("cut", "polygon", [(100, 12), (110, 26), (100, 40), (90, 26)]),
]

_W2 = 200
_D2 = mx([
    # große Stufenohren (Totem-Flügel)
    ("add", "polygon", [(0, 4), (56, 24), (56, 82), (40, 72), (40, 56), (22, 44), (22, 30)]),
    # Blockkopf
    ("add", "rect", (50, 4, 100, 112)),
    # Kerbe im Ohr
    ("cut", "polygon", [(18, 16), (48, 28), (48, 38), (28, 30)]),
    # Stirnband-Streifen
    ("cut", "rect", (58, 19, 100, 29)),
    # kantige Augen mit Block-Pupille
    ("cut", "rect", (58, 36, 92, 62)),
    ("add", "rect", (70, 44, 82, 56)),
    # breiter Mund mit Hauern
    ("cut", "rect", (58, 72, 100, 102)),
    ("add", "polygon", [(62, 72), (78, 72), (70, 90)]),
    ("add", "polygon", [(84, 72), (100, 72), (100, 88)]),
], _W2)

_W3 = 200
_D3 = mx([
    # Federkrone (Zacken)
    ("add", "polygon", [(56, 60), (56, 40), (60, 0), (74, 26), (86, 0), (100, 22), (100, 60)]),
    # Ohr: lang, schräg nach außen
    ("add", "polygon", [(0, 26), (66, 40), (62, 84)]),
    # runder Gesichtsteil
    ("add", "ellipse", (56, 26, 144, 116)),
    # Rauten-Augen
    ("cut", "polygon", [(66, 60), (80, 52), (94, 62), (80, 70)]),
    # Ohrstreifen
    ("cut", "polygon", [(22, 38), (56, 48), (54, 60)]),
    # Zackenmund
    ("cut", "polygon", [(70, 84), (100, 84), (100, 102), (92, 92), (84, 102), (76, 92), (70, 96)]),
], _W3)

_W4 = 200
_D4 = mx([
    # spitzes Knochenohr
    ("add", "polygon", [(0, 4), (70, 24), (62, 74)]),
    # Schädel
    ("add", "ellipse", (54, 0, 146, 84)),
    # Kiefer
    ("add", "rect", (70, 60, 100, 112)),
    # Loch im Ohr
    ("cut", "ellipse", (28, 20, 44, 36)),
    # große Augenhöhlen
    ("cut", "ellipse", (64, 30, 94, 60)),
    # böse Brauenkante (schräg abgeschnittene Augenhöhle)
    ("add", "polygon", [(60, 22), (100, 22), (100, 46)]),
    # Zahnfugen
    ("cut", "rect", (78, 88, 86, 112)),
], _W4) + [
    # Nasenloch
    ("cut", "polygon", [(100, 58), (108, 74), (92, 74)]),
    # Zahnreihe-Trennlinie
    ("cut", "rect", (70, 82, 130, 90)),
    ("cut", "rect", (96, 90, 104, 112)),
]

DESIGNS = {
    "g_tribal_1": {
        "name": "Holzmaske",
        "description": "Geschnitzte Goblin-Holzmaske mit Stirnraute, schrägen Augenschlitzen und Zackenmund.",
        "view": (_W1, 112),
        "height_mm": 2.4,
        "ops": _D1,
    },
    "g_tribal_2": {
        "name": "Totemkopf",
        "description": "Kantiger Totempfahl-Kopf mit Stufenohren, Stirnband und Blockzähnen.",
        "view": (_W2, 112),
        "height_mm": 2.4,
        "ops": _D2,
    },
    "g_tribal_3": {
        "name": "Schamanenmaske",
        "description": "Runde Schamanenmaske mit gezackter Federkrone, Rautenaugen und Zackenmund.",
        "view": (_W3, 116),
        "height_mm": 2.4,
        "ops": _D3,
    },
    "g_tribal_4": {
        "name": "Knochenmaske",
        "description": "Goblinschädel als Knochenmaske mit hohlen Augen, gelochten Spitzohren und Zahnreihe.",
        "view": (_W4, 112),
        "height_mm": 2.4,
        "ops": _D4,
    },
}
