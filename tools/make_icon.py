"""Draw the DX-HQ app icon (the radar mark from the brand: rings, sweep wedge, beam, cyan + magenta contacts)
and write web/dxhq-256.png (page / app-window icon) and dxhq.ico (Windows shortcut, multi-size PNG entries).

    python tools/make_icon.py

numpy only (no Pillow). Colours = the CLASSIC theme (#39ff8f green, #2de2ff cyan, #ff4fd8 magenta).
"""
import struct
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
GRN = np.array([0x39, 0xFF, 0x8F], float)
CYAN = np.array([0x2D, 0xE2, 0xFF], float)
MAG = np.array([0xFF, 0x4F, 0xD8], float)
BG = np.array([0x03, 0x07, 0x0B], float)
BG2 = np.array([0x07, 0x1C, 0x22], float)


def render(n: int) -> np.ndarray:
    ss = 4
    N = n * ss
    y, x = (np.mgrid[0:N, 0:N] + 0.5) / N * 64.0           # the brand mark's 64-unit design space
    rgb = np.zeros((N, N, 3))
    a = np.zeros((N, N))
    rc = 13.0                                               # rounded-square plate with a soft radial glow
    qx = np.clip(np.abs(x - 32) - (32 - rc), 0, None)
    qy = np.clip(np.abs(y - 32) - (32 - rc), 0, None)
    plate = np.hypot(qx, qy) <= rc
    d = np.hypot(x - 32, y - 32)
    t = np.clip(d / 32, 0, 1)[..., None]
    rgb[:] = BG2 * (1 - t) + BG * t
    a[plate] = 1.0
    small = n < 32
    k = 1.0 if n >= 48 else 1.5 if n >= 32 else 2.1          # thicker strokes at small sizes

    def paint(mask, col, alpha=1.0):
        m = (mask & plate).astype(float)[..., None] * alpha
        rgb[:] = rgb * (1 - m) + col * m

    ang = np.degrees(np.arctan2(-(y - 32), x - 32)) % 360   # 0 = east, counter-clockwise
    beam = np.degrees(np.arctan2(14, 24.2))                 # line to (56.2, 18)
    wedge = (d <= 28) & (ang >= beam) & (ang <= 90)         # wedge from 12 o'clock back to the beam
    fade = np.clip((90 - ang) / (90 - beam), 0, 1)
    m = (wedge & plate).astype(float) * (0.18 + 0.32 * fade)
    rgb[:] = rgb * (1 - m[..., None]) + GRN * m[..., None]
    paint(np.abs(d - 28) <= 1.25 * k, GRN)                  # outer ring
    if not small:
        paint(np.abs(d - 18) <= 0.6 * k, GRN, 0.55)
        paint(np.abs(d - 8) <= 0.6 * k, GRN, 0.4)
    px, py = x - 32, y - 32                                 # beam
    vx, vy = 24.2, -14.0
    tt = np.clip((px * vx + py * vy) / (vx * vx + vy * vy), 0, 1)
    paint(np.hypot(px - tt * vx, py - tt * vy) <= 1.25 * k, GRN)
    paint(d <= 2.6 * k, GRN)
    paint(np.hypot(x - 44, y - 40) <= 3.0 * (1.3 if small else 1), CYAN)
    paint(np.hypot(x - 20, y - 22) <= 2.0 * (1.4 if small else 1), MAG)
    img = np.concatenate([rgb, a[..., None] * 255], axis=2)
    img = img.reshape(n, ss, n, ss, 4).mean(axis=(1, 3))
    return np.clip(img, 0, 255).astype(np.uint8)


def png(img: np.ndarray) -> bytes:
    h, w, _ = img.shape
    raw = b"".join(b"\x00" + img[r].tobytes() for r in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main() -> None:
    sizes = [16, 24, 32, 48, 64, 128, 256]
    pngs = [png(render(s)) for s in sizes]
    head = struct.pack("<HHH", 0, 1, len(sizes))
    off = 6 + 16 * len(sizes)
    dirs = b""
    for s, p in zip(sizes, pngs):
        dirs += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(p), off)
        off += len(p)
    (ROOT / "dxhq.ico").write_bytes(head + dirs + b"".join(pngs))
    (ROOT / "web" / "dxhq-256.png").write_bytes(pngs[-1])
    (ROOT / "web" / "dxhq-512.png").write_bytes(png(render(512)))
    print("wrote dxhq.ico, web/dxhq-256.png, web/dxhq-512.png")


if __name__ == "__main__":
    main()
