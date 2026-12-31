"""Wo und in welcher Farbe das Symbol unten rechts steht.

Die Entscheidung fällt auf einem Streifen auf Symbolhöhe (von der Kartenmitte bis zur rechten
Kante), in fester Analyse-Auflösung – Vorschau und Druck kommen so zum selben Ergebnis. Alle
Maße in mm, Kartenkoordinaten in Originalausrichtung (Ursprung: linke obere Schnittkante).

Reihenfolge:
1. **Einfarbig:** Der Platz (samt Rand) ist gleichmäßig – schwarz, weiß, farbig oder ein feines
   Muster (Punkte, Raster, Schraffur mitteln sich beim Glätten aus). Symbol hell auf dunklem,
   schwarz auf hellem Grund.
2. **Zweigeteilt:** Eine senkrechte Kante über die ganze Höhe trennt zwei gleichmäßige Flächen.
   Jede Hälfte des Symbols bekommt die Farbe mit dem größten Kontrast (nur hell/schwarz, harte
   Trennung).
3. **Ausweichen:** Ist der Platz belegt (z.B. Stärke/Widerstand-Box, Loyalität), rückt das Symbol
   waagerecht nach links oder rechts – die kürzere Strecke gewinnt.
4. **Ellipse:** Passt nirgends 1. oder 2. (Verlauf, Bild, zu viele Farben), steht das Symbol weiß
   auf einer kleinen schwarzen Ellipse dort, wo es am wenigsten Kanten (Schrift, Rahmen) verdeckt.
"""
from __future__ import annotations

import functools
import math
from dataclasses import dataclass

import numpy as np

from . import config, symbols

PX_MM = 10              # Analyse-Auflösung (Pixel je mm), unabhängig von der Bildauflösung
STEP_MM = 0.1           # Schrittweite beim Ausweichen
CTX_MM = 0.3            # zusätzlicher Rand des Streifens (Glättung)
BLUR_MM = 0.5           # Glättung: Punkte, Raster, Schraffur mitteln sich aus
UNIFORM_RANGE = 30      # gleichmäßig: je Farbkanal 2.–98. Perzentil der geglätteten Fläche
EDGE_STEP = 40          # Mindestsprung der Spaltenfarbe für eine Farbkante
EDGE_WIN_MM = 0.2       # Breite, über die links/rechts der Kante gemittelt wird
EDGE_BAND_MM = 0.2      # Band um die Kante, das nicht geprüft wird (Kantenglättung im Bild)
BADGE_PAD_MM = 0.25     # Ellipse: so viel Rand um das Symbol
BADGE_BOTTOM_MM = 0.35  # Ellipse: Abstand zur unteren Schnittkante
BADGE_INSET_MM = 0.2    # Ellipse: Abstand zur Kartenkontur (Ecke)
DIST_COST = 0.3         # Ellipse: Aufschlag je mm Verschiebung (bei ähnlichen Kosten nah am Platz)
DARK = (0, 0, 0)


@dataclass
class Placement:
    box: tuple              # Symbol (mm: x0, y0, x1, y1)
    inks: tuple             # ("light"|"dark", "light"|"dark") – links, rechts
    split: float | None     # Anteil der Symbolbreite, ab dem die rechte Farbe gilt; None = einfarbig
    badge: tuple | None     # Ellipse (mm: x0, y0, x1, y1) oder None

    def ink_info(self) -> dict:
        return {"left": self.inks[0], "right": self.inks[1],
                "split": None if self.split is None else round(self.split, 4), "badge": bool(self.badge)}


def ink_rgb(ink: str, profile: dict) -> tuple:
    g = int(profile.get("gray", 255))
    return (g, g, g) if ink == "light" else DARK


# ---------------------------------------------------------------------------
# Geometrie
# ---------------------------------------------------------------------------
def _hull(pts: np.ndarray) -> np.ndarray:
    """Konvexe Hülle (monotone chain) einer Punktwolke (N, 2)."""
    p = np.unique(pts, axis=0)
    if len(p) < 3:
        return p

    def half(seq):
        out = []
        for q in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(tuple(q))
        return out
    lower, upper = half(p), half(p[::-1])
    return np.array(lower[:-1] + upper[:-1])


