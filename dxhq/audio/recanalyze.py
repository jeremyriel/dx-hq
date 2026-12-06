"""Analyse a saved recording offline: the same signal meters as the live RECEIVE page (SQI, SNR, noise, speech
share, content type, program bandwidth, hum, clicks), run over the whole file, plus the best 10 s stretch.

Deterministic: same file -> same numbers. A raw recording measures the radio; a processed one measures what
you heard (the rack's output). Runs in a background thread and yields the CPU so live audio isn't disturbed."""
from __future__ import annotations

import time
from collections import Counter

import numpy as np
import soundfile as sf
from scipy import signal

SR, BLOCK = 48000, 960


def analyze_file(path: str) -> dict:
    from .analysis import Analyzer
    from .vad import StreamingVAD
    x, sr = sf.read(path, dtype="float64", always_2d=True)
    x = x.mean(axis=1)
    if sr != SR:
        g = np.gcd(int(sr), SR)
        x = signal.resample_poly(x, SR // g, int(sr) // g)
    an = Analyzer(SR)
    vad = StreamingVAD(SR)
    rows, vads = [], []
    n = len(x) // BLOCK
    for i in range(n):
        b = x[i * BLOCK:(i + 1) * BLOCK]
        p = vad.feed(b) if vad.ok else None
        an.vad_prob = p
        if p is not None:
            vads.append(p)
        m = an.feed(b, float(np.mean(np.abs(b) > 0.98)))
        if m is not None and i * BLOCK / SR > 2.0:          # skip the analyzer's warm-up
            rows.append({**m, "_t": i * BLOCK / SR})
        if i % 50 == 49:
            time.sleep(0.002)                               # yield to the live audio thread
    secs = len(x) / SR
    if not rows:
        return {"seconds": round(secs, 1), "error": "too short to analyse (need a few seconds)"}

    def col(k):
        return np.array([float(r[k]) for r in rows if isinstance(r.get(k), (int, float))])

    sqi, snr = col("sqi"), col("snr_db")
    kinds = Counter(r.get("kind") for r in rows)
    tot = sum(kinds.values())
    best = None
    t = np.array([r["_t"] for r in rows])
    if secs >= 12:                                          # best 10 s stretch (to listen to / quote)
        starts = np.arange(0, secs - 10, 1.0)
        scores = [float(np.mean(sqi[(t >= s) & (t < s + 10)])) if np.any((t >= s) & (t < s + 10)) else -1 for s in starts]
        k = int(np.argmax(scores))
        best = {"start_s": float(starts[k]), "sqi": round(scores[k], 1)}
    v = np.array(vads)
    bw = col("bw_hi")
    return {
        "seconds": round(secs, 1),
        "sqi_avg": round(float(sqi.mean()), 1), "sqi_min": round(float(sqi.min()), 1),
        "sqi_max": round(float(sqi.max()), 1), "sqi_p50": round(float(np.median(sqi)), 1),
        "snr_db": round(float(np.median(snr)), 1), "noise_db": round(float(np.median(col("noise_db"))), 1),
        "speech_share": round(float(np.mean(v > 0.5)), 2) if len(v) else None,
        "content": {k: round(c / tot, 2) for k, c in kinds.most_common()},
        "content_main": kinds.most_common(1)[0][0],
        "program_bw_hz": round(float(np.median(bw))) if len(bw) else None,
        "hum_db": round(float(np.median(col("hum_db"))), 1),
        "clicks_per_s": round(float(np.median(col("impulse_rate"))), 2),
        "fade_db": round(float(np.median(col("fade_db"))), 1),
        "dropout_share": round(float(np.mean([bool(r.get("dropout")) for r in rows])), 2),
        "best_10s": best,
        "sqi_series": [round(float(s), 1) for s in sqi[:: max(1, len(sqi) // 120)]],
    }
