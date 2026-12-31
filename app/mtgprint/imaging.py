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
import threading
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
    places: dict | None = None      # {Symbol: {"box", "ink", "badge"}} für ``prepare(places=…)``
    watermark_parts: list | None = None  # Teilflächen von ``watermark`` (je Fund eine Box, zum Anzeigen)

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


# Obergrenze für gleichzeitig dekodierte Bilder im ganzen Prozess (je Bild > 100 MB RAM) – auch wenn
# mehrere Anfragen parallel laufen, z.B. nach mehrfachem Neuladen der Seite.
_slots = threading.BoundedSemaphore(max(1, config.WORKERS))


def _limited(fn):
    @functools.wraps(fn)
    def run(*args, **kwargs):
        with _slots:
            return fn(*args, **kwargs)
    return run


@_limited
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
WM_LOGO_H, WM_LOGO_W = 0.05, 0.10  # Ersteller-Logo rechts der Sammlerinfos (JohnPrime, Kreis, Teufel): max. Größe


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


# Zusätze im Sammlerinfo-Block unten links (z.B. "WillieTanner Proxy • NOT FOR SALE"): Analyse in
# doppelter Auflösung (ein "•" ist bei 500 px nur ~3 px groß). Maße relativ zur Versalhöhe.
WM_BELOW_W = 0.1         # Fenster unter einem Fund: je Seite so viel Breite dazu …
WM_BELOW_DEV = 0.1       # … darin höchstens dieser Anteil heller Pixel
WM_SIDE_DARK = 0.85      # Anteil dunkler Pixel am Seitenrand (Bild darf oberhalb des Textrahmens bis an den Rand reichen)
LB_SCALE = 2
LB_MIN_LINE = 0.35       # flachere Stücke (Punkte, Unterlängen) gehören zur Nachbarzeile
LB_MAX_LINE = 0.035      # höher (Anteil der Kartenhöhe) = keine Textzeile
LB_WORD_GAP = 0.33       # Lücke ab der ein neues Wort beginnt (Buchstabenabstand ≤ ~0,2)
LB_BIG_GAP = 1.3         # Lücke ab der ein neuer Abschnitt beginnt
LB_STYLE_GAP = 0.45      # Schriftwechsel zählt nur bei einer Lücke über dem Wortabstand …
LB_STYLE_THICK = 1.4     # … und deutlich anderer Strichstärke (Schrifthöhe allein zählt nicht:
                         # Proxyshop setzt den Erstellernamen oft in Kapitälchen direkt neben die Nummer)
LB_SPLIT = 0.08          # Zeilenprofil darunter = Lücke zwischen zwei sich berührenden Zeilen
LB_ALIGN = 1.0           # nach großer Lücke bündig über einem Wort der 2. Zeile = Proxyshop-Spalte (bleibt)
                         # (nur noch, wenn der Künstler oben steht)
# Glyphen der oberen Zeile: Vorlagen aus tools/make_glyphs.py
GLYPH_FILE = Path(__file__).with_name("glyphs.npz")
LB_GLYPH = (12, 16)      # Vorlagenraster (Breite, Höhe)
LB_ASPECT = 0.35         # Abzug je Unterschied im (log.) Seitenverhältnis
LB_LETTER = 0.06         # Buchstabe: Vorsprung vor der besten Ziffer …
LB_DIGIT = 0.1           # … Ziffer: Vorsprung vor dem besten Buchstaben (sonst zweideutig)
LB_LINE_GAP = 1.2        # Nummernzeile: höchstens so weit (× Versalhöhe) über der zweiten Zeile
LB_BRUSH = 0.25          # Pinsel „✑“: Vorsprung vor jeder Ziffer und jedem Buchstaben
LB_AMBIG = set("OoQDIliSsZzBG")       # sehen Ziffern zu ähnlich (0, 1, 5, 2, 8, 6)
LB_RARITY = set("CURMSPLTBcurmsplt")  # Seltenheit (Common … Mythic, Special, Promo, Land, Token, Bonus)


