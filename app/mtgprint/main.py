"""FastAPI-Anwendung: REST-API + Web-Oberfläche."""
from __future__ import annotations

import hashlib
import io
import logging
import re
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image

from . import __version__, calibration, color, config, imaging, mpcfill, pdfgen, printer, storage
from .layout import PRESETS, SPACING_LAYOUTS, SPACING_MODES, apply_spacing, geometry, normalize_layout, paper_key, reflow, slots_per_page

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("mtgprint")

STATIC_DIR = Path(__file__).parent / "static"
MAX_ZIP_BYTES = 4 * 1024 ** 3
DETECT_V = 7  # erhöhen, wenn sich Bleed-/Wasserzeichen-Erkennung ändern -> Karten werden neu analysiert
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
    return s["print"]["options_by_printer"].get(pid, {})


def _color_adj(s: dict, pid: str, profile_id: str | None = None) -> dict:
    """Werte eines Farbprofils des Druckers (ohne ID: das aktive)."""
    return storage.color_profile(pid, profile_id, s)["values"]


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
        "papers": list(config.PAPER_SIZES_MM),
        "paper_labels": config.PAPER_LABELS,
        "presets": {k: v for k, v in PRESETS.items()},
        "card_default": [config.DEFAULT_CARD_W_MM, config.DEFAULT_CARD_H_MM],
        "calibration_ref": calibration.REF,
    }


@app.get("/api/settings")
def get_settings():
    return storage.get_settings()


@app.patch("/api/settings")
def patch_settings(patch: dict = Body(...)):
    return storage.update_settings(patch)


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
    thumb = imaging.make_thumbnail(path, card, config.THUMBS_DIR / f"{card['id']}.jpg")
    card.update(fx=thumb["fx"], fy=thumb["fy"], synthetic_bleed=thumb["synthetic"],
                watermark_box=thumb["watermark_box"])
    card["thumb_v"] = int(card.get("thumb_v", 0)) + 1
    return card


def _build_card(name: str, data: bytes, opts: dict, digest: str) -> dict:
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


def _ingest(name: str, data: bytes, opts: dict, cards: dict) -> tuple[dict, bool]:
    digest = hashlib.sha1(data).hexdigest()[:16]
    if digest in cards:
        _apply_upload_opts(cards[digest], opts)
        return cards[digest], False
    card = _build_card(name, data, opts, digest)
    cards[digest] = card
    return card, True


def _place(project: dict, ids: list[str]) -> int:
    """Hängt Karten hinter dem letzten belegten Slot an (absichtliche Lücken bleiben)."""
    per = slots_per_page(storage.effective_layout(project["layout"]))
    flat = [s for p in project["pages"] for s in p]
    while flat and flat[-1] is None:
        flat.pop()
    flat.extend(ids)
    project["pages"] = reflow([flat], per)
    return len(ids)


@app.get("/api/cards")
def list_cards():
    cards = storage.get_cards()
    missing = [c for c in cards.values() if c.get("detect_v") != DETECT_V]
    if missing:  # Karten aus älteren Versionen nachrüsten (inkl. neuer Vorschau), parallel
        with ThreadPoolExecutor(max_workers=config.WORKERS) as ex:
            list(ex.map(_refresh_card, missing))
    if missing:
        storage.save_cards(cards)
    return sorted((_card_public(c) for c in cards.values()), key=lambda c: c.get("created", 0))


