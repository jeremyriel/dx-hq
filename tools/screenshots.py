"""Regenerate the documentation screenshots and animated GIFs from the DEMO station.

    python tools/screenshots.py                 # everything (starts the demo server itself)
    python tools/screenshots.py --only map      # shots whose name contains "map"
    python tools/screenshots.py --url http://127.0.0.1:8791 --no-server

Drives headless Chrome over the DevTools protocol (--mute-audio: nothing is ever played), writes PNGs and
GIFs into docs/img/. Needs Chrome/Edge and the `websockets` package (installed with uvicorn).
The GIF encoder is built in (numpy only): adaptive 256-colour palette, frame differencing, LZW.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "img"
W, H = 1600, 1000


# =========================================================================================== GIF encoder
def _median_cut(px: np.ndarray, n: int = 255) -> np.ndarray:
    boxes = [px]
    while len(boxes) < n:
        i = max(range(len(boxes)), key=lambda k: (np.ptp(boxes[k], axis=0).max() * len(boxes[k]) ** .5) if len(boxes[k]) > 1 else -1)
        b = boxes[i]
        if len(b) < 2:
            break
        ch = int(np.argmax(np.ptp(b, axis=0)))
        b = b[b[:, ch].argsort()]
        h = len(b) // 2
        boxes[i:i + 1] = [b[:h], b[h:]]
    return np.array([bb.mean(axis=0) for bb in boxes]).clip(0, 255).astype(np.uint8)


def _lzw(idx: np.ndarray, min_code: int = 8) -> bytes:
    clear, eoi = 1 << min_code, (1 << min_code) + 1
    table = {bytes([i]): i for i in range(clear)}
    nxt, size = eoi + 1, min_code + 1
    out, bitbuf, nbits = bytearray(), 0, 0

    def emit(code):
        nonlocal bitbuf, nbits
        bitbuf |= code << nbits
        nbits += size
        while nbits >= 8:
            out.append(bitbuf & 255)
            bitbuf >>= 8
            nbits -= 8
    emit(clear)
    data = idx.tobytes()
    w = data[:1]
    for c in data[1:]:
        wc = w + bytes([c])
        if wc in table:
            w = wc
            continue
        emit(table[w])
        if nxt < 4096:
            table[wc] = nxt
            nxt += 1
            if nxt > (1 << size) and size < 12:
                size += 1
        else:
            emit(clear)
            table = {bytes([i]): i for i in range(clear)}
            nxt, size = eoi + 1, min_code + 1
        w = bytes([c])
    emit(table[w])
    emit(eoi)
    if nbits:
        out.append(bitbuf & 255)
    blocks = bytearray()
    for i in range(0, len(out), 255):
        chunk = out[i:i + 255]
        blocks += bytes([len(chunk)]) + chunk
    return bytes(blocks) + b"\x00"


def write_gif(frames: list[np.ndarray], path: Path, delay_cs: int = 25) -> None:
    """frames: list of HxWx3 uint8. Global palette (index 255 = transparent for unchanged pixels)."""
    h, w, _ = frames[0].shape
    sample = np.concatenate([f.reshape(-1, 3)[::97] for f in frames])
    pal = _median_cut(sample.astype(np.int16), 255)
    # nearest-palette lookup table on a 5-bit/channel grid
    g = np.stack(np.meshgrid(*[np.arange(32) * 8 + 4] * 3, indexing="ij"), -1).reshape(-1, 3).astype(np.int32)
    lut = np.empty(len(g), np.uint8)
    for i in range(0, len(g), 4096):
        d = ((g[i:i + 4096, None, :] - pal[None, :, :].astype(np.int32)) ** 2).sum(-1)
        lut[i:i + 4096] = d.argmin(1)
    def quant(f):
        q = (f >> 3).astype(np.int32)
        return lut[(q[..., 0] << 10) | (q[..., 1] << 5) | q[..., 2]]
    pal_full = np.vstack([pal, np.zeros((256 - len(pal), 3), np.uint8)])
    gif = bytearray(b"GIF89a" + struct.pack("<HHBBB", w, h, 0xF7, 0, 0) + pal_full.tobytes())
    gif += b"\x21\xFF\x0BNETSCAPE2.0\x03\x01\x00\x00\x00"      # loop forever
    prev = None
    for f in frames:
        idx = quant(f)
        if prev is None:
            x0, y0, x1, y1, sub, trans = 0, 0, w, h, idx, False
        else:
            diff = idx != prev
            if not diff.any():
                diff[0, 0] = True
            ys, xs = np.where(diff)
            y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
            sub = idx[y0:y1, x0:x1].copy()
            sub[~diff[y0:y1, x0:x1]] = 255
            trans = True
        gif += b"\x21\xF9\x04" + bytes([0x05 if trans else 0x04]) + struct.pack("<H", delay_cs) + bytes([255]) + b"\x00"
        gif += b"\x2C" + struct.pack("<HHHHB", int(x0), int(y0), int(x1 - x0), int(y1 - y0), 0)
        gif += b"\x08" + _lzw(np.ascontiguousarray(sub))
        prev = idx
    gif += b"\x3B"
    path.write_bytes(bytes(gif))


# =========================================================================================== shot list
# each: name, tab (or None), js to run before (may return a promise), wait seconds, kind ("png" | "gif"), options
SHOTS = [
    # ---- README hero GIFs (large)
    {"name": "hero-receive", "tab": "receive", "js": "TUNE", "wait": 40, "gif": {"frames": 36, "every": 0.28, "scale": 0.8}},
    {"name": "hero-map", "tab": "map", "js": "document.querySelector('#map-anim')?.click(); 1", "wait": 5, "gif": {"frames": 40, "every": 0.25, "scale": 0.8}},
    {"name": "hero-tour", "tour": ["receive", "log", "map", "sky", "db", "missions", "lab"], "wait": 4, "gif": {"per_tab": 5, "every": 0.5, "scale": 0.75}},
    # ---- page screenshots
    {"name": "receive", "tab": "receive", "js": "TUNE", "wait": 40},
    {"name": "receive-identify", "tab": "receive", "js": "IDENTIFY", "wait": 2},
    {"name": "receive-howto", "tab": "receive", "js": "document.querySelector('#howto').click(); 1", "wait": 1.5, "after": "CLOSE"},
    {"name": "log", "tab": "log", "wait": 4},
    {"name": "log-detail", "tab": "log", "until": "#logtable tr.click", "js": "(() => { const b = document.querySelector('#logtable td div[title^=\"signal capture\"]'); (b ? b.closest('tr') : document.querySelector('#logtable tr.click')).click(); return 1; })()", "wait": 9, "after": "CLOSE"},
    {"name": "log-recordings", "tab": "log", "js": "document.querySelector('#rectable')?.scrollIntoView(); 1", "wait": 2},
    {"name": "map", "tab": "map", "wait": 5},
    {"name": "map-globe", "tab": "map", "js": "document.querySelector('#mv-globe')?.click(); 1", "wait": 4, "after": "document.querySelector('#mv-map')?.click(); 1"},
    {"name": "map-radar", "tab": "map", "js": "document.querySelector('#mv-radar')?.click(); 1", "wait": 4, "after": "document.querySelector('#mv-map')?.click(); 1"},
    {"name": "skywatch", "tab": "sky", "wait": 6},
    {"name": "lab", "tab": "lab", "wait": 7},
    {"name": "database", "tab": "db", "js": "DBSW", "wait": 2},
    {"name": "missions", "tab": "missions", "until": "#recheck *", "wait": 3},
    {"name": "radio", "tab": "radio", "wait": 4},
    {"name": "system-radio", "tab": "system", "until": "#sys-radio-form .ctltable", "js": "new Promise(r => setTimeout(() => { document.querySelector('#sys-radio')?.scrollIntoView({block:'start'}); r(1); }, 3000))", "wait": 2},
    {"name": "system-theme", "tab": "system", "until": "#sys-theme .themecard", "js": "new Promise(r => setTimeout(() => { document.querySelector('#sys-theme')?.scrollIntoView({block:'center'}); r(1); }, 3000))", "wait": 2},
    {"name": "system-ai", "tab": "system", "until": "#sys-ai .aiitem", "js": "new Promise(r => setTimeout(() => { document.querySelector('#sys-ai')?.scrollIntoView({block:'start'}); r(1); }, 4000))", "wait": 4},
    {"name": "setup-welcome", "tab": "receive", "js": "SETUP:0", "wait": 2},
    {"name": "setup-radio", "tab": None, "js": "SETUP:2", "wait": 2},
    {"name": "setup-audio", "tab": None, "js": "SETUP:4", "wait": 2},
    {"name": "setup-ai", "tab": None, "js": "SETUP:5", "wait": 4, "after": "document.querySelector('#su-close')?.click(); 1"},
    # ---- themes
    {"name": "theme-phosphor", "tab": "receive", "js": "THEME:phosphor", "wait": 4},
    {"name": "theme-modern", "tab": "map", "js": "THEME:modern", "wait": 4},
    {"name": "theme-tactical", "tab": "log", "js": "THEME:tactical", "wait": 3},
    {"name": "theme-deepspace", "tab": "sky", "js": "THEME:deepspace", "wait": 5, "after": "THEME:classic"},
    # ---- feature GIFs for the docs
    {"name": "gif-identify-log", "tab": "receive", "js": "IDENTIFY", "wait": 1, "gif": {"frames": 24, "every": 0.35, "scale": 0.7}},
    {"name": "gif-themes", "themes": ["classic", "phosphor", "modern", "tactical", "deepspace"], "tab": "receive", "wait": 2,
     "gif": {"per_tab": 4, "every": 0.5, "scale": 0.7}},
]

JS = {
    "IDENTIFY": "new Promise(res => { document.querySelector('#r-freq').value = '5850'; document.querySelector('#r-freq').dispatchEvent(new Event('input'));"
                " setTimeout(() => { document.querySelector('#idbtn').click(); setTimeout(() => res(1), 3500); }, 600); })",
    "TUNE": "(() => { const i = document.querySelector('#r-freq'); i.value = '5850'; i.dispatchEvent(new Event('input')); return 1; })()",
    "CLOSE": "document.querySelector('#modal')?.classList.remove('open'); 1",
    # international shortwave on air now or within 6 h, ranked by possibility
    "DBSW": "new Promise(res => setTimeout(() => { const s = (id, v) => { const e = document.querySelector(id); e.value = v; e.dispatchEvent(new Event('change')); };"
            " s('#db-src', 'EiBi'); s('#db-band', '31m'); s('#db-when', '6'); s('#db-sort', 'possibility'); document.querySelector('#dbtable').innerHTML = '';"
            " document.querySelector('#db-go').click(); const t0 = Date.now(); const w = () => (document.querySelector('#dbtable th') || Date.now() - t0 > 90000)"
            " ? res(1) : setTimeout(w, 400); w(); }, 1500))",
}


def expand(js: str | None) -> str | None:
    if not js:
        return None
    if js in JS:
        return JS[js]
    if js.startswith("THEME:"):
        return f"import('/static/js/core.js').then(m => {{ m.applyTheme('{js[6:]}', false); return 1; }})"
    if js.startswith("SETUP:"):
        n = int(js[6:])
        return (f"import('/static/js/setup.js').then(async m => {{ if (!document.querySelector('#setup.open')) await m.openSetup();"
                f" for (let i = 0; i < {n}; i++) document.querySelector('#su-skip')?.click(); return 1; }})" if n else
                "import('/static/js/setup.js').then(async m => { await m.openSetup(); return 1; })")
    return js


def find_chrome() -> str:
    for c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium"):
        if Path(c).exists():
            return c
    sys.exit("Chrome / Edge not found")


async def run(url: str, only: str | None) -> None:
    import websockets
    prof = tempfile.mkdtemp(prefix="dxhq-shots-")
    port = 9341
    proc = subprocess.Popen([find_chrome(), "--headless=new", "--mute-audio", "--hide-scrollbars", f"--remote-debugging-port={port}",
                             f"--user-data-dir={prof}", f"--window-size={W},{H}", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        page = None
        for _ in range(60):
            try:
                page = next(t for t in json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json").read()) if t["type"] == "page")
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=2 ** 26) as ws:
            n = 0

            async def call(method, params=None, timeout=60):
                nonlocal n
                n += 1
                my = n
                await ws.send(json.dumps({"id": my, "method": method, "params": params or {}}))
                end = time.time() + timeout
                while time.time() < end:
                    m = json.loads(await asyncio.wait_for(ws.recv(), timeout))
                    if m.get("id") == my:
                        return m.get("result", {})
                    if m.get("method") == "Runtime.exceptionThrown":
                        d = m["params"]["exceptionDetails"]
                        print("  JS EXCEPTION:", (d.get("exception") or {}).get("description", d.get("text"))[:200])
                return {}

            async def ev(js):
                r = await call("Runtime.evaluate", {"expression": js, "awaitPromise": True, "returnByValue": True})
                return (r.get("result") or {}).get("value")

            async def rgb(png: bytes) -> np.ndarray:
                """Decode a screenshot to RGB pixels in the browser (canvas), avoiding a Python PNG decoder."""
                b64 = base64.b64encode(png).decode()
                v = await ev("(async () => { const bm = await createImageBitmap(await (await fetch('data:image/png;base64," + b64 + "')).blob());"
                             " const c = new OffscreenCanvas(bm.width, bm.height); const x = c.getContext('2d'); x.drawImage(bm, 0, 0);"
                             " const d = x.getImageData(0, 0, bm.width, bm.height).data; const o = new Uint8Array(bm.width * bm.height * 3);"
                             " for (let i = 0, j = 0; i < d.length; i += 4) { o[j++] = d[i]; o[j++] = d[i + 1]; o[j++] = d[i + 2]; }"
                             " let s = ''; for (let i = 0; i < o.length; i += 0x8000) s += String.fromCharCode.apply(null, o.subarray(i, i + 0x8000));"
                             " return [bm.width, bm.height, btoa(s)]; })()")
                w_, h_, data = v
                return np.frombuffer(base64.b64decode(data), np.uint8).reshape(h_, w_, 3)

            async def shot(scale=1.0) -> bytes:
                p = {"format": "png"}
                if scale != 1.0:
                    p["clip"] = {"x": 0, "y": 0, "width": W, "height": H, "scale": scale}
                return base64.b64decode((await call("Page.captureScreenshot", p))["data"])

            await call("Runtime.enable")
            await call("Page.enable")
            await call("Emulation.setDeviceMetricsOverride", {"width": W, "height": H, "deviceScaleFactor": 1, "mobile": False})
            await call("Page.navigate", {"url": url + "/?noboot&nosetup"})
            await asyncio.sleep(8)
            await ev("localStorage.setItem('dx.tips','0'); document.body.classList.remove('tips'); 1")
            await ev("Promise.all([fetch('/api/audio/sim', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify("
                     "{program: 'speech', level_db: -10, hiss_db: -44, hum_db: -62, het_hz: 1850, het_db: -44, impulses: 0.6, fade_db: 8})}),"
                     " fetch('/api/radio', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({freq_khz: 5850})})]).then(() => 1)")
            await asyncio.sleep(6)
            await ev("fetch('/api/smart', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({self_tune: false, hunt: false})}).then(() => 1)")
            OUT.mkdir(parents=True, exist_ok=True)
            for s in SHOTS:
                if only and only not in s["name"]:
                    continue
                t0 = time.time()
                if s.get("tab"):
                    await ev(f"document.querySelector('[data-tab={s['tab']}]').click(); 1")
                if s.get("until"):
                    sel = s["until"].replace("'", "\'")
                    await ev("new Promise(r => { const t0 = Date.now(); const w = () => (document.querySelector('" + sel + "') || Date.now() - t0 > 60000)"
                             " ? r(1) : setTimeout(w, 300); w(); })")
                if s.get("js"):
                    await ev(expand(s["js"]))
                await asyncio.sleep(s.get("wait", 2))
                g = s.get("gif")
                if g:
                    frames = []
                    if "tour" in s or "themes" in s:
                        for item in s.get("tour") or s.get("themes"):
                            await ev(f"document.querySelector('[data-tab={item}]').click(); 1" if "tour" in s else expand("THEME:" + item))
                            await asyncio.sleep(s.get("wait", 2))
                            for _ in range(g["per_tab"]):
                                frames.append(await rgb(await shot(g.get("scale", 1))))
                                await asyncio.sleep(g["every"])
                        if "themes" in s:
                            await ev(expand("THEME:classic"))
                    else:
                        for _ in range(g["frames"]):
                            frames.append(await rgb(await shot(g.get("scale", 1))))
                            await asyncio.sleep(g["every"])
                    path = OUT / f"{s['name']}.gif"
                    write_gif(frames, path, int(g["every"] * 100) if "per_tab" not in g else 50)
                    print(f"  {path.name}: {len(frames)} frames, {path.stat().st_size / 1e6:.1f} MB ({time.time() - t0:.0f} s)")
                else:
                    path = OUT / f"{s['name']}.png"
                    path.write_bytes(await shot())
                    print(f"  {path.name}: {path.stat().st_size / 1e3:.0f} kB")
                if s.get("after"):
                    await ev(expand(s["after"]))
                    await asyncio.sleep(0.5)
            await ev("fetch('/api/smart', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({self_tune: true, hunt: true})}).then(() => 1)")
    finally:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            proc.kill()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8796")
    ap.add_argument("--no-server", action="store_true", help="use an already running demo server at --url")
    ap.add_argument("--only", default=None)
    a = ap.parse_args()
    srv = None
    if not a.no_server:
        demo = ROOT / "data-demo"
        if not (demo / "dxhq.db").exists():
            subprocess.run([sys.executable, str(ROOT / "tools" / "make_demo.py")], check=True)
        env = {**os.environ, "DXHQ_DATA": str(demo)}
        port = a.url.rsplit(":", 1)[1]
        srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "dxhq.app:app", "--port", port, "--log-level", "warning"], cwd=ROOT, env=env)
        for _ in range(60):
            try:
                urllib.request.urlopen(a.url + "/api/ping", timeout=2)
                break
            except Exception:  # noqa: BLE001
                time.sleep(1)
    try:
        asyncio.run(run(a.url, a.only))
    finally:
        if srv:
            srv.terminate()


if __name__ == "__main__":
    main()
