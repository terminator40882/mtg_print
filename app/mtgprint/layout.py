"""Seitengeometrie: Position der Karten-Slots, Bleed-Bereiche und Schnittlinien.

Alle Maße in Millimetern, Ursprung oben links auf dem Blatt (wie beim Messen
mit dem Lineal). Die Umrechnung in PDF-Koordinaten passiert erst in ``pdfgen``.
"""
from __future__ import annotations

import math
from copy import deepcopy

from . import config

DEFAULT_LAYOUT = {
    "paper": "A4",
    "card_w": config.DEFAULT_CARD_W_MM,
    "card_h": config.DEFAULT_CARD_H_MM,
    "cols": 0,             # 0 = automatisch (A4: 3)
    "rows": 0,             # 0 = automatisch (A4: 3)
    "gap": 0.0,            # Abstand zwischen Karten; 0 = Karten stoßen aneinander (8 Schnitte)
    "gap_y": -1.0,         # senkrechter Abstand zwischen den Reihen; negativ = wie "gap"
    "bleed_limit": -1.0,   # Bleed je Seite höchstens so groß (auch außen); negativ = unbegrenzt
    "grid_shift_y": 0.0,   # Raster gegenüber der senkrechten Mitte verschieben (vom Abstand-Modus gesetzt)
    "corner_radius": 0.0,  # Eckenradius der Karte; > 0: Bild samt Bleed mit Radius + Bleed gerundet
    "hide_cut_marks": False,  # Schnittmarken unabhängig von "cut_marks" weglassen (vom Abstand-Modus gesetzt)
    "spread": False,       # "Maximaler Abstand": Blatt in gleiche Felder teilen, Karte mittig je Feld
    "rotate_cards": False, # Karten um 90° gedreht (quer) platzieren, z.B. 13x18 mit Rand
    "borderless": False,   # Randlos drucken (z.B. 13x18: 2x2 Karten)
    "outer_bleed": 3.0,    # wie weit das Bild an den Außenkanten über die Schnittlinie reicht
    "offset_x": 0.0,       # bewusste Verschiebung des Rasters (zusätzlich zur Kalibrierung)
    "offset_y": 0.0,
    "back_shift_x": 0.6,   # Rückseitendruck: alle Rückseiten so weit nach rechts (negativ: links), 0,1-mm-Schritte
    "min_margin": 4.0,     # Mindestrand für die automatische Spalten/Zeilen-Berechnung
    "cut_marks": True,
    "cut_mark_len": 0.0,   # 0 = bis zum Blattrand
    "cut_mark_width": 0.2,
    "cut_mark_gap": 1.0,   # Abstand Schnittmarke <-> Bildkante
    "cut_mark_color": "#000000",
    "page_label": True,
    "quality": "high",     # original | high | standard
    "synthetic_bleed": config.SYNTHETIC_BLEED_MM,
}

LIMITS = {
    "card_w": (20.0, 200.0), "card_h": (20.0, 280.0), "cols": (0, 10), "rows": (0, 10),
    "gap": (0.0, 20.0), "gap_y": (-1.0, 30.0), "bleed_limit": (-1.0, 10.0),
    "grid_shift_y": (-30.0, 30.0), "corner_radius": (0.0, 10.0),
    "outer_bleed": (0.0, 10.0), "offset_x": (-30.0, 30.0),
    "offset_y": (-30.0, 30.0), "back_shift_x": (-10.0, 10.0), "min_margin": (0.0, 30.0), "cut_mark_len": (0.0, 50.0),
    "cut_mark_width": (0.05, 2.0), "cut_mark_gap": (0.0, 10.0), "synthetic_bleed": (0.0, 6.0),
}