@app.post("/api/cards/upload")
def upload_cards(
    files: list[UploadFile] = File(...),
    bleed_mode: str = Form("mpc"),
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

    def handle(name: str, data: bytes):
        if Path(name).suffix.lower() in config.IMAGE_EXTENSIONS:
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
    def work(item):
        name, data = item
        digest = hashlib.sha1(data).hexdigest()[:16]
        if digest in cards:
            # vorhandenes Bild: neue Padding-Einstellungen übernehmen (statt still zu ignorieren)
            try:
                return name, digest, ("updated" if _apply_upload_opts(cards[digest], opts) else None), None
            except Exception as e:
                log.exception("Aktualisieren fehlgeschlagen: %s", name)
                return name, digest, None, e
        try:
            return name, digest, _build_card(name, data, opts, digest), None
        except Exception as e:
            log.exception("Upload fehlgeschlagen: %s", name)
            return name, digest, None, e

    with ThreadPoolExecutor(max_workers=config.WORKERS) as ex:
        for name, digest, card, err in ex.map(work, pending):
            if err:
                errors.append(f"{Path(name).name}: {err}")
                continue
            if isinstance(card, dict) and digest not in cards:
                cards[digest] = card
                added.append(digest)
            else:
                existing.append(digest)
                if card == "updated" and digest not in updated:
                    updated.append(digest)
            order.append(digest)
    storage.save_cards(cards)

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
    storage.save_cards(cards)
    return out


@app.post("/api/cards/delete")
def delete_cards(payload: dict = Body(...)):
    cards = storage.get_cards()
    removed_slots = 0
    for cid in payload.get("ids", []):
        card = cards.pop(cid, None)
        if not card:
            continue
        for p in (config.CARDS_DIR / card["file"], config.THUMBS_DIR / f"{cid}.jpg"):
            p.unlink(missing_ok=True)
        removed_slots += storage.remove_card_from_projects(cid)
    storage.save_cards(cards)
    return {"ok": True, "removed_slots": removed_slots}


@app.get("/api/cards/{card_id}/thumb")
def card_thumb(card_id: str):
    path = config.THUMBS_DIR / f"{card_id}.jpg"
    if not path.exists():
        cards = storage.get_cards()
        if card_id not in cards:
            raise HTTPException(404)
        _refresh_card(cards[card_id])
        storage.save_cards(cards)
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
    mg = geometry(apply_spacing(p["layout"], "max"))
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
            pages.append([s if (s and s in cards) else None for s in page])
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


def _unique(path: Path) -> Path:
    """Dateiname, der noch nicht existiert (zwei Exporte in derselben Sekunde)."""
    n = 2
    out = path
    while out.exists():
        out = path.with_name(f"{path.stem}-{n}{path.suffix}")
        n += 1
    return out


def _cleanup_exports(keep: int = 40):
    files = sorted(config.EXPORTS_DIR.glob("*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files[keep:]:
        f.unlink(missing_ok=True)


def _render_project(pid: str, payload: dict, max_dpi: float | None = None) -> tuple[Path, dict, dict]:
    p = storage.get_project(pid)
    pages = parse_pages(payload.get("pages"), len(p["pages"]))
    s = storage.get_settings()
    printer_id = _pid(payload.get("printer"), s)
    profile = None
    if payload.get("calibrated", True):
        profile = storage.get_profile(payload.get("profile_id"), printer_id)
    cards = storage.get_cards()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    suffix = "" if profile and profile["id"] != "default" else "_unkalibriert"
    out = _unique(config.EXPORTS_DIR / f"{_slug(p['name'])}_{stamp}{suffix}.pdf")
    render = {**p, "layout": storage.effective_layout(p["layout"], s)}
    # Farbprofil: "color_profile_id" oder das aktive des Druckers (aus mit "color_adjust": false)
    cprof = storage.color_profile(printer_id, payload.get("color_profile_id"), s) \
        if payload.get("color_adjust", True) else None
    adj = cprof["values"] if cprof else None
    neutral = color.is_neutral(adj)
    result = pdfgen.build_project_pdf(render, cards, out, profile, pages, max_dpi=max_dpi, color_adjust=adj,
                                      color_name="" if neutral else cprof["name"])
    result["color"] = color.describe(adj)
    result["color_profile"] = "" if neutral else cprof["name"]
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
                           f"{' (randlos)' if lay['borderless'] else ''}. Bitte im Druckdialog eine Seitengröße wählen.")
    # Bilder direkt auf die Rasterauflösung des Druckers bringen (hochwertiges Lanczos
    # statt Ghostscript-Abtastung, deutlich kleinere Druckdaten)
    dpi = printer.raster_dpi(opts.get("cupsPrintQuality"), pid=printer_id)
    out, result, p = _render_project(pid, {**payload, "printer": printer_id}, max_dpi=dpi)
    if result["cards"] == 0:
        raise ValueError("Die ausgewählten Seiten enthalten keine Karten")
    job = printer.print_pdf(out, opts, payload.get("copies", 1), title=p["name"], pid=printer_id)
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
        for e in entries:
            if mapping.get(e["id"]):
                continue
            try:
                with tempfile.TemporaryDirectory() as td:
                    path = mpcfill.download_drive_image(e["id"], Path(td))
                    name = f"{e['name'] or e['id']} ({e['id']}){path.suffix}"
                    card, _ = _ingest(name, path.read_bytes(), opts, cards)
                    card["drive_id"] = e["id"]
                    mapping[e["id"]] = card["id"]
                    downloaded.append(e["name"] or e["id"])
            except Exception as ex:
                log.warning("Download %s fehlgeschlagen: %s", e["id"], ex)
        storage.save_cards(cards)
    for e in entries:
        if not mapping.get(e["id"]):
            missing.append(e["name"] or e["id"])

    # Reihenfolge nach MPC-Slots (Vorderseiten), danach die Rückseiten
    seq = []
    for section in (order["fronts"], [b for b in entries if b in order["backs"]]):
        slot_map = {}
        for e in section:
            for s in e["slots"] or [len(slot_map)]:
                slot_map[s] = mapping.get(e["id"])
        seq.extend(slot_map[k] for k in sorted(slot_map))
    ids = [c for c in seq if c]
    if replace:
        project["pages"] = [[None] * slots_per_page(storage.effective_layout(project["layout"]))]
    _place(project, ids)
    project = storage.save_project(project)
    return {"placed": len(ids), "missing": sorted(set(missing)), "downloaded": downloaded,
            "project": _project_out(project)}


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
        **_color_state(s, pid),
        "raster_dpi": printer.raster_dpi(
            printer.effective_options(saved, pid=pid).get("cupsPrintQuality"), pid=pid) if opts else None,
    }


@app.post("/api/printer/setup")
def printer_setup(printer_id: str = Query("", alias="printer")):
    return printer.setup_queue(_pid(printer_id), force=True)


@app.post("/api/printer/options")
def printer_options(payload: dict = Body(...)):
    s = storage.get_settings()
    pid = _pid(payload.get("printer"), s)
    s["print"]["options_by_printer"][pid] = {k: str(v) for k, v in (payload.get("options") or {}).items()}
    storage.save_settings(s)
    return {"printer": pid, "effective": printer.effective_options(s["print"]["options_by_printer"][pid], pid=pid)}


def _color_meta(pid: str) -> dict:
    """Regler-Definitionen (Bezeichnung, Bereich, Gruppe) – beim Laserdrucker nur Schwarz."""
    keys = color.MONO_PARAMS if printer.monochrome(pid) else tuple(color.PARAMS)
    return {k: color.PARAMS[k] for k in keys}


def _color_state(s: dict, pid: str) -> dict:
    """Farbprofile + aktive Werte des Druckers (für /api/printer und /api/printer/color)."""
    active = storage.color_profile(pid, None, s)
    return {
        "color": active["values"],
        "color_active": active["id"],
        "color_profiles": storage.color_profiles(pid, s),
        "color_params": _color_meta(pid),
        "color_groups": color.GROUPS,
        "color_test": s["color_test"].get(pid),
    }


def _check_values(new) -> dict:
    if not isinstance(new, dict):
        raise ValueError("color muss ein Objekt sein, z.B. {\"shadows\": 30}")
    unknown = sorted(set(new) - set(color.PARAMS))
    if unknown:
        raise ValueError(f"Unbekannte Farbwerte: {', '.join(unknown)} (erlaubt: {', '.join(color.PARAMS)})")
    return new


@app.get("/api/printer/color")
def printer_color_get(printer_id: str = Query("", alias="printer")):
    s = storage.get_settings()
    pid = _pid(printer_id, s)
    st = _color_state(s, pid)
    return {"printer": pid, **st, "description": color.describe(st["color"]),
            "params": st["color_params"], "monochrome": printer.monochrome(pid)}


@app.post("/api/printer/color")
def printer_color_set(payload: dict = Body(...)):
    """Werte des AKTIVEN Farbprofils setzen, z.B. {"printer": "inkjet", "color": {"shadows": 40}}.

    Ist "Original" aktiv, wird ein neues Profil „Eigene Einstellung“ angelegt und aktiviert.
    Fehlende Werte werden auf 0 gesetzt; mit "merge": true bleiben sie unverändert."""
    s = storage.get_settings()
    pid = _pid(payload.get("printer"), s)
    new = _check_values(payload.get("color") or {})
    active = storage.color_profile(pid, None, s)
    base = active["values"] if payload.get("merge") else {}
    values = color.normalize({**base, **new})
    if active["id"] == storage.ORIGINAL_COLOR:
        prof = {"id": uuid.uuid4().hex[:10], "name": "Eigene Einstellung", "printer": pid, "values": values}
        s["color_profiles"].append(prof)
        s["active_color_profile"][pid] = prof["id"]
    else:
        next(p for p in s["color_profiles"] if p["id"] == active["id"])["values"] = values
    storage.save_settings(s)
    return printer_color_get(pid)


@app.post("/api/printer/color/profiles")
def color_profile_create(payload: dict = Body(...)):
    """Neues Farbprofil: {"printer": "inkjet", "name": "Holo-Papier", "color": {…}, "activate": true}."""
    s = storage.get_settings()
    pid = _pid(payload.get("printer"), s)
    name = str(payload.get("name") or "").strip()[:60]
    if not name:
        raise ValueError("Bitte einen Namen für das Farbprofil angeben")
    prof = {"id": uuid.uuid4().hex[:10], "name": name, "printer": pid,
            "values": color.normalize(_check_values(payload.get("color") or {}))}
    s["color_profiles"].append(prof)
    if payload.get("activate", True):
        s["active_color_profile"][pid] = prof["id"]
    storage.save_settings(s)
    return {**printer_color_get(pid), "profile": prof}


def _own_color_profile(s: dict, prof_id: str) -> dict:
    if prof_id == storage.ORIGINAL_COLOR:
        raise ValueError("„Original“ ist fest eingebaut und kann nicht geändert werden – lege ein neues Profil an")
    for p in s["color_profiles"]:
        if p["id"] == prof_id:
            return p
    raise KeyError(f"Farbprofil {prof_id}")


@app.put("/api/printer/color/profiles/{prof_id}")
def color_profile_update(prof_id: str, payload: dict = Body(...)):
    """Farbprofil ändern: {"name": "…"} und/oder {"color": {…}, "merge": true}."""
    s = storage.get_settings()
    prof = _own_color_profile(s, prof_id)
    if "name" in payload:
        name = str(payload.get("name") or "").strip()[:60]
        if not name:
            raise ValueError("Der Name darf nicht leer sein")
        prof["name"] = name
    if "color" in payload:
        new = _check_values(payload.get("color") or {})
        prof["values"] = color.normalize({**(prof["values"] if payload.get("merge") else {}), **new})
    storage.save_settings(s)
    return printer_color_get(prof["printer"])


@app.delete("/api/printer/color/profiles/{prof_id}")
def color_profile_delete(prof_id: str):
    s = storage.get_settings()
    prof = _own_color_profile(s, prof_id)
    s["color_profiles"] = [p for p in s["color_profiles"] if p["id"] != prof_id]
    storage.save_settings(s)  # aktives Profil fällt beim Laden auf "Original" zurück
    return printer_color_get(prof["printer"])


@app.post("/api/printer/color/active")
def color_profile_activate(payload: dict = Body(...)):
    """Aktives Farbprofil des Druckers wählen: {"printer": "inkjet", "profile_id": "…"}."""
    s = storage.get_settings()
    pid = _pid(payload.get("printer"), s)
    prof = storage.color_profile(pid, payload.get("profile_id") or storage.ORIGINAL_COLOR, s)
    s["active_color_profile"][pid] = prof["id"]
    storage.save_settings(s)
    return printer_color_get(pid)


def _axis(spec: dict | None, default_param: str, default_center: int, default_step: int, params: dict) -> dict:
    spec = spec or {}
    param = spec.get("param") or default_param
    if param not in params:
        raise ValueError(f"Regler „{param}“ gibt es für diesen Drucker nicht")
    try:
        center = int(round(float(spec.get("center", default_center))))
        step = abs(int(round(float(spec.get("step", default_step)))))
    except (TypeError, ValueError):
        raise ValueError("Mitte und Schritt müssen Zahlen sein")
    lo, hi = params[param]["min"], params[param]["max"]
    return {"param": param, "center": center, "step": step,
            "values": [min(hi, max(lo, center + i * step)) for i in (-1, 0, 1)]}


@app.post("/api/printer/color/test")
def color_test_sheet(payload: dict = Body(default={})):
    """Farb-Testblatt A6: Graukeil/Farbkeile + 3 × 3 Varianten einer Karte in Originalgröße.

    {"printer": "inkjet", "card": "<id>", "crop": "text"|"art"|"center",
     "base_profile_id": "…", "rows": {"param": "shadows", "center": 40, "step": 40},
     "cols": {"param": "saturation", "center": 30, "step": 30},
     "options": {"MediaType": "…", "cupsPrintQuality": "High"}, "title": "Runde 1 · Blatt 1",
     "action": "pdf" | "print"}
    Varianten-Codes: Zeilen A–C, Spalten 1–3 (z.B. "B2" = beide Mitte)."""
    s = storage.get_settings()
    pid = _pid(payload.get("printer"), s)
    params = _color_meta(pid)
    mono = printer.monochrome(pid)
    rows = _axis(payload.get("rows"), "shadows", 40, 40, params)
    cols = _axis(payload.get("cols"), "contrast_black" if mono else "saturation", 30, 30, params)
    if rows["param"] == cols["param"]:
        raise ValueError("Zeilen und Spalten brauchen zwei verschiedene Regler")
    base = storage.color_profile(pid, payload.get("base_profile_id"), s)
    variants, grid = {}, []
    for ri, rv in enumerate(rows["values"]):
        line = []
        for ci, cv in enumerate(cols["values"]):
            code = f"{'ABC'[ri]}{ci + 1}"
            vals = color.normalize({**base["values"], rows["param"]: rv, cols["param"]: cv})
            variants[code] = vals
            line.append({"code": code, "values": vals, "row": rv, "col": cv})
        grid.append(line)

    action = payload.get("action", "pdf")
    label = config.printer_cfg(pid)["label"]
    popts = printer.ppd_options(pid)
    opts: dict = {}
    if action == "print":
        if not printer.configured(pid):
            raise RuntimeError(f"Drucker „{label}“ ist nicht konfiguriert")
        opts = printer.effective_options(_print_opts(s, pid), "A6", False, pid=pid)
        opts = printer.apply_overrides(opts, payload.get("options"), pid=pid)
        if "PageSize" not in opts:
            raise RuntimeError(f"Der Drucker „{label}“ meldet keine Seitengröße A6 (105 × 148 mm)")
    else:
        opts = printer.apply_overrides({}, payload.get("options"), pid=pid) if popts else dict(payload.get("options") or {})

    def choice_label(key: str) -> str:
        for o in popts:
            if o["key"] == key:
                return next((c["label"] for c in o["choices"] if c["value"] == opts.get(key)), opts.get(key, ""))
        return str(opts.get(key, ""))

    card_id = payload.get("card") or ""
    source, card_name, card = None, "Farbtafel", None
    if card_id:
        cards = storage.get_cards()
        if card_id not in cards:
            raise KeyError(f"Karte {card_id}")
        card = cards[card_id]
        card_name = card.get("name") or card_id
        path = config.CARDS_DIR / card["file"]
        dpi = printer.raster_dpi(opts.get("cupsPrintQuality"), pid=pid) if popts else 600
        source = imaging.prepare(path, card, max_dpi=dpi)
    crop = payload.get("crop") if payload.get("crop") in pdfgen.TEST_CROPS else "text"
    title = str(payload.get("title") or "").strip()[:60] or f"Farbtest {time.strftime('%d.%m.%Y %H:%M')}"
    base_desc = color.describe(base["values"])
    media = choice_label("MediaType") or "Druckerstandard"
    quality = choice_label("cupsPrintQuality") or "Standard"
    stamp = time.strftime("%d.%m.%Y %H:%M")
    crop_txt = f" ({pdfgen.TEST_CROPS[crop]['label']})" if card else ""
    info = [
        f"{label} · Papiertyp: {media} · Qualität: {quality} · {stamp}",
        f"Basis: {base['name']}" + (f" ({base_desc})" if base_desc else "") + f" · Karte: {card_name}{crop_txt}",
    ]
    out = _unique(config.EXPORTS_DIR / f"Farbtest_{_slug(title)}_{time.strftime('%Y%m%d-%H%M%S')}.pdf")
    pdfgen.build_color_test_pdf(out, title, info, grid, rows["param"], cols["param"], source, crop)
    _cleanup_exports()
    s = storage.get_settings()
    s["color_test"][pid] = {"title": title, "time": time.strftime("%Y-%m-%d %H:%M"), "rows": rows, "cols": cols,
                            "base_profile_id": base["id"], "card": card_id, "crop": crop,
                            "options": {k: v for k, v in opts.items() if k in ("MediaType", "cupsPrintQuality", "InputSlot")},
                            "variants": variants}
    storage.save_settings(s)
    result = {"url": f"/api/exports/{out.name}", "file": out.name, "variants": variants, "title": title,
              "options": opts, "printer": pid}
    if action == "print":
        result["job"] = printer.print_pdf(out, opts, 1, title=title, pid=pid)
    return result


def _preview_source(card_id: str, width: int) -> Image.Image:
    """Unverändertes Vorschaubild: Karte so aufbereitet wie für den Druck (Drehung, Bleed,
    Wasserzeichen, sRGB) bzw. die Farbtafel."""
    width = max(120, min(int(width), 1600))
    if not card_id:
        return color.test_chart(width, round(width * 0.7))
    cards = storage.get_cards()
    if card_id not in cards:
        raise HTTPException(404, "Karte nicht gefunden")
    card = cards[card_id]
    path = config.CARDS_DIR / card["file"]
    if not path.exists():
        raise HTTPException(404, "Bilddatei fehlt")
    dpi = width / ((config.DEFAULT_CARD_W_MM + 2 * config.SYNTHETIC_BLEED_MM) / config.MM_PER_INCH)
    img = imaging.prepare(path, card, max_dpi=dpi).image.convert("RGB")
    if img.width > width:
        img = img.resize((width, max(1, round(img.height * width / img.width))), Image.Resampling.LANCZOS)
    return img


def _jpeg(img: Image.Image, cache: str) -> Response:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95, subsampling=0)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": cache})


