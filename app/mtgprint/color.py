"""Farbanpassung pro Drucker: einzelne Farbbestandteile (C, M, Y, K) verstärken/abschwächen.

Die Anpassung wird beim Erzeugen der Druckdaten direkt auf die Kartenbilder
angewendet (treiberlose IPP-Drucker bieten dafür keine Optionen). Jeder Drucker
hat eigene, dauerhaft gespeicherte Werte (``settings.print.color_by_printer``).

Modell: das RGB-Bild wird in einfaches CMYK zerlegt (K = 1 − max(R,G,B),
C/M/Y = Anteil der jeweiligen Farbe am Rest), jeder Bestandteil bekommt eine
Gradationskurve ``v' = v·(1+s) / (1 + s·v)`` (s = Stärke/100) und wird
zurückgerechnet. Die Kurve lässt 0 (kein Farbauftrag, Papierweiß) und 100 %
unverändert und verstärkt bzw. schwächt helle und mittlere Töne – ohne Abrisse in
gesättigten Bereichen. Ohne Anpassung ist die Umrechnung verlustfrei.

Angewendet wird das per 3D-LUT (Pillow ``Color3DLUT``, C-Code, trilinear) –
schnell genug auch für 1200-dpi-Bilder.
"""
from __future__ import annotations

import functools

import numpy as np
from PIL import Image, ImageFilter

# Bestandteil -> Bezeichnung (Reihenfolge = Anzeige)
CHANNELS = {"cyan": "Cyan", "magenta": "Magenta", "yellow": "Gelb", "black": "Schwarz"}
# Stärke in Prozent: 0 = unverändert, +100 = deutlich kräftiger, −50 = deutlich schwächer
MIN_PCT, MAX_PCT = -50, 100
NEUTRAL = {k: 0 for k in CHANNELS}
LUT_SIZE = 33


def normalize(adj: dict | None) -> dict:
    """Nur bekannte Bestandteile, Werte als ganze Prozent im gültigen Bereich."""
    out = dict(NEUTRAL)
    for k, v in (adj or {}).items():
        if k not in CHANNELS:
            continue
        try:
            val = float(v)
        except (TypeError, ValueError):
            continue
        if val != val:  # NaN
            continue
        out[k] = int(round(min(MAX_PCT, max(MIN_PCT, val))))
    return out


def is_neutral(adj: dict | None) -> bool:
    return not any(normalize(adj).values())


def describe(adj: dict | None) -> str:
    """Kurztext für Seitenbeschriftung / Meldungen, z.B. 'C +10 %, K +20 %'."""
    n = normalize(adj)
    short = {"cyan": "C", "magenta": "M", "yellow": "Y", "black": "K"}
    return ", ".join(f"{short[k]} {v:+d} %" for k, v in n.items() if v)


def key(adj: dict | None) -> tuple:
    """Hashbarer Schlüssel (für Caches)."""
    n = normalize(adj)
    return tuple(n[k] for k in CHANNELS)


def _curve(v: np.ndarray, pct: int) -> np.ndarray:
    if not pct:
        return v
    s = pct / 100.0
    return v * (1.0 + s) / (1.0 + s * v)


def apply_array(rgb: np.ndarray, adj: dict | None) -> np.ndarray:
    """Anpassung auf ein float-Array (..., 3) mit Werten 0..1 anwenden."""
    n = normalize(adj)
    rgb = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0)
    mx = rgb.max(axis=-1, keepdims=True)
    k = 1.0 - mx
    with np.errstate(divide="ignore", invalid="ignore"):
        cmy = np.where(mx > 0, (mx - rgb) / np.where(mx > 0, mx, 1.0), 0.0)
    c = _curve(cmy[..., 0:1], n["cyan"])
    m = _curve(cmy[..., 1:2], n["magenta"])
    y = _curve(cmy[..., 2:3], n["yellow"])
    k = _curve(k, n["black"])
    out = (1.0 - np.concatenate([c, m, y], axis=-1)) * (1.0 - k)
    return np.clip(out, 0.0, 1.0)


@functools.lru_cache(maxsize=16)
def _lut(adj_key: tuple) -> ImageFilter.Color3DLUT:
    adj = dict(zip(CHANNELS, adj_key))
    g = np.linspace(0.0, 1.0, LUT_SIZE)
    # Color3DLUT erwartet die Tabelle mit R als schnellster Achse
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")
    grid = np.stack([r, gg, b], axis=-1).reshape(-1, 3)
    table = apply_array(grid, adj).astype(np.float32).ravel()
    return ImageFilter.Color3DLUT(LUT_SIZE, table, channels=3)


def apply(im: Image.Image, adj: dict | None) -> Image.Image:
    """Bild mit der Farbanpassung zurückgeben (unverändert, wenn neutral)."""
    if is_neutral(adj):
        return im
    if im.mode != "RGB":
        im = im.convert("RGB")
    return im.filter(_lut(key(adj)))


def test_chart(width: int = 480, height: int = 336) -> Image.Image:
    """Farbtafel für die Vorschau: Verläufe C, M, Y, K, R, G, B und ein Farbkreis-Band."""
    x = np.linspace(0.0, 1.0, width)[None, :, None]
    rows = [
        1.0 - x * np.array([1, 0, 0]),          # Cyan
        1.0 - x * np.array([0, 1, 0]),          # Magenta
        1.0 - x * np.array([0, 0, 1]),          # Gelb
        np.repeat(1.0 - x, 3, axis=2),          # Schwarz / Grau
        1.0 - x * np.array([0, 1, 1]),          # Rot
        1.0 - x * np.array([1, 0, 1]),          # Grün
        1.0 - x * np.array([1, 1, 0]),          # Blau
    ]
    h = np.linspace(0.0, 6.0, width, endpoint=False)[None, :]
    hue = np.stack([np.clip(np.abs(((h + o) % 6) - 3) - 1, 0, 1) for o in (0, 4, 2)], axis=-1)
    rows.append(hue)
    band = max(1, height // len(rows))
    img = np.concatenate([np.repeat(r, band, axis=0) for r in rows], axis=0)
    return Image.fromarray((img * 255 + 0.5).astype(np.uint8), "RGB")
