"""DRIFT TRACK: let the filters follow slow changes in reception.

On AM (envelope detection) the station's audio frequencies do not move when the radio or the transmitter drifts: a
time station's 500 Hz tone stays at 500 Hz. What moves instead is reception itself, and those are tracked here or by
the modules this steers:
  · time-station tones: measured to ~0.05 Hz (zoomed FFT + parabolic peak) while a tone minute is running; if the tone
    is ever more than 1 Hz off (an SSB / sync detector, a sound card clock far off), the TIME FILTER's ±4 Hz tone
    filter is slid onto it, at most 0.5 Hz/s. On AM this reads ≈ 0 and only confirms the filter is centred;
  · whistles from neighbouring carriers: the whistle notch re-centres on smaller moves (SmartRack `het_tol`);
  · a slow fade-out (minutes, not static bursts): a hint to retune slightly or try the station's other frequencies;
  · after ⚓ STABILIZE, all of this runs faster for 2 minutes.
Static bursts and sudden drops are RE-ACQUIRE's job (hunter.py)."""
from __future__ import annotations

import time
from collections import deque

import numpy as np

FADE_WINDOW_S = 120.0


def tone_offset_hz(v: np.ndarray, sr: int, f: float, search_hz: float = 15.0) -> tuple[float | None, float]:
    """(measured − nominal) frequency of a steady tone near f, and its line height in dB (None if no clear line)."""
    n = len(v)
    if n < sr * 2:
        return None, 0.0
    pad = 1 << int(np.ceil(np.log2(n * 4)))
    X = np.abs(np.fft.rfft(np.asarray(v, np.float64) * np.hanning(n), pad))
    fr = np.fft.rfftfreq(pad, 1 / sr)
    band = (fr > f - search_hz) & (fr < f + search_hz)
    if band.sum() < 5:
        return None, 0.0
    idx = np.nonzero(band)[0]
    k = int(idx[np.argmax(X[idx])])
    ring = X[(np.abs(fr - f) < 60) & (np.abs(fr - f) > search_hz + 5)]
    height = float(20 * np.log10(X[k] / (np.median(ring) + 1e-12))) if len(ring) else 0.0
    if height < 10.0 or k <= 0 or k >= len(X) - 1 or abs(fr[k] - f) > search_hz - 2.0:
        return None, height                       # no clear line, or a peak at the edge of the search range
    a, b, c = np.log(X[k - 1] + 1e-18), np.log(X[k] + 1e-18), np.log(X[k + 1] + 1e-18)
    d = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
    return float(fr[k] + d * (fr[1] - fr[0]) - f), height


