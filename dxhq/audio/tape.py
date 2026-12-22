"""Signal tape: a rolling 60 s history of the analyzer (radio-in and cleaned-out spectra + metrics).

When you identify a station or press LOG IT, the last ~30 s of the tape is frozen into a *reception
capture*: raw + cleaned spectrogram (the two waterfalls), the per-frequency noise floor, the filter
shape, SQI statistics over the window, a measured SINPO suggestion and the radio/DSP settings at
that moment. It is saved under data/captures/<id>.npz + <id>.json and linked to the log entry, so the
log keeps what the signal actually looked like (and an ML-ready numeric spectrogram).
"""
from __future__ import annotations

import json
import re
import threading
import time
import warnings
from collections import deque
from datetime import datetime, timezone

import numpy as np

from ..config import DATA

CAPTURES = DATA / "captures"
CAPTURES.mkdir(parents=True, exist_ok=True)
ID_RE = re.compile(r"^[0-9A-Za-z_-]{1,64}$")

METRIC_KEYS = ("sqi", "snr_db", "noise_db", "flatness", "hum_db", "impulse_rate", "fade_db", "clip")


def _sinpo(m: dict) -> dict:
    """Suggested SINPO from measurements (each digit 1 = worst … 5 = best). The operator's ear has the last word."""
    snr, fade, sqi = m.get("snr_db") or 0, m.get("fade_db") or 0, m.get("sqi") or 0
    step = lambda v, edges: 1 + sum(v > e for e in edges)  # noqa: E731
    s = step(snr, (6, 12, 20, 30))
    i = 5 - min(3, m.get("het_count", 0)) - (1 if (m.get("hum_db") or 0) > 20 else 0)
    n = step(snr, (6, 12, 20, 30)) - (1 if (m.get("impulse_rate") or 0) > 5 else 0)
    p = 6 - step(fade, (1.5, 3, 6, 10))
    o = step(sqi, (20, 40, 60, 80))
    d = [max(1, min(5, int(v))) for v in (s, i, n, p, o)]
    return {"code": "".join(map(str, d)),
            "why": {"S": f"SNR {snr:.0f} dB", "I": f"{m.get('het_count', 0)} whistle(s), hum {m.get('hum_db') or 0:.0f} dB",
                    "N": f"SNR {snr:.0f} dB, {m.get('impulse_rate') or 0:.1f} clicks/s", "P": f"fading ±{fade:.1f} dB",
                    "O": f"SQI {sqi:.0f}"}}