def _runs(idx: np.ndarray, gap: float) -> list[tuple[int, int]]:
    """Aufeinanderfolgende Indizes zu (Anfang, Ende) zusammenfassen; Lücken < gap überbrücken."""
    out: list[tuple[int, int]] = []
    if not len(idx):
        return out
    s = p = int(idx[0])
    for i in idx[1:]:
        i = int(i)
        if i - p > gap:
            out.append((s, p + 1))
            s = i
        p = i
    out.append((s, p + 1))
    return out


def _block(b: np.ndarray, c0: int, c1: int, n: int = 1) -> dict:
    """Maße eines Spaltenbereichs einer Textzeile (Maske ``b``)."""
    sub = b[:, c0:c1]
    ys = np.flatnonzero(sub.any(axis=1))
    # Strichstärke: mittlere Länge der hellen Läufe waagrecht + senkrecht (fett ≈ 1,5× normal)
    def run_len(m: np.ndarray) -> float:
        runs = int((np.diff(m.astype(np.int8), axis=1) == 1).sum() + m[:, 0].sum())
        return m.sum() / max(1, runs)
    return {"x0": c0, "x1": c1, "y0": int(ys[0]), "y1": int(ys[-1]) + 1, "n": n,
            "thick": run_len(sub) + run_len(sub.T), "sep": None}


def _words(b: np.ndarray, gap: float, dot=None) -> list[dict]:
    """Wörter einer Textzeile (Maske ``b``): Spaltenblöcke, getrennt durch Lücken > gap.
    ``dot(piece) -> bool``: solche Einzelzeichen (Mittelpunkt „•“) trennen immer, auch eng gesetzt."""
    out: list[dict] = []
    cur: list[tuple[int, int]] = []

    def close():
        if cur:
            out.append(_block(b, cur[0][0], cur[-1][1], len(cur)))
            cur.clear()
    for c0, c1 in _runs(np.flatnonzero(b.any(axis=0)), 1):
        if dot is not None and dot(_block(b, c0, c1)):
            close()
            w = _block(b, c0, c1)
            w["sep"] = "dot"
            out.append(w)
            continue
        if cur and c0 - cur[-1][1] + 1 > gap:
            close()
        cur.append((c0, c1))
    close()
    return out


def _is_dot(w: dict, cap: float, base: float) -> bool:
    """Mittelpunkt „•“: klein, etwa quadratisch, mittig über der Grundlinie (ein „.“ sitzt darauf,
    ein Apostroph „'“ hängt oben an der Versalhöhe)."""
    ww, hh = w["x1"] - w["x0"], w["y1"] - w["y0"]
    mid = (w["y0"] + w["y1"]) / 2
    return (0.2 * cap <= ww <= 0.55 * cap and 0.2 * cap <= hh <= 0.55 * cap and ww <= 1.6 * hh
            and hh <= 1.6 * ww and w["y1"] <= base - 0.08 * cap and base - 0.65 * cap <= mid <= base - 0.2 * cap)


def _sep_kind(w: dict, cap: float, base: float) -> str | None:
    """Trennzeichen zwischen Wörtern: Punkt "•", Strich "|" oder Gedankenstrich "-"/"–"."""
    if w["n"] != 1:
        return None
    ww, hh = w["x1"] - w["x0"], w["y1"] - w["y0"]
    mid = (w["y0"] + w["y1"]) / 2
    centered = base - 0.8 * cap <= mid <= base - 0.2 * cap
    if _is_dot(w, cap, base):
        return "dot"
    if ww <= 0.22 * cap and hh >= 0.85 * cap and w["y1"] >= base + 0.1 * cap:
        return "bar"            # "|" reicht unter die Grundlinie – ein "l" oder "I" nicht
    if hh <= 0.25 * cap and 0.3 * cap <= ww <= 1.5 * cap and centered:
        return "dash"
    return None