@functools.lru_cache(maxsize=64)
def _badge_ellipse(shape: str, pad_rel: float) -> tuple:
    """Ellipse (cx, cy, a, b) in Symbolhöhen, relativ zur linken oberen Ecke der Symbol-Box.

    Kleinste achsparallele Ellipse, die die Form samt ``pad_rel`` Abstand umschließt. Für jedes
    Achsverhältnis wird der Mittelpunkt so gewählt, dass sie oben (Ohrspitzen) und unten (Kinn)
    anliegt – die äußersten Punkte haben dann alle genau den Abstand ``pad_rel``."""
    m = np.asarray(symbols.render_mask(shape, 240)) > 127
    H, W = m.shape
    ys, xs = np.nonzero(m)
    if not len(xs):
        w = W / H
        return (w / 2, 0.5, w / 2 + pad_rel, 0.5 + pad_rel)
    # Pixel-Ecken der äußersten Pixel je Zeile, davon nur die konvexe Hülle (bestimmt allein die
    # umschließende Ellipse)
    rows = np.nonzero(m.any(axis=1))[0]
    left = m[rows].argmax(axis=1)
    right = W - 1 - m[rows, ::-1].argmax(axis=1)
    ex = np.concatenate([left, left, right + 1, right + 1])
    ey = np.concatenate([rows, rows + 1, rows, rows + 1])
    corners = np.stack([ex, ey], 1)
    hull = _hull(corners) / H
    t = np.linspace(0, 2 * math.pi, 48, endpoint=False)
    px = (hull[:, 0, None] + pad_rel * np.cos(t)).ravel()
    py = (hull[:, 1, None] + pad_rel * np.sin(t)).ravel()
    cx = (xs.min() + xs.max() + 1) / 2 / H        # Mitte (symmetrische Formen)
    dx2 = (px - cx) ** 2

    def b_for(r: float, cy: float) -> float:
        return float(np.sqrt((dx2 / (r * r) + (py - cy) ** 2).max()))

    def golden(f, lo, hi, n=36):
        g = (math.sqrt(5) - 1) / 2
        a, b = lo, hi
        c, d = b - g * (b - a), a + g * (b - a)
        fc, fd = f(c), f(d)
        for _ in range(n):
            if fc < fd:
                b, d, fd = d, c, fc
                c = b - g * (b - a)
                fc = f(c)
            else:
                a, c, fc = c, d, fd
                d = a + g * (b - a)
                fd = f(d)
        return (a + b) / 2

    y_lo, y_hi = float(py.min()), float(py.max())

    def best_cy(r: float) -> float:          # b(cy) ist konvex: Minimum = oben und unten anliegend
        return golden(lambda cy: b_for(r, cy), y_lo, y_hi)

    def area(r: float) -> float:
        return r * b_for(r, best_cy(r)) ** 2

    rs = np.linspace(0.5, 4.0, 15)
    i = int(np.argmin([area(r) for r in rs]))
    r = golden(area, rs[max(0, i - 1)], rs[min(len(rs) - 1, i + 1)], 30)
    cy = best_cy(r)
    b = b_for(r, cy)
    return (float(cx), float(cy), float(r * b), float(b))


@dataclass
class _Geom:
    w: float
    h: float
    x1: float        # rechte Kante am festen Platz
    y0: float
    y1: float
    ex: float        # Ellipse: Mittelpunkt relativ zur linken oberen Ecke der Symbol-Box (mm)
    ey: float
    a: float         # Halbachsen der Ellipse
    b: float
    badge_y0: float  # Oberkante des Symbols mit Ellipse (sie hält Abstand zur unteren Kante)

    @property
    def badge_cy(self) -> float:
        return self.badge_y0 + self.ey


def _geom(profile: dict, cw: float, ch: float) -> _Geom:
    h = float(profile["height_mm"])
    w = h * symbols.aspect(profile["shape"])
    y1 = ch - symbols.SLOT_BOTTOM_MM
    ex, ey, a, b = (v * h for v in _badge_ellipse(profile["shape"], round(BADGE_PAD_MM / h, 5)))
    y0 = y1 - h
    return _Geom(w, h, cw - symbols.SLOT_RIGHT_MM, y0, y1, ex, ey, a, b,
                 min(y0, ch - BADGE_BOTTOM_MM - b - ey))


