"""Build the release zip that users download:  python tools/make_release.py  ->  dist/DX-HQ-<version>.zip

Uses `git archive` of the local `public` branch (what tools/publish_public.py pushed to the public repo), so
private dev files (savestate.md, private/, ...) and untracked data never ship, and the launchers keep their
executable bit for macOS/Linux. The archive unpacks into a DX-HQ-<version>/ folder. Publish first.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> None:
    from dxhq import __version__
    if subprocess.run(["git", "rev-parse", "--verify", "-q", "refs/heads/public"], cwd=ROOT, capture_output=True).returncode:
        sys.exit("no local 'public' branch: run tools/publish_public.py first")
    out = ROOT / "dist" / f"DX-HQ-{__version__}.zip"
    out.parent.mkdir(exist_ok=True)
    subprocess.run(["git", "archive", "--format=zip", f"--prefix=DX-HQ-{__version__}/", "-o", str(out), "public"], cwd=ROOT, check=True)
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
