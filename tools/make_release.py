"""Build the release zip that users download:  python tools/make_release.py  ->  dist/DX-HQ-<version>.zip

Uses `git archive` of the current commit, so only tracked files ship (no data/, .venv, data-demo/ or caches) and
the launchers keep their executable bit for macOS/Linux. The archive unpacks into a DX-HQ-<version>/ folder.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> None:
    from dxhq import __version__
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if dirty:
        print("warning: uncommitted changes are NOT included (git archive uses the last commit):\n" + dirty)
    out = ROOT / "dist" / f"DX-HQ-{__version__}.zip"
    out.parent.mkdir(exist_ok=True)
    subprocess.run(["git", "archive", "--format=zip", f"--prefix=DX-HQ-{__version__}/", "-o", str(out), "HEAD"], cwd=ROOT, check=True)
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