def _split_line(prof: np.ndarray, r0: int, r1: int) -> list[list[int]]:
    """Zeilen trennen, die sich nur über Unter-/Oberlängen oder Akzente berühren ("Proxy" über "LOÏC"):
    an einer fast leeren Pixelzeile, wenn darüber und darunter je eine halbe Zeilenhöhe Text steht."""
    p = prof[r0:r1]
    h = r1 - r0
    lo, hi = round(0.3 * h), round(0.7 * h)
    if hi - lo < 2 or p.max() == 0:
        return [[r0, r1]]
    i = lo + int(np.argmin(p[lo:hi]))
    if p[i] > LB_SPLIT * p.max() or min(i, h - i - 1) < 6:
        return [[r0, r1]]
    return _split_line(prof, r0, r0 + i) + _split_line(prof, r0 + i + 1, r1)


@functools.cache
def _glyph_templates() -> tuple:
    z = np.load(GLYPH_FILE)
    chars = str(z["chars"])
    vecs = np.array([_norm_vec(a) for a in z["imgs"]])
    is_digit = np.array([c in str(z["digits"]) for c in chars])
    return (chars, vecs, np.log(z["aspect"]), is_digit,
            _norm_vec(z["brush"]), float(np.log(z["brush_aspect"])))


def _norm_vec(img: np.ndarray) -> np.ndarray:
    v = img.astype(np.float32).ravel()
    v -= v.mean()
    n = np.linalg.norm(v)
    return v / n if n else v


def _glyph_vec(a: np.ndarray) -> np.ndarray:
    im = Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8))
    return _norm_vec(np.asarray(im.resize(LB_GLYPH, Image.Resampling.BOX)))


def _glyph(a: np.ndarray) -> tuple[str, float, float, float]:
    """Ein Zeichen (Helligkeit 0..1) mit den Vorlagen vergleichen: (bestes Zeichen, beste Ziffer,
    bester Buchstabe, Pinsel) – Korrelation minus Abzug für ein anderes Seitenverhältnis."""
    chars, vecs, log_asp, is_digit, brush, brush_asp = _glyph_templates()
    v = _glyph_vec(a)
    asp = math.log(max(a.shape[1] / a.shape[0], 0.05))
    s = vecs @ v - LB_ASPECT * np.abs(log_asp - asp)
    return (chars[int(np.argmax(s))], float(s[is_digit].max()), float(s[~is_digit].max()),
            float(v @ brush) - LB_ASPECT * abs(asp - brush_asp))


def _pieces(g: np.ndarray, b: np.ndarray) -> list[dict]:
    """Einzelzeichen einer Textzeile: Spaltenläufe der Maske, mit Helligkeit 0..1."""
    out = []
    for c0, c1 in _runs(np.flatnonzero(b.any(axis=0)), 1):
        ys = np.flatnonzero(b[:, c0:c1].any(axis=1))
        y0, y1 = int(ys[0]), int(ys[-1]) + 1
        out.append({"c0": c0, "c1": c1, "y0": y0, "y1": y1,
                    "a": np.clip((g[y0:y1, c0:c1] - 40) / 150, 0, 1)})
    return out


def _has_brush(pieces: list[dict], cap: float) -> bool:
    """Steht das Pinsel-Symbol „✑“ (vor dem Künstlernamen) in der Zeile?"""
    for p in pieces:
        if 0.4 * cap <= p["y1"] - p["y0"] <= cap:
            _, d, l, br = _glyph(p["a"])
            if br - max(d, l) > LB_BRUSH:
                return True
    return False


