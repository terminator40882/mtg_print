"""Import von MPC-Fill-Bestellungen (XML).

Eine MPC-Fill-XML enthält pro Kartenbild die Drive-ID, den Namen und die
Slot-Nummern (= Reihenfolge und Anzahl). Wir ordnen die XML-Einträge den
hochgeladenen Bildern zu (über die Drive-ID im Dateinamen oder den Namen) und
können fehlende Bilder optional direkt von Google Drive laden.
"""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from .storage import clean_name


def parse_order(xml_bytes: bytes) -> dict:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise ValueError(f"Keine gültige MPC-Fill-XML-Datei ({e})") from None
    if root.find("fronts") is None:
        raise ValueError("Keine MPC-Fill-Bestellung: Die XML enthält keinen Abschnitt <fronts>.")

    def cards(section: str) -> list[dict]:
        out = []
        sec = root.find(section)
        if sec is None:
            return out
        for c in sec.findall("card"):
            slots_text = (c.findtext("slots") or "").strip()
            slots = [int(s) for s in re.split(r"[,\s]+", slots_text) if s.strip().isdigit()]
            out.append({
                "id": (c.findtext("id") or "").strip(),
                "name": (c.findtext("name") or "").strip(),
                "query": (c.findtext("query") or "").strip(),
                "slots": slots,
            })
        return out

    details = root.find("details")
    try:
        quantity = int(details.findtext("quantity") or 0) if details is not None else 0
    except ValueError:
        quantity = 0
    return {
        "quantity": quantity,
        "fronts": cards("fronts"),
        "backs": cards("backs"),
        "cardback": (root.findtext("cardback") or "").strip(),
    }


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", clean_name(s).lower())


def match_cards(entries: list[dict], cards: dict) -> dict[str, str | None]:
    """Ordnet XML-Einträge (Drive-ID) Bibliothekskarten zu."""
    by_drive = {}
    by_name = {}
    for cid, c in cards.items():
        if c.get("drive_id"):
            by_drive[c["drive_id"]] = cid
        # Dateiname + Namen bitgleicher Duplikate, die beim Hochladen zusammengeführt wurden
        for orig in [c.get("original_name", ""), *c.get("aliases", [])]:
            for m in re.finditer(r"[A-Za-z0-9_\-]{20,}", orig):
                by_drive.setdefault(m.group(0), cid)
            by_name.setdefault(_norm(orig), cid)
        by_name.setdefault(_norm(c.get("name", "")), cid)
    out = {}
    for e in entries:
        cid = by_drive.get(e["id"])
        if not cid and e["name"]:
            cid = by_name.get(_norm(e["name"]))
        out[e["id"]] = cid
    return out


DRIVE_URLS = (
    "https://drive.usercontent.google.com/download?id={id}&export=download&confirm=t",
    "https://drive.google.com/uc?export=download&id={id}",
)
DRIVE_TRIES = 3            # je Adresse; Google Drive drosselt bei vielen Anfragen
DRIVE_RETRY_WAIT = 1.5     # Sekunden, wächst je Versuch


def _fetch(url: str, timeout: float) -> tuple[str, bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (MTG Print Studio)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.headers.get("Content-Type", ""), resp.read(), resp.headers.get("Content-Disposition", "")


def _confirm_url(html: str, drive_id: str) -> str | None:
    """Bestätigungsseite von Google Drive ("Datei kann nicht auf Viren geprüft werden") ->
    Adresse des eigentlichen Downloads."""
    vals = dict(re.findall(r'name="(confirm|uuid|at)"\s+value="([^"]*)"', html))
    if "confirm" not in vals:
        m = re.search(r"confirm=([0-9A-Za-z_\-]+)", html)
        if not m:
            return None
        vals["confirm"] = m.group(1)
    q = urllib.parse.urlencode({"id": drive_id, "export": "download", **vals})
    return f"https://drive.usercontent.google.com/download?{q}"


def download_drive_image(drive_id: str, dest_dir: Path, timeout: float = 60) -> Path:
    """Lädt ein Bild von Google Drive (öffentliche MPC-Fill-Bilder)."""
    if not re.fullmatch(r"[A-Za-z0-9_\-]{10,}", drive_id):
        raise ValueError("ungültige Drive-ID")
    last: Exception | None = None
    for tmpl in DRIVE_URLS:
        for attempt in range(DRIVE_TRIES):
            try:
                ctype, data, disp = _fetch(tmpl.format(id=drive_id), timeout)
                if ctype.startswith("text/html"):
                    nxt = _confirm_url(data.decode("utf-8", "replace"), drive_id)
                    if nxt:
                        ctype, data, disp = _fetch(nxt, timeout)
                if not ctype.startswith("image/"):
                    raise RuntimeError("Google Drive lieferte kein Bild (Limit erreicht oder Datei privat?)")
                m = re.search(r'filename="?([^";]+)"?', disp)
                ext = Path(m.group(1)).suffix if m else ("." + ctype.split("/")[1].split(";")[0])
                dest_dir.mkdir(parents=True, exist_ok=True)
                path = dest_dir / f"{drive_id}{(ext or '.png').lower()}"
                path.write_bytes(data)
                return path
            except urllib.error.HTTPError as e:
                last = RuntimeError(f"Google Drive: HTTP {e.code}")
                if e.code in (403, 404):        # privat / gelöscht: nächste Adresse, kein Wiederholen
                    break
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = RuntimeError(f"keine Verbindung zu Google Drive ({getattr(e, 'reason', e)})")
            except RuntimeError as e:
                last = e
            if attempt + 1 < DRIVE_TRIES:
                time.sleep(DRIVE_RETRY_WAIT * (attempt + 1))
    raise last or RuntimeError("Download fehlgeschlagen")


def own_backs(order: dict) -> list[dict]:
    """Rückseiten doppelseitiger Karten – ohne Standard-Rückseiten: das Cardback der Bestellung und
    andere gewöhnliche Kartenrücken (MPC-Fill sucht sie mit dem Präfix ``b:``)."""
    return [e for e in order["backs"] if e["slots"] and not e["query"].lower().startswith("b:")
            and not (e["id"] and e["id"] == order["cardback"])]


def card_sequence(order: dict) -> list[tuple[dict, dict | None]]:
    """(Vorderseite, eigene Rückseite oder None) in der Reihenfolge der MPC-Slots, mehrfach nach
    Anzahl der Slots. Einträge ohne Slot-Angabe kommen hinter den höchsten belegten Slot."""
    slot_map: dict[int, dict] = {}
    for e in order["fronts"]:
        for s in e["slots"]:
            slot_map.setdefault(s, e)
    nxt = max(slot_map, default=-1) + 1
    for e in order["fronts"]:
        if not e["slots"]:
            slot_map[nxt] = e
            nxt += 1
    backs: dict[int, dict] = {}
    for e in own_backs(order):
        for s in e["slots"]:
            backs.setdefault(s, e)
    return [(slot_map[k], backs.get(k)) for k in sorted(slot_map)]
