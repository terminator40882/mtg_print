"""Persistenz als JSON-Dateien im Datenverzeichnis (einfach zu sichern / einzusehen)."""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path

from . import calibration, config, symbols
from .layout import DEFAULT_LAYOUT, PRESETS, SPACING_MODES, apply_spacing, join_slot, normalize_layout, reflow, slots_per_page, split_slot

_lock = threading.RLock()
# Für Lesen-Ändern-Schreiben der Kartenbibliothek (cards.json): parallele Uploads/Importe
# dürfen sich gegenseitig keine Karten überschreiben.
cards_lock = threading.RLock()

# Mitgelieferte Standardwerte (Format = Export aus "Einstellungen → Konfiguration
# exportieren"). Werden über DEFAULT_SETTINGS gelegt; eine vorhandene
# settings.json hat immer Vorrang.
DEFAULTS_FILE = Path(__file__).parent / "defaults.json"


BUILTIN_SETTINGS = {
    "default_layout": DEFAULT_LAYOUT,
    "upload_defaults": {
        "bleed_mode": "auto",   # Padding beim Hochladen; MPC-Fill-Importe nutzen immer "mpc"
        "bleed_mm": 3.0,
        "fill_corners": True,
        "auto_rotate": True,
        "bleed_fill": "edge",
        "watermark": "auto",    # Wasserzeichen im schwarzen Rand: "auto" (schwärzen) | "off"
        "v": 2,                 # Stand der Standardwerte (2: Padding "auto" statt "mpc")
    },
    "print": {
        # CUPS/PPD-Optionen je Drucker, z.B. {"inkjet": {"MediaType": "PhotographicGlossy"}}
        "options_by_printer": {pid: {} for pid in config.PRINTERS},
        "use_calibration": True,
    },
    "mode": "normal",           # Navbar: "normal" (Inkjet) | "foil" (Folieren, Laserdrucker)
    # Nur für sehr alte Projekte ohne eigenes Symbol (früher globale Einstellung); neue Projekte: "none"
    "default_symbol": "none",
    "spacing": "seamless",      # Navbar: "seamless" (nahtlos) | "max" (maximaler Abstand) | "narrow" (Die Cutter); kommt aus dem aktiven Druckprofil
    "profiles": [calibration.DEFAULT_PROFILE],
    "active_profile": {pid: "default" for pid in config.PRINTERS},
    "ui": {},                   # Browser-Einstellungen (Zoom, Ansicht) als Rückfallwert
    "last_project": None,
    # Druckprofile (Drucker + Abstand + Papier + Kalibrierung + Qualität); leer = aus mode/spacing ableiten
    "print_profiles": [],
    "active_print_profile": None,
}


def _deep_merge(base, over):
    if isinstance(base, dict) and isinstance(over, dict):
        out = deepcopy(base)
        for k, v in over.items():
            out[k] = _deep_merge(base.get(k), v) if k in base else deepcopy(v)
        return out
    return deepcopy(over)


def load_defaults() -> dict:
    """DEFAULT_SETTINGS = eingebaute Werte + defaults.json (falls vorhanden)."""
    try:
        extra = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        extra = {}
    if not isinstance(extra, dict):
        extra = {}
    extra = {k: v for k, v in extra.items() if k in BUILTIN_SETTINGS and k != "last_project"}
    return _deep_merge(BUILTIN_SETTINGS, extra)


DEFAULT_SETTINGS = load_defaults()


