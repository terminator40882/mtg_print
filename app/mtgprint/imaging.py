"""Bildverarbeitung: Bleed-Erkennung, Normalisierung, synthetischer Bleed, Thumbnails.

Jedes Kartenbild wird intern als "Karte + Bleed" behandelt. ``prepare`` liefert
ein RGB-Bild und den Bleed-Anteil pro Seite (als Bruchteil der Bildbreite /
-höhe). Bilder ohne Padding bekommen einen synthetischen Bleed (Randpixel werden
nach außen verlängert), damit auch Außenkanten sauber geschnitten werden können.
"""
from __future__ import annotations

import functools
import hashlib
import io
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageOps

from . import config, symbol_place, symbols

Image.MAX_IMAGE_PIXELS = 400_000_000  # große MPC-Scans (1200 DPI) zulassen

BLEED_MODES = {
    "mpc": "MPC-Fill (erkennt 0,12\" / 1/8\" pro Bild)",
    "eighth": "Fest 1/8 Zoll (3,175 mm)",
    "auto": "Automatisch (auch „kein Padding“)",
    "custom": "Eigene Breite (mm)",
    "none": "Kein Padding",
}

_IN = config.MM_PER_INCH
# Bekannte Bleed-Konventionen: (Name, Kartenbreite in, Kartenhöhe in, Bleed in)
CONVENTIONS = [
    ("MPC-Vorlage 2,5×3,5\" + 0,12\"", 2.5, 3.5, 0.12),
    ("2,5×3,5\" + 1/8\"", 2.5, 3.5, 0.125),
    ("63×88 mm + 3,048 mm (MPC-Fill)", 63 / _IN, 88 / _IN, 3.048 / _IN),
    ("63×88 mm + 1/8\"", 63 / _IN, 88 / _IN, 0.125),
]
NO_BLEED_CONVENTIONS = [
    ("ohne Padding 63×88 mm", 63 / _IN, 88 / _IN, 0.0),
    ("ohne Padding 2,5×3,5\"", 2.5, 3.5, 0.0),
]
MAX_MISMATCH = 0.005  # 0,5 % DPI-Unterschied zwischen den Achsen


def match_convention(w: int, h: int, include_none: bool = False) -> dict:
    """Welche Konvention erklärt die Bildgröße am besten?

    Bei der richtigen Annahme ist die Auflösung (DPI) auf beiden Achsen gleich.
    Echte Beispiele: 2192×2992 / 3288×4488 = MPC-Vorlage bei exakt 800 / 1200 DPI,
    2176×2960 = 63×88 mm + 1/8\" bei 797 DPI.
    """
    if w > h:
        w, h = h, w
    best = None
    for name, cw, ch, b in CONVENTIONS + (NO_BLEED_CONVENTIONS if include_none else []):
        dx, dy = w / (cw + 2 * b), h / (ch + 2 * b)
        mismatch = abs(dx / dy - 1)
        if best is None or mismatch < best["mismatch"]:
            best = {"name": name, "mismatch": mismatch, "dpi": (dx + dy) / 2,
                    "fx": b / (cw + 2 * b), "fy": b / (ch + 2 * b), "bleed_mm": b * _IN}
    return best

NO_BLEED_RATIO = config.DEFAULT_CARD_W_MM / config.DEFAULT_CARD_H_MM            # 0.716
MPC_RATIO = (config.MPC_CARD_W_IN + 2 * config.MPC_BLEED_IN) / (
    config.MPC_CARD_H_IN + 2 * config.MPC_BLEED_IN)                              # 0.733


@dataclass
class Prepared:
    image: Image.Image   # RGB
    fx: float            # Bleed links/rechts als Anteil der Bildbreite
    fy: float            # Bleed oben/unten als Anteil der Bildhöhe
    synthetic: bool      # Bleed wurde künstlich erzeugt
    watermark: tuple | None = None  # geschwärzte Fläche (Bildanteile x0, y0, x1, y1)
    symbol: tuple | None = None     # eingesetztes Symbol (Bildanteile x0, y0, x1, y1)
    symbol_ink: dict | None = None  # Farben des Symbols (symbol_place.Placement.ink_info)
    badge: tuple | None = None      # schwarze Ellipse unter dem Symbol (Bildanteile) oder None

    @property
    def card_px(self) -> tuple[float, float]:
        w, h = self.image.size
        return w * (1 - 2 * self.fx), h * (1 - 2 * self.fy)


# ---------------------------------------------------------------------------
# Bleed-Berechnung
# ---------------------------------------------------------------------------
def _fractions_from_inches(b_in: float) -> tuple[float, float]:
    return (b_in / (config.MPC_CARD_W_IN + 2 * b_in),
            b_in / (config.MPC_CARD_H_IN + 2 * b_in))


def detect_bleed_inches(w: int, h: int) -> float:
    """Schätzt den (gleichmäßigen) Bleed in Zoll aus dem Seitenverhältnis,
    unter der Annahme, dass die Karte selbst 2.5" x 3.5" groß ist."""
    if h <= w:
        return 0.0
    b = (3.5 * w - 2.5 * h) / (2 * (h - w))
    return max(0.0, min(b, 0.3))


def detect_bleed_mm(w: int, h: int, card_w_mm: float = config.DEFAULT_CARD_W_MM,
                    card_h_mm: float = config.DEFAULT_CARD_H_MM) -> float:
    """Gleichmäßiger Bleed (mm pro Seite) aus dem Seitenverhältnis, Karte = 63 x 88 mm
    (wie MPC-Fill). Aus w = k*63 + 2b, h = k*88 + 2b folgt k = (h-w)/25 px/mm."""
    if h <= w:
        return 0.0
    k = (h - w) / (card_h_mm - card_w_mm)
    b = (w - card_w_mm * k) / 2 / k
    return max(0.0, min(b, 8.0))


