"""FastAPI-Anwendung: REST-API + Web-Oberfläche."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import shutil
import tempfile
import threading
import time
import uuid
from copy import deepcopy
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, calibration, config, imaging, jobs, mpcfill, pdfgen, printer, storage, symbol_place, symbols
from .layout import PRESETS, SPACING_LAYOUTS, SPACING_MODES, apply_spacing, double_sided_first, geometry, join_slot, normalize_layout, paper_key, reflow, slots_per_page, split_slot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("mtgprint")

STATIC_DIR = Path(__file__).parent / "static"
MAX_ZIP_BYTES = 4 * 1024 ** 3
DETECT_V = 9  # erhöhen, wenn sich Bleed-/Wasserzeichen-Erkennung ändern -> Karten werden neu analysiert
UPLOAD_BLEED_KEYS = ("bleed_mode", "bleed_mm", "fill_corners", "watermark")
_upload_lock = threading.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    printer.start_setup_threads()
    yield


app = FastAPI(title="MTG Print Studio", version=__version__, lifespan=lifespan)


@app.exception_handler(KeyError)
async def _key_error(_, exc):
    return JSONResponse({"detail": f"Nicht gefunden: {exc}"}, status_code=404)


@app.exception_handler(ValueError)
async def _value_error(_, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(RuntimeError)
async def _runtime_error(_, exc):
    # z.B. Drucker nicht erreichbar / CUPS-Fehler -> verständliche Meldung im UI
    return JSONResponse({"detail": str(exc)}, status_code=503)


# ---------------------------------------------------------------------------
# Allgemein
# ---------------------------------------------------------------------------
def _pid(value: str | None = None, s: dict | None = None) -> str:
    """Drucker-ID aus der Anfrage, sonst der Drucker des gespeicherten Druckmodus."""
    if value in config.PRINTERS:
        return value
    return storage.mode_printer(s)


def _geometry(layout: dict, s: dict | None = None) -> dict:
    """Geometrie mit globalem Kartenabstand und den Rändern des aktiven Druckers."""
    s = s or storage.get_settings()
    return geometry(storage.effective_layout(layout, s), config.printer_cfg(_pid(None, s))["margins"])


def _print_opts(s: dict, pid: str) -> dict:
    """Gespeicherte Druckoptionen: die des aktiven Druckprofils, wenn es diesen Drucker nutzt."""
    act = storage.active_print_profile(s)
    if config.MODES[act["mode"]] == pid:
        return act["options"]
    return s["print"]["options_by_printer"].get(pid, {})


@app.get("/api/info")
def info():
    return {
        "version": __version__,
        "printer_configured": printer.configured(),
        "printer_uri": config.printer_uri(),
        "printers": {pid: {"label": cfg["label"], "kind": cfg["kind"], "uri": config.printer_uri(pid),
                           "queue": cfg["queue"], "configured": printer.configured(pid)}
                     for pid, cfg in config.PRINTERS.items()},
        "modes": config.MODES,
        "mode_labels": config.MODE_LABELS,
        "spacing_modes": SPACING_MODES,
        "spacing_layouts": SPACING_LAYOUTS,
        "bleed_modes": imaging.BLEED_MODES,
        "watermark_modes": imaging.WATERMARK_MODES,
        "symbol_options": symbols.SELECTABLE,
        "papers": list(config.PAPER_SIZES_MM),
        "paper_labels": config.PAPER_LABELS,
        "presets": {k: v for k, v in PRESETS.items()},
        "paper_presets": {k: v["label"] for k, v in PRESETS.items()},
        "qualities": storage.QUALITIES,
        "card_default": [config.DEFAULT_CARD_W_MM, config.DEFAULT_CARD_H_MM],
        "calibration_ref": calibration.REF,
    }


@app.get("/api/settings")
def get_settings():
    return storage.get_settings()


@app.patch("/api/settings")
def patch_settings(patch: dict = Body(...)):
    return storage.update_settings(patch)


# ---------------------------------------------------------------------------
# Symbol unten rechts (pro Projekt: symbols.SELECTABLE)
# ---------------------------------------------------------------------------
def _symbol_key() -> str:
    """Kennung der Symbol-Prüfung, mit der eine Vorschau erzeugt wurde (Vorschau ohne Symbol)."""
    return json.dumps([*(symbols.cache_key(p) for p in symbols.PLACEMENT_PROFILES.values()), "overlay"])


@app.get("/api/symbols/{profile_id}/preview.png")
def symbol_preview(profile_id: str, height: int = Query(96, ge=16, le=600), transparent: bool = False,
                   ink: str = Query("light", pattern="^(light|dark)$")):
    if transparent:  # Einblendung in der Vorschau: hell (wie gedruckt auf Dunkel) oder schwarz
        png = symbols.overlay_png(profile_id, height, None if ink == "light" else symbol_place.DARK[0])
    else:
        png = symbols.preview_png(profile_id, height)
    return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=3600"})


@app.get("/api/symbols/demo.png")
def symbol_demo(profile: str = Query(...), height_mm: float | None = Query(None)):
    """Kartenausschnitt unten rechts vorher/nachher mit einer Beispielkarte."""
    if profile not in symbols.PROFILES:
        raise KeyError(profile)
    return Response(symbols.demo_png({"profile": profile, "height_mm": height_mm}), media_type="image/png",
                    headers={"Cache-Control": "no-cache"})


@app.post("/api/geometry")
def post_geometry(layout: dict = Body(...)):
    return _geometry(normalize_layout(layout))


@app.get("/api/config/export")
def config_export():
    """Komplette Konfiguration aus der Oberfläche – Format von mtgprint/defaults.json."""
    s = storage.get_settings()
    out = {k: v for k, v in s.items() if k != "last_project"}
    out["_meta"] = {
        "version": __version__,
        "exported": time.strftime("%Y-%m-%d %H:%M:%S"),
        "printers": {pid: {"label": cfg["label"], "uri": config.printer_uri(pid), "queue": cfg["queue"]}
                     for pid, cfg in config.PRINTERS.items()},
        "hint": "Als Standard hinterlegen: Inhalt (ohne _meta) nach app/mtgprint/defaults.json übernehmen.",
    }
    return out


# ---------------------------------------------------------------------------
# Karten
# ---------------------------------------------------------------------------
def _card_public(c: dict) -> dict:
    out = dict(c)
    out["thumb"] = f"/api/cards/{c['id']}/thumb?v={c.get('thumb_v', 0)}"
    return out


def _set_detection(card: dict, w: int, h: int) -> None:
    m = imaging.match_convention(w, h, include_none=True)
    card["detected_bleed_mm"] = round(m["bleed_mm"], 3)
    card["detected_convention"] = m["name"]
    card["detected_dpi"] = round(m["dpi"])
    card["detected_mismatch_pct"] = round(m["mismatch"] * 100, 3)
    card["detect_v"] = DETECT_V


def _refresh_card(card: dict) -> dict:
    path = config.CARDS_DIR / card["file"]
    w, h = imaging.image_size(path)
    card["w"], card["h"] = w, h
    card["suggested_mode"] = imaging.suggest_mode(w, h)
    rw, rh = (h, w) if int(card.get("rotation", 0)) % 180 == 90 else (w, h)
    # Bleed, den das Seitenverhältnis dieses Bildes nahelegt (mm pro Seite) – zur Kontrolle
    _set_detection(card, rw, rh)
    card["dpi"] = round(imaging.effective_dpi(w, h, card))
    thumb = imaging.make_thumbnail(path, card, config.THUMBS_DIR / f"{card['id']}.jpg",
                                   places=symbols.PLACEMENT_PROFILES)  # nur Platz prüfen; eingeblendet wird je Projekt
    card.update(fx=thumb["fx"], fy=thumb["fy"], synthetic_bleed=thumb["synthetic"],
                watermark_box=thumb["watermark_box"], watermark_parts=thumb["watermark_parts"],
                symbol_places=thumb["symbol_places"], symbol_key=_symbol_key())
    card["thumb_v"] = int(card.get("thumb_v", 0)) + 1
    return card


def _build_card(name: str, data: bytes, opts: dict, digest: str, phash: str | None = None) -> dict:
    ext = Path(name).suffix.lower()
    if ext == ".jpeg":
        ext = ".jpg"
    fname = f"{digest}{ext}"
    (config.CARDS_DIR / fname).write_bytes(data)
    w, h = imaging.image_size(config.CARDS_DIR / fname)
    card = {
        "id": digest,
        "name": storage.clean_name(Path(name).name),
        "original_name": Path(name).name,
        "file": fname,
        "bleed_mode": opts["bleed_mode"],
        "bleed_mm": opts["bleed_mm"],
        "fill_corners": opts["fill_corners"],
        "bleed_fill": opts.get("bleed_fill", "edge"),
        "watermark": opts.get("watermark") or _upload_default("watermark", "auto"),
        "rotation": 90 if (opts["auto_rotate"] and w > h) else 0,
        "created": time.time(),
        "phash": phash or imaging.pixel_hash(data),
    }
    m = re.search(r"([A-Za-z0-9_\-]{25,})", Path(name).stem)
    if m:
        card["drive_id"] = m.group(1)
    return _refresh_card(card)


def _upload_default(key: str, fallback):
    return storage.get_settings()["upload_defaults"].get(key, fallback)


def _apply_upload_opts(card: dict, opts: dict) -> bool:
    """Bereits vorhandenes Bild erneut hochgeladen: gewählte Padding-Einstellungen übernehmen.
    Gibt True zurück, wenn sich etwas geändert hat (Karte wurde neu aufbereitet)."""
    with _upload_lock:  # dasselbe Bild kann in einem Upload mehrfach vorkommen
        return _apply_upload_opts_locked(card, opts)


def _apply_upload_opts_locked(card: dict, opts: dict) -> bool:
    changed = False
    for k in UPLOAD_BLEED_KEYS:
        if k == "bleed_mm" and opts.get("bleed_mode") != "custom":
            continue  # die Breite zählt nur bei "Eigene Breite"
        if k in opts and card.get(k) != opts[k]:
            card[k] = opts[k]
            changed = True
    if changed:
        _refresh_card(card)
    return changed


def _by_phash(cards: dict) -> dict[str, str]:
    """Pixel-Hash -> Karten-ID (älteste Karte gewinnt)."""
    out: dict[str, str] = {}
    for cid, c in sorted(cards.items(), key=lambda kv: kv[1].get("created", 0)):
        if c.get("phash"):
            out.setdefault(c["phash"], cid)
    return out


def _find_existing(data: bytes, cards: dict, by_hash: dict) -> tuple[str, str | None, str | None]:
    """(Byte-Digest, Pixel-Hash, ID einer vorhandenen gleichen Karte oder None)."""
    digest = hashlib.sha1(data).hexdigest()[:16]
    if digest in cards:
        return digest, cards[digest].get("phash"), digest
    try:
        ph = imaging.pixel_hash(data)
    except Exception:  # kein lesbares Bild -> Fehler kommt beim Aufbereiten
        return digest, None, None
    return digest, ph, by_hash.get(ph)


def _drop_card_files(card: dict) -> None:
    for p in (config.CARDS_DIR / card["file"], config.THUMBS_DIR / f"{card['id']}.jpg"):
        p.unlink(missing_ok=True)


def _add_alias(card: dict, name: str | None) -> None:
    """Dateinamen eines bitgleichen Duplikats merken – z.B. für die Zuordnung beim
    MPC-Fill-Import (Name / Drive-ID im Dateinamen)."""
    name = Path(name or "").name
    if name and name != card.get("original_name") and name not in card.setdefault("aliases", []):
        card["aliases"] = (card["aliases"] + [name])[-20:]


def _commit_cards(new: list[dict] = (), updated: list[dict] = (),
                  aliases: list[tuple[str, str]] = ()) -> dict[str, str]:
    """Neue/geänderte Karten in cards.json übernehmen – unter Sperre auf dem aktuellen
    Stand der Datei, damit parallele Uploads einander nichts überschreiben. Eine neue Karte,
    deren Pixel schon als andere Karte vorhanden sind, wird verworfen (ihr Dateiname bleibt
    als Alias erhalten). ``aliases``: (Karten-ID, Dateiname) weiterer gleicher Dateien.
    Gibt {neue ID: endgültige ID} zurück."""
    mapping: dict[str, str] = {}
    with storage.cards_lock:
        cards = storage.get_cards()
        for c in updated:
            if c["id"] in cards:
                cards[c["id"]] = c
        by_hash = _by_phash(cards)
        for c in new:
            if c["id"] in cards:          # dieselbe Datei kam parallel schon an
                mapping[c["id"]] = c["id"]
                continue
            dup = by_hash.get(c.get("phash")) if c.get("phash") else None
            if dup:
                mapping[c["id"]] = dup
                _add_alias(cards[dup], c.get("original_name"))
                _drop_card_files(c)
                continue
            cards[c["id"]] = c
            if c.get("phash"):
                by_hash[c["phash"]] = c["id"]
            mapping[c["id"]] = c["id"]
        for cid, name in aliases:
            target = cards.get(mapping.get(cid, cid))
            if target:
                _add_alias(target, name)
        storage.save_cards(cards)
    return mapping


def _dedupe_library() -> dict:
    """Bitgleiche Bilder (gleiche Pixel) zu einer Karte zusammenführen: die älteste bleibt,
    Projekte zeigen danach auf sie, die übrigen Dateien werden gelöscht."""
    with storage.cards_lock:
        cards = storage.get_cards()
        todo = [c for c in cards.values() if not c.get("phash")]

        def ph(c):
            try:
                return imaging.pixel_hash(config.CARDS_DIR / c["file"])
            except Exception:
                return None
        with ThreadPoolExecutor(max_workers=config.WORKERS) as ex:
            for i in range(0, len(todo), REFRESH_BATCH):
                batch = todo[i:i + REFRESH_BATCH]
                for c, h in zip(batch, ex.map(ph, batch)):
                    # unlesbare Datei: eindeutiger Platzhalter, damit sie nicht bei jedem Laden erneut geprüft wird
                    c["phash"] = h or f"unreadable-{c['id']}"
                storage.save_cards(cards)  # Zwischenstand sichern
        by_hash = _by_phash(cards)
        mapping = {cid: by_hash[c["phash"]] for cid, c in cards.items()
                   if c.get("phash") and by_hash[c["phash"]] != cid}
        for old, keep in mapping.items():
            gone = cards.pop(old)
            for name in [gone.get("original_name"), *gone.get("aliases", [])]:
                _add_alias(cards[keep], name)
            _drop_card_files(gone)
        if mapping:
            storage.save_cards(cards)
    slots = storage.replace_cards_in_projects(mapping)
    return {"merged": len(mapping), "slots": slots}


def _place(project: dict, ids: list[str]) -> int:
    """Hängt Karten hinter dem letzten belegten Slot an (absichtliche Lücken bleiben)."""
    per = slots_per_page(storage.effective_layout(project["layout"]))
    flat = [s for p in project["pages"] for s in p]
    while flat and flat[-1] is None:
        flat.pop()
    flat.extend(ids)
    project["pages"] = reflow([flat], per)
    return len(ids)


# ---------------------------------------------------------------------------
# Karten aus älteren Versionen nachrüsten (Analyse + Vorschaubild): höchstens ein Lauf gleichzeitig,
# im Hintergrund, ein Bild nach dem anderen, Zwischenstand alle REFRESH_BATCH Karten gespeichert.
# ---------------------------------------------------------------------------
REFRESH_BATCH = 10
REFRESH_WAIT_S = 2.0       # so lange wartet die Kartenliste auf einen kurzen Lauf
CARD_INPUTS = ("bleed_mode", "bleed_mm", "fill_corners", "rotation", "bleed_fill", "watermark")
_refresh_lock = threading.Lock()
_refresh_idle = threading.Event()
_refresh_idle.set()
_refresh = {"running": False, "done": 0, "total": 0, "failed": []}


def _derive_symbols(card: dict) -> bool:
    """Neue Symbole: Platz aus dem eines schon geprüften ableiten (``symbol_place.derive``), ohne das
    Bild zu öffnen. True, wenn danach alle wählbaren Symbole bekannt sind."""
    try:
        *keys, kind = json.loads(card.get("symbol_key") or "[null]")
    except ValueError:
        return False
    if card.get("detect_v") != DETECT_V or kind != "overlay" or "fx" not in card:
        return False
    old = card.get("symbol_places")
    if old is None:  # Karten bis Version mit nur einem Symbol
        old = {"goblin": card.get("symbol_box") and {"box": card["symbol_box"], "ink": card["symbol_ink"],
                                                     "badge": card.get("symbol_badge")}}
    profiles = symbols.PLACEMENT_PROFILES
    known = {k: old[k] for k, p in profiles.items() if k in old and symbols.cache_key(p) in keys}
    places = {}
    for k, p in profiles.items():
        if k in known:
            places[k] = known[k]
            continue
        places[k] = next(filter(None, (symbol_place.derive(v, profiles[n], p, card) for n, v in known.items())), None)
        if places[k] is None:
            return False
    card.update(symbol_places=places, symbol_key=_symbol_key())
    return True


def _derive_all_symbols() -> None:
    sk = _symbol_key()
    if all(c.get("symbol_key") == sk for c in storage.get_cards().values()):
        return
    with storage.cards_lock:
        cards = storage.get_cards()
        if sum(_derive_symbols(c) for c in cards.values() if c.get("symbol_key") != sk):
            storage.save_cards(cards)


def _stale_cards() -> list[dict]:
    """Zu analysieren: Karten älterer Versionen und Vorschaubilder mit anderer Symbol-Prüfung."""
    sk = _symbol_key()
    return [c for c in storage.get_cards().values() if c["id"] not in _refresh["failed"]
            and (c.get("detect_v") != DETECT_V or c.get("symbol_key") != sk)]


def _commit_refreshed(done: list[dict]) -> None:
    """Analyse übernehmen, ohne inzwischen geänderte Karten zu überschreiben."""
    with storage.cards_lock:
        cards = storage.get_cards()
        for c in done:
            cur = cards.get(c["id"])
            if not cur:
                continue
            if any(cur.get(k) != c.get(k) for k in CARD_INPUTS):
                cur["detect_v"] = 0  # Bild-Einstellungen während der Analyse geändert: noch einmal
            else:
                cur.update({k: v for k, v in c.items() if k not in ("name", "aliases", "phash", "drive_id")})
        storage.save_cards(cards)


def _refresh_job() -> None:
    try:
        while True:
            todo = _stale_cards()
            if not todo:
                return
            _refresh["total"] = _refresh["done"] + len(todo)
            batch = []
            for card in todo[:REFRESH_BATCH]:
                try:
                    batch.append(_refresh_card(card))
                except Exception as ex:  # noqa: BLE001 – defekte Datei: überspringen, Rest weiter
                    log.warning("Karte %s nicht analysiert: %s", card.get("name"), ex)
                    _refresh["failed"].append(card["id"])
                _refresh["done"] += 1
            _commit_refreshed(batch)
    except Exception:  # noqa: BLE001
        log.exception("Nachrüsten der Karten abgebrochen")
    finally:
        with _refresh_lock:
            _refresh["running"] = False
            _refresh_idle.set()


def _start_refresh() -> None:
    with _refresh_lock:
        if _refresh["running"]:
            return
        todo = _stale_cards()
        if not todo:
            return
        _refresh.update(running=True, done=0, total=len(todo))
        _refresh_idle.clear()
        threading.Thread(target=_refresh_job, daemon=True, name="card-refresh").start()


@app.get("/api/cards/refresh")
def refresh_status():
    """Fortschritt des Nachrüstens nach einem Update."""
    return {"running": _refresh["running"], "done": _refresh["done"], "total": _refresh["total"],
            "failed": len(_refresh["failed"])}


@app.get("/api/cards")
def list_cards():
    cards = storage.get_cards()
    if any(not c.get("phash") for c in cards.values()):
        _dedupe_library()  # Karten älterer Versionen: Pixel-Hash nachrüsten, Duplikate zusammenführen
    _derive_all_symbols()
    _start_refresh()
    _refresh_idle.wait(REFRESH_WAIT_S)  # wenige Karten: gleich fertig; viele: Liste mit bisherigem Stand
    cards = storage.get_cards()
    return sorted((_card_public(c) for c in cards.values()), key=lambda c: c.get("created", 0))


@app.post("/api/cards/dedupe")
def dedupe_cards():
    return _dedupe_library()


@app.post("/api/cards/upload")
def upload_cards(
    files: list[UploadFile] = File(...),
    bleed_mode: str = Form("auto"),
    bleed_mm: float = Form(3.0),
    fill_corners: bool = Form(True),
    auto_rotate: bool = Form(True),
    watermark: str = Form("auto"),
    project_id: str = Form(""),
    quantity: int = Form(0),
):
    if bleed_mode not in imaging.BLEED_MODES:
        raise ValueError("Unbekannter Bleed-Modus")
    if watermark not in imaging.WATERMARK_MODES:
        raise ValueError("Unbekannter Wasserzeichen-Modus")
    opts = {"bleed_mode": bleed_mode, "bleed_mm": bleed_mm, "fill_corners": fill_corners,
            "auto_rotate": auto_rotate, "watermark": watermark}
    cards = storage.get_cards()
    added, existing, updated, errors, order = [], [], [], [], []

    pending: list[tuple[str, bytes]] = []

    seen: set[str] = set()

    def handle(name: str, data: bytes):
        if Path(name).suffix.lower() not in config.IMAGE_EXTENSIONS:
            return
        digest = hashlib.sha1(data).hexdigest()
        if digest in seen:  # dieselbe Datei mehrfach im Upload (z.B. Ordner + ZIP)
            return
        seen.add(digest)
        pending.append((name, data))

    for f in files:
        name = f.filename or "upload"
        if name.lower().endswith(".zip"):
            with tempfile.TemporaryFile() as tmp:
                shutil.copyfileobj(f.file, tmp)
                tmp.seek(0)
                try:
                    with zipfile.ZipFile(tmp) as z:
                        total = 0
                        members = sorted((i for i in z.infolist() if not i.is_dir()), key=lambda i: i.filename)
                        for info_ in members:
                            if "__MACOSX" in info_.filename or Path(info_.filename).name.startswith("."):
                                continue
                            total += info_.file_size
                            if total > MAX_ZIP_BYTES:
                                errors.append("ZIP zu groß – Rest übersprungen")
                                break
                            handle(info_.filename, z.read(info_))
                except zipfile.BadZipFile:
                    errors.append(f"{name}: keine gültige ZIP-Datei")
        else:
            handle(name, f.file.read())
    # Thumbnails & Analyse parallel auf allen Kernen
    by_hash = _by_phash(cards)

    def work(item):
        name, data = item
        try:
            digest, ph, same = _find_existing(data, cards, by_hash)
            if same:
                # vorhandenes (bitgleiches) Bild: neue Padding-Einstellungen übernehmen
                return name, same, ("updated" if _apply_upload_opts(cards[same], opts) else None), None
            return name, digest, _build_card(name, data, opts, digest, ph), None
        except Exception as e:
            log.exception("Upload fehlgeschlagen: %s", name)
            return name, None, None, e

    new_cards, touched = [], {}
    results = []
    with ThreadPoolExecutor(max_workers=config.WORKERS) as ex:
        for name, cid, card, err in ex.map(work, pending):
            if err:
                errors.append(f"{Path(name).name}: {err}")
                continue
            if isinstance(card, dict):
                new_cards.append(card)
            elif card == "updated":
                touched[cid] = cards[cid]
            results.append((cid, card, name))
    mapping = _commit_cards(new=new_cards, updated=list(touched.values()),
                            aliases=[(cid, name) for cid, card, name in results if not isinstance(card, dict)])
    for cid, card, _name in results:
        final = mapping.get(cid, cid)
        if isinstance(card, dict) and final == cid and cid not in added:
            added.append(cid)
        elif not isinstance(card, dict) or final != cid:
            if final not in existing and final not in added:
                existing.append(final)
            if card == "updated" and final not in updated:
                updated.append(final)
        order.append(final)

    placed = 0
    if project_id and quantity > 0 and order:
        project = storage.get_project(project_id)
        ids = []
        for cid in dict.fromkeys(order):  # Reihenfolge des Uploads, ohne Duplikate
            ids.extend([cid] * quantity)
        placed = _place(project, ids)
        storage.save_project(project)
    return {"added": added, "existing": existing, "updated": updated, "errors": errors, "placed": placed}


@app.patch("/api/cards/{card_id}")
def patch_card(card_id: str, patch: dict = Body(...)):
    return _card_public(_update_cards([card_id], patch)[0])


@app.post("/api/cards/bulk")
def bulk_cards(payload: dict = Body(...)):
    return [_card_public(c) for c in _update_cards(payload.get("ids", []), payload.get("patch", {}))]


def _update_cards(ids: list[str], patch: dict) -> list[dict]:
    cards = storage.get_cards()
    allowed = {"name", "bleed_mode", "bleed_mm", "fill_corners", "rotation", "bleed_fill", "watermark"}
    out, to_refresh = [], []
    for cid in ids:
        card = cards[cid]
        relevant = False
        for k, v in patch.items():
            if k not in allowed:
                continue
            if k == "bleed_mode" and v not in imaging.BLEED_MODES:
                raise ValueError("Unbekannter Bleed-Modus")
            if k == "watermark" and v not in imaging.WATERMARK_MODES:
                raise ValueError("Unbekannter Wasserzeichen-Modus")
            if k == "rotation":
                v = int(v) % 360
                if v not in (0, 90, 180, 270):
                    raise ValueError("Rotation muss 0/90/180/270 sein")
            if k == "bleed_mm":
                v = max(0.0, min(float(v), 10.0))
            if card.get(k) != v:
                card[k] = v
                relevant = relevant or k != "name"
        if relevant:
            to_refresh.append(card)
        out.append(card)
    with ThreadPoolExecutor(max_workers=config.WORKERS) as ex:
        list(ex.map(_refresh_card, to_refresh))
    _commit_cards(updated=out)
    return out


@app.post("/api/cards/delete")
def delete_cards(payload: dict = Body(...)):
    removed = []
    with storage.cards_lock:
        cards = storage.get_cards()
        for cid in payload.get("ids", []):
            card = cards.pop(cid, None)
            if card:
                _drop_card_files(card)
                removed.append(cid)
        storage.save_cards(cards)
    removed_slots = storage.replace_cards_in_projects({cid: None for cid in removed})
    return {"ok": True, "removed_slots": removed_slots}


@app.get("/api/cards/{card_id}/thumb")
def card_thumb(card_id: str):
    path = config.THUMBS_DIR / f"{card_id}.jpg"
    if not path.exists():
        cards = storage.get_cards()
        if card_id not in cards:
            raise HTTPException(404)
        _commit_cards(updated=[_refresh_card(cards[card_id])])
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=31536000"})


@app.get("/api/cards/{card_id}/original")
def card_original(card_id: str):
    card = storage.get_cards()[card_id]
    return FileResponse(config.CARDS_DIR / card["file"], filename=card["original_name"])


# ---------------------------------------------------------------------------
# Projekte
# ---------------------------------------------------------------------------
def _project_out(p: dict) -> dict:
    s = storage.get_settings()
    out = dict(p)
    out["layout"] = storage.effective_layout(p["layout"], s)
    out["geometry"] = _geometry(p["layout"], s)
    mg = geometry(apply_spacing(storage.profile_layout(p["layout"], s), "max"))
    out["max_gap"] = {"x": mg["gap_x"], "y": mg["gap_y"]}  # für die Anzeige im Umschalter
    return out


@app.get("/api/projects")
def list_projects():
    projects = storage.list_projects()
    if not projects:
        storage.create_project("Mein erstes Projekt")
        projects = storage.list_projects()
    return projects


@app.post("/api/projects")
def create_project(payload: dict = Body(default={})):
    src = payload.get("copy_from")
    if src:
        base = storage.get_project(src)
        p = storage.create_project(payload.get("name") or f"{base['name']} (Kopie)", base["layout"])
        p["pages"] = [list(pg) for pg in base["pages"]]
        p["symbol"] = base["symbol"]
        p = storage.save_project(p)
    else:
        p = storage.create_project(payload.get("name") or "Neues Projekt")
    return _project_out(p)


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    p = storage.get_project(pid)
    storage.update_settings({"last_project": pid})
    return _project_out(p)


@app.put("/api/projects/{pid}")
def put_project(pid: str, payload: dict = Body(...)):
    p = storage.get_project(pid)
    if "name" in payload:
        p["name"] = str(payload["name"])[:200] or p["name"]
    if "symbol" in payload:
        if payload["symbol"] not in symbols.SELECTABLE:
            raise ValueError("Unbekanntes Symbol")
        p["symbol"] = payload["symbol"]
    if "layout" in payload:
        old_per = slots_per_page(storage.effective_layout(p["layout"]))
        p["layout"] = normalize_layout({**p["layout"], **payload["layout"]})
        new_per = slots_per_page(storage.effective_layout(p["layout"]))
        if old_per != new_per and "pages" not in payload:
            p["pages"] = reflow(p["pages"], new_per)
    if "pages" in payload:
        cards = storage.get_cards()
        pages = []
        for page in payload["pages"]:
            sides = [split_slot(s) for s in page]
            pages.append([join_slot(f, b if b in cards else None) if f in cards else None for f, b in sides])
        p["pages"] = pages
    return _project_out(storage.save_project(p))


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    storage.delete_project(pid)
    return {"ok": True}


def parse_pages(spec: str | None, n: int) -> list[int]:
    """'1-3,5' -> [0,1,2,4]; leer -> alle Seiten."""
    if not spec or not str(spec).strip():
        return list(range(n))
    out = []
    for part in str(spec).replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a = int(a) if a else 1
            b = int(b) if b else n
            out.extend(range(a - 1, b))
        else:
            out.append(int(part) - 1)
    res = [i for i in dict.fromkeys(out) if 0 <= i < n]
    if not res:
        raise ValueError(f"Keine gültigen Seiten in '{spec}' (Projekt hat {n} Seiten)")
    return res


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s).strip("_")[:50] or "proxies"


def _cleanup_exports(keep: int = 40):
    files = sorted(config.EXPORTS_DIR.glob("*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files[keep:]:
        f.unlink(missing_ok=True)


def _render_project(pid: str, payload: dict, max_dpi: float | None = None) -> tuple[Path, dict, dict]:
    p = storage.get_project(pid)
    side = payload.get("side") or "front"
    if side not in ("front", "back"):
        raise ValueError("Unbekannte Blattseite")
    pages = parse_pages(payload.get("pages"), len(p["pages"]))
    cards = storage.get_cards()
    # Seiten ohne Bild weglassen (Vorderseiten: außer mit ``include_empty``); Rückseiten: Blätter ohne
    # eigene Rückseite müssen nie noch einmal durch den Drucker
    missing = {i for n in pages for s in p["pages"][n] if (i := split_slot(s)[side == "back"]) and i not in cards}
    if side == "back" or not payload.get("include_empty"):
        pages = [i for i in pages if any(split_slot(s)[side == "back"] in cards for s in p["pages"][i])]
        if not pages:
            raise ValueError("Die ausgewählten Seiten enthalten keine Karten"
                             + (" mit eigener Rückseite" if side == "back" else ""))
    s = storage.get_settings()
    printer_id = _pid(payload.get("printer"), s)
    profile = None
    if payload.get("calibrated", True):
        profile = storage.get_profile(payload.get("profile_id"), printer_id)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    suffix = "_Rueckseiten" if side == "back" else ""
    suffix += "" if profile and profile["id"] != "default" else "_unkalibriert"
    out = config.EXPORTS_DIR / f"{_slug(p['name'])}_{stamp}{suffix}.pdf"
    render = {**p, "layout": storage.effective_layout(p["layout"], s)}
    result = pdfgen.build_project_pdf(render, cards, out, profile, pages, max_dpi=max_dpi,
                                      symbol=symbols.project_symbol(p.get("symbol")), side=side)
    result["sheets"] = [i + 1 for i in pages]
    result["missing"] = sorted(missing | set(result["missing"]))  # auch von weggelassenen Seiten
    _cleanup_exports()
    return out, result, p


@app.post("/api/projects/{pid}/pdf")
def project_pdf(pid: str, payload: dict = Body(default={})):
    out, result, _ = _render_project(pid, payload)
    return {**result, "url": f"/api/exports/{out.name}", "file": out.name}


@app.post("/api/projects/{pid}/print")
def project_print(pid: str, payload: dict = Body(default={})):
    s = storage.get_settings()
    printer_id = _pid(payload.get("printer"), s)
    label = config.printer_cfg(printer_id)["label"]
    if not printer.configured(printer_id):
        env = "PRINTER_IP" if printer_id == "inkjet" else "LASER_PRINTER_IP"
        raise RuntimeError(f"Drucker „{label}“ ist nicht konfiguriert – {env} in der .env setzen "
                           "und den Container neu starten.")
    lay = storage.get_project(pid)["layout"]
    opts = printer.effective_options(_print_opts(s, printer_id), lay["paper"], lay["borderless"], pid=printer_id)
    opts = printer.apply_overrides(opts, payload.get("options"), pid=printer_id)
    if "PageSize" not in opts:
        raise RuntimeError(f"Der Drucker meldet keine passende Seitengröße für {config.PAPER_LABELS.get(lay['paper'], lay['paper'])}"
                           f"{' (randlos)' if lay['borderless'] else ''}. Bitte im Reiter „Drucker“ unter Druckoptionen eine Seitengröße wählen.")
    # Bilder direkt auf die Rasterauflösung des Druckers bringen (hochwertiges Lanczos
    # statt Ghostscript-Abtastung, deutlich kleinere Druckdaten)
    dpi = printer.raster_dpi(opts.get("cupsPrintQuality"), pid=printer_id)
    out, result, p = _render_project(pid, {**payload, "printer": printer_id}, max_dpi=dpi)
    if result["cards"] == 0:
        raise ValueError("Die ausgewählten Seiten enthalten keine Karten")
    title = p["name"] + (" (Rückseiten)" if payload.get("side") == "back" else "")
    job = printer.print_pdf(out, opts, payload.get("copies", 1), title=title, pid=printer_id)
    return {**result, "job": job, "options": opts, "printer": printer_id, "printer_label": label,
            "url": f"/api/exports/{out.name}"}


@app.post("/api/projects/{pid}/import-mpcfill")
def import_mpcfill(pid: str, file: UploadFile = File(...), download_missing: bool = Form(False),
                   include_backs: bool = Form(False), replace: bool = Form(True),
                   bleed_mode: str = Form("mpc")):
    project = storage.get_project(pid)
    order = mpcfill.parse_order(file.file.read())
    cards = storage.get_cards()
    entries = list(order["fronts"])
    if include_backs:
        entries += [b for b in order["backs"] if b["id"] != order["cardback"]]
    mapping = mpcfill.match_cards(entries, cards)
    downloaded, missing = [], []
    if download_missing:
        opts = {"bleed_mode": bleed_mode, "bleed_mm": 3.0, "fill_corners": True, "auto_rotate": True,
                "watermark": _upload_default("watermark", "auto")}
        by_hash = _by_phash(cards)
        todo = list({e["id"]: e for e in entries if e["id"] and not mapping.get(e["id"])}.values())

        def fetch(e):
            try:
                with tempfile.TemporaryDirectory() as td:
                    path = mpcfill.download_drive_image(e["id"], Path(td))
                    data = path.read_bytes()
                digest, ph, same = _find_existing(data, cards, by_hash)
                if same:
                    return e, same, None
                name = f"{e['name'] or e['id']} ({e['id']}){path.suffix}"
                card = _build_card(name, data, opts, digest, ph)
                card["drive_id"] = e["id"]
                return e, card["id"], card
            except Exception as ex:
                log.warning("Download %s fehlgeschlagen: %s", e["id"], ex)
                return e, None, None

        new_cards = []
        with ThreadPoolExecutor(max_workers=4) as ex:  # Google Drive mag keine Massenanfragen
            for e, cid, card in ex.map(fetch, todo):
                if not cid:
                    continue
                if card:
                    new_cards.append(card)
                mapping[e["id"]] = cid
                downloaded.append(e["name"] or e["id"])
        final = _commit_cards(new=new_cards)
        mapping = {k: final.get(v, v) if v else v for k, v in mapping.items()}
    for e in entries:
        if not mapping.get(e["id"]):
            missing.append(e["name"] or e["id"])

    # Reihenfolge nach MPC-Slots (Vorderseiten), danach die Rückseiten.
    # Einträge ohne Slot-Angabe kommen hinter den höchsten belegten Slot.
    seq = []
    for section in (order["fronts"], [b for b in entries if b in order["backs"]]):
        slot_map = {}
        for e in section:
            for s in e["slots"]:
                slot_map.setdefault(s, mapping.get(e["id"]))
        nxt = max(slot_map, default=-1) + 1
        for e in section:
            if not e["slots"]:
                slot_map[nxt] = mapping.get(e["id"])
                nxt += 1
        seq.extend(slot_map[k] for k in sorted(slot_map))
    ids = [c for c in seq if c]
    if replace:
        project["pages"] = [[None] * slots_per_page(storage.effective_layout(project["layout"]))]
    _place(project, ids)
    project = storage.save_project(project)
    return {"placed": len(ids), "missing": sorted(set(missing)), "downloaded": downloaded,
            "project": _project_out(project)}


@app.post("/api/mpcfill/import")
def mpcfill_import_start(file: UploadFile = File(...), bleed_mode: str = Form("mpc")):
    """MPC-Fill-XML: alle Vorderseiten und die eigenen Rückseiten doppelseitiger Karten laden
    (Bibliothek oder Google Drive) und in ein neues Projekt setzen, doppelseitige zuerst – im
    Hintergrund, Fortschritt über ``GET /api/jobs/{id}``."""
    order = mpcfill.parse_order(file.file.read())
    seq = mpcfill.card_sequence(order)
    if not seq:
        raise ValueError("Die MPC-Fill-Bestellung enthält keine Vorderseiten.")
    name = re.sub(r"\.xml$", "", Path(file.filename or "").name, flags=re.I).strip() or "MPC-Fill-Bestellung"
    backs = [{**e, "back": True} for e in mpcfill.own_backs(order)]
    unique: dict[str, dict] = {}
    for i, e in enumerate(order["fronts"] + backs):
        unique.setdefault(e["id"] or f"#{i}", e)
    unique = list(unique.values())
    jid = jobs.create("mpcfill", total=len(unique), name=name, downloaded=0, reused=0, failed=[],
                      steps_total=len(unique), steps_done=0, phase="start")
    if bleed_mode not in imaging.BLEED_MODES:
        bleed_mode = "mpc"
    threading.Thread(target=_mpc_import_job, args=(jid, name, seq, unique, bleed_mode),
                     daemon=True, name=f"mpcfill-{jid}").start()
    return {"job_id": jid, "total": len(unique), "name": name}


def _mpc_label(e: dict) -> str:
    """Anzeigename eines XML-Eintrags (ohne Dateiendung)."""
    return Path(e["name"]).stem if e["name"] else (e["id"] or "?")


def _mpc_side_label(e: dict, back: bool) -> str:
    return _mpc_label(e) + (" (Rückseite)" if back else "")


def _mpc_import_job(jid: str, name: str, seq: list[tuple[dict, dict | None]], unique: list[dict], bleed_mode: str) -> None:
    """Fortschritt in Schritten: eine zu ladende Karte zählt 2 (geladen, aufbereitet), eine Karte
    aus der Bibliothek 1. Jedes fertige Bild wird sofort gespeichert – auch bei Abbruch/Fehler."""
    try:
        cards = storage.get_cards()
        mapping = mpcfill.match_cards([e for e in unique if e["id"]], cards)
        for front, back in seq:  # Vorder- und Rückseite heißen gleich: nicht über den Namen verwechseln
            if back and back["id"] != front["id"] and mapping.get(back["id"]) == mapping.get(front["id"]):
                mapping[back["id"]] = None
        reused = [e for e in unique if mapping.get(e["id"])]
        todo = [e for e in unique if not mapping.get(e["id"])]
        jobs.update(jid, steps_total=len(reused) + 2 * len(todo), phase="load")
        opts = {"bleed_mode": bleed_mode, "bleed_mm": 3.0, "fill_corners": True, "auto_rotate": True,
                "watermark": _upload_default("watermark", "auto")}
        by_hash = _by_phash(cards)
        restyle: dict[str, str] = {}   # Karten-ID -> Anzeigename; Bibliotheksbild bekommt MPC-Padding
        for e in reused:
            jobs.incr(jid, "reused")
            cid = mapping[e["id"]]
            if cards[cid].get("bleed_mode") != bleed_mode and cid not in restyle:
                restyle[cid] = _mpc_label(e)
            else:
                jobs.incr(jid, "done")
                jobs.incr(jid, "steps_done")

        def restyle_one(cid: str):
            try:
                if jobs.cancelled(jid):
                    return None
                jobs.update(jid, current=f"Bereitet auf: {restyle[cid]}")
                card = deepcopy(cards[cid])
                _apply_upload_opts(card, {"bleed_mode": bleed_mode})
                _commit_cards(updated=[card])
                return card
            except Exception as ex:  # noqa: BLE001 – Karte bleibt dann im bisherigen Format
                log.warning("MPC-Fill: %s nicht umgestellt: %s", restyle[cid], ex)
                return None
            finally:
                jobs.incr(jid, "done")
                jobs.incr(jid, "steps_done")

        def fetch(e):
            label = _mpc_label(e)
            steps = 0
            try:
                if jobs.cancelled(jid):
                    return e, None
                if not e["id"]:
                    raise RuntimeError("keine Drive-ID in der XML")
                jobs.update(jid, current=f"Lädt von Google Drive: {label}")
                with tempfile.TemporaryDirectory() as td:
                    path = mpcfill.download_drive_image(e["id"], Path(td))
                    data = path.read_bytes()
                jobs.incr(jid, "steps_done")
                steps = 1
                jobs.update(jid, current=f"Bereitet auf: {label}")
                digest, ph, same = _find_existing(data, cards, by_hash)
                if same:
                    return e, same
                card = _build_card(f"{label} ({e['id']}){path.suffix}", data, opts, digest, ph)
                card["drive_id"] = e["id"]
                return e, _commit_cards(new=[card]).get(card["id"], card["id"])  # sofort sichern
            except Exception as ex:  # noqa: BLE001 – Fehler je Karte melden, Rest weiter laden
                log.warning("MPC-Fill: %s (%s) nicht geladen: %s", label, e["id"], ex)
                jobs.append(jid, "failed", {"name": _mpc_side_label(e, bool(e.get("back"))), "error": str(ex)})
                return e, None
            finally:
                jobs.incr(jid, "steps_done", 2 - steps)
                jobs.incr(jid, "done")

        with ThreadPoolExecutor(max_workers=4) as ex:  # Google Drive mag keine Massenanfragen
            list(ex.map(restyle_one, list(restyle)))
            for e, cid in ex.map(fetch, todo):
                if cid:
                    mapping[e["id"]] = cid
                    jobs.incr(jid, "downloaded")
        if jobs.cancelled(jid):
            jobs.update(jid, state="cancelled", current="")
            return
        jobs.update(jid, phase="project", current="Projekt wird angelegt …")
        missing, ids = set(), []
        for front, back in seq:
            cid, bid = mapping.get(front["id"]), mapping.get(back["id"]) if back else None
            if not cid:
                missing.add(_mpc_side_label(front, False))
            if back and not bid:
                missing.add(_mpc_side_label(back, True))
            ids.append(join_slot(cid, bid))
        missing = sorted(missing)
        ids = double_sided_first(ids)
        project = storage.create_project(name)
        _place(project, ids)
        project = storage.save_project(project)
        j = jobs.get(jid) or {}
        jobs.update(jid, state="done", current="", result={
            "project_id": project["id"], "project_name": project["name"], "placed": len(ids),
            "double_sided": sum(1 for s in ids if split_slot(s)[1]),
            "missing": missing, "downloaded": j.get("downloaded", 0), "reused": j.get("reused", 0)})
    except Exception as ex:  # noqa: BLE001
        log.exception("MPC-Fill-Import fehlgeschlagen")
        jobs.update(jid, state="error", error=str(ex) or ex.__class__.__name__, current="")


@app.get("/api/jobs/{jid}")
def job_status(jid: str):
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404, "Unbekannter Vorgang")
    return j


@app.post("/api/jobs/{jid}/cancel")
def job_cancel(jid: str):
    if not jobs.cancel(jid):
        raise HTTPException(404, "Unbekannter Vorgang")
    return jobs.get(jid)


@app.get("/api/exports/{name}")
def get_export(name: str, download: bool = False):
    if not re.fullmatch(r"[\w\-.]+\.pdf", name):
        raise HTTPException(404)
    path = config.EXPORTS_DIR / name
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="application/pdf",
                        filename=name if download else None,
                        content_disposition_type="attachment" if download else "inline")


# ---------------------------------------------------------------------------
# Drucker
# ---------------------------------------------------------------------------
@app.get("/api/printer")
def printer_status(project_id: str = "", paper: str = "", borderless: bool = False, printer_id: str = Query("", alias="printer")):
    s = storage.get_settings()
    pid = _pid(printer_id, s)
    st = printer.status_basic(pid)
    attrs, err = printer.printer_attributes(pid) if st["configured"] else (None, "")
    opts = printer.ppd_options(pid) if st["queue_ready"] else []
    saved = _print_opts(s, pid)
    if project_id:
        lay = storage.get_project(project_id)["layout"]
        paper, borderless = lay["paper"], lay["borderless"]
    paper = paper if paper in config.PAPER_SIZES_MM else "A4"
    return {
        **st,
        "attributes": attrs,
        "attributes_error": err,
        "queue_state": printer.queue_state(pid) if st["queue_ready"] else "",
        "options": opts,
        "recommended": printer.recommended_options(opts, paper, borderless, pid=pid) if opts else {},
        "effective": printer.effective_options(saved, paper, borderless, pid=pid) if opts else {},
        "paper": paper, "borderless": borderless,
        "paper_check": printer.paper_check(paper, pid) if st["configured"] else None,
        "page_sizes": printer.ppd_page_sizes(pid) if opts else [],
        "saved": saved,
        "raster_dpi": printer.raster_dpi(
            printer.effective_options(saved, pid=pid).get("cupsPrintQuality"), pid=pid) if opts else None,
    }


@app.post("/api/printer/setup")
def printer_setup(printer_id: str = Query("", alias="printer")):
    return printer.setup_queue(_pid(printer_id), force=True)


@app.post("/api/printer/options")
def printer_options(payload: dict = Body(...)):
    """Druckoptionen speichern: im aktiven Druckprofil, wenn es diesen Drucker nutzt."""
    s = storage.get_settings()
    pid = _pid(payload.get("printer"), s)
    opts = storage.clean_print_options(payload.get("options") or {})
    act = storage.active_print_profile(s)
    if config.MODES[act["mode"]] == pid:
        act["options"] = opts
    else:
        s["print"]["options_by_printer"][pid] = opts
    s = storage.save_settings(storage.sanitize(s))
    return {"printer": pid, "effective": printer.effective_options(_print_opts(s, pid), pid=pid)}


@app.get("/api/printer/jobs")
def printer_jobs(printer_id: str = Query("", alias="printer")):
    return printer.jobs(pid=_pid(printer_id))


@app.get("/api/printer/diagnostics")
def printer_diagnostics(printer_id: str = Query("", alias="printer")):
    """Alles, was zur Fehlersuche nötig ist, in einem Block (zum Kopieren)."""
    s = storage.get_settings()
    pid = _pid(printer_id, s)
    st = printer.status_basic(pid)
    attrs, err = printer.printer_attributes(pid, max_age=0) if st["configured"] else (None, "")
    return {
        "status": st,
        "attributes": attrs,
        "attributes_error": err,
        "queue_state": printer.queue_state(pid),
        "effective_options": printer.effective_options(_print_opts(s, pid), pid=pid) if st["queue_ready"] else {},
        "ppd_page_sizes": printer.ppd_page_sizes(pid),
        "paper_check_13x18": printer.paper_check("13x18", pid) if st["configured"] else None,
        "jobs": printer.jobs(limit=5, pid=pid),
        "cups_log": printer.cups_log(250),
    }


@app.post("/api/printer/jobs/{job_id}/cancel")
def printer_cancel(job_id: str):
    printer.cancel(job_id)
    return {"ok": True}


@app.post("/api/printer/jobs/cancel-all")
def printer_cancel_all(printer_id: str = Query("", alias="printer")):
    printer.cancel_all(_pid(printer_id))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Druckprofile (Drucker + Abstand + Papier + Kalibrierung + Bildqualität)
# ---------------------------------------------------------------------------
def _find_print_profile(s: dict, pp_id: str) -> dict:
    p = next((x for x in s["print_profiles"] if x["id"] == pp_id), None)
    if not p:
        raise KeyError(pp_id)
    return p


def _calib_for(s: dict, printer: str, paper: str) -> str:
    """Passendes Kalibrierprofil nach einem Druckerwechsel: zuerst eins für dieses Papier,
    sonst das zuletzt aktive des Druckers, sonst unkalibriert."""
    lay = PRESETS[paper]["layout"]
    key = paper_key(lay)
    own = [c for c in s["profiles"] if c["id"] != "default" and c.get("printer", "inkjet") == printer]
    match = next((c for c in own if c.get("paper") == key), None)
    if match:
        return match["id"]
    active = s["active_profile"].get(printer, "default")
    return active if any(c["id"] == active for c in own) else "default"


@app.post("/api/print-profiles")
def print_profile_new(payload: dict = Body(default={})):
    s = storage.get_settings()
    base = _find_print_profile(s, payload.get("copy_from") or s["active_print_profile"])
    p = {**deepcopy(base), "id": "pp-" + uuid.uuid4().hex[:8]}
    p["name"] = str(payload.get("name") or "").strip()[:80] or f"{base['name']} (Kopie)"
    s["print_profiles"].append(p)
    s["active_print_profile"] = p["id"]
    return storage.save_settings(storage.sanitize(s))


@app.put("/api/print-profiles/{pp_id}")
def print_profile_update(pp_id: str, payload: dict = Body(...)):
    s = storage.get_settings()
    p = _find_print_profile(s, pp_id)
    if "name" in payload:
        p["name"] = str(payload["name"]).strip()[:80] or p["name"]
    if "spacing" in payload:
        if payload["spacing"] not in SPACING_MODES:
            raise ValueError("Unbekannter Abstand")
        p["spacing"] = payload["spacing"]
    if "paper" in payload:
        if payload["paper"] not in PRESETS:
            raise ValueError("Unbekanntes Papier")
        p["paper"] = payload["paper"]
    if "layout" in payload:
        lay = payload["layout"]
        if not isinstance(lay, dict) or set(lay) - set(storage.PROFILE_LAYOUT_KEYS):
            raise ValueError("Unbekannte Layout-Einstellung im Druckprofil")
        p["layout"] = storage.profile_layout_values({**p["layout"], **lay})
    if "options" in payload:
        if not isinstance(payload["options"], dict):
            raise ValueError("Druckoptionen müssen ein Objekt sein")
        p["options"] = storage.clean_print_options(payload["options"])
    if "quality" in payload:
        if payload["quality"] not in storage.QUALITIES:
            raise ValueError("Unbekannte Bildqualität")
        p["quality"] = payload["quality"]
    if "mode" in payload:
        if payload["mode"] not in config.MODES:
            raise ValueError("Unbekannter Drucker")
        if payload["mode"] != p["mode"]:
            p["mode"] = payload["mode"]
            if "options" not in payload:
                p["options"] = {}  # Druckoptionen gehören zum anderen Drucker
            if "calibration" not in payload:
                p["calibration"] = _calib_for(s, config.MODES[p["mode"]], p["paper"])
    if "calibration" in payload:
        cal = next((c for c in s["profiles"] if c["id"] == payload["calibration"]), None)
        if not cal:
            raise KeyError(payload["calibration"])
        if not _profile_belongs(cal, config.MODES[p["mode"]]):
            raise ValueError(f"Das Kalibrierprofil „{cal['name']}“ gehört zu einem anderen Drucker")
        p["calibration"] = cal["id"]
    return storage.save_settings(storage.sanitize(s))


@app.delete("/api/print-profiles/{pp_id}")
def print_profile_delete(pp_id: str):
    s = storage.get_settings()
    _find_print_profile(s, pp_id)
    if len(s["print_profiles"]) <= 1:
        raise ValueError("Das letzte Druckprofil kann nicht gelöscht werden")
    s["print_profiles"] = [p for p in s["print_profiles"] if p["id"] != pp_id]
    return storage.save_settings(storage.sanitize(s))


@app.post("/api/print-profiles/active")
def print_profile_activate(payload: dict = Body(...)):
    s = storage.get_settings()
    s["active_print_profile"] = _find_print_profile(s, payload.get("id"))["id"]
    return storage.save_settings(storage.sanitize(s))


# ---------------------------------------------------------------------------
# Kalibrierung
# ---------------------------------------------------------------------------
def _use_calibration(s: dict, pid: str, calib_id: str) -> None:
    """Kalibrierprofil für den Drucker aktivieren – im aktiven Druckprofil, wenn es diesen
    Drucker benutzt (sonst als zuletzt aktives Profil des Druckers gemerkt)."""
    s["active_profile"][pid] = calib_id
    act = storage.active_print_profile(s)
    if config.MODES[act["mode"]] == pid:
        act["calibration"] = calib_id


def _profile_belongs(p: dict, pid: str) -> bool:
    return p["id"] == "default" or p.get("printer", "inkjet") == pid


@app.get("/api/calibration")
def calibration_info(printer_id: str = Query("", alias="printer")):
    s = storage.get_settings()
    pid = _pid(printer_id, s)
    return {
        "printer": pid,
        "profiles": [{**p, "description": calibration.describe(p)} for p in s["profiles"] if _profile_belongs(p, pid)],
        "active": s["active_profile"].get(pid, "default"),
        "ref": calibration.REF,
        "refs": {pk: calibration.ref_for(pk) for pk in config.PAPER_SIZES_MM},
    }


@app.post("/api/calibration/profiles")
def calibration_new(payload: dict = Body(default={})):
    s = storage.get_settings()
    pid = _pid(payload.get("printer"), s)
    base = None
    if payload.get("copy_from"):
        base = next((p for p in s["profiles"] if p["id"] == payload["copy_from"]), None)
    p = calibration.new_profile(payload.get("name", ""), base)
    p["printer"] = pid
    s["profiles"].append(p)
    if payload.get("activate", True):
        _use_calibration(s, pid, p["id"])
    storage.save_settings(storage.sanitize(s))
    return p


@app.put("/api/calibration/profiles/{prof_id}")
def calibration_update(prof_id: str, payload: dict = Body(...)):
    s = storage.get_settings()
    for p in s["profiles"]:
        if p["id"] == prof_id:
            for k in ("name", "notes"):
                if k in payload:
                    p[k] = str(payload[k])
            for k in ("offset_x", "offset_y"):
                if k in payload:
                    p[k] = round(max(-30.0, min(30.0, float(payload[k]))), 3)
            for k in ("scale_x", "scale_y"):
                if k in payload:
                    p[k] = round(max(0.9, min(1.1, float(payload[k]))), 6)
            if "measurements" in payload:
                p["measurements"] = payload["measurements"]
            if "paper" in payload:
                p["paper"] = payload["paper"] or None
            storage.save_settings(s)
            return {**p, "description": calibration.describe(p)}
    raise KeyError(prof_id)


@app.delete("/api/calibration/profiles/{prof_id}")
def calibration_delete(prof_id: str):
    if prof_id == "default":
        raise ValueError("Das Standardprofil kann nicht gelöscht werden")
    s = storage.get_settings()
    s["profiles"] = [p for p in s["profiles"] if p["id"] != prof_id]
    for pid, active in s["active_profile"].items():
        if active == prof_id:
            s["active_profile"][pid] = "default"
    storage.save_settings(storage.sanitize(s))  # Druckprofile mit diesem Profil -> unkalibriert
    return {"ok": True}


@app.post("/api/calibration/active")
def calibration_active(payload: dict = Body(...)):
    s = storage.get_settings()
    pid = _pid(payload.get("printer"), s)
    prof = next((p for p in s["profiles"] if p["id"] == payload.get("id")), None)
    if not prof:
        raise KeyError(payload.get("id"))
    if not _profile_belongs(prof, pid):
        raise ValueError(f"Das Profil „{prof['name']}“ gehört zu einem anderen Drucker")
    _use_calibration(s, pid, prof["id"])
    storage.save_settings(storage.sanitize(s))
    return {"printer": pid, "active": prof["id"]}


@app.post("/api/calibration/compute")
def calibration_compute(payload: dict = Body(...)):
    paper = payload.get("paper") if payload.get("paper") in config.PAPER_SIZES_MM else "A4"
    m = calibration.from_measurements(float(payload["a"]), float(payload["b"]),
                                      float(payload["c"]), float(payload["d"]), calibration.ref_for(paper))
    base = calibration.DEFAULT_PROFILE
    if payload.get("printed_with_profile", True):
        base = storage.get_profile(payload.get("profile_id"), _pid(payload.get("printer")))
    total = calibration.combine(base, m)
    return {"measured": m, "result": total, "description": calibration.describe(total)}


def _deliver(path: Path, action: str, title: str, paper: str = "A4", borderless: bool = False,
             pid: str = config.DEFAULT_PRINTER):
    if action == "print":
        s = storage.get_settings()
        label = config.printer_cfg(pid)["label"]
        if not printer.configured(pid):
            raise RuntimeError(f"Drucker „{label}“ ist nicht konfiguriert")
        opts = printer.effective_options(_print_opts(s, pid), paper, borderless, pid=pid)
        if "PageSize" not in opts:
            raise RuntimeError(f"Der Drucker „{label}“ meldet keine passende Seitengröße für {paper}"
                               f"{' (randlos)' if borderless else ''}")
        job = printer.print_pdf(path, opts, 1, title=title, pid=pid)
        return {"job": job, "url": f"/api/exports/{path.name}", "options": opts, "printer": pid}
    return {"url": f"/api/exports/{path.name}"}


@app.post("/api/calibration/page")
def calibration_page(payload: dict = Body(default={})):
    pid = _pid(payload.get("printer"))
    profile = None if payload.get("uncalibrated") else storage.get_profile(payload.get("profile_id"), pid)
    out = config.EXPORTS_DIR / f"Kalibrierseite_{time.strftime('%Y%m%d-%H%M%S')}.pdf"
    paper = payload.get("paper") if payload.get("paper") in config.PAPER_SIZES_MM else "A4"
    borderless = bool(payload.get("borderless"))
    pdfgen.build_calibration_pdf(out, profile, paper, borderless)
    return _deliver(out, payload.get("action", "pdf"), "Kalibrierseite", paper, borderless, pid)


@app.post("/api/calibration/cut-test")
def cut_test(payload: dict = Body(default={})):
    s = storage.get_settings()
    pid = _pid(payload.get("printer"), s)
    profile = None if payload.get("uncalibrated") else storage.get_profile(payload.get("profile_id"), pid)
    layout = s["default_layout"]
    if payload.get("project_id"):
        layout = storage.get_project(payload["project_id"])["layout"]
    layout = storage.effective_layout(layout, s)
    out = config.EXPORTS_DIR / f"Probeschnitt_{time.strftime('%Y%m%d-%H%M%S')}.pdf"
    pdfgen.build_cut_test_pdf(out, layout, profile)
    lay = normalize_layout(layout)
    return _deliver(out, payload.get("action", "pdf"), "Probeschnitt", lay["paper"], lay["borderless"], pid)


# ---------------------------------------------------------------------------
# Statische Oberfläche
# ---------------------------------------------------------------------------
def _asset_version(name: str) -> str:
    """Kurzer Hash des Dateiinhalts – ändert sich mit jedem Update der Datei."""
    return hashlib.sha1((STATIC_DIR / name).read_bytes()).hexdigest()[:10]


@app.get("/")
def index():
    # app.js / style.css mit Inhalts-Hash verlinken: Nach einem Update lädt der Browser
    # garantiert die neuen Dateien statt einer veralteten Version aus dem Cache.
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for name in ("app.js", "style.css"):
        html = html.replace(f'"/static/{name}"', f'"/static/{name}?v={_asset_version(name)}"')
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


class _RevalidatingStaticFiles(StaticFiles):
    """Statische Dateien immer beim Server nachfragen (ETag), nie blind aus dem Cache."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/static", _RevalidatingStaticFiles(directory=STATIC_DIR), name="static")