def derive(known: dict | None, known_profile: dict, profile: dict, card: dict) -> dict | None:
    """Platz eines Symbols aus dem gespeicherten Platz eines anderen ableiten, ohne das Bild zu öffnen.

    ``known``: {"box", "ink", "badge"} (Bildanteile, wie in ``card["symbol_places"]``). Geht nur, wenn
    das bekannte Symbol einfarbig am festen Platz steht und mindestens so breit ist: Dann ist die Fläche
    des neuen (gleiche Höhe, gleiche rechte Kante) schon geprüft. Sonst (ausgewichen, zweigeteilt,
    Ellipse, breiteres Symbol) None: Das muss am Bild entschieden werden."""
    if not known or known.get("badge") or known["ink"]["split"] is not None or known["ink"]["left"] != known["ink"]["right"]:
        return None
    ratio = symbols.aspect(profile["shape"]) / symbols.aspect(known_profile["shape"])
    if ratio > 1 or profile["height_mm"] != known_profile["height_mm"]:
        return None
    x0, y0, x1, y1 = known["box"]
    rot = int(card.get("rotation", 0)) % 360
    # Achse, auf der die Symbolbreite liegt, und ob seine rechte Kante am größeren Wert steht
    turned, far = rot in (90, 270), rot in (0, 90)
    lo, hi = (y0, y1) if turned else (x0, x1)
    bleed = card["fy"] if turned else card["fx"]
    # Symbolbreite in mm ist bekannt -> Abstand der rechten Kante zur Schnittkante in mm
    mm = known_profile["height_mm"] * symbols.aspect(known_profile["shape"]) / (hi - lo)
    if abs(((1 - bleed - hi) if far else (lo - bleed)) * mm - symbols.SLOT_RIGHT_MM) > STEP_MM / 2:
        return None                       # ausgewichen
    if far:
        lo = round(hi - (hi - lo) * ratio, 4)
    else:
        hi = round(lo + (hi - lo) * ratio, 4)
    return {"box": [x0, lo, x1, hi] if turned else [lo, y0, hi, y1], "ink": dict(known["ink"]), "badge": None}


def strip_rect(profile: dict, cw: float, ch: float) -> tuple:
    """Streifen (mm), der für die Entscheidung gebraucht wird."""
    g = _geom(profile, cw, ch)
    top = min(g.y0 - symbols.SLOT_MARGIN_MM, g.badge_cy - g.b) - CTX_MM
    return (cw / 2 - CTX_MM, max(0.0, top), cw, ch)


def _inside(x: float, y: float, cw: float, ch: float, inset: float = 0.0) -> bool:
    """Liegt der Punkt (mm) innerhalb der Karte mit runden Ecken (mit Abstand ``inset``)?"""
    if x < inset or y < inset or x > cw - inset or y > ch - inset:
        return False
    r = config.CARD_CORNER_RADIUS_MM
    cx, cy = min(max(x, r), cw - r), min(max(y, r), ch - r)
    return math.hypot(x - cx, y - cy) <= r - inset + 1e-9


# ---------------------------------------------------------------------------
# Bildanalyse
# ---------------------------------------------------------------------------
def _box(a: np.ndarray, r: int) -> np.ndarray:
    """Box-Filter (Fenster 2r+1) mit Randfortsetzung."""
    if r <= 0:
        return a
    p = np.pad(a, ((r, r), (r, r), (0, 0)), mode="edge")
    c = np.pad(p.cumsum(0).cumsum(1), ((1, 0), (1, 0), (0, 0)))
    n = 2 * r + 1
    return (c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]) / (n * n)


def _uniform(reg: np.ndarray, k: float) -> np.ndarray | None:
    """Grundfarbe, wenn die Fläche (nach dem Glätten) gleichmäßig ist, sonst None."""
    if reg.shape[0] < 1 or reg.shape[1] < 1:
        return None
    b = _box(reg, max(1, round(BLUR_MM * k / 2))).reshape(-1, 3)
    lo, hi = np.percentile(b, [2, 98], axis=0)
    if (hi - lo).max() > UNIFORM_RANGE:
        return None
    return np.median(b, axis=0)


def _ink(bg: np.ndarray, profile: dict) -> str:
    """Hell oder schwarz – was mehr Kontrast zum Hintergrund hat."""
    lum = float(bg @ np.array([0.299, 0.587, 0.114]))
    return "light" if lum < int(profile.get("gray", 255)) / 2 else "dark"


def _analyse(reg: np.ndarray, k: float, profile: dict):
    """(Farbe links, Farbe rechts, Kante in Spalten des Ausschnitts oder None) – oder None."""
    bg = _uniform(reg, k)
    if bg is not None:
        ink = _ink(bg, profile)
        return ink, ink, None
    cols = np.median(reg, axis=0)                       # Spaltenfarbe über die ganze Höhe
    n, kk = cols.shape[0], max(2, round(EDGE_WIN_MM * k))
    if n < 2 * kk + 1:
        return None
    cs = np.vstack([np.zeros((1, 3), np.float32), np.cumsum(cols, axis=0)])
    j = np.arange(kk, n - kk)
    left = (cs[j] - cs[j - kk]) / kk
    right = (cs[j + 1 + kk] - cs[j + 1]) / kk
    d = np.abs(left - right).max(axis=1)
    i = int(np.argmax(d))
    if d[i] < EDGE_STEP:
        return None
    e = int(j[i])
    band = max(1, round(EDGE_BAND_MM * k))
    sides = []
    for side in (reg[:, :max(0, e - band)], reg[:, e + band + 1:]):
        # zu schmal zum Prüfen (Kante ganz am Rand des Platzes): lieber ein Stück weiterrücken
        sbg = _uniform(side, k) if side.shape[1] >= 2 else None
        if sbg is None:            # auch: schräge/unterbrochene Kante, mehr als zwei Farben
            return None
        sides.append(_ink(sbg, profile))
    return sides[0], sides[1], e + 0.5