def normalize_layout(data: dict | None) -> dict:
    out = deepcopy(DEFAULT_LAYOUT)
    for key, value in (data or {}).items():
        if key not in DEFAULT_LAYOUT:
            continue
        default = DEFAULT_LAYOUT[key]
        try:
            if isinstance(default, bool):
                value = bool(value)
            elif isinstance(default, int):
                value = int(value)
            elif isinstance(default, float):
                value = float(value)
            else:
                value = str(value)
        except (TypeError, ValueError):
            continue
        if key in LIMITS:
            lo, hi = LIMITS[key]
            value = type(default)(min(max(value, lo), hi))
            if key == "back_shift_x":
                value = round(value, 1)
        out[key] = value
    if out["paper"] not in config.PAPER_SIZES_MM:
        out["paper"] = "A4"
    if out["quality"] not in ("original", "high", "standard"):
        out["quality"] = "high"
    return out


def slot_size(layout: dict) -> tuple[float, float]:
    """Größe eines Slots auf dem Blatt (bei gedrehten Karten vertauscht)."""
    if layout.get("rotate_cards"):
        return layout["card_h"], layout["card_w"]
    return layout["card_w"], layout["card_h"]


def gaps(layout: dict) -> tuple[float, float]:
    """Fester Abstand zwischen den Karten (waagerecht, senkrecht), ohne "spread"."""
    gap_y = layout.get("gap_y", -1.0)
    return layout["gap"], (layout["gap"] if gap_y < 0 else gap_y)


def grid_size(layout: dict) -> tuple[int, int]:
    pw, ph = config.PAPER_SIZES_MM[layout["paper"]]
    cw, ch = slot_size(layout)
    gx, gy = (0.0, 0.0) if layout.get("spread") else gaps(layout)  # spread: Raster wie nahtlos
    m = 0.0 if layout.get("borderless") else layout["min_margin"]
    auto_c = max(1, math.floor((pw - 2 * m + gx) / (cw + gx) + 1e-9))
    auto_r = max(1, math.floor((ph - 2 * m + gy) / (ch + gy) + 1e-9))
    return (layout["cols"] or auto_c, layout["rows"] or auto_r)


def slots_per_page(layout: dict) -> int:
    c, r = grid_size(layout)
    return c * r


SPACING_MODES = {"seamless": "Nahtlos", "max": "Maximaler Abstand", "narrow": "Die Cutter"}

# Werte, die der jeweilige Abstand-Modus im Layout setzt (überschreibt das Projekt-Layout).
_DEFAULTS = {"gap_y": -1.0, "bleed_limit": -1.0, "grid_shift_y": 0.0, "corner_radius": 0.0,
             "hide_cut_marks": False}
SPACING_LAYOUTS = {
    "seamless": {"gap": 0.0, "spread": False, **_DEFAULTS},
    "max": {"gap": 0.0, "spread": True, **_DEFAULTS},
    # Die Cutter: 0,4 mm Bleed rundum, 2,4 mm waagerecht (1,6 mm weiß zwischen den Bildern) und
    # 9,6 mm senkrecht zwischen den Karten. A4: 3 × 3 Karten. Das Raster sitzt 0,4 mm über der
    # Mitte (6,5 mm Rand oben, 7,3 mm unten). Der Bleed läuft um die runden Kartenecken herum
    # (Radius Karte 3 mm + 0,4 mm Bleed = 3,4 mm, konzentrisch zur Kartenecke). Keine Schnittmarken.
    "narrow": {"gap": 2.4, "gap_y": 9.6, "spread": False, "bleed_limit": 0.4, "grid_shift_y": -0.4,
               "corner_radius": config.CARD_CORNER_RADIUS_MM, "hide_cut_marks": True},
}


def apply_spacing(layout: dict | None, mode: str | None) -> dict:
    """Layout mit der globalen Abstand-Einstellung (Navbar).

    seamless: Karten stoßen aneinander. max: Blatt in Spalten × Zeilen gleich große Felder
    teilen, jede Karte mittig – gleich viel Platz rundum, wenn das Blatt gleichmäßig
    zerschnitten wird (A4 3×3: 7 / 11 mm zwischen den Karten, 3,5 / 5,5 mm zum Rand).
    narrow: 2,4 mm / 9,6 mm Abstand und nur 0,4 mm Bleed (A4: 3 × 3 Karten).
    """
    out = normalize_layout(layout)
    if mode not in SPACING_MODES:
        return out
    return normalize_layout({**out, **SPACING_LAYOUTS[mode]})