def suggest_mode(w: int, h: int) -> str:
    """Welche Einstellung passt zum Seitenverhältnis? ('mpc' oder 'none')."""
    if w > h:
        w, h = h, w
    r = w / h
    return "none" if abs(r - NO_BLEED_RATIO) < abs(r - MPC_RATIO) else "mpc"


def bleed_fractions(mode: str, w: int, h: int, custom_mm: float | None = None,
                    card_w_mm: float = config.DEFAULT_CARD_W_MM,
                    card_h_mm: float = config.DEFAULT_CARD_H_MM) -> tuple[float, float]:
    """Bleed-Anteil (fx, fy) pro Seite für ein Bild der Größe w x h (bereits rotiert)."""
    if mode in ("mpc", "auto"):
        # Auch im MPC-Modus werden eindeutige Bilder OHNE Padding (z.B. Scryfall 745x1040)
        # erkannt – sonst würde die Karte um 0,12" pro Seite beschnitten und vergrößert.
        # Echte MPC-Bilder passen nie zu einer Konvention ohne Bleed (>2 % Abweichung).
        m = match_convention(w, h, include_none=True)
        if m["mismatch"] > MAX_MISMATCH and mode == "mpc":
            return _fractions_from_inches(config.MPC_BLEED_IN)  # unbekannt -> MPC-Vorlage
        if m["mismatch"] > MAX_MISMATCH:
            b = detect_bleed_mm(w, h, card_w_mm, card_h_mm)
            return (0.0, 0.0) if b < 0.8 else (b / (card_w_mm + 2 * b), b / (card_h_mm + 2 * b))
        return m["fx"], m["fy"]
    if mode == "eighth":
        return _fractions_from_inches(config.EIGHTH_INCH_BLEED_IN)
    if mode == "custom":
        b = max(0.0, float(custom_mm or 0.0))
        return b / (card_w_mm + 2 * b), b / (card_h_mm + 2 * b)
    return 0.0, 0.0


# ---------------------------------------------------------------------------
# Bild laden / normalisieren
# ---------------------------------------------------------------------------
def open_image(path: Path) -> Image.Image:
    im = Image.open(path)
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:  # pragma: no cover - defekte EXIF-Daten
        pass
    return im


def image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        return im.size


def pixel_hash(data: bytes | Path) -> str:
    """Kennung des Bildinhalts unabhängig von der Datei: gleiche Pixel (nach EXIF-Drehung)
    und gleiches Farbprofil ergeben denselben Wert – auch wenn sich Metadaten, Dateiname oder
    PNG-Kompression unterscheiden."""
    src = io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data
    with Image.open(src) as raw:
        icc = raw.info.get("icc_profile") or b""
        im = ImageOps.exif_transpose(raw)
        has_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
        im = im.convert("RGBA" if has_alpha else "RGB")
        if has_alpha and im.getchannel("A").getextrema() == (255, 255):
            im = im.convert("RGB")  # vollständig deckender Alphakanal = kein Alphakanal
        h = hashlib.sha1()
        h.update(f"{im.mode}:{im.width}x{im.height}:".encode())
        h.update(hashlib.sha1(icc).digest())
        h.update(im.tobytes())
    return h.hexdigest()[:20]


def _to_srgb(im: Image.Image) -> Image.Image:
    icc = im.info.get("icc_profile")
    if icc and im.mode in ("RGB", "RGBA", "CMYK"):
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            dst = ImageCms.createProfile("sRGB")
            out_mode = "RGBA" if im.mode == "RGBA" else "RGB"
            return ImageCms.profileToProfile(im, src, dst, outputMode=out_mode)
        except Exception:
            pass
    if im.mode == "CMYK":
        return im.convert("RGB")
    return im


def _border_color(rgba: Image.Image) -> tuple[int, int, int]:
    """Medianfarbe des Kartenrands (für das Füllen transparenter Ecken)."""
    small = rgba.copy()
    small.thumbnail((240, 336))
    a = np.asarray(small.convert("RGBA"))
    h, w = a.shape[:2]
    i0, i1 = max(1, int(w * 0.012)), max(2, int(w * 0.045))
    mask = np.zeros((h, w), bool)
    mask[:, i0:i1] = True
    mask[:, w - i1:w - i0] = True
    mask[i0:i1, :] = True
    mask[h - i1:h - i0, :] = True
    mask &= a[..., 3] > 250
    if mask.sum() < 10:
        return (0, 0, 0)
    px = a[..., :3][mask]
    return tuple(int(v) for v in np.median(px, axis=0))


def _flatten(im: Image.Image, fill_corners: bool) -> Image.Image:
    if im.mode == "P":
        im = im.convert("RGBA")
    if im.mode in ("RGBA", "LA"):
        rgba = im.convert("RGBA")
        alpha = rgba.getchannel("A")
        if alpha.getextrema()[0] < 255:
            color = _border_color(rgba) if fill_corners else (255, 255, 255)
            bg = Image.new("RGB", rgba.size, color)
            bg.paste(rgba, mask=alpha)
            return bg
        return rgba.convert("RGB")
    return im.convert("RGB")


CORNER_BOX = 0.08        # untersuchter Eckbereich (Anteil der Bildbreite); Rundung ≈ 4,7 %
CORNER_MAX_AREA = 0.35   # mehr als das ist kein Eck-Hintergrund mehr, sondern Bildinhalt
CORNER_MIN_DIFF = 80     # Ecke muss sich deutlich vom Kartenrand unterscheiden (Summe |ΔRGB|)
CORNER_EDGE_RUN = 0.012  # Hintergrund muss so weit an beiden Kanten entlanglaufen
CORNER_MAX_STD = 14      # ... und nahezu einfarbig sein (JPEG-Rauschen erlaubt)