def _migrate(s: dict) -> dict:
    """Einstellungen älterer Versionen (ein Drucker) auf mehrere Drucker umstellen."""
    pr = s.setdefault("print", {})
    if "options" in pr:  # früher: ein Satz Optionen für den einzigen Drucker
        old = pr.pop("options") or {}
        obp = pr.setdefault("options_by_printer", {})
        if old and not obp.get("inkjet"):
            obp["inkjet"] = old
    if isinstance(s.get("active_profile"), str):
        s["active_profile"] = {"inkjet": s["active_profile"]}
    for prof in s.get("profiles", []):
        if prof.get("id") != "default":
            prof.setdefault("printer", "inkjet")
    if isinstance(s.get("spacing"), dict):  # früher: zwei frei einstellbare Abstände A/B
        s["spacing"] = "max" if s["spacing"].get("active") == "b" else "seamless"
    if s.get("spacing") == "guides":  # früherer Name des Modus "Die Cutter" (mit Hilfslinien)
        s["spacing"] = "narrow"
    ud = s.get("upload_defaults")
    if isinstance(ud, dict) and ud.get("v", 1) < 2:
        # Standard-Padding war früher "mpc" -> einmalig auf "Automatisch" (eigene Wahl danach bleibt)
        if ud.get("bleed_mode", "mpc") == "mpc":
            ud["bleed_mode"] = "auto"
        ud["v"] = 2
    return s


def _sanitize(s: dict) -> dict:
    if s.get("mode") not in config.MODES:
        s["mode"] = "normal"
    if s.get("spacing") not in SPACING_MODES:
        s["spacing"] = "seamless"
    ids = {p["id"] for p in s["profiles"]}
    obp = s["print"].setdefault("options_by_printer", {})
    ap = s["active_profile"] if isinstance(s.get("active_profile"), dict) else {}
    for pid in config.PRINTERS:
        obp.setdefault(pid, {})
        if ap.get(pid) not in ids:
            ap[pid] = "default"
    s["active_profile"] = ap
    if not isinstance(s.get("ui"), dict):
        s["ui"] = {}
    # früher ein globales Symbol-Profil -> wird zum Standard für Projekte ("goblin", wenn eins aktiv war)
    old = s.pop("symbol", None)
    if isinstance(old, dict):
        s["default_symbol"] = "goblin" if symbols.project_symbol(old.get("profile")) else "none"
    if s.get("default_symbol") not in symbols.SELECTABLE:
        s["default_symbol"] = "none"
    _sync_print_profiles(s)
    return s


# ---------------------------------------------------------------------------
# Druckprofile: Drucker (Modus) + Abstand + Papier + Kalibrierung + Bildqualität
# ---------------------------------------------------------------------------
# Felder, die das Papier-Preset eines Druckprofils im Projekt-Layout festlegt
PAPER_PRESET_KEYS = ("paper", "borderless", "rotate_cards", "cols", "rows")
# Layoutwerte, die das Druckprofil festlegt (Schnitt, Kartengröße, Bleed, Versatz, Ausgabe)
PROFILE_LAYOUT_KEYS = ("cut_marks", "cut_mark_len", "cut_mark_width", "cut_mark_gap", "card_w", "card_h",
                       "outer_bleed", "synthetic_bleed", "offset_x", "offset_y", "page_label", "back_shift_x")
QUALITIES = {"high": "1200 DPI (Standard)", "original": "Original (verlustfrei, große PDFs)",
             "standard": "600 DPI (kleinere PDFs)"}
MIGRATED_PROFILE_ID = "pp-default"


def print_profile_name(p: dict) -> str:
    """Vorschlagsname, z.B. „Inkjet · Nahtlos · A4“."""
    printer = config.printer_cfg(config.MODES.get(p.get("mode"), config.DEFAULT_PRINTER))["label"]
    paper = PRESETS.get(p.get("paper"), PRESETS["a4"])["label"].split(" · ")[0]
    return f"{printer} · {SPACING_MODES.get(p.get('spacing'), '')} · {paper}"


def _calib_ok(s: dict, calib_id, printer: str) -> bool:
    return any(c["id"] == calib_id and (c["id"] == "default" or c.get("printer", "inkjet") == printer)
               for c in s["profiles"])


def _paper_preset_of(layout: dict | None) -> str:
    lay = layout or {}
    for key, pr in PRESETS.items():
        pl = pr["layout"]
        if pl["paper"] == lay.get("paper") and bool(pl["borderless"]) == bool(lay.get("borderless")):
            return key
    return "a4"


