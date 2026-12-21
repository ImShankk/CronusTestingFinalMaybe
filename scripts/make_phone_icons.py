"""Draws the phone app's home-screen icons (face/phone/icon-*.png): the
Chronos dial, in the face's colours. Run again if the look changes."""
import math
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "face" / "phone"
BG, RING, HAND, DOT = (4, 5, 7), (111, 195, 223), (228, 232, 238), (240, 167, 58)


def icon(size: int) -> Image.Image:
    s = size * 4                                   # draw big, shrink: smooth edges
    im = Image.new("RGB", (s, s), BG)
    d = ImageDraw.Draw(im)
    c, r = s / 2, s * 0.34
    w = max(2, int(s * 0.022))
    d.ellipse([c - r, c - r, c + r, c + r], outline=RING, width=w)
    for i in range(12):
        a = math.radians(i * 30)
        inner = r * (0.78 if i % 3 == 0 else 0.86)
        x0, y0 = c + inner * math.sin(a), c - inner * math.cos(a)
        x1, y1 = c + r * 0.94 * math.sin(a), c - r * 0.94 * math.cos(a)
        d.line([x0, y0, x1, y1], fill=RING, width=w if i % 3 == 0 else max(1, w // 2))
    for angle, length, width in ((300, 0.5, w * 1.4), (60, 0.72, w)):   # 10:10
        a = math.radians(angle)
        d.line([c, c, c + r * length * math.sin(a), c - r * length * math.cos(a)], fill=HAND, width=int(width))
    d.ellipse([c - w * 1.6, c - w * 1.6, c + w * 1.6, c + w * 1.6], fill=DOT)
    return im.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for n in (180, 192, 512):
        icon(n).save(OUT / f"icon-{n}.png", optimize=True)
        print("wrote", OUT / f"icon-{n}.png")