def _fill_baked_corners(im: Image.Image) -> Image.Image:
    """Abgerundete Ecken mit eingebackenem Hintergrund (z.B. weiß bei Scryfall-JPGs) mit
    der Randfarbe füllen – sonst bleiben nach dem Schneiden helle Ecken stehen und der
    künstliche Bleed zieht sie nach außen.

    Pro Ecke wird ab dem Eckpixel die zusammenhängende Fläche ähnlicher Farbe gesucht
    (nur im kleinen Eckbereich) und durch die Randfarbe ersetzt (inkl. 2 px Kantenglättung).
    """
    w, h = im.size
    box = max(4, round(min(w, h) * CORNER_BOX))
    border = _border_color(im.convert("RGBA"))
    out = im.copy()
    sentinel = (1, 254, 3)
    for cx, cy in ((0, 0), (w - box, 0), (0, h - box), (w - box, h - box)):
        crop = im.crop((cx, cy, cx + box, cy + box))
        seed = (0 if cx == 0 else box - 1, 0 if cy == 0 else box - 1)
        seed_col = crop.getpixel(seed)
        if sum(abs(a - b) for a, b in zip(seed_col, border)) < CORNER_MIN_DIFF:
            continue  # Ecke hat schon Randfarbe (oder ist Teil eines Vollbilds)
        filled = crop.copy()
        ImageDraw.floodfill(filled, seed, sentinel, thresh=60)
        a = np.asarray(filled)
        orig = np.asarray(crop).astype(np.int16)
        mask = np.all(a == sentinel, axis=-1) & ~np.all(orig == sentinel, axis=-1)
        if not mask.any() or mask.mean() > CORNER_MAX_AREA:
            continue
        # Plausibel wie eine Rundung? Die Fläche läuft an BEIDEN Kanten ab der Ecke ein Stück
        # entlang (Radius ≈ 4,7 % der Breite) und ist einfarbig (eingebackener Hintergrund).
        k = max(3, round(min(w, h) * CORNER_EDGE_RUN))
        mf = mask[::1 if cy == 0 else -1, ::1 if cx == 0 else -1]  # Ecke nach oben links drehen
        if not (mf[0, :k].all() and mf[:k, 0].all()):
            continue
        if orig[mask].std(axis=0).max() > CORNER_MAX_STD:
            continue
        m = Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(5))
        out.paste(Image.new("RGB", (box, box), border), (cx, cy), m)
    return out


# ---------------------------------------------------------------------------
# Wasserzeichen im schwarzen Rand (MPC-Fill: "mpcautofill.com", "Playtest Card –
# Not For Sale", Logos der Ersteller …) erkennen und schwärzen
# ---------------------------------------------------------------------------
WATERMARK_MODES = {
    "auto": "Automatisch erkennen und schwärzen",
    "off": "Nicht verändern",
}
WM_ANALYSIS_W = 500      # Analysebreite in px (Erkennung ist unabhängig von der Auflösung)
WM_DARK = 60             # Luminanz darunter = schwarzer Rand
WM_BRIGHT = 90           # Luminanz darüber = Schrift / Logo
WM_BAND = (0.025, 0.16)  # erlaubte Höhe des unteren Randes (Anteil der Kartenhöhe)
WM_MIN_X = 0.4           # Wasserzeichen: Blockmitte rechts davon (Anteil der Kartenbreite)
WM_LINK = 40             # Luminanz ab der Pixel mit dem Rahmen verbunden gelten (P/T-Box, Schatten …)
WM_HALO = 3              # übermalter Saum um die Schrift (Analyse-px ≈ 0,4 mm)
WM_KEEP_MARGIN = 2       # Sicherheitsabstand (Analyse-px ≈ 0,13 mm) um geschützte Rahmenteile
WM_BLACK = 30           # Randfarbe muss schwarz sein: jeder RGB-Kanal höchstens so hell
WM_MAX_CHROMA = 12       # Wasserzeichen sind grau/weiß (Median max-min der RGB-Kanäle)
WM_MAX_BG_DEV = 0.02     # max. Anteil Hintergrund-Pixel, die nicht Randfarbe sind
WM_BG_TOL = 8            # … wobei "Randfarbe" = höchstens so weit (je Kanal) von ihr entfernt
WM_TEXT_H = 0.021        # Schrift: höchstens eine Zeile (Anteil der Kartenhöhe) …
WM_MIN_W = 0.015         # … und nicht nur ein Punkt (Anteil der Kartenbreite)
WM_LOGO_H, WM_LOGO_W = 0.05, 0.08  # Logo genau mittig (z.B. JohnPrime): max. Größe


def _grow(seed: np.ndarray, mask: np.ndarray, max_iter: int = 2000) -> np.ndarray:
    """Alle Pixel von ``mask``, die (8-Nachbarschaft) mit ``seed`` zusammenhängen."""
    cur = seed & mask
    for _ in range(max_iter):
        d = cur.copy()
        d[1:] |= cur[:-1]
        d[:-1] |= cur[1:]
        e = d.copy()
        e[:, 1:] |= d[:, :-1]
        e[:, :-1] |= d[:, 1:]
        e &= mask
        if np.array_equal(e, cur):
            break
        cur = e
    return cur


def _dilate(m: np.ndarray, n: int) -> np.ndarray:
    for _ in range(n):
        d = m.copy()
        d[1:] |= m[:-1]
        d[:-1] |= m[1:]
        m = d.copy()
        m[:, 1:] |= d[:, :-1]
        m[:, :-1] |= d[:, 1:]
    return m