@app.get("/api/printer/color/source")
def printer_color_source(card: str = "", width: int = 600):
    """Ausgangsbild für die Live-Vorschau im Browser (ohne Anpassung; die rechnet color.js).

    Verlustfrei als PNG, damit die Vorschau keine JPEG-Artefakte zeigt, die der Druck nicht hat."""
    buf = io.BytesIO()
    _preview_source(card, width).save(buf, "PNG", compress_level=1)
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@app.get("/api/printer/color/preview")
def printer_color_preview(request: Request, printer_id: str = Query("", alias="printer"),
                          card: str = "", width: int = 480):
    """Vorschau (JPEG): Kartenbild bzw. Farbtafel mit der Farbanpassung, serverseitig gerechnet.

    Werte als Query-Parameter (cyan, magenta, yellow, black, contrast_color, contrast_black);
    ohne Werte gilt die gespeicherte Anpassung des Druckers. Druckt der Drucker nur
    Schwarz (Laser), ist die Vorschau in Graustufen."""
    pid = _pid(printer_id)
    vals = {k: v for k, v in request.query_params.items() if k in color.PARAMS}
    adj = color.normalize(vals) if vals else _color_adj(storage.get_settings(), pid)
    out = color.apply(_preview_source(card, width), adj)
    if printer.monochrome(pid):
        out = out.convert("L")
    return _jpeg(out, "no-store")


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
# Kalibrierung
# ---------------------------------------------------------------------------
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
        s["active_profile"][pid] = p["id"]
    storage.save_settings(s)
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
    storage.save_settings(s)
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
    s["active_profile"][pid] = prof["id"]
    storage.save_settings(s)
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
    for name in ("color.js", "app.js", "style.css"):
        html = html.replace(f'"/static/{name}"', f'"/static/{name}?v={_asset_version(name)}"')
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


class _RevalidatingStaticFiles(StaticFiles):
    """Statische Dateien immer beim Server nachfragen (ETag), nie blind aus dem Cache."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/static", _RevalidatingStaticFiles(directory=STATIC_DIR), name="static")
