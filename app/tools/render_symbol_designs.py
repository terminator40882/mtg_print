"""Vorschau + Prüfung für Symbol-Designs (symbol_designs/style_*.py).

    python tools/render_symbol_designs.py mtgprint/symbol_designs/style_xyz.py out.png

Zeigt je Design: groß, in Druckgröße bei 600 / 300 / 150 DPI (pixelgenau vergrößert) und
eingesetzt im Kartenausschnitt unten rechts. Gibt Prüfergebnisse aus (FEHLER = muss behoben werden).
"""
from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from mtgprint import imaging, symbols  # noqa: E402


def load(path: str) -> dict:
    spec = importlib.util.spec_from_file_location("design_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.DESIGNS


def main(src: str, out: str) -> int:
    designs = load(src)
    font = symbols._font(20)
    card = symbols.demo_card()
    errors = 0
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        cp = Path(tmp) / "c.png"
        card.save(cp)
        for did, d in designs.items():
            shape = f"_test_{did}"
            symbols.SHAPES[shape] = {"view": tuple(d["view"]), "ops": d["ops"]}
            symbols.render_mask.cache_clear()
            h_mm = float(d.get("height_mm", 2.4))
            vw, vh = d["view"]
            msgs = []
            if not 0.6 <= vw / vh <= 2.2:
                msgs.append(f"FEHLER Seitenverhältnis {vw / vh:.2f} (erlaubt 0,6–2,2)")
            if not 2.0 <= h_mm <= 3.0:
                msgs.append(f"FEHLER height_mm {h_mm} (erlaubt 2,0–3,0)")
            m = np.asarray(symbols.render_mask(shape, 28))
            cov = (m > 128).mean()
            if not 0.2 <= cov <= 0.75:
                msgs.append(f"FEHLER Weißanteil {cov:.2f} bei 28 px (erlaubt 0,2–0,75)")
            big_m = np.asarray(symbols.render_mask(shape, 200)) > 100
            ys_, xs_ = np.nonzero(big_m)
            if len(xs_) and ((xs_.max() - xs_.min() + 1) / big_m.shape[1] < 0.9 and (ys_.max() - ys_.min() + 1) / big_m.shape[0] < 0.9):
                msgs.append("WARNUNG Form füllt den view-Rahmen nicht aus (Rand ungenutzt)")
            prof = {"shape": shape, "height_mm": h_mm, "gray": 235, "align": "right"}
            res = imaging.prepare(cp, {"bleed_mode": "mpc"}, symbol=prof)
            if not res.symbol:
                msgs.append("FEHLER passt nicht in den Rand der Beispielkarte")
            else:
                got = (res.symbol[3] - res.symbol[1]) * res.image.height / (2100 / 88)
                if got < h_mm * 0.95:
                    msgs.append(f"WARNUNG im Rand auf {got:.2f} mm verkleinert (zu breit?)")
            errors += sum(x.startswith("FEHLER") for x in msgs)
            print(f"{did}: {d.get('name')} – " + ("; ".join(msgs) if msgs else "ok"))

            tiles = []
            big = Image.open(io.BytesIO(symbols.preview_png_shape(shape, 200, 235)))
            tiles.append(big)
            for dpi in (600, 300, 150):
                px = max(4, round(h_mm / 25.4 * dpi))
                sm = Image.open(io.BytesIO(symbols.preview_png_shape(shape, px, 235, pad=2)))
                f = 200 / px
                tiles.append(sm.resize((max(1, round(sm.width * f)), max(1, round(sm.height * f))), Image.Resampling.NEAREST))
            W, H = card.size
            crop = res.image.crop((round(W * 0.55), round(H * 0.88), W, round(H * 0.985)))
            crop = crop.resize((360, round(crop.height * 360 / crop.width)), Image.Resampling.LANCZOS)
            tiles.append(crop)
            rows.append((f"{did}: {d.get('name')}  ({h_mm} mm)", msgs, tiles))
            del symbols.SHAPES[shape]

    lab = 30
    width = max(sum(t.width + 12 for t in tiles) for _, _, tiles in rows) + 12
    height = sum(max(t.height for t in tiles) + lab + 12 for _, _, tiles in rows) + 12
    sheet = Image.new("RGB", (width, height), (70, 70, 70))
    dr = ImageDraw.Draw(sheet)
    y = 12
    for title, msgs, tiles in rows:
        dr.text((12, y + 4), title + ("   " + " | ".join(msgs) if msgs else ""), fill=(255, 255, 255), font=font)
        x = 12
        for t in tiles:
            sheet.paste(t, (x, y + lab))
            x += t.width + 12
        y += max(t.height for t in tiles) + lab + 12
    sheet.save(out)
    print(f"Bild: {out}  (Spalten: groß | 600 DPI | 300 DPI | 150 DPI | auf der Karte)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
