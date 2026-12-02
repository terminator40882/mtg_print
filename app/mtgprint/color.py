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

Zusätzlich gibt es einen Kontrast für die Farbbestandteile (C, M, Y gemeinsam)
und einen für Schwarz (K): eine S-Kurve um 50 %, ebenfalls mit festen Endpunkten.
Reihenfolge je Bestandteil: erst Stärke, dann Kontrast.

Danach zwei Tonwert-Regler auf das RGB-Bild (für Spezialpapier wie Holo-/Foilpapier,
auf dem helle Töne im Glanz verschwinden):

* **Tiefen** ``x' = x·(1 − t·(1−x)²)`` je Kanal: dunkle Bereiche werden dunkler, helle
  bleiben fast unverändert (Weiß und Schwarz fix, immer monoton).
* **Sättigung**: Abstand jeder Farbe zur Helligkeit (Luma Rec. 601) wird mit (1+s)
  skaliert – kräftigere Farben, ohne das Bild insgesamt dunkler zu machen.

Die Live-Vorschau im Browser (``static/color.js``) rechnet exakt dieselbe Formel.
"""
from __future__ import annotations

import numpy as np
from PIL import Image

# Bestandteil -> Bezeichnung (Reihenfolge = Anzeige)
CHANNELS = {"cyan": "Cyan", "magenta": "Magenta", "yellow": "Gelb", "black": "Schwarz"}
# Kontrast der Farbbestandteile (C, M, Y gemeinsam) bzw. von Schwarz (K)
CONTRASTS = {"contrast_color": "Kontrast Farbe", "contrast_black": "Kontrast Schwarz"}
# Stärke in Prozent: 0 = unverändert, +100 = deutlich kräftiger, −50 = deutlich schwächer
MIN_PCT, MAX_PCT = -50, 100
# Kontrast in Prozent: +100 = volle S-Kurve, −100 = maximal flach
MIN_CONTRAST, MAX_CONTRAST = -100, 100
PARAMS = {
    # Tonwert: zuerst in der Oberfläche, für Holo-/Foilpapier am wichtigsten
    "shadows": {"label": "Tiefen", "min": -50, "max": 100, "group": "tone"},
    "saturation": {"label": "Sättigung", "min": -100, "max": 100, "group": "tone"},
    **{k: {"label": v, "min": MIN_PCT, "max": MAX_PCT, "group": "strength"} for k, v in CHANNELS.items()},
    **{k: {"label": v, "min": MIN_CONTRAST, "max": MAX_CONTRAST, "group": "contrast"} for k, v in CONTRASTS.items()},
}
GROUPS = {"tone": "Tiefen & Sättigung", "strength": "Stärke", "contrast": "Kontrast"}
# Laserdrucker (nur Schwarz): nur diese Werte wirken
MONO_PARAMS = ("shadows", "black", "contrast_black")
NEUTRAL = {k: 0 for k in PARAMS}
SHORT = {"cyan": "C", "magenta": "M", "yellow": "Y", "black": "K",
         "contrast_color": "Kontrast Farbe", "contrast_black": "Kontrast K",
         "shadows": "Tiefen", "saturation": "Sättigung"}
CHUNK_ROWS = 256  # Bilder streifenweise rechnen (Speicher bei 1200 dpi)


def normalize(adj: dict | None) -> dict:
    """Nur bekannte Werte, als ganze Prozent im jeweils gültigen Bereich."""
    out = dict(NEUTRAL)
    for k, v in (adj or {}).items():
        if k not in PARAMS:
            continue
        try:
            val = float(v)
        except (TypeError, ValueError):
            continue
        if val != val:  # NaN
            continue
        out[k] = int(round(min(PARAMS[k]["max"], max(PARAMS[k]["min"], val))))
    return out


def is_neutral(adj: dict | None) -> bool:
    return not any(normalize(adj).values())


def describe(adj: dict | None) -> str:
    """Kurztext für Seitenbeschriftung / Meldungen, z.B. 'C +10 %, K +20 %, Kontrast K +15 %'."""
    n = normalize(adj)
    return ", ".join(f"{SHORT[k]} {v:+d} %" for k, v in n.items() if v)


def key(adj: dict | None) -> tuple:
    """Hashbarer Schlüssel (für Caches)."""
    n = normalize(adj)
    return tuple(n[k] for k in PARAMS)


def _strength(v: np.ndarray, pct: int) -> np.ndarray:
    """Stärke: v·(1+s)/(1+s·v) – 0 und 1 fix, helle/mittlere Töne kräftiger bzw. schwächer."""
    if not pct:
        return v
    s = pct / 100.0
    return v * (1.0 + s) / (1.0 + s * v)


def _contrast(v: np.ndarray, pct: int) -> np.ndarray:
    """Kontrast: Mischung mit der S-Kurve 3v²−2v³ um 50 % – 0 und 1 fix, immer monoton.

    +100 % = volle S-Kurve (Mitte 1,5× steiler), −100 % = Gegenkurve (Mitte halb so steil)."""
    if not pct:
        return v
    c = pct / 100.0
    return v + c * (v * v * (3.0 - 2.0 * v) - v)


def _shadows(x: np.ndarray, pct: int) -> np.ndarray:
    """Tiefen: x·(1 − t·(1−x)²) auf RGB-Werte (1 = weiß). Steigung bei Weiß bleibt 1,
    bei Schwarz 1 − t: Dunkles wird dunkler, Helles bleibt (nahezu) wie es ist."""
    if not pct:
        return x
    t = pct / 100.0
    d = 1.0 - x
    return x * (1.0 - t * d * d)


def _saturation(rgb: np.ndarray, pct: int) -> np.ndarray:
    if not pct:
        return rgb
    luma = rgb[..., 0:1] * 0.299 + rgb[..., 1:2] * 0.587 + rgb[..., 2:3] * 0.114
    return luma + (1.0 + pct / 100.0) * (rgb - luma)


def apply_array(rgb: np.ndarray, adj: dict | None) -> np.ndarray:
    """Anpassung auf ein float-Array (..., 3) mit Werten 0..1 anwenden.

    Gleiche Formel wie die Live-Vorschau im Browser (static/color.js)."""
    n = normalize(adj)
    rgb = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0)
    mx = rgb.max(axis=-1, keepdims=True)
    k = 1.0 - mx
    with np.errstate(divide="ignore", invalid="ignore"):
        cmy = np.where(mx > 0, (mx - rgb) / np.where(mx > 0, mx, 1.0), 0.0)
    parts = []
    for i, ch in enumerate(("cyan", "magenta", "yellow")):
        parts.append(_contrast(_strength(cmy[..., i:i + 1], n[ch]), n["contrast_color"]))
    k = _contrast(_strength(k, n["black"]), n["contrast_black"])
    out = (1.0 - np.concatenate(parts, axis=-1)) * (1.0 - k)
    out = _shadows(out, n["shadows"])
    out = _saturation(out, n["saturation"])
    return np.clip(out, 0.0, 1.0)


def apply(im: Image.Image, adj: dict | None) -> Image.Image:
    """Bild mit der Farbanpassung zurückgeben (unverändert, wenn neutral).

    Exakt pro Pixel gerechnet (keine LUT-Näherung), damit Druck und Vorschau übereinstimmen."""
    if is_neutral(adj):
        return im
    if im.mode != "RGB":
        im = im.convert("RGB")
    a = np.asarray(im)
    out = np.empty_like(a)
    for y in range(0, a.shape[0], CHUNK_ROWS):
        part = apply_array(a[y:y + CHUNK_ROWS] / 255.0, adj)
        out[y:y + CHUNK_ROWS] = np.rint(part * 255.0)
    return Image.fromarray(out, "RGB")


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