def find_watermark(im: Image.Image, fx: float, fy: float) -> dict | None:
    """Sucht Schrift/Logos im unteren schwarzen Rand rechts der Sammlerinfos.

    ``im`` in Originalausrichtung (hochkant), ``fx``/``fy`` = Bleed-Anteile. Liefert
    ``{"box": (x0, y0, x1, y1) als Bildanteile, "color": Randfarbe, "paint": Maske}``
    oder None. ``paint`` markiert innerhalb der Box die Pixel, die übermalt werden
    (nur die Schrift/das Logo samt schmalem Saum – Rahmenteile sind ausgenommen).

    Ablauf: Rahmen-Unterkante von unten her suchen (erste überwiegend helle Zeile),
    darunter muss ein schwarzes Band liegen, das seitlich in einen schwarzen Rand
    übergeht. Alles, was mit dem Rahmen zusammenhängt und in den Rand ragt (Stärke/
    Widerstandskraft-Box, Loyalitäts-Schild, Holo-Stempel, Schatten), ist geschützt.
    Die übrigen hellen Pixel im Band werden zu Blöcken zusammengefasst; der Block am
    linken Rand (Set, Nummer, Künstler) bleibt, alles rechts davon gilt als Wasserzeichen.
    """
    small = im.convert("RGB")
    if small.width != WM_ANALYSIS_W:
        small = small.resize((WM_ANALYSIS_W, max(1, round(WM_ANALYSIS_W * small.height / small.width))),
                             Image.Resampling.BILINEAR)
    rgb = np.asarray(small)
    a = np.asarray(small.convert("L")).astype(np.int16)
    H, W = a.shape
    x0, x1 = round(fx * W), W - round(fx * W)
    y0, y1 = round(fy * H), H - round(fy * H)
    cw, ch = x1 - x0, y1 - y0
    if cw < 50 or ch < 50:
        return None
    # Rahmen-Unterkante: von unten nach oben die erste Zeile, die überwiegend nicht schwarz ist
    ix0, ix1 = x0 + round(0.06 * cw), x1 - round(0.06 * cw)
    nondark = (a[:, ix0:ix1] >= WM_DARK).mean(axis=1)
    frame = y1 - 1
    while frame > y1 - 0.2 * ch and nondark[frame] < 0.5:
        frame -= 1
    if not (WM_BAND[0] * ch <= y1 - frame <= WM_BAND[1] * ch):
        return None
    top = frame + max(2, round(0.006 * ch))  # Kante/Schatten des Rahmens auslassen
    reg = a[top:y1, x0:x1]
    if reg.shape[0] < 3 or np.median(reg) > 35:
        return None  # Band ist nicht schwarz (z.B. Vollbild-Karte, weißer/farbiger Rand)
    # Schwarzer Rand auch seitlich (unteres Kartenviertel) – schließt dunkle Vollbild-Motive aus
    sw = max(2, round(0.02 * cw))
    rows = slice(max(y0, frame - round(0.12 * ch)), y1)
    sides = np.concatenate([a[rows, x0:x0 + sw].ravel(), a[rows, x1 - sw:x1].ravel()])
    if (sides < WM_DARK).mean() < 0.9:
        return None
    # Geschützt: alles, was vom Rahmen aus zusammenhängend in den Rand hineinreicht
    r0 = max(0, frame - round(0.05 * ch))
    link = a[r0:H] >= WM_LINK
    seed = np.zeros_like(link)
    seed[:frame - r0 + 1] = link[:frame - r0 + 1]
    keep = np.zeros((H, W), bool)
    keep[r0:H] = _dilate(_grow(seed, link), WM_KEEP_MARGIN)
    bright = (reg > WM_BRIGHT) & ~keep[top:y1, x0:x1]
    xs = np.flatnonzero(bright.any(axis=0))
    if not len(xs):
        return None
    # helle Spalten zu Blöcken zusammenfassen (Buchstaben- und Wortabstände überbrücken)
    gap = max(2, round(0.02 * cw))
    runs, s, p = [], xs[0], xs[0]
    for x in xs[1:]:
        if x - p > gap:
            runs.append((s, p + 1))
            s = x
        p = x
    runs.append((s, p + 1))
    # Sammlerinfos: zusammenhängender Block ab dem linken Rand (Lücken < 5 % der Breite)
    left_end = 0
    if runs[0][0] < 0.2 * cw:
        left_end = runs[0][1]
        for r in runs[1:]:
            if r[0] - left_end >= 0.05 * cw:
                break
            left_end = r[1]
    dark = rgb[top:y1, x0:x1][reg < WM_DARK]
    if not len(dark):
        return None
    color = tuple(int(v) for v in np.median(dark, axis=0))
    if max(color) > WM_BLACK:
        return None  # nur auf schwarzem Hintergrund (nicht dunkelblau, dunkelgrau, Bild …)
    bg = float(np.median(reg[reg < WM_DARK]))

    def is_watermark(r: tuple) -> bool:
        """Nur, was wie ein Wasserzeichen aussieht: graue/weiße Schrift in EINER Zeile oder
        ein kleines Logo genau in der Mitte, auf einfarbigem Rand. Farbige Symbole
        (Stärke/Widerstand-Icons, Loyalität), höhere Elemente (Set-Symbol, Schilde) und
        alles auf Bild-Hintergrund bleibt."""
        if r[0] < left_end or (r[0] + r[1]) / 2 <= WM_MIN_X * cw:
            return False
        blk = bright[:, r[0]:r[1]]
        yy = np.flatnonzero(blk.any(axis=1))
        h, w = (yy[-1] + 1 - yy[0]) / ch, (r[1] - r[0]) / cw
        if r[1] > cw - sw:                       # berührt den Kartenrand
            return False
        px_ = rgb[top:y1, x0 + r[0]:x0 + r[1]][blk].astype(np.int16)
        if np.median(px_.max(axis=1) - px_.min(axis=1)) > WM_MAX_CHROMA:
            return False
        sub = reg[max(0, yy[0] - 3):yy[-1] + 4, max(0, r[0] - 4):r[1] + 4]
        other = ~_dilate(sub > WM_DARK, 2)
        if other.any() and (np.abs(sub[other] - bg) > 20).mean() > WM_MAX_BG_DEV:
            return False
        text = h <= WM_TEXT_H and w >= WM_MIN_W
        logo = abs((r[0] + r[1]) / 2 / cw - 0.5) <= 0.03 and h <= WM_LOGO_H and w <= WM_LOGO_W
        return text or logo

    wm = [r for r in runs if is_watermark(r)]
    if not wm:
        return None
    acc = np.zeros_like(bright)
    for r in wm:
        acc[:, r[0]:r[1]] = bright[:, r[0]:r[1]]
    # alle übrigen hellen Pixel (Sammlerinfos, Symbole …) zusätzlich schützen
    keep[top:y1, x0:x1] |= _dilate(bright & ~acc, WM_KEEP_MARGIN + 1)
    bx0, bx1 = min(r[0] for r in wm), max(r[1] for r in wm)
    ys = np.flatnonzero(acc.any(axis=1))
    px, py = 0.015 * cw, 0.008 * ch
    # Box auf ganze Analyse-Pixel, damit die Schutzmaske exakt dazu passt
    X0 = math.floor(max(x0 + bx0 - px, x0 + left_end + 1 if left_end else 0))
    X1 = math.ceil(min(x1 - sw, x0 + bx1 + px))
    Y0 = math.floor(max(frame + 2, top + ys[0] - py))
    Y1 = math.ceil(min(y1 + round(fy * H), top + ys[-1] + 1 + py))
    # Übermalt wird nur die Schrift samt schmalem Saum (Kantenglättung), nie die ganze Box.
    paint = np.zeros((H, W), bool)
    paint[top:y1, x0:x1] = _dilate(acc, WM_HALO)
    paint &= ~keep
    # Nur auf schwarzem Hintergrund: alles im Saum außer der Schrift selbst muss schwarz sein
    stroke = np.zeros((H, W), bool)
    stroke[top:y1, x0:x1] = _dilate(reg > WM_DARK, 1)
    around = paint & ~stroke
    if around.any():
        dev = np.abs(rgb[around].astype(np.int16) - np.array(color)).max(axis=1)
        if (rgb[around].max(axis=1) > WM_BLACK).mean() > WM_MAX_BG_DEV or (dev > WM_BG_TOL).mean() > WM_MAX_BG_DEV:
            return None  # Hintergrund nicht einfarbig schwarz (z.B. dunkles Bild, das bis in den Rand reicht)
    return {"box": (X0 / W, Y0 / H, X1 / W, Y1 / H), "color": color, "paint": paint[Y0:Y1, X0:X1].copy()}