def _last_project_layout(s: dict) -> dict | None:
    pid = s.get("last_project")
    try:
        return json.loads(_project_path(pid).read_text(encoding="utf-8")).get("layout") if pid else None
    except (KeyError, OSError, ValueError):
        return None


def _sync_print_profiles(s: dict) -> None:
    """Druckprofile prüfen (ältere Einstellungen: eins aus Modus/Abstand/Kalibrierung anlegen) und
    Modus, Abstand und aktive Kalibrierung aus dem aktiven Druckprofil ableiten."""
    raw = s.get("print_profiles") if isinstance(s.get("print_profiles"), list) else []
    profiles, seen = [], set()
    for p in raw:
        if isinstance(p, dict) and isinstance(p.get("id"), str) and p["id"] and p["id"] not in seen:
            seen.add(p["id"])
            profiles.append(p)
    base_layout = None
    if not profiles or any(not isinstance(p.get("layout"), dict) or set(PROFILE_LAYOUT_KEYS) - set(p["layout"])
                           for p in profiles):
        base_layout = normalize_layout(_last_project_layout(s) or s.get("default_layout"))
    if not profiles:
        pid = config.MODES.get(s["mode"], config.DEFAULT_PRINTER)
        p = {"id": MIGRATED_PROFILE_ID, "mode": s["mode"], "spacing": s["spacing"],
             "paper": _paper_preset_of(_last_project_layout(s)),
             "calibration": s["active_profile"].get(pid, "default"), "quality": "high"}
        p["name"] = print_profile_name(p)
        profiles.append(p)
    for p in profiles:
        if p.get("mode") not in config.MODES:
            p["mode"] = "normal"
        if p.get("spacing") not in SPACING_MODES:
            p["spacing"] = "seamless"
        if p.get("paper") not in PRESETS:
            p["paper"] = "a4"
        if p.get("quality") not in QUALITIES:
            p["quality"] = "high"
        if not _calib_ok(s, p.get("calibration"), config.MODES[p["mode"]]):
            p["calibration"] = "default"
        p["name"] = str(p.get("name") or "").strip()[:80] or print_profile_name(p)
        own = p.get("layout") if isinstance(p.get("layout"), dict) else {}
        p["layout"] = profile_layout_values({**(base_layout or {}), **own})
        if not isinstance(p.get("options"), dict):  # ältere Profile: Druckoptionen des Druckers übernehmen
            p["options"] = s["print"]["options_by_printer"].get(config.MODES[p["mode"]], {})
        p["options"] = clean_print_options(p["options"])
    s["print_profiles"] = profiles
    if s.get("active_print_profile") not in {p["id"] for p in profiles}:
        s["active_print_profile"] = profiles[0]["id"]
    act = active_print_profile(s)
    s["mode"], s["spacing"] = act["mode"], act["spacing"]
    s["active_profile"][config.MODES[act["mode"]]] = act["calibration"]


def clean_print_options(opts) -> dict:
    """CUPS-Optionen eines Druckprofils: nur Text-Schlüssel/-Werte (gültige Werte prüft printer.effective_options)."""
    if not isinstance(opts, dict):
        return {}
    return {str(k)[:64]: str(v)[:128] for k, v in list(opts.items())[:40] if isinstance(k, str) and v is not None}


def active_print_profile(s: dict | None = None) -> dict:
    s = s or get_settings()
    return next(p for p in s["print_profiles"] if p["id"] == s["active_print_profile"])


def profile_layout_values(values: dict | None) -> dict:
    """Nur die Layoutwerte des Druckprofils, geprüft (Grenzen wie im Layout)."""
    lay = normalize_layout({k: v for k, v in (values or {}).items() if k in PROFILE_LAYOUT_KEYS})
    return {k: lay[k] for k in PROFILE_LAYOUT_KEYS}


