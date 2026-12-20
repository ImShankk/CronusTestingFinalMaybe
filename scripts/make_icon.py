"""Draw Chronos's icon (a small astrolabe: gold rings and clock hands on night
blue) and write face/chronos.ico. Pure numpy + zlib, no image library.

    python scripts/make_icon.py
"""
import struct
import zlib
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent.parent / "face" / "chronos.ico"
SIZES = (16, 24, 32, 48, 64, 128, 256)
GOLD = np.array([216, 180, 90]) / 255
CORE = np.array([255, 236, 190]) / 255
NIGHT = np.array([11, 16, 32]) / 255


def render(n: int, ss: int = 4) -> np.ndarray:
    m = n * ss
    y, x = (np.mgrid[0:m, 0:m] + 0.5) / m * 2 - 1           # -1..1
    r = np.hypot(x, y)
    ang = np.arctan2(x, -y)                                  # 0 at 12 o'clock, clockwise
    rgb = np.zeros((m, m, 3))
    a = np.zeros((m, m))
    disc = r <= 0.98
    rgb[disc] = NIGHT
    a[disc] = 1.0
    line = 0.045 if n <= 32 else 0.03

    def paint(mask, col, alpha=1.0):
        rgb[mask] = rgb[mask] * (1 - alpha) + col * alpha
        a[mask] = 1.0

    paint(np.abs(r - 0.86) < line, GOLD)                      # outer ring
    if n >= 24:
        paint(np.abs(r - 0.62) < line * 0.8, GOLD, 0.75)      # inner ring
    if n >= 32:                                               # hour ticks
        for k in range(12):
            t = k / 12 * 2 * np.pi
            d = np.abs(np.angle(np.exp(1j * (ang - t))))
            paint((d * r < line * 0.8) & (r > 0.72) & (r < 0.86), GOLD)

    def hand(theta, length, width):
        ux, uy = np.sin(theta), -np.cos(theta)
        along = x * ux + y * uy
        across = np.abs(-x * uy + y * ux)
        paint((along > -0.05) & (along < length) & (across < width * (1 - along / length * 0.6)), GOLD)

    hand(np.radians(300), 0.42, line * 1.6)                   # ten past... ten
    hand(np.radians(60), 0.66, line * 1.1)
    paint(r < 0.16, CORE)                                     # the core
    rgba = np.dstack([rgb, a]).reshape(n, ss, n, ss, 4).mean(axis=(1, 3))
    return (np.clip(rgba, 0, 1) * 255).round().astype(np.uint8)


def png(rgba: np.ndarray) -> bytes:
    h, w, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[i].tobytes() for i in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    images = [png(render(n)) for n in SIZES]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, blob = b"", b""
    for n, img in zip(SIZES, images):
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(img), offset + len(blob))
        blob += img
    OUT.write_bytes(header + entries + blob)
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