# Symbol unten rechts: Platz und Farben bestimmt symbol_place (auf einem Streifen in
# Originalausrichtung); hier nur Ausschneiden, Zurückdrehen und Einzeichnen.
_TO_ORIG = {90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_270}
_FROM_ORIG = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}


def _rect_rotated(rect: tuple, rotation: int, ow: int, oh: int) -> tuple:
    """Pixel-Rechteck (x0, y0, x1, y1) der Originalausrichtung -> im gedrehten Bild."""
    x0, y0, x1, y1 = rect
    if rotation == 90:    # im Uhrzeigersinn: (x, y) -> (oh-1-y, x)
        return oh - y1, x0, oh - y0, x1
    if rotation == 180:
        return ow - x1, oh - y1, ow - x0, oh - y0
    if rotation == 270:   # (x, y) -> (y, ow-1-x)
        return y0, ow - x1, y1, ow - x0
    return rect


def _crop_orig(im: Image.Image, rect: tuple, rotation: int, ow: int, oh: int) -> Image.Image:
    c = im.crop(_rect_rotated(rect, rotation, ow, oh))
    return c.transpose(_TO_ORIG[rotation]) if rotation in _TO_ORIG else c


@dataclass
class _CardGeom:
    """Karte in Originalausrichtung: Bildgröße, Ursprung der Schnittkante und Pixel je mm."""
    ow: int
    oh: int
    ox: float
    oy: float
    kx: float
    ky: float
    cw: float
    ch: float

    def px(self, box: tuple) -> tuple:
        return (self.ox + box[0] * self.kx, self.oy + box[1] * self.ky,
                self.ox + box[2] * self.kx, self.oy + box[3] * self.ky)

    def frac(self, box: tuple) -> tuple:
        x0, y0, x1, y1 = self.px(box)
        return x0 / self.ow, y0 / self.oh, x1 / self.ow, y1 / self.oh

    def rect(self, box: tuple, pad: int = 0) -> tuple:
        x0, y0, x1, y1 = self.px(box)
        return (max(0, math.floor(x0) - pad), max(0, math.floor(y0) - pad),
                min(self.ow, math.ceil(x1) + pad), min(self.oh, math.ceil(y1) + pad))


def _find_place(im: Image.Image, profile: dict, rotation: int, g: _CardGeom):
    sr = symbol_place.strip_rect(profile, g.cw, g.ch)
    x0, y0, x1, y1 = g.rect(sr)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    real = ((x0 - g.ox) / g.kx, (y0 - g.oy) / g.ky, (x1 - g.ox) / g.kx, (y1 - g.oy) / g.ky)
    crop = _crop_orig(im, (x0, y0, x1, y1), rotation, g.ow, g.oh).convert("RGB")
    size = (max(4, round((real[2] - real[0]) * symbol_place.PX_MM)),
            max(4, round((real[3] - real[1]) * symbol_place.PX_MM)))
    crop = crop.resize(size, Image.Resampling.BOX if crop.width >= size[0] else Image.Resampling.BILINEAR)
    return symbol_place.place(np.asarray(crop), real, g.cw, g.ch, profile)


