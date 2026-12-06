"""Render the social-media sharing cards from docs/branding/social.html into docs/social/.

    python tools/make_social.py

| file | size | for |
|---|---|---|
| dxhq-og-1200x630.png | 1200x630 | Open Graph / X (Twitter) large card, Facebook, LinkedIn, Discord, Slack, Reddit |
| dxhq-github-1280x640.png | 1280x640 | GitHub repository "Social preview" (Settings -> General) |
| dxhq-square-1080x1080.png | 1080x1080 | Instagram / Mastodon / Facebook feed posts |
| dxhq-story-1080x1920.png | 1080x1920 | Instagram & Facebook stories, TikTok / Shorts covers |

Uses the screenshots in docs/img (regenerate those first with tools/screenshots.py if the UI changed).
"""
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

CARDS = [("og", 1200, 630, "dxhq-og-1200x630.png"), ("github", 1280, 640, "dxhq-github-1280x640.png"),
         ("square", 1080, 1080, "dxhq-square-1080x1080.png"), ("story", 1080, 1920, "dxhq-story-1080x1920.png")]


META = {
    "Title": "DX-HQ: DX Headquarters for shortwave & AM radio",
    "Description": ("Free, open-source listening headquarters for shortwave and medium-wave (AM) radio: live audio "
                    "cleanup, station identification, logging with full conditions, great-circle map, space weather, "
                    "a coach for your own radio's controls, optional local AI. Windows, macOS, Linux."),
    "Author": "Jeremy Riel",
    "Copyright": "MIT License (c) 2026 Jeremy Riel",
    "Source": "https://github.com/jeremyriel/dx-hq",
    "Keywords": "shortwave, SWL, DX, DXing, medium wave, AM radio, mediumwave DX, radio logging, propagation, "
                "space weather, SDR, open source",
    "Software": "DX-HQ tools/make_social.py",
}


def tag_png(path: Path, meta: dict) -> None:
    """Insert iTXt text chunks (UTF-8 title/description/author/URL/keywords) right after IHDR."""
    data = path.read_bytes()
    ihdr_end = 8 + 8 + struct.unpack(">I", data[8:12])[0] + 4
    chunks = b""
    for k, v in meta.items():
        body = k.encode("latin-1") + bytes(1) + bytes(2) + bytes(1) + bytes(1) + v.encode("utf-8")   # keyword NUL, uncompressed, empty lang, empty translated keyword
        chunks += struct.pack(">I", len(body)) + b"iTXt" + body + struct.pack(">I", zlib.crc32(b"iTXt" + body) & 0xFFFFFFFF)
    path.write_bytes(data[:ihdr_end] + chunks + data[ihdr_end:])


def main() -> None:
    from screenshots import find_chrome
    src = (ROOT / "docs" / "branding" / "social.html").resolve().as_uri()
    out_dir = ROOT / "docs" / "social"
    out_dir.mkdir(parents=True, exist_ok=True)
    for card, w, h, name in CARDS:
        out = out_dir / name
        with tempfile.TemporaryDirectory(prefix="dxhq-social-") as prof:
            subprocess.run([find_chrome(), "--headless=new", "--hide-scrollbars", "--force-device-scale-factor=1",
                            f"--user-data-dir={prof}", f"--window-size={w},{h}", "--allow-file-access-from-files",
                            "--virtual-time-budget=4000", f"--screenshot={out}", f"{src}?card={card}"],
                           check=True, capture_output=True)
        tag_png(out, {**META, "Title": f"{META['Title']} ({w}x{h})"})
        print(f"wrote {out.relative_to(ROOT)} ({out.stat().st_size / 1e3:.0f} kB)")


if __name__ == "__main__":
    main()
