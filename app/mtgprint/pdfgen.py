"""PDF-Erzeugung: Kartenbögen, Kalibrierseite und Probeschnitt-Seite."""
from __future__ import annotations

import datetime as dt
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from reportlab import rl_config

from reportlab.lib.colors import Color, HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas as rl_canvas

from . import calibration, color, config, imaging
from .layout import geometry, normalize_layout

PT = 72.0 / 25.4  # PDF-Punkte pro mm

# Bilder binär einbetten statt als ASCII85-Text: reportlab kodiert ASCII85 ohne
# C-Beschleuniger in reinem Python – das war >80 % der gesamten PDF-Zeit.
rl_config.useA85 = 0


class Page:
    """Hilfsklasse: zeichnet in mm mit Ursprung oben links."""

    def __init__(self, c: rl_canvas.Canvas, page_h: float):
        self.c = c
        self.H = page_h

    def X(self, x):
        return x * PT

    def Y(self, y):
        return (self.H - y) * PT

    def line(self, x1, y1, x2, y2, width=0.2, color="#000000"):
        c = self.c
        c.setStrokeColor(HexColor(color))
        c.setLineWidth(width * PT)
        c.line(self.X(x1), self.Y(y1), self.X(x2), self.Y(y2))

    def rect(self, x, y, w, h, stroke=None, fill=None, width=0.2, radius=0.0):
        c = self.c
        if stroke:
            c.setStrokeColor(HexColor(stroke) if isinstance(stroke, str) else stroke)
            c.setLineWidth(width * PT)
        if fill:
            c.setFillColor(HexColor(fill) if isinstance(fill, str) else fill)
        if radius > 0:
            c.roundRect(self.X(x), self.Y(y + h), w * PT, h * PT, radius * PT,
                        stroke=1 if stroke else 0, fill=1 if fill else 0)
        else:
            c.rect(self.X(x), self.Y(y + h), w * PT, h * PT, stroke=1 if stroke else 0, fill=1 if fill else 0)

    def _clip(self, clip_rect, radius=0.0):
        cx, cy, cw, ch = clip_rect
        p = self.c.beginPath()
        if radius > 0:
            p.roundRect(self.X(cx), self.Y(cy + ch), cw * PT, ch * PT, radius * PT)
        else:
            p.rect(self.X(cx), self.Y(cy + ch), cw * PT, ch * PT)
        self.c.clipPath(p, stroke=0, fill=0)

    def text(self, x, y, s, size=8, color="#000000", font="Helvetica", align="left", max_w=None):
        c = self.c
        if max_w:
            while size > 4 and stringWidth(s, font, size) > max_w * PT:
                size -= 0.25
            while len(s) > 4 and stringWidth(s, font, size) > max_w * PT:
                s = s.rstrip("…")[:-1] + "…"
        c.setFillColor(HexColor(color))
        c.setFont(font, size)
        if align == "center":
            c.drawCentredString(self.X(x), self.Y(y), s)
        elif align == "right":
            c.drawRightString(self.X(x), self.Y(y), s)
        else:
            c.drawString(self.X(x), self.Y(y), s)

    def clip_image(self, reader, img_rect, clip_rect, radius=0.0):
        c = self.c
        c.saveState()
        self._clip(clip_rect, radius)
        ix, iy, iw, ih = img_rect
        c.drawImage(reader, self.X(ix), self.Y(iy + ih), iw * PT, ih * PT, mask=None)
        c.restoreState()

    def clip_image_rotated(self, reader, center, iw, ih, clip_rect, radius=0.0):
        """Bild (hochkant iw x ih) um 90° gegen den Uhrzeigersinn gedreht um center zeichnen."""
        c = self.c
        c.saveState()
        self._clip(clip_rect, radius)
        c.translate(self.X(center[0]), self.Y(center[1]))
        c.rotate(90)
        c.drawImage(reader, -iw / 2 * PT, -ih / 2 * PT, iw * PT, ih * PT, mask=None)
        c.restoreState()


def _begin_page(c, geo, profile):
    c.saveState()
    m = calibration.pdf_matrix(profile, geo["page_h"])
    if m:
        c.transform(*m)


def _end_page(c):
    c.restoreState()
    c.showPage()