def _draw_place(im: Image.Image, pl, profile: dict, rotation: int, g: _CardGeom) -> Image.Image:
    """Symbol (und ggf. die schwarze Ellipse) in Bildauflösung einzeichnen."""
    rect = g.rect(pl.badge or pl.box, pad=1)
    px0, py0, px1, py1 = rect
    pw, ph = px1 - px0, py1 - py0
    if pw < 2 or ph < 2:
        return im
    patch = np.asarray(_crop_orig(im, rect, rotation, g.ow, g.oh).convert("RGB")).astype(np.float32)
    if pl.badge:
        ss = 4
        ex0, ey0, ex1, ey1 = g.px(pl.badge)
        e = Image.new("L", (pw * ss, ph * ss), 0)
        ImageDraw.Draw(e).ellipse(((ex0 - px0) * ss, (ey0 - py0) * ss, (ex1 - px0) * ss, (ey1 - py0) * ss), fill=255)
        ea = np.asarray(e.resize((pw, ph), Image.Resampling.LANCZOS), np.float32)[..., None] / 255
        patch = patch * (1 - ea)                    # schwarze Ellipse
    sx0, sy0, sx1, sy1 = g.px(pl.box)
    mask = symbols.render_mask(profile["shape"], max(4, round(sy1 - sy0)))
    mw, mh = mask.size
    mx = round((sx0 + sx1) / 2 - mw / 2) - px0
    my = round((sy0 + sy1) / 2 - mh / 2) - py0
    ink = np.empty((mh, mw, 3), np.float32)
    cut = mw if pl.split is None else round(pl.split * mw)
    ink[:, :cut] = symbol_place.ink_rgb(pl.inks[0], profile)   # harte Trennung, nur zwei Farben
    ink[:, cut:] = symbol_place.ink_rgb(pl.inks[1], profile)
    al = np.asarray(mask, np.float32)[..., None] / 255
    # Ausschnitt von Maske und Patch, der sich überlappt
    ax0, ay0 = max(0, -mx), max(0, -my)
    bx0, by0 = max(0, mx), max(0, my)
    w, h = min(mw - ax0, pw - bx0), min(mh - ay0, ph - by0)
    if w > 0 and h > 0:
        a = al[ay0:ay0 + h, ax0:ax0 + w]
        patch[by0:by0 + h, bx0:bx0 + w] = (patch[by0:by0 + h, bx0:bx0 + w] * (1 - a)
                                           + ink[ay0:ay0 + h, ax0:ax0 + w] * a)
    out = Image.fromarray(np.clip(patch + 0.5, 0, 255).astype(np.uint8), "RGB")
    if rotation in _FROM_ORIG:
        out = out.transpose(_FROM_ORIG[rotation])
    res = im.copy()
    r = _rect_rotated(rect, rotation, g.ow, g.oh)
    res.paste(out, (r[0], r[1]))
    return res


def _rotate_box(box: tuple, rotation: int) -> tuple:
    """Box (Bildanteile) der Originalausrichtung -> nach ``prepare``-Drehung."""
    x0, y0, x1, y1 = box
    if rotation == 90:    # im Uhrzeigersinn
        return 1 - y1, x0, 1 - y0, x1
    if rotation == 180:
        return 1 - x1, 1 - y1, 1 - x0, 1 - y0
    if rotation == 270:
        return y0, 1 - x1, y1, 1 - x0
    return box