class DriftTracker:
    def __init__(self, engine) -> None:
        self.engine = engine
        self.enabled = True
        self.tone_off = 0.0
        self.tone_db = 0.0
        self.measured = False
        self.readings: deque = deque(maxlen=7)
        self.hist: deque = deque(maxlen=int(FADE_WINDOW_S / 2) + 5)
        self.t_hint = 0.0
        self.hint: str | None = None

    def reset(self) -> None:
        """New frequency: forget the tone readings and put the TIME FILTER's tone back on nominal."""
        self.readings.clear()
        self.tone_off, self.tone_db, self.measured = 0.0, 0.0, False
        self.hist.clear()
        self.hint = None
        tf = self.engine.chain.blocks.get("timef")
        if tf is not None:
            tf.params["tone_shift_hz"] = 0.0

    def fast(self) -> bool:
        st = self.engine.hunter.stab
        return bool(st and time.monotonic() < st.get("until", 0))

    def tick(self, freq, g, m: dict) -> None:
        """Every ~2 s from the hunt thread."""
        eng = self.engine
        eng.smart.het_tol = 6.0 if self.enabled else 15.0
        if not self.enabled:
            return
        fast = self.fast()
        if fast:
            eng.smart.het_tol = 3.0
        self._tones(g, fast)
        self._fade(freq, g, m)

    def _tones(self, g, fast: bool) -> None:
        h = self.engine.hunter
        lk = h.timelock
        tf = self.engine.chain.blocks.get("timef")
        if tf is None or not (g and getattr(g, "time_station", False)) or not lk.locked or not lk.station:
            return
        seg = (lk.state or {}).get("segment") or {}
        # the whole 6 s window must lie inside the tone period (seconds 1-45): a window running past the tone's end
        # reads a partial tone and gives a wrong frequency
        if seg.get("kind") == "tone" and seg.get("tone") and 8.0 <= (seg.get("second") or 0) <= 44.5:
            v, _ = h.audio16(6.0)
            off, height = tone_offset_hz(v, 16000, float(seg["tone"]))
            if off is not None and height >= 20.0:
                self.readings.append(off)
                keep = list(self.readings)[-3:] if fast else list(self.readings)
                self.tone_off = float(np.median(keep))       # median: one odd reading can't move the filter
                self.tone_db, self.measured = height, True
        cur = float(tf.params.get("tone_shift_hz") or 0.0)
        target = self.tone_off if abs(self.tone_off) > 1.0 else 0.0
        step = 2.0 if fast else 1.0                    # per 2 s tick: 1 Hz/s fast, 0.5 Hz/s normal
        new = cur + float(np.clip(target - cur, -step, step))
        if abs(new - cur) > 0.01:
            tf.params["tone_shift_hz"] = round(new, 2)
            if abs(new) > 1.0 and abs(cur) <= 1.0:
                self.engine.smart.event(f"DRIFT: the station's tone is {self.tone_off:+.1f} Hz off; TIME FILTER "
                                        "follows it")

    def _fade(self, freq, g, m: dict) -> None:
        """A steady decline over ~2 min without static bursts = the path is closing, not the rack."""
        h = self.engine.hunter
        q = min(40.0, h.timelock.z) if (g and getattr(g, "time_station", False) and h.timelock.station) else m.get("sqi")
        if q is None:
            return
        now = time.monotonic()
        self.hist.append((now, float(q), float(m.get("impulse_rate") or 0.0)))
        pts = [p for p in self.hist if now - p[0] <= FADE_WINDOW_S]
        if len(pts) < 40 or now - pts[0][0] < FADE_WINDOW_S * 0.9:
            return
        t = np.array([p[0] for p in pts]) - pts[0][0]
        y = np.array([p[1] for p in pts])
        slope = float(np.polyfit(t, y, 1)[0]) * 60.0            # quality units per minute
        rel = slope / (abs(float(np.median(y[: len(y) // 3]))) + 1e-6)
        bursts = float(np.median([p[2] for p in pts]))
        if rel < -0.15 and bursts < 2.0 and now - self.t_hint > 600:
            self.t_hint = now
            from .timestation import STATIONS, stations_on
            alts = []
            for k in stations_on(freq):
                alts += [f for f in STATIONS[k]["freqs"] if abs(f - float(freq or 0)) > 1]
            alt = f"; or try its other frequencies: {', '.join(str(f) for f in sorted(set(alts))[:5])} kHz" if alts else ""
            self.hint = f"signal fading out over the last 2 min ({rel * 100:.0f}%/min, no static bursts): the path is " \
                        f"closing, not the filters. Try ±1 kHz on the dial{alt}"
            self.engine.smart.event("DRIFT: " + self.hint)

    def state(self) -> dict:
        tf = self.engine.chain.blocks.get("timef")
        return {"enabled": self.enabled, "fast": self.fast(),
                "tone_offset_hz": round(self.tone_off, 2) if self.measured else None,
                "tone_shift_hz": float(tf.params.get("tone_shift_hz") or 0.0) if tf is not None else 0.0,
                "het_tol_hz": getattr(self.engine.smart, "het_tol", 15.0), "hint": self.hint}