def draw_cut_marks(pg: Page, geo: dict, layout: dict):
    if not layout["cut_marks"] or layout["hide_cut_marks"]:
        return
    g = geo["grid"]
    off = geo["outer_bleed"] + layout["cut_mark_gap"]
    ln = layout["cut_mark_len"]
    width, color = layout["cut_mark_width"], layout["cut_mark_color"]
    pw, ph = geo["page_w"], geo["page_h"]
    top, bottom = g["y"] - off, g["y"] + g["h"] + off
    left, right = g["x"] - off, g["x"] + g["w"] + off

    def edge_tick(x1, y1, x2, y2):
        # Liegt über dem Bild-Bleed (randlos): weiß hinterlegt, damit sie auf jedem Motiv sichtbar ist
        if abs(x2 - x1) + abs(y2 - y1) < 0.3:
            return
        pg.line(x1, y1, x2, y2, width * 3, "#ffffff")
        pg.line(x1, y1, x2, y2, width, color)

    for x in geo["cuts_x"]:
        if top > 0:
            pg.line(x, top, x, max(0.0, top - ln) if ln else 0.0, width, color)
        else:
            edge_tick(x, 0.0, x, max(g["y"], 0.0))
        if bottom < ph:
            pg.line(x, bottom, x, min(ph, bottom + ln) if ln else ph, width, color)
        else:
            edge_tick(x, ph, x, min(g["y"] + g["h"], ph))
    for y in geo["cuts_y"]:
        if left > 0:
            pg.line(left, y, max(0.0, left - ln) if ln else 0.0, y, width, color)
        else:
            edge_tick(0.0, y, max(g["x"], 0.0), y)
        if right < pw:
            pg.line(right, y, min(pw, right + ln) if ln else pw, y, width, color)
        else:
            edge_tick(pw, y, min(g["x"] + g["w"], pw), y)


def draw_label(pg: Page, geo: dict, layout: dict, text: str):
    if not layout["page_label"] or not text:
        return
    g = geo["grid"]
    avail_h = g["y"] - geo["outer_bleed"] - layout["cut_mark_gap"]
    if avail_h < 5:
        return
    x0 = g["x"] + 2
    x1 = geo["cuts_x"][1] - 2 if len(geo["cuts_x"]) > 1 else geo["page_w"] - 5
    pg.text(x0, avail_h / 2 + 2.5, text, size=6, color="#777777", max_w=x1 - x0)


class ImageCache:
    """Bereitet jedes Kartenbild einmal pro PDF auf – parallel auf allen Kernen.

    Pillow gibt beim Dekodieren, Skalieren und Kodieren den GIL frei, daher
    reichen Threads. reportlab dedupliziert identische Bilder im PDF.
    """

    def __init__(self, cards: dict, layout: dict, max_dpi: float | None = None,
                 color_adjust: dict | None = None):
        self.cards = cards
        self.layout = layout
        self.color_adjust = color_adjust
        q = layout["quality"]
        dpi = imaging.QUALITY_MAX_DPI[q]
        if max_dpi:
            dpi = min(dpi, max_dpi) if dpi else max_dpi
        self.max_dpi = dpi
        self._cache: dict[str, tuple | None] = {}

    def _load(self, card_id: str):
        card = self.cards.get(card_id)
        if not card:
            return None
        path = config.CARDS_DIR / card["file"]
        if not path.exists():
            return None
        data, fx, fy = imaging.pdf_image(path, card, self.layout["quality"], self.max_dpi,
                                         self.layout["synthetic_bleed"], self.layout["card_w"],
                                         self.layout["card_h"], self.color_adjust)
        src = str(data) if isinstance(data, Path) else ImageReader(io.BytesIO(data))
        return src, fx, fy

    def prefetch(self, card_ids) -> None:
        todo = [c for c in dict.fromkeys(card_ids) if c and c not in self._cache]
        if not todo:
            return
        with ThreadPoolExecutor(max_workers=min(config.WORKERS, len(todo))) as ex:
            for cid, entry in zip(todo, ex.map(self._load, todo)):
                self._cache[cid] = entry

    def get(self, card_id: str):
        if card_id not in self._cache:
            self._cache[card_id] = self._load(card_id)
        return self._cache[card_id]


def bleed_radius(slot: dict, bleeds) -> float:
    """Eckenradius des Bildes samt Bleed: konzentrisch zur runden Kartenecke (Radius + Bleed)."""
    r = slot.get("corner_radius", 0.0)
    return r + min(bleeds) if r > 0 else 0.0