def geometry(layout: dict, margins: dict | None = None) -> dict:
    """Berechnet alle Rechtecke einer Seite (unabhängig von den Bildern).

    ``margins``: nicht bedruckbarer Rand des Druckers (Standard: Inkjet).
    """
    layout = normalize_layout(layout)
    pw, ph = config.PAPER_SIZES_MM[layout["paper"]]
    cols, rows = grid_size(layout)
    cw, ch = slot_size(layout)
    if layout["spread"]:
        # gleich große Felder, Karte mittig: Abstand zwischen Karten = 2 × Abstand zum Rand
        gap_x, gap_y = max(0.0, pw / cols - cw), max(0.0, ph / rows - ch)
    else:
        gap_x, gap_y = gaps(layout)
    grid_w = cols * cw + (cols - 1) * gap_x
    grid_h = rows * ch + (rows - 1) * gap_y
    x0 = (pw - grid_w) / 2 + layout["offset_x"]
    y0 = (ph - grid_h) / 2 + layout["grid_shift_y"] + layout["offset_y"]
    outer = layout["outer_bleed"]
    inner_x, inner_y = gap_x / 2, gap_y / 2
    if layout["bleed_limit"] >= 0:
        lim = layout["bleed_limit"]
        outer, inner_x, inner_y = min(outer, lim), min(inner_x, lim), min(inner_y, lim)

    slots = []
    for r in range(rows):
        for c in range(cols):
            x = x0 + c * (cw + gap_x)
            y = y0 + r * (ch + gap_y)
            slots.append({
                "index": r * cols + c, "row": r, "col": c, "rotated": bool(layout["rotate_cards"]),
                "x": x, "y": y, "w": cw, "h": ch, "corner_radius": layout["corner_radius"],
                # gewünschte Bleed-Ausdehnung je Seite (wird durch das Bild begrenzt)
                "bleed": {
                    "l": outer if c == 0 else inner_x,
                    "r": outer if c == cols - 1 else inner_x,
                    "t": outer if r == 0 else inner_y,
                    "b": outer if r == rows - 1 else inner_y,
                },
            })

    def uniq(values):
        out = []
        for v in sorted(values):
            if not out or abs(v - out[-1]) > 1e-6:
                out.append(round(v, 4))
        return out

    cuts_x = uniq([s["x"] for s in slots] + [s["x"] + cw for s in slots])
    cuts_y = uniq([s["y"] for s in slots] + [s["y"] + ch for s in slots])
    pm = margins or config.PRINTER_MARGINS_MM
    margins = {"l": x0, "r": pw - x0 - grid_w, "t": y0, "b": ph - y0 - grid_h}
    if layout["borderless"]:
        fits = min(margins.values()) >= -1e-6
        printable = fits
    else:
        fits = x0 - outer >= 0 and y0 - outer >= 0 and x0 + grid_w + outer <= pw and y0 + grid_h + outer <= ph
        printable = all(margins[k] >= pm[k] - 1e-6 for k in pm)
    return {
        "page_w": pw, "page_h": ph, "cols": cols, "rows": rows,
        "spread": layout["spread"], "gap_x": round(gap_x, 3), "gap_y": round(gap_y, 3),
        "paper": layout["paper"], "borderless": layout["borderless"],
        "rotate_cards": layout["rotate_cards"],
        "printable": printable,
        "grid": {"x": x0, "y": y0, "w": grid_w, "h": grid_h},
        "outer_bleed": outer,
        "slots": slots, "cuts_x": cuts_x, "cuts_y": cuts_y,
        "num_cuts": len(cuts_x) + len(cuts_y),
        "margins": margins,
        "fits": fits,
    }