def _word_kind(pieces: list[dict], cap: float, base: float) -> str:
    """Wortklasse der oberen Zeile: number, single (einzelner Großbuchstabe), neutral (nur
    zweideutige Zeichen in Versalhöhe, z.B. „000“) oder text."""
    if not pieces:
        return "text"
    n = n_letter = n_digit = 0
    full_all = True
    single = None
    for p in pieces:
        ch, d, l, _ = _glyph(p["a"])
        # "/" mit angrenzender Ziffer verschmolzen: von über der Versalhöhe bis unter die Grundlinie
        slashy = p["y0"] <= base - 0.95 * cap and p["y1"] > base + 0.08 * cap
        full = p["y0"] <= base - 0.8 * cap and p["y1"] <= base + 0.15 * cap
        n += 1
        n_letter += not slashy and (not full or (l - d > LB_LETTER and ch not in LB_AMBIG))
        n_digit += not slashy and full and d - l >= LB_DIGIT
        full_all &= full or slashy
        single = ch if full and not slashy else None
    if n == 1 and single in LB_RARITY:
        return "single"
    if n_letter <= 0.25 * n and n_digit >= 1:
        return "number"
    if n_letter == 0 and full_all:
        return "neutral"
    return "text"


def _number_line_keep(words: list[dict], pieces: list[dict], cap: float, base: float) -> list[bool]:
    """Obere Zeile mit Nummer: welche Wörter bleiben (Sammlernummer und Seltenheitsbuchstabe)."""
    kinds = ["sep" if w["sep"] else
             _word_kind([p for p in pieces if p["c0"] >= w["x0"] and p["c1"] <= w["x1"]], cap, base)
             for w in words]
    idx = [i for i, k in enumerate(kinds) if k != "sep"]

    def neighbour(i: int, step: int) -> int | None:
        j = i + step
        while 0 <= j < len(kinds) and kinds[j] == "sep":
            j += step
        return j if 0 <= j < len(kinds) else None
    # zweideutige Wörter („000“, „0“) am Zeilenanfang (ggf. nach der Seltenheit) oder direkt neben
    # einer Nummer gehören zu ihr (weite Laufweite trennt „0129“ in „01 29“)
    if idx:
        if kinds[idx[0]] == "single" and len(idx) > 1 and kinds[idx[1]] == "neutral":
            kinds[idx[1]] = "number"
        if kinds[idx[0]] == "neutral":
            kinds[idx[0]] = "number"
    changed = True
    while changed:
        changed = False
        for i in idx:
            if kinds[i] == "neutral" and any(0 <= j < len(kinds) and kinds[j] == "number" for j in (i - 1, i + 1)):
                kinds[i] = "number"
                changed = True
    keep = []
    for i, k in enumerate(kinds):
        if k == "single":   # Seltenheit nur direkt vor oder nach der Nummer
            k = "number" if any(j is not None and kinds[j] == "number"
                                for j in (neighbour(i, -1), neighbour(i, 1))) else "text"
        keep.append(k == "number")
    return keep