def draw_card(pg: Page, slot: dict, entry: tuple):
    reader, fx, fy = entry
    rotated = slot.get("rotated")
    # Abmessungen der Karte im Bild (immer hochkant)
    card_w, card_h = (slot["h"], slot["w"]) if rotated else (slot["w"], slot["h"])
    img_w = card_w / (1 - 2 * fx)
    img_h = card_h / (1 - 2 * fy)
    ax, ay = fx * img_w, fy * img_h  # verfügbarer Bleed (mm) im Bild
    if rotated:
        ax, ay = ay, ax               # auf dem Blatt sind die Achsen vertauscht
    b = slot["bleed"]
    l, r = min(b["l"], ax), min(b["r"], ax)
    t, btm = min(b["t"], ay), min(b["b"], ay)
    clip = (slot["x"] - l, slot["y"] - t, slot["w"] + l + r, slot["h"] + t + btm)
    radius = bleed_radius(slot, (l, r, t, btm))
    if rotated:
        center = (slot["x"] + slot["w"] / 2, slot["y"] + slot["h"] / 2)
        pg.clip_image_rotated(reader, center, img_w, img_h, clip, radius)
    else:
        pg.clip_image(reader, (slot["x"] - ax, slot["y"] - ay, img_w, img_h), clip, radius)


def _new_canvas(path: Path, geo: dict, title: str) -> rl_canvas.Canvas:
    c = rl_canvas.Canvas(str(path), pagesize=(geo["page_w"] * PT, geo["page_h"] * PT))
    c.setTitle(title)
    c.setAuthor("MTG Print Studio")
    c.setCreator("MTG Print Studio")
    return c


def build_project_pdf(project: dict, cards: dict, out: Path, profile: dict | None = None,
                      pages: list[int] | None = None, max_dpi: float | None = None,
                      color_adjust: dict | None = None, color_name: str = "") -> dict:
    """max_dpi: zusätzliche Obergrenze, z.B. die Rasterauflösung des Druckers beim Drucken.
    color_adjust: Farbanpassung des Druckers (C/M/Y/K verstärken), None = unverändert."""
    layout = normalize_layout(project.get("layout"))
    geo = geometry(layout)
    all_pages = project.get("pages", [])
    indices = pages if pages is not None else list(range(len(all_pages)))
    indices = [i for i in indices if 0 <= i < len(all_pages)]
    c = _new_canvas(out, geo, project.get("name", "MTG Proxies"))
    cache = ImageCache(cards, layout, max_dpi, color_adjust)
    cache.prefetch(s for pi in indices for s in all_pages[pi])
    missing = set()
    n_cards = 0
    for n, pi in enumerate(indices, start=1):
        pg = Page(c, geo["page_h"])
        _begin_page(c, geo, profile)
        for slot, card_id in zip(geo["slots"], all_pages[pi]):
            if not card_id:
                continue
            entry = cache.get(card_id)
            if entry is None:
                missing.add(card_id)
                continue
            draw_card(pg, slot, entry)
            n_cards += 1
        draw_cut_marks(pg, geo, layout)
        label = f"{project.get('name', '')} · Seite {pi + 1}/{len(all_pages)}"
        if profile and profile.get("id") != "default":
            label += f" · Kalibrierung: {profile.get('name', '')}"
        if not color.is_neutral(color_adjust):
            label += f" · Farbe: {color_name + ' – ' if color_name else ''}{color.describe(color_adjust)}"
        draw_label(pg, geo, layout, label)
        _end_page(c)
    if not indices:
        pg = Page(c, geo["page_h"])
        pg.text(geo["page_w"] / 2, 40, "Keine Seiten ausgewählt", 14, align="center")
        c.showPage()
    c.save()
    imaging.prune_cache()
    return {"pages": len(indices), "cards": n_cards, "missing": sorted(missing)}


# ---------------------------------------------------------------------------
# Kalibrierseite
# ---------------------------------------------------------------------------
EDGE_OVERSHOOT_MM = 5.0   # Linien ragen so weit über das Blatt hinaus (werden vom Drucker abgeschnitten)
EDGE_SCALE_MM = 10        # Länge der Randskalen (mm ab Blattkante)