def mirror_geometry(geo: dict, shift_x: float = 0.0) -> dict:
    """Seite für den Rückseitendruck: links <-> rechts gespiegelt, oben/unten bleibt gleich.
    ``shift_x``: danach alles um so viele mm nach rechts (auf der Rückseite gesehen) schieben.

    Das Blatt wird wie eine Buchseite über die senkrechte Achse gewendet. Die Reihenfolge der
    Slots bleibt (Slot i = Rückseite von Slot i der Vorderseite), nur ihre Position wechselt.
    """
    out = deepcopy(geo)
    pw = geo["page_w"]
    for s in out["slots"]:
        s["x"] = pw - s["x"] - s["w"] + shift_x
        s["col"] = geo["cols"] - 1 - s["col"]
        s["bleed"]["l"], s["bleed"]["r"] = s["bleed"]["r"], s["bleed"]["l"]
        s["back"] = True  # quer liegende Karten: andersherum drehen, damit oben auf oben liegt
    g, m = out["grid"], out["margins"]
    g["x"] = pw - g["x"] - g["w"] + shift_x
    m["l"], m["r"] = m["r"] + shift_x, m["l"] - shift_x
    out["cuts_x"] = sorted(round(pw - x + shift_x, 4) for x in geo["cuts_x"])
    return out


# ---------------------------------------------------------------------------
# Slots: "<Karten-ID>" oder "<Karten-ID>|<Karten-ID der eigenen Rückseite>" (doppelseitige Karte).
# Ohne zweiten Teil hat die Karte die Standard-Rückseite. Weil beides in einem Wert steckt, bleibt
# die Rückseite beim Verschieben, Kopieren, Sortieren und Umbrechen immer bei ihrer Karte.
# ---------------------------------------------------------------------------
SLOT_SEP = "|"


def split_slot(slot: str | None) -> tuple[str | None, str | None]:
    """(Vorderseite, eigene Rückseite oder None)"""
    front, _, back = (slot or "").partition(SLOT_SEP)
    return front or None, (back or None) if front else None


def join_slot(front: str | None, back: str | None = None) -> str | None:
    if not front:
        return None
    return f"{front}{SLOT_SEP}{back}" if back else front


def double_sided_first(slots: list[str | None]) -> list[str]:
    """Karten mit eigener Rückseite nach vorne, sonst gleiche Reihenfolge; Lücken entfallen."""
    return sorted((s for s in slots if s), key=lambda s: split_slot(s)[1] is None)


def reflow(pages: list[list], per_page: int) -> list[list]:
    """Slots auf eine neue Seitengröße umbrechen (Reihenfolge bleibt erhalten)."""
    flat = [s for p in pages for s in p]
    while flat and flat[-1] is None:
        flat.pop()
    out = [flat[i:i + per_page] for i in range(0, len(flat), per_page)] or [[]]
    for p in out:
        p.extend([None] * (per_page - len(p)))
    return out


# Fertige Voreinstellungen (in der Oberfläche als Buttons). Der Kartenabstand
# kommt nicht von hier, sondern aus der globalen Abstand-Einstellung (Navbar).
PRESETS = {
    "a4": {"label": "A4 · 9 Karten", "layout": {"paper": "A4", "borderless": False, "rotate_cards": False,
                                                 "cols": 0, "rows": 0, "offset_x": 0.0, "offset_y": 0.0}},
    "13x18-borderless": {"label": "13×18 randlos · 4 Karten",
                         "layout": {"paper": "13x18", "borderless": True, "rotate_cards": False,
                                    "cols": 2, "rows": 2, "offset_x": 0.0, "offset_y": 0.0}},
    "13x18": {"label": "13×18 mit Rand · 2 Karten quer",
              "layout": {"paper": "13x18", "borderless": False, "rotate_cards": True,
                         "cols": 1, "rows": 2, "offset_x": 0.0, "offset_y": 0.0}},
}


def paper_key(layout: dict) -> str:
    """Schlüssel für Papier + Randlos (Kalibrierprofile gelten je Papiersorte)."""
    return layout["paper"] + ("-randlos" if layout.get("borderless") else "")
