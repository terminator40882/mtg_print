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
@functools.lru_cache(maxsize=32)
def _badge_scale(shape: str) -> float:
    """Faktor, um den eine Ellipse mit dem Seitenverhältnis des Symbols größer sein muss als seine
    Box, damit sie die ganze Form umschließt (z.B. die Ohrspitzen)."""
    m = np.asarray(symbols.render_mask(shape, 112)) > 127
    h, w = m.shape
    ys, xs = np.nonzero(m)
    if not len(xs):
        return 1.0
    dx = (xs + 0.5 - w / 2) / (w / 2)
    dy = (ys + 0.5 - h / 2) / (h / 2)
    return float(np.sqrt(dx * dx + dy * dy).max())


@dataclass
class _Geom:
    w: float
    h: float
    x1: float       # rechte Kante am festen Platz
    y0: float
    y1: float
    a: float        # Halbachsen der Ellipse
    b: float
    badge_cy: float  # Mitte der Ellipse (hält Abstand zur unteren Kante)


def _geom(profile: dict, cw: float, ch: float) -> _Geom:
    h = float(profile["height_mm"])
    w = h * symbols.aspect(profile["shape"])
    y1 = ch - symbols.SLOT_BOTTOM_MM
    s = _badge_scale(profile["shape"])
    a, b = s * w / 2 + BADGE_PAD_MM, s * h / 2 + BADGE_PAD_MM
    cy = y1 - h / 2
    return _Geom(w, h, cw - symbols.SLOT_RIGHT_MM, y1 - h, y1, a, b, min(cy, ch - BADGE_BOTTOM_MM - b))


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

    # 1.–3. ein- oder zweifarbig, möglichst nah am festen Platz
    r0, r1 = row(g.y0 - m), row(g.y1 + m)
    for dx in dxs:
        x0, x1 = g.x1 + dx - g.w, g.x1 + dx
        if x0 - m < cw / 2 or not all(_inside(x, y, cw, ch) for x in (x0 - m, x1 + m) for y in (g.y0 - m, g.y1 + m)):
            continue
        c0, c1 = col(x0 - m), col(x1 + m)
        res = _analyse(a[r0:r1, c0:c1], k, profile)
        if not res:
            continue
        il, ir, edge = res
        split = None
        if il != ir:
            ex = sx0 + (c0 + edge) / kx
            split = (ex - x0) / (x1 - x0)
            if split <= 0.02:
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
        cx = g.x1 + dx - g.w / 2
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
            best = (cost, cx)
    if best is None:
        return None
    cx = best[1]
    return Placement((cx - g.w / 2, cy - g.h / 2, cx + g.w / 2, cy + g.h / 2), ("light", "light"), None,
                     (cx - g.a, cy - g.b, cx + g.a, cy + g.b))
