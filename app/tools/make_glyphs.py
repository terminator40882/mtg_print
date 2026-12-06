"""Glyphen-Vorlagen für die Sammlerinfos unten links (mtgprint/glyphs.npz) erzeugen.

    python tools/make_glyphs.py

Rendert Ziffern, "/" und Buchstaben aus freien Schriften (Pillow-Standardschrift, DejaVu,
Liberation, Carlito, FreeFont; unter Debian: fonts-dejavu-core, fonts-liberation, fonts-crosextra-carlito,
fonts-freefont-ttf) und legt sie normiert auf 12×16 px ab. Dazu kommt das Pinsel-Symbol „✑“ vor dem
Künstlernamen, ausgeschnitten aus einer echten Karte (keine freie Schrift zeichnet es gleich).
Die App braucht zur Laufzeit nur die .npz, keine Schriftdateien.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

GW, GH = 12, 16
DIGITS = "0123456789/"
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz&'-"
FONT_DIR = Path("/usr/share/fonts/truetype")
FONTS = [None,  # Pillow-Standardschrift
         "dejavu/DejaVuSans.ttf", "dejavu/DejaVuSans-Bold.ttf",
         "liberation/LiberationSans-Regular.ttf", "liberation/LiberationSans-Bold.ttf",
         "crosextra/Carlito-Regular.ttf", "crosextra/Carlito-Bold.ttf",
         "freefont/FreeSans.ttf", "freefont/FreeSansBold.ttf",
         "liberation/LiberationSerif-Regular.ttf", "liberation/LiberationSerif-Bold.ttf"]
SIZE = 40
# Pinsel „✑“ (14×22 px, Helligkeit 0–255) aus der zweiten Sammlerzeile einer MPC-Fill-Karte
BRUSH = bytes.fromhex(
    "0000000000000000558b8d661b000000000000000000b9e94700000050ffda7c7cb9fff36b00000000000000"
    "dbffff8a002cff79000000000068f3e2490000000000dbffffff7ce0c400000000000000008bf69908000000"
    "dbffffffffff2a00000000000000000035c4c5360000dbffffffffff245a5727000000000000000086ca5f00"
    "dbffffffffffffffffffda831100000000000055da8fdbffffffffffffffffffffffffbb5a29244486dfffca"
    "dbffffffffffffffffffffffffffffffffffffffc50cdbffffffffffffffffffffffffffffffffffff900000"
    "dbffffffe4ffffffffffffffffffffffffff42000000dbffffff0077ffffffffffffffffffffbb0000000000"
    "c5ffe4140000b8ffffffffffffffe94e000000000000414900000000006ed6f8fae4ac530000000000000000")
OUT = Path(__file__).resolve().parents[1] / "mtgprint" / "glyphs.npz"


def shrink(a: np.ndarray) -> np.ndarray:
    """Glyphe (0..1) auf das Vorlagenraster bringen – genau wie imaging._glyph_vec."""
    im = Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8))
    return np.asarray(im.resize((GW, GH), Image.Resampling.BOX))


def render(font, ch: str) -> np.ndarray | None:
    im = Image.new("L", (SIZE * 3, SIZE * 3))
    ImageDraw.Draw(im).text((SIZE, SIZE // 2), ch, font=font, fill=255)
    a = np.asarray(im, np.float32) / 255
    ys, xs = np.nonzero(a > 0.5)
    if not len(ys):
        return None
    return a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def main() -> None:
    chars, imgs, aspect = [], [], []
    for fp in FONTS:
        font = ImageFont.load_default(size=SIZE) if fp is None else ImageFont.truetype(str(FONT_DIR / fp), SIZE)
        for ch in DIGITS + LETTERS:
            a = render(font, ch)
            if a is None:
                continue
            chars.append(ch)
            imgs.append(shrink(a))
            aspect.append(a.shape[1] / a.shape[0])
    brush = np.frombuffer(BRUSH, np.uint8).reshape(14, 22)
    np.savez_compressed(OUT, chars=np.array("".join(chars)), imgs=np.array(imgs, np.uint8),
                        aspect=np.array(aspect, np.float32), digits=np.array(DIGITS),
                        brush=shrink(brush / 255), brush_aspect=np.float32(22 / 14))
    print(f"{len(chars)} Vorlagen -> {OUT} ({OUT.stat().st_size} Bytes)")


if __name__ == "__main__":
    main()
