"""Hilfen für Symbol-Designs."""
from __future__ import annotations


def mirror(points, width):
    """Punkte an der senkrechten Mittelachse (x = width / 2) spiegeln."""
    return [(width - x, y) for x, y in points]


def mx(ops, width):
    """Ops um eine gespiegelte Kopie ergänzen (für symmetrische Formen: nur die linke Hälfte zeichnen)."""
    out = []
    for op, kind, geo in ops:
        out.append((op, kind, geo))
        if kind == "polygon":
            out.append((op, kind, mirror(geo, width)))
        elif kind in ("ellipse", "rect"):
            x0, y0, x1, y1 = geo
            out.append((op, kind, (width - x1, y0, width - x0, y1)))
    return out