def _find_in(im: Image.Image, fx: float, fy: float) -> dict | None:
    if im.mode in ("RGBA", "LA", "P", "PA"):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (0, 0, 0))  # transparente Ecken = schwarzer Rand
        bg.paste(rgba, mask=rgba.getchannel("A"))
        im = bg
    elif im.mode != "RGB":
        im = im.convert("RGB")
    if im.width > 2 * WM_ANALYSIS_W:  # erst grob verkleinern (schnell), Feinarbeit in find_watermark
        im = im.reduce(im.width // (2 * WM_ANALYSIS_W))
    return find_watermark(im, fx, fy)


@functools.lru_cache(maxsize=512)
def _detect_jpeg(path: str, size: int, mtime: float, fx: float, fy: float) -> dict | None:
    with Image.open(path) as im:
        w, h = im.size
        im.draft("RGB", (WM_ANALYSIS_W, round(WM_ANALYSIS_W * h / w)))  # verkleinert dekodieren
        return _find_in(ImageOps.exif_transpose(im), fx, fy)


def detect_watermark(path: Path, card: dict, card_w_mm: float = config.DEFAULT_CARD_W_MM,
                     card_h_mm: float = config.DEFAULT_CARD_H_MM,
                     image: Image.Image | None = None) -> dict | None:
    """Wasserzeichen der Karte (Box in Originalausrichtung) oder None – gemäß Kartenmodus.

    JPEGs werden immer selbst verkleinert dekodiert (schnell und identisch zur Prüfung beim
    Durchreichen in die PDF); bei anderen Formaten wird ``image`` (bereits geladen, in
    Originalausrichtung) verwendet, falls übergeben."""
    if card.get("watermark", "auto") == "off":
        return None
    try:
        with Image.open(path) as probe:
            is_jpeg = probe.format == "JPEG"
            w, h = probe.size
            if probe.getexif().get(0x0112, 1) in (5, 6, 7, 8):  # EXIF-Drehung um 90°
                w, h = h, w
        rotation = int(card.get("rotation", 0)) % 360
        rw, rh = (h, w) if rotation in (90, 270) else (w, h)
        fx, fy = bleed_fractions(card.get("bleed_mode", "mpc"), rw, rh, card.get("bleed_mm"), card_w_mm, card_h_mm)
        if rotation in (90, 270):
            fx, fy = fy, fx
        if is_jpeg:
            st = path.stat()
            return _detect_jpeg(str(path), st.st_size, st.st_mtime, round(fx, 6), round(fy, 6))
        if image is not None:
            return _find_in(image, fx, fy)
        return _find_in(open_image(path), fx, fy)
    except Exception:  # pragma: no cover - defekte Bilder werden an anderer Stelle gemeldet
        return None


def _blackout(im: Image.Image, wm: dict, rotation: int) -> Image.Image:
    """Nur die Pixel der Maske ``paint`` (Wasserzeichen + Saum) mit der Randfarbe übermalen."""
    w, h = im.size
    x0, y0, x1, y1 = _rotate_box(wm["box"], rotation)
    bx0, by0 = math.floor(x0 * w), math.floor(y0 * h)
    bx1, by1 = max(bx0 + 1, math.ceil(x1 * w)), max(by0 + 1, math.ceil(y1 * h))
    paint = np.rot90(wm["paint"], k={90: -1, 180: 2, 270: 1}.get(rotation, 0))
    m = Image.fromarray((paint * 255).astype(np.uint8)).resize((bx1 - bx0, by1 - by0), Image.Resampling.BILINEAR)
    mask = Image.fromarray(np.where(np.asarray(m) >= 128, 255, 0).astype(np.uint8))
    out = im.copy()
    out.paste(Image.new("RGB", (bx1 - bx0, by1 - by0), tuple(wm["color"])), (bx0, by0), mask)
    return out


def _pad(im: Image.Image, px_x: int, px_y: int, mode: str) -> Image.Image:
    if px_x <= 0 and px_y <= 0:
        return im
    a = np.asarray(im)
    np_mode = "symmetric" if mode == "mirror" else "edge"
    a = np.pad(a, ((px_y, px_y), (px_x, px_x), (0, 0)), mode=np_mode)
    return Image.fromarray(a)


def prepare(path: Path, card: dict, max_dpi: float | None = None,
            synthetic_bleed_mm: float = config.SYNTHETIC_BLEED_MM,
            card_w_mm: float = config.DEFAULT_CARD_W_MM,
            card_h_mm: float = config.DEFAULT_CARD_H_MM, symbol: dict | None = None,
            draw_symbol: bool = True) -> Prepared:
    """Lädt ein Kartenbild und liefert es normalisiert als Karte + Bleed.

    ``symbol``: Symbol-Profil (``symbols.get_profile``) – wird unten rechts eingesetzt; Platz und
    Farben bestimmt ``symbol_place``. ``draw_symbol=False``: nur bestimmen und zurückgeben
    (Vorschaubilder: das Symbol wird je Projekt eingeblendet)."""
    im = open_image(path)
    wm = detect_watermark(path, card, card_w_mm, card_h_mm, image=im)
    rotation = int(card.get("rotation", 0)) % 360
    if rotation == 90:
        im = im.transpose(Image.Transpose.ROTATE_270)
    elif rotation == 180:
        im = im.transpose(Image.Transpose.ROTATE_180)
    elif rotation == 270:
        im = im.transpose(Image.Transpose.ROTATE_90)

    w, h = im.size
    mode = card.get("bleed_mode", "mpc")
    fx, fy = bleed_fractions(mode, w, h, card.get("bleed_mm"), card_w_mm, card_h_mm)

    # Auflösung begrenzen (spart Speicher & Druckzeit, ohne sichtbaren Verlust)
    if max_dpi:
        card_px_w = w * (1 - 2 * fx)
        dpi = card_px_w / (card_w_mm / config.MM_PER_INCH)
        if dpi > max_dpi * 1.02:
            scale = max_dpi / dpi
            new = (max(1, round(w * scale)), max(1, round(h * scale)))
            if im.mode not in ("RGB", "RGBA", "L", "LA", "CMYK"):
                im = im.convert("RGBA")
            im = im.resize(new, Image.Resampling.LANCZOS, reducing_gap=3.0)
            w, h = im.size

    im = _to_srgb(im)
    im = _flatten(im, bool(card.get("fill_corners", True)))

    wm_box = sym_box = badge_box = sym_ink = None
    if wm:
        im = _blackout(im, wm, rotation)
        wm_box = _rotate_box(wm["box"], rotation)
    if symbol:
        # fester Platz unten rechts in Leserichtung der Karte (= Originalausrichtung des Bildes);
        # Kartenmaße je Achse nach dem Seitenverhältnis (quer liegende Karten: Breite = 88 mm)
        turned = rotation in (90, 270)
        fw_mm, fh_mm = (card_h_mm, card_w_mm) if im.width > im.height else (card_w_mm, card_h_mm)
        fxo, fyo = (fy, fx) if turned else (fx, fy)
        cwo, cho = (fh_mm, fw_mm) if turned else (fw_mm, fh_mm)
        ow, oh = (im.height, im.width) if turned else im.size
        g = _CardGeom(ow, oh, fxo * ow, fyo * oh, ow * (1 - 2 * fxo) / cwo, oh * (1 - 2 * fyo) / cho, cwo, cho)
        pl = _find_place(im, symbol, rotation, g)
        if pl:
            if draw_symbol:
                im = _draw_place(im, pl, symbol, rotation, g)
            sym_box = _rotate_box(g.frac(pl.box), rotation)
            badge_box = _rotate_box(g.frac(pl.badge), rotation) if pl.badge else None
            sym_ink = pl.ink_info()

    synthetic = False
    if fx <= 0 and fy <= 0 and card.get("fill_corners", True):
        # Bild ohne Padding: Kartenkante = Bildkante -> eingebackene runde Ecken füllen
        im = _fill_baked_corners(im)
    if fx <= 0 and fy <= 0 and synthetic_bleed_mm > 0:
        px_per_mm_x = w / card_w_mm
        px_per_mm_y = h / card_h_mm
        pad_x = max(1, round(synthetic_bleed_mm * px_per_mm_x))
        pad_y = max(1, round(synthetic_bleed_mm * px_per_mm_y))
        im = _pad(im, pad_x, pad_y, card.get("bleed_fill", "edge"))
        fx = pad_x / im.size[0]
        fy = pad_y / im.size[1]
        synthetic = True
        nw, nh = im.size
        # Boxen auf das vergrößerte Bild umrechnen
        wm_box, sym_box, badge_box = ((None if b is None else ((b[0] * w + pad_x) / nw, (b[1] * h + pad_y) / nh,
                                                                (b[2] * w + pad_x) / nw, (b[3] * h + pad_y) / nh))
                                      for b in (wm_box, sym_box, badge_box))
    return Prepared(im, fx, fy, synthetic, wm_box, sym_box, sym_ink, badge_box)


def effective_dpi(w: int, h: int, card: dict) -> float:
    rotation = int(card.get("rotation", 0)) % 180
    if rotation == 90:
        w, h = h, w
    fx, _ = bleed_fractions(card.get("bleed_mode", "mpc"), w, h, card.get("bleed_mm"))
    return w * (1 - 2 * fx) / (config.DEFAULT_CARD_W_MM / config.MM_PER_INCH)


def make_thumbnail(path: Path, card: dict, out: Path, width_px: int = 360, symbol: dict | None = None) -> dict:
    """Thumbnail (Karte + Bleed, ohne Symbol) erzeugen. Gibt die Bleed-Anteile zurück und mit
    ``symbol`` Platz und Farben, mit denen das Symbol gedruckt würde (``symbol_box``,
    ``symbol_ink``, ``symbol_badge``)."""
    dpi = width_px / (config.DEFAULT_CARD_W_MM / config.MM_PER_INCH)
    # in Druckauflösung aufbereiten, damit die Symbol-Entscheidung dieselbe ist wie im PDF
    p = prepare(path, card, max_dpi=max(dpi, THUMB_ANALYSIS_DPI), symbol=symbol, draw_symbol=False)
    im = p.image
    target = round(width_px / max(1e-6, 1 - 2 * p.fx))
    if im.width > target * 1.02:
        im = im.resize((target, max(1, round(im.height * target / im.width))), Image.Resampling.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, "JPEG", quality=85, optimize=True)

    def r(b):
        return [round(v, 4) for v in b] if b else None
    return {"fx": p.fx, "fy": p.fy, "synthetic": p.synthetic, "watermark_box": r(p.watermark),
            "symbol_box": r(p.symbol), "symbol_ink": p.symbol_ink, "symbol_badge": r(p.badge)}


THUMB_ANALYSIS_DPI = 300


def encode_for_pdf(p: Prepared, quality: str) -> io.BytesIO:
    """Bild für die PDF-Einbettung kodieren (JPEG wird von reportlab 1:1 übernommen)."""
    buf = io.BytesIO()
    if quality == "original":
        p.image.save(buf, "PNG", optimize=False, compress_level=6)
    else:
        q = 95 if quality == "high" else 90
        p.image.save(buf, "JPEG", quality=q, subsampling=0 if quality == "high" else 2, optimize=True)
    buf.seek(0)
    return buf


QUALITY_MAX_DPI = {"original": None, "high": 1200, "standard": 600}


# ---------------------------------------------------------------------------
# PDF-Einbettung: Durchreichen, Aufbereiten, Cache
# ---------------------------------------------------------------------------
def _is_srgb(icc: bytes | None) -> bool:
    if not icc:
        return True
    try:
        desc = ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(icc)))
        return "srgb" in desc.lower()
    except Exception:
        return False


