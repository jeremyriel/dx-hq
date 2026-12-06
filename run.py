"""Start the DX-HQ server.
Usage: python run.py [--host 0.0.0.0] [--port 8765] [--no-browser] [--tab] [--demo] [--data DIR]

- --demo runs the synthetic demo station (UIC, Chicago; made-up logs, frozen space weather) from ./data-demo,
  generating it first if needed. Your own data is not touched. It uses its own port range (8785+).
- --data DIR uses another data folder (same as setting the DXHQ_DATA environment variable).

- DX-HQ opens in its own app window (Chrome/Edge "app mode": no tabs or address bar, its own taskbar entry),
  separate from any browser windows you already have open. Use --tab for a normal browser tab instead.
- If DX-HQ is already running on one of the ports, it just opens a window to it (no duplicate instances).
- If the preferred port is used by another program, the next free port is used.
- The window is opened only once the server actually answers (startup takes a few seconds).
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

PORT_RANGE = 20


def is_dxhq(port: int, demo: bool | None = None) -> bool:
    """True if a DX-HQ server already answers on this port (and, when `demo` is given, is / is not the demo)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            d = json.loads(r.read().decode())
            return d.get("app") == "DX-HQ" and (demo is None or bool(d.get("demo")) == demo)
    except Exception:  # noqa: BLE001
        return False


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host if host != "0.0.0.0" else "", port))
            return True
        except OSError:
            return False


def find_app_browser() -> str | None:
    """Chromium-family browser that supports --app windows (Chrome preferred, then Edge, Chromium, Brave)."""
    cands: list[str] = []
    if sys.platform == "win32":
        roots = [os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        for rel in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe",
                    r"Chromium\Application\chrome.exe", r"BraveSoftware\Brave-Browser\Application\brave.exe"):
            cands += [str(Path(r) / rel) for r in roots if r]
    elif sys.platform == "darwin":
        for app in ("Google Chrome", "Microsoft Edge", "Chromium", "Brave Browser"):
            cands.append(f"/Applications/{app}.app/Contents/MacOS/{app}")
            cands.append(str(Path.home() / f"Applications/{app}.app/Contents/MacOS/{app}"))
    else:
        cands += [shutil.which(n) or "" for n in ("google-chrome", "google-chrome-stable", "microsoft-edge",
                                                   "chromium", "chromium-browser", "brave-browser")]
    return next((c for c in cands if c and Path(c).exists()), None)


def work_area() -> tuple[int, int, int, int]:
    """(left, top, width, height) of the usable screen area (excludes the taskbar where possible)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            r = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)   # SPI_GETWORKAREA
            if r.right > r.left:
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:  # noqa: BLE001
            pass
    try:
        import tkinter
        t = tkinter.Tk(); t.withdraw()
        w, h = t.winfo_screenwidth(), t.winfo_screenheight()
        t.destroy()
        return 0, 0, w, h
    except Exception:  # noqa: BLE001
        return 0, 0, 1600, 1000


def app_profile_dir() -> Path:
    """A browser profile used only for the DX-HQ window, so it is a separate, independent app window (own
    taskbar/dock entry and icon) that never opens as a tab in your everyday browser, whatever your default is."""
    data = Path(os.environ.get("DXHQ_DATA") or (Path(__file__).resolve().parent / "data"))
    p = data / ".app-window"
    p.mkdir(parents=True, exist_ok=True)
    return p


def open_ui(url: str, tab: bool = False) -> None:
    """Open DX-HQ in a standalone app window at 90% of the screen, centred (falls back to the default browser)."""
    exe = None if tab else find_app_browser()
    if exe:
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) if sys.platform == "win32" else 0
            L, T, W, H = work_area()
            w, h = int(W * 0.9), int(H * 0.9)
            x, y = L + (W - w) // 2, T + (H - h) // 2
            subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={app_profile_dir()}", "--no-first-run",
                              "--no-default-browser-check", "--disable-features=Translate",
                              f"--window-size={w},{h}", f"--window-position={x},{y}"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
            print(f"Opened DX-HQ in its own window ({Path(exe).stem}).", flush=True)
            return
        except OSError as e:
            print(f"Could not open an app window ({e}); using the default browser.", flush=True)
    print("No Chrome / Edge / Brave / Chromium found: opening a normal browser tab instead. Install one of them "
          "(free) for DX-HQ's own window.", flush=True)
    webbrowser.open(url)


def open_when_ready(url: str, port: int, tab: bool, timeout: float = 90.0) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not port_free("127.0.0.1", port) and is_dxhq(port):
            print(f"DX-HQ is ready -> {url}", flush=True)
            open_ui(url, tab)
            return
        time.sleep(0.5)
    print(f"DX-HQ did not respond within {timeout:.0f} s - check the messages above, then open {url} manually.", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="DX-HQ")
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to listen from phones/other PCs on your LAN")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="don't open any window")
    ap.add_argument("--tab", action="store_true", help="open in a normal browser tab instead of an app window")
    ap.add_argument("--demo", action="store_true", help="run the synthetic demo station (data-demo/), not your own data")
    ap.add_argument("--data", default=None, help="data folder to use (default: ./data)")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent
    if args.demo:
        demo_dir = root / "data-demo"
        if not (demo_dir / "dxhq.db").exists():
            print("Building the demo station (UIC, Chicago - synthetic data) ...", flush=True)
            subprocess.run([sys.executable, str(root / "tools" / "make_demo.py"), "--out", str(demo_dir)], check=True)
        os.environ["DXHQ_DATA"] = str(demo_dir)
        if args.port == 8765:
            args.port = 8785
    elif args.data:
        os.environ["DXHQ_DATA"] = str(Path(args.data).expanduser().resolve())

    # already running? -> just open it. Only probe ports that are in use: on Windows a connect to a
    # closed port takes ~1.5 s to fail, while the bind test is instant.
    for p in range(args.port, args.port + PORT_RANGE):
        if not port_free(args.host, p) and is_dxhq(p, args.demo):
            url = f"http://localhost:{p}"
            print(f"DX-HQ is already running at {url} - opening it (close the server window to stop it).", flush=True)
            if not args.no_browser:
                open_ui(url, args.tab)
            return

    port = next((p for p in range(args.port, args.port + PORT_RANGE) if port_free(args.host, p)), None)
    if port is None:
        raise SystemExit(f"No free port between {args.port} and {args.port + PORT_RANGE - 1}.")
    if port != args.port:
        print(f"Note: port {args.port} is used by another program on this PC, so DX-HQ will use port {port}.")
    url = f"http://localhost:{port}"
    print(f"Starting DX-HQ at {url} ... (its window opens automatically when it's ready)", flush=True)
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(url, port, args.tab), daemon=True).start()
    uvicorn.run("dxhq.app:app", host=args.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