def _edge_scales(pg: Page, pw: float, ph: float) -> None:
    """Randskalen an allen vier Kanten: mm-Striche ab Blattkante (0) nach innen.

    Die Skalenlinie läuft bis über die Kante. Am Ausdruck sieht man am ersten
    sichtbaren Strich bzw. am Ende der Linie, wie nah der Drucker an den Rand druckt.
    """
    n, out_ = EDGE_SCALE_MM, EDGE_OVERSHOOT_MM
    tx, ly = round(pw * 0.72, 1), round(ph * 0.62, 1)  # abseits der Beschriftungen

    def tick(i):  # Strichlänge je mm
        return 3.0 if i % 5 == 0 else 1.6

    # oben / unten: Linie senkrecht zur Kante, Striche waagerecht
    for top in (True, False):
        y_edge = 0.0 if top else ph
        sgn = 1 if top else -1
        pg.line(tx, y_edge - sgn * out_, tx, y_edge + sgn * n, 0.15)
        for i in range(0, n + 1):
            y = y_edge + sgn * i
            pg.line(tx - tick(i), y, tx + tick(i), y, 0.1)
            if i and i % 5 == 0:
                pg.text(tx + 3.6, y + 1.0, str(i), 4.5, "#333333")
        pg.text(tx - 3.6, y_edge + sgn * (n - 1) + 1.0, "Rand (mm)", 4.5, "#555555", align="right")
    # links / rechts: Linie waagerecht, Striche senkrecht
    for left in (True, False):
        x_edge = 0.0 if left else pw
        sgn = 1 if left else -1
        pg.line(x_edge - sgn * out_, ly, x_edge + sgn * n, ly, 0.15)
        for i in range(0, n + 1):
            x = x_edge + sgn * i
            pg.line(x, ly - tick(i), x, ly + tick(i), 0.1)
            if i and i % 5 == 0:
                pg.text(x, ly + 5.6, str(i), 4.5, "#333333", align="center")
        pg.text(x_edge + sgn * n / 2, ly - 3.8, "Rand (mm)", 4.5, "#555555", align="center")