def _left_block_extras(im: Image.Image, H: int, W: int, top: int, y1: int, x0: int,
                       left_end: int, keep: np.ndarray, ch: int) -> np.ndarray | None:
    """Maske (Analyse-Raster, Zeilen top..y1, Spalten x0..x0+left_end) der Zusätze im linken Block.

    Obere Zeile: alles außer Sammlernummer und Seltenheitsbuchstabe. Steht dort der Künstler
    („✑ Name“), nur der hintere Teil nach einem Trenner (außer der Proxyshop-Spalte).
    Dazu eine dritte Zeile. None, wenn nichts zu entfernen ist."""
    s = LB_SCALE
    cols = x0 + left_end
    if y1 - top < 3 or left_end < 4:
        return None
    sx, sy = im.width / W, im.height / H
    strip = im.convert("L").crop((0, round(top * sy), round(cols * sx), round(y1 * sy)))
    g = np.asarray(strip.resize((cols * s, (y1 - top) * s), Image.Resampling.BILINEAR)).astype(np.int16)
    k = np.repeat(np.repeat(keep[top:y1, :cols], s, axis=0), s, axis=1)
    b = (g > WM_BRIGHT) & ~k
    b[:, :x0 * s] = False
    # Textzeilen per Zeilenprojektion; flache Stücke der nächsten Zeile zuschlagen
    lines = []
    for r in _runs(np.flatnonzero(b.any(axis=1)), 1):
        lines += _split_line(b.sum(axis=1), *r)
    if not lines:
        return None
    hmax = max(r[1] - r[0] for r in lines)
    for r in [r for r in lines if r[1] - r[0] < LB_MIN_LINE * hmax]:
        lines.remove(r)
        if lines:
            near = min(lines, key=lambda q: min(abs(q[0] - r[1]), abs(r[0] - q[1])))
            near[0], near[1] = min(near[0], r[0]), max(near[1], r[1])
    lines.sort()
    if len(lines) < 2 or any(r[1] - r[0] > LB_MAX_LINE * ch * s for r in lines):
        return None
    out = np.zeros_like(b)
    # obere Zeile: Wörter, Trenner, Abschnitte
    l0, l1 = lines[0]
    top_b = b[l0:l1]
    words = _words(top_b, 0)
    base = float(np.median([w["y1"] for w in words]))      # Grundlinie (Unterlängen sind seltener)
    # Versalhöhe: Oberkante der höchsten Zeichen (Großbuchstaben, Oberlängen), nicht der x-Höhe
    cap = max(2.0, base - float(np.percentile([w["y0"] for w in words], 10)))
    words = _words(top_b, LB_WORD_GAP * cap, dot=lambda p: _is_dot(p, cap, base))
    for w in words:
        w["sep"] = w["sep"] or _sep_kind(w, cap, base)
    pieces = _pieces(g[l0:l1], top_b)
    # Nummernzeile: dicht über der zweiten Zeile (sonst z.B. Flavor-Text einer dunklen Karte),
    # ohne Künstler – darin bleiben nur Sammlernummer und Seltenheit
    if lines[1][0] - l1 <= LB_LINE_GAP * cap and not _has_brush(pieces, cap):
        for w, kept in zip(words, _number_line_keep(words, pieces, cap, base)):
            if not kept:
                out[l0:l1, w["x0"]:w["x1"]] = top_b[:, w["x0"]:w["x1"]]
        return _left_block_finish(out, b, lines, x0, left_end)
    second = _words(b[lines[1][0]:lines[1][1]], LB_WORD_GAP * cap)
    starts = [w["x0"] for w in second[1:]]

    def aligned(x: int) -> bool:
        return any(abs(x - st) <= LB_ALIGN * cap for st in starts)

    cut = None              # Spalte, ab der die obere Zeile entfernt wird
    sep_x = None            # Beginn der Trenner vor dem aktuellen Wort
    seen_sep = False
    prev = None
    n_seg = 0               # Wörter im aktuellen Abschnitt
    for i, w in enumerate(words):
        if w["sep"]:
            sep_x = w["x0"] if sep_x is None else sep_x
            seen_sep = True
            continue
        if prev is not None:
            gap = w["x0"] - prev["x1"]
            wide = sep_x is None and gap >= LB_BIG_GAP * cap
            new_seg = sep_x is not None or wide
            rest = sum(1 for q in words[i:] if not q["sep"])
            # Schriftwechsel ohne Trenner („2021 Custom Proxy NOT FOR SALE“): nur zwischen ganzen
            # Wortgruppen – nicht zwischen Seltenheit und Nummer („U 2662“) und nicht hinter
            # Seltenheit + Nummer, wo die Proxyshop-Spalte in anderer Schrift beginnt („C 0129 Esax's Proxy“)
            if not new_seg and not seen_sep and n_seg >= 3 and rest >= 2 and gap >= LB_STYLE_GAP * cap:
                ta, tb = sorted((prev["thick"], w["thick"]))
                new_seg = tb >= LB_STYLE_THICK * ta
            if new_seg:
                seen_sep = True
                n_seg = 0
                # Proxyshop-Spalte: nur nach großer Lücke (nach "•", "|" oder Schriftwechsel nie)
                if not (wide and aligned(w["x0"])):
                    cut = sep_x if sep_x is not None else w["x0"]
                    break
        prev = w
        n_seg += 1
        sep_x = None
    if cut is not None:
        out[l0:l1, cut:] = top_b[:, cut:]
    return _left_block_finish(out, b, lines, x0, left_end)


