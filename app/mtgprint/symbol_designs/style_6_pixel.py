"""Goblinköpfe im Retro-Pixel-Art-Stil (8-Bit-Look).

Jedes Design ist eine ASCII-Bitmap ('#' = weiß, '.' = schwarz); ``_bitmap_ops`` fasst
benachbarte Pixel einer Zeile zu Rechtecken zusammen.
"""
from __future__ import annotations

STYLE = "Pixel"

CELL = 10  # Größe eines Pixels im view-Koordinatensystem


def _bitmap_ops(rows: list[str], cell: int = CELL) -> list:
    """ASCII-Bitmap in ("add", "rect", ...)-Ops umwandeln (Läufe je Zeile zusammengefasst)."""
    ops = []
    for y, row in enumerate(rows):
        x = 0
        while x < len(row):
            if row[x] == "#":
                x0 = x
                while x < len(row) and row[x] == "#":
                    x += 1
                ops.append(("add", "rect", (x0 * cell, y * cell, x * cell, (y + 1) * cell)))
            else:
                x += 1
    return ops


def _design(name: str, description: str, rows: list[str], height_mm: float = 2.4) -> dict:
    width = len(rows[0])
    assert all(len(r) == width for r in rows), name
    return {
        "name": name,
        "description": description,
        "view": (width * CELL, len(rows) * CELL),
        "height_mm": height_mm,
        "ops": _bitmap_ops(rows),
    }


# 1) Klassischer Goblin, 16×9: weit ausgestellte Spitzohren, Augenlöcher, Grinsen mit zwei Hauern.
_P1 = [
    "#....######....#",
    "##..########..##",
    ".##.########.##.",
    ".####..##..####.",
    "..############..",
    "....########....",
    "....#.#..#.#....",
    ".....######.....",
    "......####......",
]

# 2) Profil, 14×9: Goblin von der Seite – lange Spitznase nach links, großes Ohr nach hinten oben.
_P2 = [
    ".....####....#",
    "....######..##",
    "...##.#######.",
    "############..",
    ".##########...",
    "...#..#####...",
    "....#######...",
    "....######....",
    ".....####.....",
]

# 3) Space-Invader-Goblin, 13×8: Ohren statt Antennen, Zahnreihe, Invader-Füßchen.
_P3 = [
    "#...#####...#",
    "##.#######.##",
    ".###.###.###.",
    "..#########..",
    "..##.#.#.##..",
    "...#######...",
    "...#.....#...",
    "..##.....##..",
]

# 4) Grimmiger Goblin, 18×10: waagerechte Ohren, schräge böse Augen, Hakennase.
_P4 = [
    ".......####.......",
    ".....########.....",
    "##..##########..##",
    "######.####.######",
    "..####..##..####..",
    "....###.##.###....",
    "....##########....",
    "....#.#....#.#....",
    ".....########.....",
    ".......####.......",
]

DESIGNS = {
    "g_pixel_1": _design(
        "Pixel-Goblin",
        "Klassischer 8-Bit-Goblinkopf mit weit ausgestellten Spitzohren und grinsendem Hauer-Maul.",
        _P1,
    ),
    "g_pixel_2": _design(
        "Pixel-Profil",
        "Goblinkopf im Profil mit langer Spitznase, schmalem Grinsen und großem, nach hinten ragendem Spitzohr.",
        _P2,
    ),
    "g_pixel_3": _design(
        "Space-Goblin",
        "Goblin im Stil eines Space-Invaders: Spitzohren statt Antennen, Zahnreihe und Füßchen.",
        _P3,
    ),
    "g_pixel_4": _design(
        "Grimm-Pixel",
        "Grimmiger Goblin mit waagerechten Ohren, schrägen bösen Augen und Hakennase.",
        _P4,
    ),
}
