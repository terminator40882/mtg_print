"""Zentrale Konfiguration (Umgebungsvariablen, Pfade, physikalische Konstanten)."""
from __future__ import annotations

import os
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    value = os.environ.get(name, default)
    return value.strip() if isinstance(value, str) else default


DATA_DIR = Path(_env("DATA_DIR", "/data"))
CARDS_DIR = DATA_DIR / "cards"          # Originalbilder
THUMBS_DIR = DATA_DIR / "thumbs"        # Vorschaubilder (inkl. Bleed)
PROJECTS_DIR = DATA_DIR / "projects"    # Projekt-JSONs
EXPORTS_DIR = DATA_DIR / "exports"      # erzeugte PDFs
CACHE_DIR = DATA_DIR / "cache"          # aufbereitete Bilder für PDFs (beschleunigt Wiederholungen)
SETTINGS_FILE = DATA_DIR / "settings.json"
CARDS_FILE = DATA_DIR / "cards.json"

# --- Drucker -------------------------------------------------------------
# Zwei treiberlose Drucker: "inkjet" (Canon G650, normales Drucken) und
# "laser" (Folieren). PRINTER_IP/PRINTER_URI/PRINTER_QUEUE gelten wie bisher
# für den Inkjet, damit bestehende .env-Dateien weiter funktionieren.
PRINTER_IP = _env("PRINTER_IP")
PRINTER_URI = _env("PRINTER_URI")  # optional, überschreibt PRINTER_IP
PRINTER_QUEUE = _env("PRINTER_QUEUE", "Canon_G650") or "Canon_G650"
# "auto" = automatisch Glossy II / Glossy aus den vom Drucker gemeldeten Typen wählen
PRINT_MEDIA_TYPE = _env("PRINT_MEDIA_TYPE", "auto") or "auto"
PRINT_QUALITY = _env("PRINT_QUALITY", "high") or "high"   # draft | normal | high
PRINT_INPUT_SLOT = _env("PRINT_INPUT_SLOT", "auto") or "auto"

# Nicht bedruckbarer Rand bei Druck MIT Rand (Canon PIXMA: oben 3, unten 5, seitlich 3,4 mm)
PRINTER_MARGINS_MM = {"l": 3.4, "r": 3.4, "t": 3.0, "b": 5.0}
LASER_MARGINS_MM = {"l": 4.2, "r": 4.2, "t": 4.2, "b": 4.2}

PRINTERS = {
    "inkjet": {
        "label": "Inkjet",
        "kind": "inkjet",
        "ip": PRINTER_IP,
        "uri": PRINTER_URI,
        "queue": PRINTER_QUEUE,
        "media_type": PRINT_MEDIA_TYPE,
        "quality": PRINT_QUALITY,
        "input_slot": PRINT_INPUT_SLOT,
        "color": "color",
        "margins": PRINTER_MARGINS_MM,
    },
    "laser": {
        "label": "Laserdrucker",
        "kind": "laser",
        "ip": _env("LASER_PRINTER_IP"),
        "uri": _env("LASER_PRINTER_URI"),
        "queue": _env("LASER_PRINTER_QUEUE", "Laserdrucker") or "Laserdrucker",
        # "auto" = Papiertyp des Druckers nicht anfassen (Druckerstandard)
        "media_type": _env("LASER_PRINT_MEDIA_TYPE", "auto") or "auto",
        "quality": _env("LASER_PRINT_QUALITY", "high") or "high",
        "input_slot": _env("LASER_PRINT_INPUT_SLOT", "auto") or "auto",
        # "gray" = nur Schwarz/Graustufen, kein Farbtoner (Folieren); "color" = Farbe erlaubt
        "color": "color" if _env("LASER_PRINT_COLOR", "gray").lower() == "color" else "gray",
        "margins": LASER_MARGINS_MM,
    },
}
DEFAULT_PRINTER = "inkjet"

# Druckmodus in der Navbar -> Drucker
MODES = {"normal": "inkjet", "foil": "laser"}
MODE_LABELS = {"normal": "Normal", "foil": "Folieren"}


def printer_id(pid: str | None) -> str:
    return pid if pid in PRINTERS else DEFAULT_PRINTER


def printer_cfg(pid: str | None = None) -> dict:
    return PRINTERS[printer_id(pid)]


def printer_uri(pid: str | None = None) -> str:
    """IPP-URI des Druckers (treiberlos / IPP Everywhere / AirPrint)."""
    cfg = printer_cfg(pid)
    if cfg["uri"]:
        return cfg["uri"]
    if cfg["ip"]:
        return f"ipp://{cfg['ip']}:631/ipp/print"
    return ""


# --- Physik --------------------------------------------------------------
MM_PER_INCH = 25.4

# Originale Magic-Karten: 63 x 88 mm
DEFAULT_CARD_W_MM = 63.0
DEFAULT_CARD_H_MM = 88.0
CARD_CORNER_RADIUS_MM = 3.0  # Eckenradius einer Magic-Karte (≈ 4,7 % der Breite)

# MPC / MPC-Fill-Bilder: Karte 2.5" x 3.5" plus Bleed. Laut MakePlayingCards
# ist die Vorlage 822 x 1122 px @ 300 DPI = 2.74" x 3.74", also 0.12" (3.05 mm)
# pro Seite. Umgangssprachlich wird das oft "1/8 Zoll" (0.125" = 3.175 mm)
# genannt; beides ist als Preset wählbar.
MPC_CARD_W_IN = 2.5
MPC_CARD_H_IN = 3.5
MPC_BLEED_IN = 0.12
EIGHTH_INCH_BLEED_IN = 0.125

# Bleed, der für Bilder OHNE Padding synthetisch erzeugt wird (mm)
SYNTHETIC_BLEED_MM = 3.0

PAPER_SIZES_MM = {
    "A4": (210.0, 297.0),
    "13x18": (127.0, 177.8),   # 13 x 18 cm Fotopapier = 5 x 7 Zoll
    "Letter": (215.9, 279.4),
}
# Nur für Farb-Testblätter (Reiter Drucker), NICHT als Papier im Kartenlayout wählbar
TEST_PAPER_SIZES_MM = {"A6": (105.0, 148.0)}


def paper_mm(paper: str) -> tuple[float, float]:
    """Blattgröße in mm – Layout-Papiere und Testblatt-Formate."""
    return PAPER_SIZES_MM.get(paper) or TEST_PAPER_SIZES_MM.get(paper) or PAPER_SIZES_MM["A4"]


PAPER_LABELS = {
    "A4": "A4 (210 × 297 mm)",
    "13x18": "13 × 18 cm Foto (5 × 7″)",
    "Letter": "US Letter",
}
# Parallelität (Bildaufbereitung, Thumbnails). 0 = alle Kerne
WORKERS = int(_env("WORKERS", "0") or 0) or (os.cpu_count() or 2)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}


def ensure_dirs() -> None:
    for d in (DATA_DIR, CARDS_DIR, THUMBS_DIR, PROJECTS_DIR, EXPORTS_DIR, CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)