def _left_block_finish(out: np.ndarray, b: np.ndarray, lines: list, x0: int, left_end: int) -> np.ndarray | None:
    s = LB_SCALE
    if len(lines) >= 3:     # eigene dritte Zeile (z.B. "NOT FOR SALE" unter dem Künstler)
        r0, r1 = lines[-1]
        out[r0:r1] = b[r0:r1]
    if not out.any():
        return None
    h, w_ = out.shape[0] // s, out.shape[1] // s
    small = out[:h * s, :w_ * s].reshape(h, s, w_, s).any(axis=(1, 3))
    return small[:, x0:x0 + left_end]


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
    In diesem Block werden nur Zusätze entfernt (``_left_block_extras``): in der oberen Zeile alles
    außer Sammlernummer und Seltenheit („PROXY“, „Esax's Proxy“, „• NOT FOR SALE“) und eine eigene
    dritte Zeile.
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
    if (sides < WM_DARK).mean() < WM_SIDE_DARK:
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
        ein kleines Logo rechts der Sammlerinfos, auf einfarbigem Rand. Farbige Symbole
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
        # breiter darunter muss leerer Rand sein (nicht ein fast schwarzes Gemälde, das bis in den Rand reicht)
        m = round(WM_BELOW_W * cw)
        below = reg[yy[-1] + 3:, max(0, r[0] - m):r[1] + m]
        if below.size and (below > WM_DARK).mean() > WM_BELOW_DEV:
            return False
        text = h <= WM_TEXT_H and w >= WM_MIN_W
        logo = h <= WM_LOGO_H and w <= WM_LOGO_W    # Ersteller-Logo (z.B. Kreis mit Initialen, Teufel)
        return text or logo

    wm = [r for r in runs if is_watermark(r)]
    extra = np.zeros_like(bright)
    if left_end:
        m = _left_block_extras(im, H, W, top, y1, x0, left_end, keep, ch)
        if m is not None:
            # nicht nur "hell": schmale Zeichen ("|", "•") sind im Analyse-Raster nur noch grau
            extra[:, :left_end] = m & (reg[:, :left_end] > WM_DARK) & ~keep[top:y1, x0:x0 + left_end]
            px_ = rgb[top:y1, x0:x1][extra].astype(np.int16)
            # nur graue/weiße Schrift auf einfarbig schwarzem Rand (sonst bleibt der Block, wie er ist)
            around = _dilate(extra, WM_HALO) & ~_dilate(reg > WM_DARK, 1)
            near = rgb[top:y1, x0:x1][around].astype(np.int16)
            if (not len(px_) or np.median(px_.max(axis=1) - px_.min(axis=1)) > WM_MAX_CHROMA
                    or (len(near) and ((near.max(axis=1) > WM_BLACK).mean() > WM_MAX_BG_DEV
                                       or (np.abs(near - np.array(color)).max(axis=1) > WM_BG_TOL).mean() > WM_MAX_BG_DEV))):
                extra[:] = False
    if not wm and not extra.any():
        return None
    acc = extra.copy()
    for r in wm:
        acc[:, r[0]:r[1]] = bright[:, r[0]:r[1]]
    # alle übrigen hellen Pixel (Sammlerinfos, Symbole …) zusätzlich schützen – im linken Block
    # nur knapp, damit z.B. ein "•" direkt hinter einem bleibenden Wort ganz verschwindet
    other = bright & ~acc
    protect = _dilate(other, WM_KEEP_MARGIN + 1)
    if left_end and extra.any():
        protect[:, :left_end] = _dilate(other, 1)[:, :left_end]
    keep[top:y1, x0:x1] |= protect
    xs_acc = np.flatnonzero(acc.any(axis=0))
    bx0, bx1 = int(xs_acc[0]), int(xs_acc[-1]) + 1
    ys = np.flatnonzero(acc.any(axis=1))
    px, py = 0.015 * cw, 0.008 * ch
    # Box auf ganze Analyse-Pixel, damit die Schutzmaske exakt dazu passt
    X0 = math.floor(max(x0 + bx0 - px, x0 if extra.any() else (x0 + left_end + 1 if left_end else 0)))
    X1 = math.ceil(min(x1 - sw, x0 + bx1 + px))
    Y0 = math.floor(max(frame + 2, top + ys[0] - py))
    Y1 = math.ceil(min(y1 + round(fy * H), top + ys[-1] + 1 + py))
    # Übermalt wird nur die Schrift samt schmalem Saum (Kantenglättung), nie die ganze Box.
    paint = np.zeros((H, W), bool)
    paint[top:y1, x0:x1] = _dilate(acc, WM_HALO)
    paint &= ~keep
    paint[top:y1, x0:x1] |= acc             # die Schrift selbst immer
    # Nur auf schwarzem Hintergrund: alles im Saum außer der Schrift selbst muss schwarz sein
    stroke = np.zeros((H, W), bool)
    stroke[top:y1, x0:x1] = _dilate(reg > WM_DARK, 1)
    around = paint & ~stroke
    if around.any():
        dev = np.abs(rgb[around].astype(np.int16) - np.array(color)).max(axis=1)
        if (rgb[around].max(axis=1) > WM_BLACK).mean() > WM_MAX_BG_DEV or (dev > WM_BG_TOL).mean() > WM_MAX_BG_DEV:
            return None  # Hintergrund nicht einfarbig schwarz (z.B. dunkles Bild, das bis in den Rand reicht)
    # Teilflächen zum Anzeigen (z.B. "• NOT FOR SALE" links und "mpcfill.com" rechts getrennt –
    # die Gesamt-Box würde auch die bleibenden Sammlerinfos dazwischen überdecken)
    parts = []
    for c0, c1 in _runs(xs_acc, gap):
        for r0, r1 in _runs(np.flatnonzero(acc[:, c0:c1].any(axis=1)), 2):
            cs = np.flatnonzero(acc[r0:r1, c0:c1].any(axis=0))
            parts.append((float(x0 + c0 + cs[0] - 1) / W, float(top + r0 - 1) / H,
                          float(x0 + c0 + cs[-1] + 2) / W, float(top + r1 + 1) / H))
    return {"box": (X0 / W, Y0 / H, X1 / W, Y1 / H), "color": color, "paint": paint[Y0:Y1, X0:X1].copy(),
            "parts": parts}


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
        im.draft("RGB", (2 * WM_ANALYSIS_W, round(2 * WM_ANALYSIS_W * h / w)))  # verkleinert dekodieren (linker Block: doppelte Auflösung)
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
            draw_symbol: bool = True, places: dict | None = None) -> Prepared:
    """Lädt ein Kartenbild und liefert es normalisiert als Karte + Bleed.

    ``symbol``: Symbol-Profil (``symbols.get_profile``) – wird unten rechts eingesetzt; Platz und
    Farben bestimmt ``symbol_place``. ``draw_symbol=False``: nur bestimmen und zurückgeben.
    ``places``: {Name: Symbol-Profil} – Platz und Farben für mehrere Symbole bestimmen, ohne sie zu
    zeichnen (Vorschaubilder: das Symbol wird je Projekt eingeblendet)."""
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
    wm_parts = []
    if wm:
        im = _blackout(im, wm, rotation)
        wm_box = _rotate_box(wm["box"], rotation)
        wm_parts = [_rotate_box(b, rotation) for b in wm.get("parts") or [wm["box"]]]
    found = {}
    if symbol or places:
        # fester Platz unten rechts in Leserichtung der Karte (= Originalausrichtung des Bildes);
        # Kartenmaße je Achse nach dem Seitenverhältnis (quer liegende Karten: Breite = 88 mm)
        turned = rotation in (90, 270)
        fw_mm, fh_mm = (card_h_mm, card_w_mm) if im.width > im.height else (card_w_mm, card_h_mm)
        fxo, fyo = (fy, fx) if turned else (fx, fy)
        cwo, cho = (fh_mm, fw_mm) if turned else (fw_mm, fh_mm)
        ow, oh = (im.height, im.width) if turned else im.size
        g = _CardGeom(ow, oh, fxo * ow, fyo * oh, ow * (1 - 2 * fxo) / cwo, oh * (1 - 2 * fyo) / cho, cwo, cho)

        def info(pl) -> dict:
            return {"box": _rotate_box(g.frac(pl.box), rotation), "ink": pl.ink_info(),
                    "badge": _rotate_box(g.frac(pl.badge), rotation) if pl.badge else None}
        for key, prof in (places or {}).items():
            pl = _find_place(im, prof, rotation, g)
            found[key] = info(pl) if pl else None
        pl = _find_place(im, symbol, rotation, g) if symbol else None
        if pl:
            if draw_symbol:
                im = _draw_place(im, pl, symbol, rotation, g)
            sym_box, sym_ink, badge_box = info(pl).values()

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
        def grow(b):
            return None if b is None else ((b[0] * w + pad_x) / nw, (b[1] * h + pad_y) / nh,
                                           (b[2] * w + pad_x) / nw, (b[3] * h + pad_y) / nh)
        wm_box, sym_box, badge_box = grow(wm_box), grow(sym_box), grow(badge_box)
        wm_parts = [grow(b) for b in wm_parts]
        found = {k: v and {**v, "box": grow(v["box"]), "badge": grow(v["badge"])} for k, v in found.items()}
    return Prepared(im, fx, fy, synthetic, wm_box, sym_box, sym_ink, badge_box, found, wm_parts or None)