def build_calibration_pdf(out: Path, profile: dict | None, paper: str = "A4", borderless: bool = False) -> None:
    layout = normalize_layout({"paper": paper, "borderless": borderless})
    geo = geometry(layout)
    pw, ph = geo["page_w"], geo["page_h"]
    ref = calibration.ref_for(paper)
    small = pw < 180
    c = _new_canvas(out, geo, "Kalibrierseite")
    pg = Page(c, ph)
    _begin_page(c, geo, profile)

    lw = 0.15
    # Messlinien bis über die Blattkante hinaus: wo sie auf dem Ausdruck enden, beginnt der
    # nicht bedruckbare Rand des Druckers. Der Überstand sorgt dafür, dass sie
    # auch mit aktiver Kalibrier-Korrektur (Versatz/Maßstab) bis an die Kante reichen.
    out_ = EDGE_OVERSHOOT_MM
    pg.line(ref["A"], -out_, ref["A"], ph + out_, lw)
    pg.line(ref["B"], -out_, ref["B"], ph + out_, lw)
    pg.line(-out_, ref["C"], pw + out_, ref["C"], lw)
    pg.line(-out_, ref["D"], pw + out_, ref["D"], lw)
    _edge_scales(pg, pw, ph)
    ys = (45, ph / 2, ph - 45) if not small else (ref["C"] + 12, ref["D"] - 8)
    xs = (45, pw / 2, pw - 45) if not small else (pw / 2 - 10,)
    for name, x in (("A", ref["A"]), ("B", ref["B"])):
        for y in ys:
            pg.text(x + 1.2, y, name, 11, font="Helvetica-Bold")
            pg.text(x + 1.2, y + 3.5, f"Soll {x:.0f} mm", 6, "#555555")
    for name, y in (("C", ref["C"]), ("D", ref["D"])):
        for x in xs:
            pg.text(x, y - 1.5, name, 11, font="Helvetica-Bold")
            pg.text(x + 4.5, y - 1.5, f"Soll {y:.1f} mm".replace(".0 ", " "), 6, "#555555")

    cw, ch = config.DEFAULT_CARD_W_MM, config.DEFAULT_CARD_H_MM
    if not small:
        # Lineal-Skalen (100 mm) zum Prüfen des Maßstabs mit einem eigenen Lineal
        x0, y0 = 55.0, 40.0
        pg.line(x0, y0, x0 + 100, y0, 0.2)
        for i in range(0, 101):
            h = 4 if i % 10 == 0 else (2.5 if i % 5 == 0 else 1.5)
            pg.line(x0 + i, y0, x0 + i, y0 + h, 0.12)
            if i % 10 == 0:
                pg.text(x0 + i, y0 + 7, str(i), 5.5, align="center")
        pg.text(x0 + 50, y0 - 2, "Horizontal 100 mm", 7, "#333333", align="center")
        x1, y1 = 35.0, 80.0
        pg.line(x1, y1, x1, y1 + 100, 0.2)
        for i in range(0, 101):
            w = 4 if i % 10 == 0 else (2.5 if i % 5 == 0 else 1.5)
            pg.line(x1, y1 + i, x1 + w, y1 + i, 0.12)
            if i % 10 == 0:
                pg.text(x1 + 5.5, y1 + i + 1.2, str(i), 5.5)
        pg.text(x1 - 1, y1 - 2.5, "Vertikal 100 mm", 7, "#333333")
        rx, ry = 95.0, 78.0
    else:
        rx, ry = (pw - cw) / 2, (ref["C"] + ref["D"]) / 2 - ch / 2
    pg.rect(rx, ry, cw, ch, stroke="#000000", fill="#f0f0f0", width=0.15)
    pg.text(rx + cw / 2, ry + ch / 2 - 2, "Referenzkarte", 9, align="center", font="Helvetica-Bold")
    pg.text(rx + cw / 2, ry + ch / 2 + 3, f"{cw:.0f} × {ch:.0f} mm", 9, align="center")
    pg.text(rx + cw / 2, ry + ch / 2 + 8, "Echte Karte drauflegen", 7, "#555555", align="center")

    stamp = dt.datetime.now().strftime("%d.%m.%Y %H:%M")
    if profile:
        info = (f"Profil '{profile.get('name')}': X {profile.get('offset_x', 0):+.2f} mm, "
                f"Y {profile.get('offset_y', 0):+.2f} mm, {profile.get('scale_x', 1) * 100:.3f} % / "
                f"{profile.get('scale_y', 1) * 100:.3f} %")
    else:
        info = "Gedruckt OHNE Kalibrierung"
    paper_txt = config.PAPER_LABELS.get(paper, paper) + (" randlos" if borderless else "")
    if not small:
        ty = 194.0
        lines = [
            ("Kalibrierung – so geht's", 11, "Helvetica-Bold"),
            ("1. Diese Seite mit denselben Einstellungen wie die Kartenbögen gedruckt? (Papier, 100 %)", 8, "Helvetica"),
            ("2. Mit einem Stahllineal von der Papierkante bis zur MITTE der Linie messen:", 8, "Helvetica"),
            ("     A und B: von der LINKEN Kante,   C und D: von der OBEREN Kante", 8, "Helvetica"),
            ("3. Am besten jede Linie an zwei Stellen messen und den Mittelwert nehmen.", 8, "Helvetica"),
            ("4. Werte in der Web-Oberfläche unter 'Kalibrierung' eintragen und speichern.", 8, "Helvetica"),
            ("5. Danach die Probeschnitt-Seite drucken, schneiden und mit einer echten Karte vergleichen.", 8, "Helvetica"),
            ("Rand: Die Linien und die Skalen 'Rand (mm)' laufen bis zur Blattkante. Wo sie enden,", 8, "Helvetica"),
            ("     beginnt der nicht bedruckbare Rand – an der Skala direkt ablesbar (Striche = 1 mm).", 8, "Helvetica"),
        ]
        for txt, size, font in lines:
            pg.text(26, ty, txt, size, font=font, max_w=160)
            ty += size * 0.55 + 2
        pg.text(pw / 2, 268, info, 6.5, "#444444", align="center", max_w=160)
        pg.text(pw / 2, 271.5, f"{paper_txt} · MTG Print Studio · {stamp}", 6, "#777777", align="center")
    else:
        pg.text(pw / 2, ref["C"] + 6, f"Kalibrierung {paper_txt}", 8, font="Helvetica-Bold", align="center",
                max_w=ref["B"] - ref["A"] - 6)
        pg.text(pw / 2, ry - 3, "A/B von LINKER, C/D von OBERER Kante messen", 5.5, "#333333", align="center",
                max_w=ref["B"] - ref["A"] - 6)
        pg.text(pw / 2, ry + ch + 5, info, 4.8, "#444444", align="center", max_w=ref["B"] - ref["A"] - 4)
        pg.text(pw / 2, ry + ch + 8.5, stamp, 4.8, "#777777", align="center")
    _end_page(c)
    c.save()