def profile_layout(layout: dict | None, s: dict | None = None) -> dict:
    """Projekt-Layout mit Papier, Layoutwerten und Bildqualität des aktiven Druckprofils (ohne Abstand)."""
    s = s or get_settings()
    p = active_print_profile(s)
    preset = PRESETS[p["paper"]]["layout"]
    out = normalize_layout(layout)
    out.update(p["layout"])
    out.update({k: preset[k] for k in PAPER_PRESET_KEYS})
    out["quality"] = p["quality"]
    return normalize_layout(out)


sanitize = _sanitize  # öffentlich: geänderte Einstellungen prüfen + Druckprofil ableiten


def _read(path: Path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return deepcopy(default)
    except json.JSONDecodeError:
        backup = path.with_suffix(path.suffix + f".broken-{int(time.time())}")
        path.rename(backup)
        return deepcopy(default)


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())  # sonst kann die Datei nach einem Absturz des Rechners leer sein
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Einstellungen
# ---------------------------------------------------------------------------
def get_settings() -> dict:
    with _lock:
        s = _migrate(_read(config.SETTINGS_FILE, DEFAULT_SETTINGS))
        for k, v in DEFAULT_SETTINGS.items():
            if k not in s:
                s[k] = deepcopy(v)
            elif isinstance(v, dict) and isinstance(s[k], dict):
                for k2, v2 in v.items():
                    s[k].setdefault(k2, deepcopy(v2))
        s["default_layout"] = normalize_layout(s["default_layout"])
        if not any(p["id"] == "default" for p in s["profiles"]):
            s["profiles"].insert(0, deepcopy(calibration.DEFAULT_PROFILE))
        return _sanitize(s)


def save_settings(s: dict) -> dict:
    with _lock:
        _write(config.SETTINGS_FILE, s)
        return s


def update_settings(patch: dict) -> dict:
    with _lock:
        s = get_settings()
        for k, v in patch.items():
            if k not in DEFAULT_SETTINGS:
                continue
            if k == "default_layout":
                s[k] = normalize_layout({**s[k], **v})
            elif k == "mode":
                # Druckmodus/Abstand gehören zum aktiven Druckprofil (ungültige Werte ignorieren)
                act = active_print_profile(s)
                if v in config.MODES and v != act["mode"]:
                    act["mode"] = v
                    act["calibration"] = s["active_profile"].get(config.MODES[v], "default")
                    act["options"] = {}  # Druckoptionen gehören zum anderen Drucker
            elif k == "spacing":
                if v in SPACING_MODES:
                    active_print_profile(s)["spacing"] = v
            elif isinstance(DEFAULT_SETTINGS[k], dict) and isinstance(v, dict):
                s[k].update(v)
            else:
                s[k] = v
        return save_settings(_sanitize(s))


def mode_printer(s: dict | None = None) -> str:
    """Drucker, der zum aktuell gewählten Druckmodus gehört."""
    s = s or get_settings()
    return config.MODES.get(s.get("mode"), config.DEFAULT_PRINTER)


def spacing_mode(s: dict | None = None) -> str:
    """Aktive Abstand-Einstellung: "seamless", "max" oder "narrow"."""
    s = s or get_settings()
    return s["spacing"] if s.get("spacing") in SPACING_MODES else "seamless"


def effective_layout(layout: dict | None, s: dict | None = None) -> dict:
    """Projekt-Layout mit Papier, Qualität und Kartenabstand des aktiven Druckprofils."""
    s = s or get_settings()
    return apply_spacing(profile_layout(layout, s), spacing_mode(s))


def get_profile(profile_id: str | None, printer: str | None = None) -> dict | None:
    """Profil per ID; ohne ID das aktive Profil des Druckers."""
    s = get_settings()
    pid = profile_id or s["active_profile"].get(config.printer_id(printer), "default")
    for p in s["profiles"]:
        if p["id"] == pid:
            return p
    return s["profiles"][0]