def effective_dpi(w: int, h: int, card: dict) -> float:
    rotation = int(card.get("rotation", 0)) % 180
    if rotation == 90:
        w, h = h, w
    fx, _ = bleed_fractions(card.get("bleed_mode", "mpc"), w, h, card.get("bleed_mm"))
    return w * (1 - 2 * fx) / (config.DEFAULT_CARD_W_MM / config.MM_PER_INCH)


@_limited
def make_thumbnail(path: Path, card: dict, out: Path, width_px: int = 360, places: dict | None = None) -> dict:
    """Thumbnail (Karte + Bleed, ohne Symbol) erzeugen. Gibt die Bleed-Anteile zurück und mit
    ``places`` ({Name: Symbol-Profil}) Platz und Farben, mit denen das jeweilige Symbol gedruckt
    würde (``symbol_places``: {Name: {"box", "ink", "badge"} oder None})."""
    dpi = width_px / (config.DEFAULT_CARD_W_MM / config.MM_PER_INCH)
    # in Druckauflösung aufbereiten, damit die Symbol-Entscheidung dieselbe ist wie im PDF
    p = prepare(path, card, max_dpi=max(dpi, THUMB_ANALYSIS_DPI), places=places)
    im = p.image
    target = round(width_px / max(1e-6, 1 - 2 * p.fx))
    if im.width > target * 1.02:
        im = im.resize((target, max(1, round(im.height * target / im.width))), Image.Resampling.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, "JPEG", quality=85, optimize=True)

    def r(b):
        return [round(v, 4) for v in b] if b else None
    return {"fx": p.fx, "fy": p.fy, "synthetic": p.synthetic, "watermark_box": r(p.watermark),
            "watermark_parts": [r(b) for b in p.watermark_parts] if p.watermark_parts else None,
            "symbol_places": {k: v and {"box": r(v["box"]), "ink": v["ink"], "badge": r(v["badge"])}
                              for k, v in p.places.items()}}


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


@_limited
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