# ---------------------------------------------------------------------------
# Probeschnitt-Seite
# ---------------------------------------------------------------------------
def build_cut_test_pdf(out: Path, layout_data: dict | None, profile: dict | None) -> None:
    layout = normalize_layout(layout_data)
    geo = geometry(layout)
    c = _new_canvas(out, geo, "Probeschnitt")
    pg = Page(c, geo["page_h"])
    _begin_page(c, geo, profile)
    colors = ["#9ecae1", "#fdae6b"]
    cw, ch = geo["slots"][0]["w"], geo["slots"][0]["h"]
    for s in geo["slots"]:
        col = colors[(s["row"] + s["col"]) % 2]
        b = s["bleed"]
        pg.rect(s["x"] - b["l"], s["y"] - b["t"], s["w"] + b["l"] + b["r"], s["h"] + b["t"] + b["b"], fill=col,
                radius=bleed_radius(s, b.values()))
    for s in geo["slots"]:
        x, y = s["x"], s["y"]
        # Innenrahmen 3 mm vom Rand: nach dem Schneiden müssen alle 4 Abstände gleich sein
        pg.rect(x + 3, y + 3, cw - 6, ch - 6, stroke="#333333", width=0.12)
        pg.line(x + cw / 2 - 4, y + ch / 2, x + cw / 2 + 4, y + ch / 2, 0.12, "#333333")
        pg.line(x + cw / 2, y + ch / 2 - 4, x + cw / 2, y + ch / 2 + 4, 0.12, "#333333")
        pg.text(x + cw / 2, y + 14, f"Slot {s['index'] + 1}", 10, "#222222", "Helvetica-Bold", "center")
        pg.text(x + cw / 2, y + 20, f"Soll: {cw:.1f} × {ch:.1f} mm", 7, "#222222", align="center")
        pg.text(x + cw / 2, y + ch - 14, "Innenrahmen überall 3 mm?", 6, "#333333", align="center", max_w=cw - 8)
        pg.text(x + cw / 2, y + ch - 10, "Fremde Farbe am Rand = Schnitt daneben", 6, "#333333", align="center",
                max_w=cw - 8)
    draw_cut_marks(pg, geo, layout)
    label = "Probeschnitt"
    if profile and profile.get("id") != "default":
        label += f" · Kalibrierung: {profile.get('name', '')}"
    draw_label(pg, geo, layout, label)
    _end_page(c)
    c.save()


# ---------------------------------------------------------------------------
# Farb-Testblatt (A6, Reiter Drucker)
# ---------------------------------------------------------------------------
# Ausschnitt der Karte in Originalgröße: senkrechte Mitte als Anteil der Kartenhöhe,
# waagerecht linksbündig ab x0 mm (Textfeld: Zeilenanfänge lesbar) oder mittig (None)
TEST_CROPS = {
    "text": {"label": "Textfeld", "cy": 0.72, "x0": 2.5},
    "art": {"label": "Artwork", "cy": 0.33, "x0": None},
    "center": {"label": "Mitte", "cy": 0.5, "x0": None},
}
# Keile: Name, RGB bei voller Deckung (0 = Tinte, 1 = Papier)
TEST_WEDGES = [("K", (0, 0, 0)), ("C", (0, 1, 1)), ("M", (1, 0, 1)), ("Y", (1, 1, 0)),
               ("R", (1, 0, 0)), ("G", (0, 1, 0)), ("B", (0, 0, 1))]
TEST_STEPS = 11  # 0, 10, … 100 %


def _crop_card(source, crop: str, w_mm: float, h_mm: float,
               card_w: float = config.DEFAULT_CARD_W_MM, card_h: float = config.DEFAULT_CARD_H_MM):
    """Ausschnitt w_mm × h_mm (Originalgröße) aus einem aufbereiteten Kartenbild."""
    im = source.image.convert("RGB")
    W, H = im.size
    sx, sy = W * (1 - 2 * source.fx) / card_w, H * (1 - 2 * source.fy) / card_h  # px pro mm
    spec = TEST_CROPS[crop]
    cy = card_h * spec["cy"]
    x0 = spec["x0"] if spec["x0"] is not None else card_w / 2 - w_mm / 2
    x0 = min(max(x0, 0.0), card_w - w_mm)
    y0 = min(max(cy - h_mm / 2, 0.0), card_h - h_mm)
    left, top = source.fx * W + x0 * sx, source.fy * H + y0 * sy
    return im.crop((round(left), round(top), round(left + w_mm * sx), round(top + h_mm * sy)))