# ---------------------------------------------------------------------------
# Karten
# ---------------------------------------------------------------------------
def get_cards() -> dict:
    with _lock:
        return _read(config.CARDS_FILE, {})


def save_cards(cards: dict) -> None:
    with _lock:
        _write(config.CARDS_FILE, cards)


def clean_name(filename: str) -> str:
    name = Path(filename).stem
    # MPC-Fill hängt oft die Google-Drive-ID in Klammern an: "Sol Ring (1AbC...xyz)"
    name = re.sub(r"\s*[\(\[][A-Za-z0-9_\-]{20,}[\)\]]\s*$", "", name)
    name = name.replace("_", " ").strip()
    return name or Path(filename).stem


# ---------------------------------------------------------------------------
# Projekte
# ---------------------------------------------------------------------------
def _project_path(pid: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{8,32}", pid or ""):
        raise KeyError(pid)
    return config.PROJECTS_DIR / f"{pid}.json"


def list_projects() -> list[dict]:
    out = []
    for p in sorted(config.PROJECTS_DIR.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        n = sum(1 for page in data.get("pages", []) for s in page if s)
        out.append({"id": data["id"], "name": data.get("name", "?"), "updated": data.get("updated", 0),
                    "pages": len(data.get("pages", [])), "cards": n})
    out.sort(key=lambda x: -x["updated"])
    return out


def get_project(pid: str) -> dict:
    with _lock:
        path = _project_path(pid)
        if not path.exists():
            raise KeyError(pid)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["layout"] = normalize_layout(data.get("layout"))
        if data.get("symbol") not in symbols.SELECTABLE:  # ältere Projekte: bisheriges globales Symbol
            data["symbol"] = get_settings()["default_symbol"]
            _write(path, data)  # festschreiben, damit es nicht der nächsten Auswahl folgt
        per = slots_per_page(effective_layout(data["layout"]))
        pages = data.get("pages") or [[None] * per]
        if any(len(p) != per for p in pages):
            pages = reflow(pages, per)
        data["pages"] = pages
        return data


def save_project(data: dict) -> dict:
    with _lock:
        data["updated"] = time.time()
        data["layout"] = normalize_layout(data.get("layout"))
        per = slots_per_page(effective_layout(data["layout"]))
        pages = data.get("pages") or [[None] * per]
        if any(len(p) != per for p in pages):
            pages = reflow(pages, per)
        data["pages"] = pages
        _write(_project_path(data["id"]), data)
        return data


def create_project(name: str, layout: dict | None = None) -> dict:
    s = get_settings()
    lay = normalize_layout(layout or s["default_layout"])
    data = {
        "id": uuid.uuid4().hex[:12],
        "name": name or "Neues Projekt",
        "created": time.time(),
        "layout": lay,
        "symbol": "none",  # standardmäßig kein Symbol; wählbar im Reiter Layout
        "pages": [[None] * slots_per_page(effective_layout(lay, s))],
    }
    return save_project(data)


def delete_project(pid: str) -> None:
    with _lock:
        path = _project_path(pid)
        if path.exists():
            path.unlink()


def replace_cards_in_projects(mapping: dict[str, str | None]) -> int:
    """Karten-IDs in allen Projekten ersetzen (``None`` = Slot leeren bzw. Rückseite entfernen).
    Gibt die Anzahl geänderter Slots zurück."""
    n = 0
    if not mapping:
        return 0
    with _lock:
        for meta in list_projects():
            p = get_project(meta["id"])
            changed = False
            for page in p["pages"]:
                for i, s in enumerate(page):
                    front, back = split_slot(s)
                    if front in mapping or back in mapping:
                        page[i] = join_slot(mapping.get(front, front), mapping.get(back, back))
                        changed = True
                        n += 1
            if changed:
                save_project(p)
    return n


def remove_card_from_projects(card_id: str) -> int:
    return replace_cards_in_projects({card_id: None})