def place(strip: np.ndarray, rect: tuple, cw: float, ch: float, profile: dict) -> Placement | None:
    """Platz und Farben des Symbols aus dem Streifen ``strip`` (RGB, deckt ``rect`` in mm ab)."""
    H, W = strip.shape[:2]
    sx0, sy0, sx1, sy1 = rect
    if H < 4 or W < 4 or sx1 <= sx0 or sy1 <= sy0:
        return None
    kx, ky = W / (sx1 - sx0), H / (sy1 - sy0)
    k = (kx + ky) / 2

    def col(x):
        return min(W, max(0, int(round((x - sx0) * kx))))

    def row(y):
        return min(H, max(0, int(round((y - sy0) * ky))))

    a = strip.astype(np.float32)
    g = _geom(profile, cw, ch)
    m = symbols.SLOT_MARGIN_MM
    n = int(cw / STEP_MM)
    dxs = sorted((round(i * STEP_MM, 2) for i in range(-n, n + 1)), key=lambda d: (abs(d), d < 0))

    # 1.–3. ein- oder zweifarbig, möglichst nah am festen Platz. Ausgewichen (dx ≠ 0) hält das Symbol
    # auf seiner Höhe mindestens eine halbe Symbolbreite Abstand zu dem Element, dem es ausweicht.
    r0, r1 = row(g.y0 - m), row(g.y1 + m)
    for dx in dxs:
        x0, x1 = g.x1 + dx - g.w, g.x1 + dx
        if x0 - m < cw / 2 or not all(_inside(x, y, cw, ch) for x in (x0 - m, x1 + m) for y in (g.y0 - m, g.y1 + m)):
            continue
        gap = m if dx == 0 else max(m, g.w / 2)
        c0, c1 = col(max(x0 - gap, cw / 2 - CTX_MM)), col(min(x1 + gap, cw))
        res = _analyse(a[r0:r1, c0:c1], k, profile)
        if not res:
            continue
        il, ir, edge = res
        split = None
        if edge is not None:
            ex = sx0 + (c0 + edge) / kx
            split = (ex - x0) / (x1 - x0)
            if dx != 0 and not 0.02 < split < 0.98:
                continue   # Kante im Abstandsbereich = Rand eines Elements: weiterrücken
            if il == ir:
                split = None
            elif split <= 0.02:
                il, split = ir, None
            elif split >= 0.98:
                ir, split = il, None
        return Placement((x0, g.y0, x1, g.y1), (il, ir), split, None)

    # 4. weiß auf schwarzer Ellipse, wo am wenigsten Kanten verdeckt werden
    lum = _box(a, 1) @ np.array([0.299, 0.587, 0.114], np.float32)
    gy, gx = np.gradient(lum)
    grad = np.hypot(gx, gy)
    cy = g.badge_cy
    t = np.linspace(0, 2 * math.pi, 48, endpoint=False)
    best = None
    for dx in dxs:
        bx0 = g.x1 + dx - g.w                 # linke Kante des Symbols
        cx = bx0 + g.ex
        if cx - g.a < cw / 2:
            continue
        if not all(_inside(cx + g.a * math.cos(v), cy + g.b * math.sin(v), cw, ch, BADGE_INSET_MM) for v in t):
            continue
        c0, c1, q0, q1 = col(cx - g.a), col(cx + g.a), row(cy - g.b), row(cy + g.b)
        if c1 - c0 < 2 or q1 - q0 < 2:
            continue
        xs = (sx0 + (np.arange(c0, c1) + 0.5) / kx - cx) / g.a
        ys = (sy0 + (np.arange(q0, q1) + 0.5) / ky - cy) / g.b
        inside = xs[None, :] ** 2 + ys[:, None] ** 2 <= 1
        if not inside.any():
            continue
        cost = float(grad[q0:q1, c0:c1][inside].mean()) + DIST_COST * abs(dx)
        if best is None or cost < best[0] - 1e-9:
            best = (cost, bx0)
    if best is None:
        return None
    bx0 = best[1]
    cx, y0 = bx0 + g.ex, g.badge_y0
    return Placement((bx0, y0, bx0 + g.w, y0 + g.h), ("light", "light"), None,
                     (cx - g.a, cy - g.b, cx + g.a, cy + g.b))
