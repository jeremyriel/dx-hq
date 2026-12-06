"""DX-HQ bootstrapper.

Run by the one-click launchers (start_dxhq.bat / .command / .sh).
- creates ./.venv if missing
- installs/updates requirements whenever requirements*.txt change (hash check)
- adds Apple-Silicon (MLX) or NVIDIA (CUDA) extras automatically when that hardware is present
- downloads offline map/JS assets on first run
- starts the server and opens the browser
"""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
STAMP = VENV / ".requirements.sha256"


def venv_python() -> Path:
    if os.name == "nt":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def banner(msg: str) -> None:
    print(f"\033[92m[DX-HQ]\033[0m {msg}", flush=True)


def requirement_files() -> list[Path]:
    files = [ROOT / "requirements.txt"]
    if sys.platform == "darwin" and platform.machine() == "arm64":
        files.append(ROOT / "requirements-mlx.txt")
    elif shutil.which("nvidia-smi") or (ROOT / "data" / ".want_cuda").exists():
        files.append(ROOT / "requirements-cuda.txt")
    return [f for f in files if f.exists()]


def req_hash(files: list[Path]) -> str:
    h = hashlib.sha256()
    for f in files:
        h.update(f.name.encode())
        h.update(f.read_bytes())
    h.update(sys.version.encode())
    return h.hexdigest()


def main() -> int:
    if sys.version_info < (3, 10):
        print("DX-HQ needs Python 3.10 or newer. Download from https://www.python.org/downloads/")
        return 1

    if not venv_python().exists():
        banner("Creating virtual environment (.venv)...")
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV)])

    py = str(venv_python())
    files = requirement_files()
    digest = req_hash(files)
    if not STAMP.exists() or STAMP.read_text().strip() != digest:
        banner("Installing / updating dependencies: " + ", ".join(f.name for f in files))
        subprocess.check_call([py, "-m", "pip", "install", "--upgrade", "pip", "-q"])
        for f in files:
            subprocess.check_call([py, "-m", "pip", "install", "-r", str(f)])
        STAMP.write_text(digest)
    else:
        banner("Dependencies up to date.")

    # Offline assets (D3, map borders, cities) - only downloads what is missing
    subprocess.call([py, str(ROOT / "tools" / "fetch_assets.py")])

    banner("Launching DX-HQ ... (Ctrl+C to stop)")
    return subprocess.call([py, str(ROOT / "run.py"), *sys.argv[1:]])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as e:
        print(f"\nSetup failed: {e}\nCheck your internet connection and try again.")
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(0)