def _passthrough(path: Path, card: dict, max_dpi: float | None, card_w_mm: float, card_h_mm: float,
                 symbol: dict | None = None):
    """Original-JPEG unverändert einbetten, wenn keine Bearbeitung nötig ist
    (schnell und ohne erneute JPEG-Kompression)."""
    if symbol or int(card.get("rotation", 0)) % 360 or card.get("bleed_mode") == "none":
        return None  # Symbol: jede Karte wird ggf. verändert
    with Image.open(path) as im:
        if im.format != "JPEG" or im.mode not in ("RGB", "L"):
            return None
        if im.getexif().get(0x0112, 1) not in (0, 1):
            return None
        if not _is_srgb(im.info.get("icc_profile")):
            return None
        w, h = im.size
    fx, fy = bleed_fractions(card.get("bleed_mode", "mpc"), w, h, card.get("bleed_mm"), card_w_mm, card_h_mm)
    if fx <= 0 or fy <= 0:
        return None
    if max_dpi:
        dpi = w * (1 - 2 * fx) / (card_w_mm / config.MM_PER_INCH)
        if dpi > max_dpi * 1.02:
            return None
    if detect_watermark(path, card, card_w_mm, card_h_mm):
        return None  # Wasserzeichen muss geschwärzt werden
    return path, fx, fy


def pdf_image(path: Path, card: dict, quality: str, max_dpi: float | None,
              synthetic_bleed_mm: float, card_w_mm: float, card_h_mm: float,
              symbol: dict | None = None) -> tuple[Path | bytes, float, float]:
    """Liefert (Datei oder Bilddaten, fx, fy) für die PDF – mit Festplatten-Cache.

    Bevorzugt einen Dateipfad: reportlab erkennt Duplikate dann am Pfad statt jedes
    Bild bei jedem Einsatz komplett zu dekodieren und zu hashen."""
    pt = _passthrough(path, card, max_dpi, card_w_mm, card_h_mm, symbol)
    if pt:
        return pt
    st = path.stat()
    key_src = json.dumps([path.name, st.st_size, int(st.st_mtime), quality, max_dpi, synthetic_bleed_mm,
                          card_w_mm, card_h_mm, card.get("bleed_mode"), card.get("bleed_mm"),
                          card.get("rotation"), card.get("fill_corners", True), card.get("bleed_fill"),
                          card.get("watermark", "auto"), symbols.cache_key(symbol), 8])
    key = hashlib.sha1(key_src.encode()).hexdigest()[:20]
    data_path = config.CACHE_DIR / f"{key}.bin"
    meta_path = config.CACHE_DIR / f"{key}.json"
    try:
        meta = json.loads(meta_path.read_text())
        if data_path.exists():
            return data_path, meta["fx"], meta["fy"]
    except (OSError, ValueError, KeyError):
        pass
    p = prepare(path, card, max_dpi=max_dpi, synthetic_bleed_mm=synthetic_bleed_mm,
                card_w_mm=card_w_mm, card_h_mm=card_h_mm, symbol=symbol)
    data = encode_for_pdf(p, quality).getvalue()
    try:
        config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = data_path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(data_path)
        meta_path.write_text(json.dumps({"fx": p.fx, "fy": p.fy}))
        return data_path, p.fx, p.fy
    except OSError:
        return data, p.fx, p.fy


def prune_cache(max_bytes: int = 3 * 1024 ** 3) -> None:
    files = sorted(config.CACHE_DIR.glob("*.bin"), key=lambda f: f.stat().st_atime, reverse=True)
    total = 0
    for f in files:
        total += f.stat().st_size
        if total > max_bytes:
            f.unlink(missing_ok=True)
            f.with_suffix(".json").unlink(missing_ok=True)