class SignalTape:
    RATE = 10            # frames per second (meters publish rate)
    SECONDS = 60

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.frames: deque = deque(maxlen=self.RATE * self.SECONDS)
        self.last: dict = {}

    def push(self, snap: dict) -> None:
        spec = snap.get("spectrum") or []
        if not spec:
            return
        out = snap.get("out_spectrum") or []
        if len(out) != len(spec):
            out = spec
        m = snap.get("metrics") or {}
        row = {k: m.get(k) for k in METRIC_KEYS}
        row["kind"] = m.get("kind") or ""
        row["het_count"] = len(m.get("hets") or [])
        row["bw_lo"], row["bw_hi"] = m.get("bw_lo"), m.get("bw_hi")
        with self.lock:
            if self.frames and len(self.frames[-1][1]) != len(spec):
                self.frames.clear()
            self.frames.append((time.time(), np.asarray(spec, np.float16), np.asarray(out, np.float16), row,
                                bool(snap.get("raw_mode"))))
            self.last = {"floor": snap.get("floor") or self.last.get("floor") or [],
                         "filter_db": snap.get("filter_db") or self.last.get("filter_db") or [],
                         "spec_fmax": snap.get("spec_fmax") or 6000.0, "source": snap.get("source"),
                         "hets": m.get("hets") or [], "mains": m.get("mains")}

    # ------------------------------------------------------------------ capture
    def capture(self, seconds: float = 30.0, radio: dict | None = None, dsp: dict | None = None,
                context: dict | None = None) -> dict:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)       # all-NaN columns (metric not measured yet)
            return self._capture(seconds, radio, dsp, context)

    def _capture(self, seconds: float, radio: dict | None, dsp: dict | None, context: dict | None) -> dict:
        with self.lock:
            now = time.time()
            fr = [f for f in self.frames if now - f[0] <= seconds]
            last = dict(self.last)
        if not fr:
            raise ValueError("no audio analysed yet: is the audio engine running?")
        t = np.array([f[0] - now for f in fr], np.float32)              # seconds relative to capture (<= 0)
        raw = np.stack([f[1] for f in fr])
        clean = np.stack([f[2] for f in fr])
        rows = [f[3] for f in fr]
        col = lambda k: np.array([r.get(k) if r.get(k) is not None else np.nan for r in rows], np.float32)  # noqa: E731
        sqi = col("sqi")
        recent = rows[-min(len(rows), self.RATE * 10):]                   # last 10 s for the SINPO estimate
        avg = {k: float(np.nanmean([r.get(k) if r.get(k) is not None else np.nan for r in recent])) for k in METRIC_KEYS}
        avg["het_count"] = int(round(np.mean([r["het_count"] for r in recent])))
        kinds = [r["kind"] for r in rows]
        kind_share = {k: round(kinds.count(k) / len(kinds), 2) for k in sorted(set(kinds)) if k}
        n = lambda v: None if v is None or not np.isfinite(v) else round(float(v), 1)  # noqa: E731
        ts = datetime.now(timezone.utc)
        cid = ts.strftime("%Y%m%dT%H%M%S") + f"_{int(now * 1000) % 1000:03d}"
        summary = {
            "id": cid, "captured_utc": ts.isoformat(), "seconds": round(float(-t[0]), 1), "frames": len(fr),
            "source": last.get("source"), "raw_mode_frames": round(sum(f[4] for f in fr) / len(fr), 2),
            "sqi_now": n(sqi[-1]), "sqi_avg": n(np.nanmean(sqi)), "sqi_min": n(np.nanmin(sqi)), "sqi_max": n(np.nanmax(sqi)),
            "metrics_avg_10s": {k: n(v) for k, v in avg.items()},
            "content": kind_share, "content_main": max(kind_share, key=kind_share.get) if kind_share else "",
            "program_bw_hz": [n(rows[-1].get("bw_lo")), n(rows[-1].get("bw_hi"))],
            "whistles_hz": [round(h.get("f", 0)) for h in last.get("hets", [])], "mains_hz": last.get("mains"),
            "sinpo_suggested": _sinpo(avg),
            "spec_fmax": last.get("spec_fmax"), "bins": int(raw.shape[1]),
            "radio": radio or {}, "dsp": dsp or {}, "context": context or {},
        }
        np.savez_compressed(CAPTURES / f"{cid}.npz", t=t, raw=raw, clean=clean,
                            floor=np.asarray(last.get("floor") or [], np.float32),
                            filter_db=np.asarray(last.get("filter_db") or [], np.float32),
                            sqi=sqi, snr=col("snr_db"), fade=col("fade_db"), noise=col("noise_db"),
                            kind=np.array(kinds))
        (CAPTURES / f"{cid}.json").write_text(json.dumps(summary, default=str, indent=1), encoding="utf-8")
        return summary


def load_capture(cid: str, max_rows: int = 160) -> dict:
    """Capture summary + display arrays (downsampled in time for the browser)."""
    if not ID_RE.match(cid or ""):
        raise FileNotFoundError(cid)
    meta = json.loads((CAPTURES / f"{cid}.json").read_text(encoding="utf-8"))
    z = np.load(CAPTURES / f"{cid}.npz", allow_pickle=False)
    step = max(1, int(np.ceil(len(z["t"]) / max_rows)))
    r = lambda a: np.round(a[::step].astype(np.float32), 1).tolist()  # noqa: E731
    return {**meta, "t": r(z["t"]), "raw": r(z["raw"]), "clean": r(z["clean"]), "sqi_series": r(z["sqi"]),
            "kind_series": z["kind"][::step].tolist(), "floor": np.round(z["floor"], 1).tolist(),
            "filter_db": np.round(z["filter_db"], 1).tolist()}


def capture_exists(cid: str | None) -> bool:
    return bool(cid) and bool(ID_RE.match(cid)) and (CAPTURES / f"{cid}.json").exists()