def build_color_test_pdf(out: Path, title: str, info: list[str], grid: list[list[dict]],
                         row_param: str, col_param: str, source=None, crop: str = "text") -> None:
    """A6-Testblatt: Kopf, Keile ohne Anpassung, 3 × 3 Varianten (Zeilen A–C, Spalten 1–3).

    Alles bleibt innerhalb des bedruckbaren Bereichs (Inkjet mit Rand: unten 5 mm)."""
    pw, ph = config.TEST_PAPER_SIZES_MM["A6"]
    c = rl_canvas.Canvas(str(out), pagesize=(pw * PT, ph * PT))
    c.setTitle(title)
    c.setAuthor("MTG Print Studio")
    c.setCreator("MTG Print Studio")
    pg = Page(c, ph)
    ml, top, cw = 6.0, 6.0, pw - 12.0

    pg.text(ml, top + 2.6, title, 7, font="Helvetica-Bold", max_w=cw)
    for i, line in enumerate(info):
        pg.text(ml, top + 5.6 + i * 2.6, line, 4.6, "#333333", max_w=cw)

    # Keile ohne Anpassung: wo verschwinden helle Stufen, wo laufen dunkle zu?
    y0, lab_w, row_h = 19.0, 5.0, 2.6
    step_w = (cw - lab_w) / TEST_STEPS
    for i in range(TEST_STEPS):
        pg.text(ml + lab_w + (i + 0.5) * step_w, y0 - 0.6, f"{i * 10}", 3.6, "#444444", align="center")
    for r, (name, full) in enumerate(TEST_WEDGES):
        y = y0 + r * row_h
        pg.text(ml + 1.2, y + row_h - 0.7, name, 4.2, "#222222", font="Helvetica-Bold")
        for i in range(TEST_STEPS):
            t = i / (TEST_STEPS - 1)  # Deckung 0..1
            rgb = [1 - t * (1 - v) for v in full]
            pg.rect(ml + lab_w + i * step_w, y, step_w + 0.02, row_h + 0.02, fill=Color(*rgb))
    wedge_end = y0 + len(TEST_WEDGES) * row_h
    pg.rect(ml + lab_w, y0, cw - lab_w, wedge_end - y0, stroke="#9a9a9a", width=0.1)
    pg.text(ml, wedge_end + 2.2, "Keile ohne Anpassung (Deckung in %) – wo verschwinden helle Stufen, wo laufen dunkle zu?",
            3.7, "#444444", max_w=cw)

    # 3 × 3 Varianten
    gap, label_h = 2.0, 3.4
    m_top, m_bottom = wedge_end + 4.0, ph - 8.6   # unten 5 mm nicht bedruckbar + Fußzeile
    cell_w = (cw - 2 * gap) / 3
    pitch = (m_bottom - m_top) / 3
    img_h = pitch - label_h
    if source is not None:
        base_img = _crop_card(source, crop, cell_w, img_h)
    else:
        base_img = color.test_chart(round(cell_w / 25.4 * 300), round(img_h / 25.4 * 300))
    short = color.SHORT
    for ri, line in enumerate(grid):
        for ci, cell in enumerate(line):
            x = ml + ci * (cell_w + gap)
            y = m_top + ri * pitch
            img = color.apply(base_img, cell["values"])
            buf = io.BytesIO()
            img.save(buf, "PNG", compress_level=3)
            buf.seek(0)
            c.drawImage(ImageReader(buf), pg.X(x), pg.Y(y + img_h), cell_w * PT, img_h * PT)
            pg.text(x, y + img_h + 2.4, cell["code"], 5.2, font="Helvetica-Bold")
            pg.text(x + 4.2, y + img_h + 2.3,
                    f"{short[row_param]} {cell['row']:+d} · {short[col_param]} {cell['col']:+d}",
                    3.7, "#333333", max_w=cell_w - 4.4)
    pg.text(ml, ph - 6.2, "Beste Variante (z.B. B2) in der App unter Drucker → Farbanpassung → „Testergebnis übernehmen“.",
            3.6, "#555555", max_w=cw)
    c.showPage()
    c.save()
