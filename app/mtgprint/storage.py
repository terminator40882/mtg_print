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

from . import calibration, color, config
from .layout import DEFAULT_LAYOUT, SPACING_MODES, apply_spacing, normalize_layout, reflow, slots_per_page

_lock = threading.RLock()

# Mitgelieferte Standardwerte (Format = Export aus "Einstellungen → Konfiguration
# exportieren"). Werden über DEFAULT_SETTINGS gelegt; eine vorhandene
# settings.json hat immer Vorrang.
DEFAULTS_FILE = Path(__file__).parent / "defaults.json"


# Eingebautes Farbprofil "Original" (keine Anpassung) – gibt es für jeden Drucker, nicht löschbar
ORIGINAL_COLOR = "original"

BUILTIN_SETTINGS = {
    "default_layout": DEFAULT_LAYOUT,
    "upload_defaults": {
        "bleed_mode": "mpc",
        "bleed_mm": 3.0,
        "fill_corners": True,
        "auto_rotate": True,
        "bleed_fill": "edge",
        "watermark": "auto",    # Wasserzeichen im schwarzen Rand: "auto" (schwärzen) | "off"
    },
    "print": {
        # CUPS/PPD-Optionen je Drucker, z.B. {"inkjet": {"MediaType": "PhotographicGlossy"}}
        "options_by_printer": {pid: {} for pid in config.PRINTERS},
        "use_calibration": True,
        "color_in_pdf": True,   # PDF-Downloads ebenfalls mit der Farbanpassung des Druckers
    },
    "mode": "normal",           # Navbar: "normal" (Inkjet) | "foil" (Folieren, Laserdrucker)
    "spacing": "seamless",      # Navbar: "seamless" (nahtlos) | "max" (maximaler Abstand) | "narrow" (schmal), global
    "profiles": [calibration.DEFAULT_PROFILE],
    "active_profile": {pid: "default" for pid in config.PRINTERS},
    # Farbprofile (Farbanpassung) je Drucker, z.B.
    # {"id": "c1a2…", "name": "Holo-Papier", "printer": "inkjet", "values": {"shadows": 40, …}}
    "color_profiles": [],
    "active_color_profile": {pid: ORIGINAL_COLOR for pid in config.PRINTERS},
    # Letztes Farb-Testblatt je Drucker (Varianten-Codes -> Werte, zum Übernehmen)
    "color_test": {},
    "ui": {},                   # Browser-Einstellungen (Zoom, Schnittlinien, Bleed) als Rückfallwert
    "last_project": None,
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
    if s.get("spacing") == "guides":  # früherer Name des Modus "Schmal" (mit Hilfslinien)
        s["spacing"] = "narrow"
    cbp = pr.pop("color_by_printer", None)  # früher: eine Farbanpassung je Drucker -> Profil "Standard"
    if isinstance(cbp, dict):
        profs = s.setdefault("color_profiles", [])
        active = s.setdefault("active_color_profile", {})
        for pid, vals in cbp.items():
            if pid in config.PRINTERS and not color.is_neutral(vals):
                pid_prof = f"{pid}-standard"
                if not any(p.get("id") == pid_prof for p in profs):
                    profs.append({"id": pid_prof, "name": "Standard", "printer": pid,
                                  "values": color.normalize(vals)})
                active.setdefault(pid, pid_prof)
    return s


def _sanitize(s: dict) -> dict:
    if s.get("mode") not in config.MODES:
        s["mode"] = "normal"
    if s.get("spacing") not in SPACING_MODES:
        s["spacing"] = "seamless"
    ids = {p["id"] for p in s["profiles"]}
    obp = s["print"].setdefault("options_by_printer", {})
    # Farbprofile: gültiger Drucker, eindeutige ID, Werte normalisiert
    cps, seen = [], {ORIGINAL_COLOR}
    for p in s.get("color_profiles") if isinstance(s.get("color_profiles"), list) else []:
        if not isinstance(p, dict) or p.get("printer") not in config.PRINTERS or p.get("id") in seen:
            continue
        seen.add(p["id"])
        cps.append({"id": str(p["id"]), "name": str(p.get("name") or "Profil")[:60], "printer": p["printer"],
                    "values": color.normalize(p.get("values"))})
    s["color_profiles"] = cps
    acp = s.get("active_color_profile") if isinstance(s.get("active_color_profile"), dict) else {}
    s["active_color_profile"] = {
        pid: acp.get(pid) if any(p["id"] == acp.get(pid) and p["printer"] == pid for p in cps) else ORIGINAL_COLOR
        for pid in config.PRINTERS}
    if not isinstance(s.get("color_test"), dict):
        s["color_test"] = {}
    ap = s["active_profile"] if isinstance(s.get("active_profile"), dict) else {}
    for pid in config.PRINTERS:
        obp.setdefault(pid, {})
        if ap.get(pid) not in ids:
            ap[pid] = "default"
    s["active_profile"] = ap
    if not isinstance(s.get("ui"), dict):
        s["ui"] = {}
    return s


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
                if v in config.MODES:  # ungültige Werte ignorieren
                    s[k] = v
            elif k == "spacing":
                if v in SPACING_MODES:  # ungültige Werte ignorieren
                    s[k] = v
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
    """Projekt-Layout mit dem globalen Kartenabstand (Navbar-Umschalter)."""
    return apply_spacing(layout, spacing_mode(s))


def get_profile(profile_id: str | None, printer: str | None = None) -> dict | None:
    """Profil per ID; ohne ID das aktive Profil des Druckers."""
    s = get_settings()
    pid = profile_id or s["active_profile"].get(config.printer_id(printer), "default")
    for p in s["profiles"]:
        if p["id"] == pid:
            return p
    return s["profiles"][0]


def original_color_profile(printer: str) -> dict:
    return {"id": ORIGINAL_COLOR, "name": "Original (keine Anpassung)", "printer": printer,
            "values": dict(color.NEUTRAL), "builtin": True}


def color_profiles(printer: str, s: dict | None = None) -> list[dict]:
    """Farbprofile des Druckers, "Original" zuerst."""
    s = s or get_settings()
    pid = config.printer_id(printer)
    return [original_color_profile(pid)] + [p for p in s["color_profiles"] if p["printer"] == pid]


def color_profile(printer: str, profile_id: str | None = None, s: dict | None = None) -> dict:
    """Farbprofil per ID (nur Profile dieses Druckers); ohne ID das aktive."""
    s = s or get_settings()
    pid = config.printer_id(printer)
    want = profile_id or s["active_color_profile"].get(pid, ORIGINAL_COLOR)
    for p in color_profiles(pid, s):
        if p["id"] == want:
            return p
    if profile_id:
        raise KeyError(f"Farbprofil „{profile_id}“ gibt es für diesen Drucker nicht")
    return original_color_profile(pid)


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
        "pages": [[None] * slots_per_page(effective_layout(lay, s))],
    }
    return save_project(data)


def delete_project(pid: str) -> None:
    with _lock:
        path = _project_path(pid)
        if path.exists():
            path.unlink()


def remove_card_from_projects(card_id: str) -> int:
    n = 0
    with _lock:
        for meta in list_projects():
            p = get_project(meta["id"])
            changed = False
            for page in p["pages"]:
                for i, s in enumerate(page):
                    if s == card_id:
                        page[i] = None
                        changed = True
                        n += 1
            if changed:
                save_project(p)
    return n
