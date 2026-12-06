"""Render the README banner (docs/branding/banner.html -> docs/img/banner.png) with headless Chrome at 2x.

    python tools/make_banner.py

Transparent outside the rounded corners, so it sits cleanly on GitHub's light and dark themes.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> None:
    from screenshots import find_chrome
    src = (ROOT / "docs" / "branding" / "banner.html").resolve()
    out = ROOT / "docs" / "img" / "banner.png"
    with tempfile.TemporaryDirectory(prefix="dxhq-banner-") as prof:
        subprocess.run([find_chrome(), "--headless=new", "--hide-scrollbars", "--force-device-scale-factor=2",
                        "--default-background-color=00000000", f"--user-data-dir={prof}", "--window-size=1200,300",
                        "--virtual-time-budget=3000", f"--screenshot={out}", src.as_uri()],
                       check=True, capture_output=True)
    print(f"wrote {out} ({out.stat().st_size / 1e3:.0f} kB)")


if __name__ == "__main__":
    main()
