"""Streaming DSP blocks for demodulated AM audio.

Every block is stateful, processes float32 mono blocks (any length), and exposes:
  enabled / auto flags, params (dict), status() -> live activity for the UI LEDs.
"""
from __future__ import annotations

import copy
import math
import threading
import time
from collections import deque
from typing import Any

import numpy as np
from scipy import signal

EPS = 1e-12


def db(x: float) -> float:
    return 20 * math.log10(max(x, EPS))


def undb(x: float) -> float:
    return 10 ** (x / 20)


# ----------------------------------------------------------------------------------------------
class Block:
    key = "block"
    name = "Block"
    always_on = False   # for blocks that are not user-toggleable

    def __init__(self, sr: int) -> None:
        self.sr = sr
        self.enabled = False
        self.auto = False
        self.params: dict[str, Any] = {}
        self.activity = 0.0      # 0..1 for LED brightness
        self.text = "idle"

    def set_params(self, **kw: Any) -> None:
        for k, v in kw.items():
            if k in self.params:
                self.params[k] = type(self.params[k])(v) if self.params[k] is not None else v
        self.rebuild()

    def rebuild(self) -> None:  # recompute coefficients
        pass

    def process(self, x: np.ndarray) -> np.ndarray:
        return x

    def status(self) -> dict:
        return {"key": self.key, "name": self.name, "enabled": self.enabled, "auto": self.auto,
                "params": self.params, "activity": round(float(self.activity), 3), "text": self.text}


class SosFilter:
    """Stateful second-order-sections filter.

    Thread-safe against retuning: the hunter, SELF-TUNE, YOU GUIDE and API calls change filters from other threads
    while the DSP thread is filtering. Coefficients and state are swapped together as one tuple, so the audio thread
    never sees an `sos` with 12 sections next to a `zi` with 11 (that raised "Invalid zi shape" and killed audio)."""

    def __init__(self, sos: np.ndarray) -> None:
        self._st: tuple[np.ndarray, np.ndarray] | None = None
        self._lock = threading.Lock()
        self.set(sos)

    def __deepcopy__(self, memo):     # hunter / SELF-TUNE copy the live chain: a consistent snapshot, a fresh lock
        with self._lock:
            sos, zi = self._st
        new = SosFilter.__new__(SosFilter)
        new._lock = threading.Lock()
        new._st = (sos.copy(), zi.copy())
        memo[id(self)] = new
        return new

    def __getstate__(self):           # pickling (hunt worker process): the state, not the lock
        with self._lock:
            return {"_st": self._st}

    def __setstate__(self, d):
        self._st = d["_st"]
        self._lock = threading.Lock()

    @property
    def sos(self) -> np.ndarray:
        return self._st[0]

    @property
    def zi(self) -> np.ndarray:
        return self._st[1]

    def set(self, sos: np.ndarray) -> None:
        sos = np.asarray(sos, dtype=np.float64)
        with self._lock:
            old = self._st[1] if self._st is not None else None
            zi = old if old is not None and old.shape == (sos.shape[0], 2) else np.zeros((sos.shape[0], 2))
            self._st = (sos, zi)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        with self._lock:
            sos, zi = self._st
            y, zo = signal.sosfilt(sos, x, zi=zi)
            self._st = (sos, zo)
        return y


def biquad_peak(f0: float, gain_db: float, q: float, sr: int) -> np.ndarray:
    A = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * f0 / sr
    alpha = math.sin(w0) / (2 * q)
    b = [1 + alpha * A, -2 * math.cos(w0), 1 - alpha * A]
    a = [1 + alpha / A, -2 * math.cos(w0), 1 - alpha / A]
    return signal.tf2sos(np.array(b) / a[0], np.array(a) / a[0])


def biquad_highshelf(f0: float, gain_db: float, sr: int) -> np.ndarray:
    A = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * f0 / sr
    alpha = math.sin(w0) / 2 * math.sqrt(2)
    cw = math.cos(w0)
    b0 = A * ((A + 1) + (A - 1) * cw + 2 * math.sqrt(A) * alpha)
    b1 = -2 * A * ((A - 1) + (A + 1) * cw)
    b2 = A * ((A + 1) + (A - 1) * cw - 2 * math.sqrt(A) * alpha)
    a0 = (A + 1) - (A - 1) * cw + 2 * math.sqrt(A) * alpha
    a1 = 2 * ((A - 1) - (A + 1) * cw)
    a2 = (A + 1) - (A - 1) * cw - 2 * math.sqrt(A) * alpha
    return signal.tf2sos(np.array([b0, b1, b2]) / a0, np.array([a0, a1, a2]) / a0)


# ----------------------------------------------------------------------------------------------
class InputGain(Block):
    """Input gain with AUTO-LEVEL: keeps peaks near -6 dBFS (below the soft-clip knee) and ignores dropouts."""
    key, name, always_on = "input", "INPUT AUTO-LEVEL", True
    KNEE = 0.8                   # soft-clip knee (-1.9 dBFS): anything above is distortion

    def __init__(self, sr: int, gain_db: float = 0.0) -> None:
        super().__init__(sr)
        self.enabled = True
        self.auto = True
        self.params = {"gain_db": float(gain_db), "soft_clip": True, "target_db": -6.0}
        self.clip_frac = 0.0
        self.knee_frac = 0.0
        self.peaks: deque[float] = deque(maxlen=250)     # pre-gain block peaks, ~5 s
        self.blocks = 0
        self.last_down = -999
        self.note = ""                                    # last auto change (picked up by the smart rack's event feed)

    def _auto(self, pk_in: float) -> None:
        g = self.params["gain_db"]
        self.blocks += 1
        if pk_in * undb(g) > self.KNEE and self.blocks - self.last_down >= 10:
            ng = max(-24.0, g - 3.0)
            self.last_down = self.blocks
            if ng != g:
                self.params["gain_db"] = ng
                self.note = f"INPUT gain → {ng:+.1f} dB (peaks hit the soft-clip knee)"
            return
        if self.blocks % 50:
            return
        arr = np.array(self.peaks)
        loud = arr[arr > undb(-70)]                       # ignore dead air / dropouts
        if len(loud) < 50:
            return
        p99 = float(np.percentile(loud, 99))
        want = float(np.clip(self.params["target_db"] - db(p99), -24.0, 30.0))
        ng = g
        if want > g + 2.0:                                # dead band ±2 dB: no wobbling on normal speech dynamics
            ng = min(want, g + 1.0)                       # up slowly (+1 dB/s)
        elif want < g - 2.0:
            ng = max(want, g - 1.0)
        ng = round(ng * 2) / 2
        if ng != g:
            self.params["gain_db"] = ng
            self.note = f"INPUT gain → {ng:+.1f} dB (level peaks {db(p99) + ng:.0f} dBFS)"

    def process(self, x: np.ndarray) -> np.ndarray:
        pk_in = float(np.max(np.abs(x))) if len(x) else 0.0
        self.peaks.append(pk_in)
        if self.auto:
            self._auto(pk_in)
        y = x * undb(self.params["gain_db"])
        a = np.abs(y)
        self.clip_frac = float(np.mean(a > 0.98))
        self.knee_frac = float(np.mean(a > self.KNEE))
        if self.params["soft_clip"]:
            over = a > self.KNEE
            if over.any():  # soft knee above 0.8
                y = np.where(over, np.sign(y) * (self.KNEE + 0.2 * np.tanh((a - self.KNEE) / 0.2)), y)
        pk = float(np.max(np.abs(y))) if len(y) else 0.0
        self.activity = min(1.0, pk)
        self.text = (f"{self.params['gain_db']:+.1f} dB  peak {db(pk):.1f} dBFS" + ("  AUTO" if self.auto else "")
                     + ("  CLIP!" if self.clip_frac > 0.001 else "  hot" if self.knee_frac > 0.001 else ""))
        return y


def protected(f: float, protect, tol: float) -> bool:
    """True when a notch at f would land on a frequency the program needs (e.g. a time station's 600 Hz tone)."""
    return any(abs(f - p) <= tol for p in (protect or ()))


class ToneClean(Block):
    """DC blocker + narrow notches on steady tones that aren't hum: e.g. the ~1 kHz whine USB audio dongles inject."""
    key, name = "tones", "DC / TONE CLEAN"
    MAX = 6

    def __init__(self, sr: int) -> None:
        super().__init__(sr)
        self.params = {"freqs": [], "widths": [], "dc": True}
        self.filters: dict[float, SosFilter] = {}
        self.protect: list[float] = []     # never notch these (time-station tones); set by Chain.set_protect
        self.dc_zi = np.zeros(1)
        self.depth_db = 0.0

    def set_params(self, **kw):
        if "freqs" in kw:
            self.params["freqs"] = [float(f) for f in kw["freqs"]][: self.MAX]
            self.params["widths"] = [float(w) for w in kw.get("widths", [4.0] * len(self.params["freqs"]))][: self.MAX]
        if "dc" in kw:
            self.params["dc"] = bool(kw["dc"])
        self.rebuild()

    def rebuild(self) -> None:
        new: dict[float, SosFilter] = {}
        widths = self.params["widths"] + [4.0] * len(self.params["freqs"])
        for f, w in zip(self.params["freqs"], widths):
            if not 40 < f < self.sr / 2 - 50 or protected(f, self.protect, 8.0):
                continue
            b, a = signal.iirnotch(f, f / max(2.0, w), fs=self.sr)
            sos = signal.tf2sos(b, a)
            near = next((k for k in self.filters if abs(k - f) < 10), None)
            flt = self.filters[near] if near is not None else SosFilter(sos)
            flt.set(sos)
            new[round(f, 1)] = flt
        self.filters = new

    def process(self, x):
        y = x
        if self.params["dc"]:   # 1-pole DC blocker, R = 0.9995 (~4 Hz)
            y, self.dc_zi = signal.lfilter([1.0, -1.0], [1.0, -0.9995], x, zi=self.dc_zi)
        for flt in self.filters.values():
            y = flt(y)
        self.depth_db = max(0.0, db(np.sqrt(np.mean(x**2) + EPS)) - db(np.sqrt(np.mean(y**2) + EPS)))
        self.activity = min(1.0, 0.3 + self.depth_db / 6) if self.filters else 0.05
        self.text = ("DC" if self.params["dc"] else "") + (
            "  + " + ", ".join(f"{k/1000:.3f}k" for k in self.filters) + f"  −{self.depth_db:.1f} dB" if self.filters else "  no steady tones")
        return y


class HighPass(Block):
    key, name = "highpass", "HIGH-PASS"

    def __init__(self, sr: int) -> None:
        super().__init__(sr)
        self.params = {"cutoff": 150.0}
        self.f = SosFilter(np.zeros((1, 6)))
        self.rebuild()

    def rebuild(self) -> None:
        self.f.set(signal.butter(4, self.params["cutoff"], "highpass", fs=self.sr, output="sos"))

    def process(self, x):
        y = self.f(x)
        removed = np.sqrt(np.mean((x - y) ** 2) + EPS)
        self.activity = min(1.0, removed * 20)
        self.text = f"cut < {self.params['cutoff']:.0f} Hz  removing {db(removed):.0f} dBFS rumble"
        return y


class HumBuzz(Block):
    """Hum + buzz remover: very narrow notches (a few Hz wide) locked to the exact measured mains frequency.

    Covers up to 33 harmonics (~2 kHz) so rectifier/switching buzz (120, 360, 420, 480, 600 Hz...) goes too,
    while each notch is so narrow it takes almost nothing out of the voice. AUTO picks which harmonics are present."""
    key, name = "hum", "HUM / BUZZ"

    def __init__(self, sr: int) -> None:
        super().__init__(sr)
        self.params = {"mains": 60.0, "harmonics": 12, "bw_hz": 3.0, "use": []}
        self.protect: list[float] = []     # harmonics that sit on a program tone are left alone (600 Hz = 10 × 60)
        self.f = SosFilter(np.zeros((1, 6)))
        self.rebuild()

    def set_params(self, **kw):
        if "use" in kw:
            self.params["use"] = sorted({int(k) for k in kw.pop("use")})
        for k, v in kw.items():
            if k in self.params:
                self.params[k] = float(v) if k != "harmonics" else int(v)
        self.rebuild()

    def harmonic_list(self) -> list[int]:
        n = int(self.params["harmonics"])
        return [k for k in (self.params["use"] or range(1, n + 1)) if 1 <= k <= 40
                and not protected(self.params["mains"] * k, self.protect, 4.0)]

    def rebuild(self) -> None:
        sos = []
        bw = max(1.0, float(self.params["bw_hz"]))
        for k in self.harmonic_list():
            f0 = self.params["mains"] * k
            if 20 < f0 < self.sr / 2 - 100:
                b, a = signal.iirnotch(f0, f0 / max(bw, f0 / 400), fs=self.sr)   # Q ≤ 400 for numerical safety
                sos.append(signal.tf2sos(b, a))
        self.f.set(np.vstack(sos) if sos else np.array([[1.0, 0, 0, 1.0, 0, 0]]))

    def process(self, x):
        y = self.f(x)
        red = max(0.0, db(np.sqrt(np.mean(x**2) + EPS)) - db(np.sqrt(np.mean(y**2) + EPS)))
        self.activity = min(1.0, 0.2 + red / 6)
        hl = self.harmonic_list()
        self.text = f"{self.params['mains']:.2f} Hz · {len(hl)} lines (to {self.params['mains'] * max(hl or [0]):.0f} Hz)  −{red:.1f} dB"
        return y


HumNotch = HumBuzz   # backwards-compatible name


class BandPass(Block):
    key, name = "bandpass", "BAND-PASS"

    def __init__(self, sr: int) -> None:
        super().__init__(sr)
        self.params = {"low": 250.0, "high": 3400.0}
        self.f = SosFilter(np.zeros((1, 6)))
        self.rebuild()

    def rebuild(self) -> None:
        lo = max(20.0, min(self.params["low"], self.params["high"] - 200))
        hi = min(self.sr / 2 - 100, max(self.params["high"], lo + 200))
        self.f.set(signal.butter(4, [lo, hi], "bandpass", fs=self.sr, output="sos"))

    def process(self, x):
        y = self.f(x)
        removed = np.sqrt(np.mean((x - y) ** 2) + EPS)
        self.activity = min(1.0, removed * 15)
        self.text = f"{self.params['low']:.0f}–{self.params['high']:.0f} Hz"
        return y


class HetNotch(Block):
    """Up to 4 tracked notches for heterodyne whistles."""
    key, name = "het", "HETERODYNE NOTCH"
    MAX = 4

    def __init__(self, sr: int) -> None:
        super().__init__(sr)
        self.params = {"freqs": [], "q": 30.0}
        self.filters: dict[float, SosFilter] = {}
        self.protect: list[float] = []
        self.depth_db = 0.0

    def set_params(self, **kw):
        if "freqs" in kw:
            self.params["freqs"] = [float(f) for f in kw["freqs"]][: self.MAX]
        if "q" in kw:
            self.params["q"] = float(kw["q"])
        self.rebuild()

    def rebuild(self) -> None:
        new: dict[float, SosFilter] = {}
        for f in self.params["freqs"]:
            if not 50 < f < self.sr / 2 - 50 or protected(f, self.protect, f / self.params["q"] + 10):
                continue
            key = round(f, 1)
            b, a = signal.iirnotch(f, self.params["q"], fs=self.sr)
            sos = signal.tf2sos(b, a)
            # keep state if a filter near this frequency already exists (smooth tracking)
            near = next((k for k in self.filters if abs(k - key) < 40), None)
            flt = self.filters[near] if near is not None else SosFilter(sos)
            flt.set(sos)
            new[key] = flt
        self.filters = new

    def process(self, x):
        y = x
        for flt in self.filters.values():
            y = flt(y)
        if self.filters:
            self.depth_db = max(0.0, db(np.sqrt(np.mean(x**2) + EPS)) - db(np.sqrt(np.mean(y**2) + EPS)))
            self.activity = min(1.0, 0.4 + self.depth_db / 10)
            self.text = "tracking " + ", ".join(f"{k/1000:.2f} kHz" for k in self.filters) + f"  −{self.depth_db:.1f} dB"
        else:
            self.activity = 0.0
            self.text = "no whistle locked"
        return y


def _lpc(ctx: np.ndarray, order: int) -> np.ndarray | None:
    """Linear-prediction coefficients a[1..p] (x[n] ≈ sum a_k x[n-k]) via autocorrelation + Toeplitz solve."""
    from scipy.linalg import solve_toeplitz
    c = ctx * np.hanning(len(ctx))
    r = np.correlate(c, c, "full")[len(c) - 1: len(c) + order]
    if r[0] < 1e-12:
        return None
    r[0] *= 1.0001      # tiny white-noise correction for stability
    try:
        return solve_toeplitz(r[:order], r[1: order + 1])
    except Exception:  # noqa: BLE001
        return None


def _predict(hist: np.ndarray, a: np.ndarray, n: int) -> np.ndarray:
    """Run the all-pole predictor forward n samples from the end of `hist`."""
    p = len(a)
    zi = signal.lfiltic([1.0], np.concatenate([[1.0], -a]), hist[-p:][::-1])
    out, _ = signal.lfilter([1.0], np.concatenate([[1.0], -a]), np.zeros(n), zi=zi)
    return out


class CrashRepair(Block):
    """Click / static-crash repair that leaves voice alone.

    Detection: a sample is a click only if the >4 kHz band jumps far above its *robust* (median-based) level
    AND above an absolute floor AND the 300-2000 Hz band jumps at the same moment (impulses are broadband,
    hiss peaks are not). If it fires more than 15 times a second it assumes it is false-triggering and raises
    its own threshold. Repair: the gap is re-synthesised by linear prediction from the audio on both sides and
    cross-faded in (no level dips, no new clicks). Long crashes (>10 ms) are smoothly ducked instead."""
    key, name = "blanker", "CRASH REPAIR"
    CTX = 1024

    def __init__(self, sr: int) -> None:
        super().__init__(sr)
        self.params = {"threshold": 8.0}
        self.hp = SosFilter(signal.butter(4, 4000, "highpass", fs=sr, output="sos"))
        self.mid = SosFilter(signal.butter(2, [300, 2000], "bandpass", fs=sr, output="sos"))
        self.sig: deque[float] = deque(maxlen=50)      # per-block median |hp|, ~1 s
        self.mid_lvl = 1e-4
        self.hist = np.zeros(self.CTX)
        self.rate = 0.0
        self.adapt = 1.0
        self.ramp = max(8, int(0.0005 * sr))
        self.dil = int(0.00075 * sr)
        self.maxfill = int(0.010 * sr)

    def _repair(self, z: np.ndarray, s: int, e: int) -> None:
        """Fill z[s:e] in place (indices in the context+block buffer)."""
        L = e - s
        order = 16
        left = z[max(0, s - 256): s]
        if L > self.maxfill or len(left) < 64:
            g = np.ones(L)                                 # long crash: duck smoothly to -12 dB
            r = min(self.ramp, L // 2)
            if r > 0:
                g[:r] = np.linspace(1, 0.25, r)
                g[-r:] = np.linspace(0.25, 1, r)
            g[r:L - r] = 0.25
            z[s:e] *= g
            return
        a = _lpc(left, order)
        if a is None:
            return
        fwd = _predict(left, a, L)
        right = z[e: e + 256]
        if len(right) >= 64:
            ab = _lpc(right[::-1], order)
            bwd = _predict(right[::-1], ab, L)[::-1] if ab is not None else fwd
            w = np.linspace(1, 0, L)
            fill = w * fwd + (1 - w) * bwd
        else:
            fill = fwd
        r = min(self.ramp, max(1, L // 3))
        fade = np.ones(L)
        fade[:r] = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, r))
        fade[-r:] = fade[:r][::-1]
        z[s:e] = fade * fill + (1 - fade) * z[s:e]

    def process(self, x):
        n = len(x)
        d = np.abs(self.hp(x))
        m = np.abs(self.mid(x))
        self.sig.append(float(np.median(d)))
        sigma = float(np.median(self.sig)) / 0.6745 + 1e-9
        thr = max(self.params["threshold"] * self.adapt * sigma, undb(-66))
        hits = d > thr
        events = 0
        z = np.concatenate([self.hist, x])
        if hits.any():
            # broadband confirmation: mid band must also jump (vs its slow level) within ±1 ms
            k = max(1, int(0.001 * self.sr))
            mid_env = np.convolve(m, np.ones(2 * k + 1) / (2 * k + 1), mode="same")
            idx = np.flatnonzero(hits)
            idx = idx[mid_env[idx] > 2.5 * self.mid_lvl]
            if len(idx):
                # impulses are SHORT: the >2.5 kHz band must be quiet in the 10 ms around the hit (excluding ±1 ms);
                # sibilants and sharp syllable onsets stay loud for tens of ms and are left alone
                d2 = d * d
                w10, w2 = int(0.010 * self.sr), int(0.002 * self.sr)
                s10 = np.convolve(d2, np.ones(w10), mode="same")
                s2 = np.convolve(d2, np.ones(w2), mode="same")
                ring = np.sqrt(np.maximum(s10 - s2, 0) / (w10 - w2))
                idx = idx[ring[idx] < thr / 4]
            if len(idx):
                hm = np.zeros(n)
                hm[idx] = 1.0
                mask = np.convolve(hm, np.ones(2 * self.dil + 1), mode="same") > 0
                edges = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
                starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
                events = len(starts)
                for s0, e0 in zip(starts, ends):
                    self._repair(z, s0 + self.CTX, e0 + self.CTX)
        self.mid_lvl = 0.98 * self.mid_lvl + 0.02 * float(np.mean(m) + 1e-7)
        y = z[self.CTX:].copy()
        self.hist = z[-self.CTX:]
        self.rate = 0.9 * self.rate + 0.1 * (events / (n / self.sr))
        # rate cap: real crashes rarely exceed ~15/s; beyond that we are false-triggering -> raise the bar
        if self.rate > 15:
            self.adapt = min(4.0, self.adapt * 1.05)
        elif self.rate < 3:
            self.adapt = max(1.0, self.adapt * 0.998)
        self.activity = min(1.0, self.rate / 10)
        self.text = f"{self.rate:.1f} repairs/s · {self.params['threshold'] * self.adapt:.1f}σ" + (
            "  (raised: too many false hits)" if self.adapt > 1.3 else "")
        return y


NoiseBlanker = CrashRepair   # backwards-compatible name


class SpectralNR(Block):
    """STFT Wiener noise reduction with minimum-statistics noise tracking.

    Always buffers (constant latency = N samples) even when disabled, so RAW/PROCESSED stay aligned.
    N = 2048 (23 Hz bins, hop 1024 = 50 % overlap, ~21 ms): fine enough to see a deep male voice's harmonics apart, which the
    HARMONIC COMB needs (SPEECH PATTERN): while the pitch tracker hears a voice, the bins between its harmonics,
    where only static lives, are pushed down a further `comb_db` (scaled by how sure the tracker is; reduced over
    music, off on unvoiced sounds). `shape_w` (set by the engine from the long-term speech-vs-pause spectrum) makes
    NR lighter where the voice actually sits and harder where only static is.
    """
    key, name = "nr", "SPECTRAL NR"
    N, H = 2048, 1024
    MS_BIAS = 2.0                # min-stats bias: on white noise the estimate is 0.71 x the true mean (0.72 at the old N 1024)
    COMB_TOP = 3000.0            # Hz: harmonics above this are too smeared by pitch glide to comb safely

    def __init__(self, sr: int) -> None:
        super().__init__(sr)
        # focus band (FAINT SIGNAL): NR is lighter inside focus_lo..focus_hi (doesn't smear a faint program) and
        # stronger outside it, by `focus_relief` (0 = off, 0.5 = half / one-and-a-half times the strength)
        self.params = {"strength": 1.0, "max_atten_db": 14.0, "focus_lo": 0.0, "focus_hi": 0.0, "focus_relief": 0.0,
                       "comb_db": 7.0}
        # SPEECH PATTERN hand-off, set by the engine each block: tracked pitch (Hz, 0 = unvoiced), how sure (0..1),
        # and how much of the program is music (the comb would strip it)
        self.f0 = 0.0
        self.vconf = 0.0
        self.music = 0.0
        self.comb_depth = 0.0          # smoothed applied depth (dB), for the status text / tests
        self.shape_w = None            # per-bin NR weight from the speech-vs-pause spectrum (None = flat)
        self._focus_key = None
        self._focus_w = None
        self.win = np.sqrt(np.hanning(self.N + 1)[:-1]).astype(np.float64)
        self.ola = 2.0 * self.H / self.N            # sqrt-Hann in and out sums to N / (2H) at hop H
        self.fps = sr / self.H                       # frames per second: every time constant below is set from it
        self.RISE = 10 ** (3 / 10 / (2 * self.fps))  # minimum statistics rise: +3 dB per 2 s
        self.gap_a = 0.985 ** (512 / self.H)         # speech-gap noise follow: ~1 s
        self.inbuf = np.zeros(self.N)
        self.outbuf = np.zeros(self.N)
        self.pending = np.zeros(0)
        self.out_q = np.zeros(self.H)  # pre-fill so arbitrary block sizes never underrun
        nb = self.N // 2 + 1
        self.noise = np.full(nb, 1e-6)
        self.minp = np.full(nb, 1e-6)
        self.psmooth = np.full(nb, 1e-6)
        self.gain = np.ones(nb)
        self.frames = 0
        self.atten_db = 0.0
        self.learn_req = False
        # speech-aware noise tracking (fed by the chain from the Silero VAD) + decision-directed SNR
        self.vad_prob: float | None = None
        self.prog_prob: float | None = None
        self.noise_gap: np.ndarray | None = None
        self.gap_age = 10**6
        self.g_prev = np.ones(nb)
        self.gamma_prev = np.ones(nb)
        self.feq: "FadeEQ | None" = None          # fade equaliser shares this STFT
        self.freqs = np.fft.rfftfreq(self.N, 1 / sr)
        self._lfreq = np.maximum(self.freqs, 1.0)
        # TIME FILTER hand-off (set by the chain each block): `ref` = the audio before the TIME FILTER, `tmode` =
        # "gate" (it is passing only tones + ticks: learn the noise from `ref`, leave the clean output alone) or
        # "voice" (announcement: real speech NR, with the noise learned from the hiss between the ticks just before)
        self.ref: np.ndarray | None = None
        self.tmode: str | None = None
        self.ref_pending = np.zeros(0)
        self.ref_inbuf = np.zeros(self.N)

    @property
    def latency(self) -> int:
        # prefill (H) + overlap-add delay (N - H)
        return self.N

    def learn(self) -> None:
        self.learn_req = True

    def _focus_weights(self):
        p = self.params
        key = (p.get("focus_lo"), p.get("focus_hi"), p.get("focus_relief"))
        if key != self._focus_key:
            self._focus_key = key
            lo, hi, r = float(key[0] or 0), float(key[1] or 0), float(np.clip(key[2] or 0, 0.0, 0.8))
            if hi > lo > 0 and r > 0:
                inside = (self.freqs >= lo) & (self.freqs <= hi)
                self._focus_w = np.where(inside, 1.0 - r, 1.0 + r)
            else:
                self._focus_w = 1.0
        return self._focus_w

    VOICE_STRENGTH, VOICE_ATTEN_DB = 1.3, 18.0     # time-station announcements: weak speech in full hiss

    def _comb(self, P: np.ndarray) -> np.ndarray | float:
        """HARMONIC COMB gain for this frame (1.0 = none). The tracker's pitch is ~20 ms old and from a coarser
        FFT, so it is refined here on this frame's own spectrum (±4 %, harmonics up to 2 kHz); between the
        harmonics the gain falls to -comb_db × confidence. Lobes widen with frequency (pitch glide smears the high
        harmonics), and nothing above COMB_TOP or below 0.7 × F0 is touched."""
        depth_db = float(self.params.get("comb_db") or 0.0) * float(np.clip(self.vconf, 0, 1)) * (1 - 0.7 * float(np.clip(self.music, 0, 1)))
        self.comb_depth = 0.6 * self.comb_depth + 0.4 * (depth_db if self.f0 > 0 else 0.0)
        if self.comb_depth < 0.3 or self.f0 <= 0:
            return 1.0
        f0s = self.f0 * (1 + np.linspace(-0.04, 0.04, 17))
        k = np.arange(1, int(2000 // self.f0) + 1)
        idx = np.clip(np.round(np.outer(f0s, k) / (self.sr / self.N)).astype(int), 0, len(P) - 1)
        lp = np.log(P + EPS)
        f0 = float(f0s[int(np.argmax(lp[idx].sum(axis=1)))])
        f = self._lfreq
        d = np.abs(f - f0 * np.round(f / f0))                    # distance to the nearest harmonic
        sig = np.maximum(25.0, 0.018 * f)
        m = np.exp(-0.5 * (d / sig) ** 2)
        floor = undb(-self.comb_depth)
        g = floor + (1 - floor) * m
        g[(f < 0.7 * f0) | (f > self.COMB_TOP)] = 1.0
        return g

    def _frame(self, frame: np.ndarray, ref_frame: np.ndarray | None = None) -> np.ndarray:
        X = np.fft.rfft(frame * self.win)
        P = np.abs(X) ** 2
        # noise is tracked on the reference when the TIME FILTER has gated the signal (its silence between ticks
        # would otherwise pull the noise estimate to ~0, and NR then did nothing when the announcement came)
        Pt = np.abs(np.fft.rfft(ref_frame * self.win)) ** 2 if ref_frame is not None else P
        self.psmooth = Pt.copy() if self.frames == 0 else 0.7 * self.psmooth + 0.3 * Pt
        if self.frames == 0:
            self.minp = self.psmooth / 2.0
        if self.learn_req:
            self.minp = self.psmooth / 2.0
            self.learn_req = False
        # minimum statistics: follow drops immediately, rise slowly (~ +3 dB / 2 s);
        # the minimum of a smoothed periodogram under-estimates the mean noise -> bias factor MS_BIAS
        self.minp = np.where(self.psmooth < self.minp, self.psmooth, self.minp * self.RISE)
        noise_ms = self.minp * self.MS_BIAS
        # in speech gaps (VAD) follow the real noise quickly (~1 s): on SW the hiss rises and falls with fades
        if self.vad_prob is not None and self.vad_prob < 0.25:
            self.noise_gap = self.psmooth.copy() if self.noise_gap is None else self.gap_a * self.noise_gap + (1 - self.gap_a) * self.psmooth
            self.gap_age = 0
        else:
            self.gap_age += 1
        if self.noise_gap is not None and self.gap_age < 4 * self.fps:
            self.noise = np.minimum(self.noise_gap, noise_ms * 3.0)   # never trust a gap estimate 5 dB above min-stats
        else:
            self.noise = noise_ms
        self.frames += 1
        g_total = None
        tmode = self.tmode if ref_frame is not None else None
        if tmode == "gate":
            self.gain[:] = 1.0              # TIME FILTER output is already clean tones + ticks: nothing to remove
            self.g_prev[:] = 1.0
            self.gamma_prev = P / (self.noise + EPS)
        elif self.enabled and self.frames > 10:
            strength, atten = self.params["strength"], self.params["max_atten_db"]
            if tmode == "voice":
                strength, atten = max(strength, self.VOICE_STRENGTH), max(atten, self.VOICE_ATTEN_DB)
            floor = undb(-atten)
            gamma = P / (self.noise + EPS)                               # a-posteriori SNR
            xi = 0.98 * self.g_prev**2 * self.gamma_prev + 0.02 * np.maximum(gamma - 1.0, 0.0)   # decision-directed a-priori SNR
            w = self._focus_weights()
            if self.shape_w is not None and len(self.shape_w) == len(P):
                w = w * self.shape_w
            g = xi / (xi + strength * w)
            g = np.clip(g, floor, 1.0)
            if tmode is None:
                g = np.maximum(g * self._comb(P), undb(-atten - float(self.params.get("comb_db") or 0.0)))
            self.gain = 0.5 * self.gain + 0.5 * g
            self.g_prev, self.gamma_prev = g, gamma
            g_total = self.gain
        else:
            self.gain[:] = 1.0
        if self.feq is not None and self.feq.enabled and self.frames > 10 and tmode is None:
            ge = self.feq.frame_gain(P, self.noise, self.prog_prob, self.freqs, self.H / 512)
            g_total = ge if g_total is None else g_total * ge
        if g_total is not None:
            Y = X * g_total
            w = P.sum() + EPS
            self.atten_db = -10 * math.log10(max(float((P * g_total**2).sum() / w), 1e-6))
        else:
            Y = X
            self.atten_db = 0.0
        return np.fft.irfft(Y, self.N) * self.win * self.ola

    def process(self, x):
        ref = self.ref if self.ref is not None and len(self.ref) == len(x) else None
        if ref is None:
            self.ref_pending = np.zeros(0)
        else:
            if len(self.ref_pending) != len(self.pending):     # (re)start in step with the signal's hops
                self.ref_pending = self.pending.copy()
                self.ref_inbuf = self.inbuf.copy()
            self.ref_pending = np.concatenate([self.ref_pending, ref])
        self.pending = np.concatenate([self.pending, x])
        out_chunks = [self.out_q]
        while len(self.pending) >= self.H:
            hop = self.pending[: self.H]
            self.pending = self.pending[self.H:]
            self.inbuf = np.concatenate([self.inbuf[self.H:], hop])
            rf = None
            if ref is not None:
                self.ref_inbuf = np.concatenate([self.ref_inbuf[self.H:], self.ref_pending[: self.H]])
                self.ref_pending = self.ref_pending[self.H:]
                rf = self.ref_inbuf
            y = self._frame(self.inbuf, rf)
            self.outbuf = np.concatenate([self.outbuf[self.H:], np.zeros(self.H)]) + y
            out_chunks.append(self.outbuf[: self.H].copy())
            self.outbuf[: self.H] = 0  # consumed (kept zero; shifted next time)
        allout = np.concatenate(out_chunks)
        res, self.out_q = allout[: len(x)], allout[len(x):]
        if len(res) < len(x):  # should not happen after prefill
            res = np.concatenate([res, np.zeros(len(x) - len(res))])
        self.activity = min(1.0, self.atten_db / 12) if self.enabled else 0.0
        vad = "" if self.vad_prob is None else ("  · speech" if self.vad_prob > 0.5 else "  · learning noise (gap)")
        self.text = (f"removing {self.atten_db:.1f} dB hiss{vad}" if self.enabled else "standby (tracking noise)")
        if self.enabled and self.comb_depth >= 0.5 and self.f0 > 0:
            self.text += f" · comb −{self.comb_depth:.0f} dB @ {self.f0:.0f} Hz"
        if ref is not None and self.tmode == "gate":
            self.text = "TIME FILTER is cleaning: learning the hiss between ticks for the next announcement"
        elif ref is not None and self.tmode == "voice":
            self.text = f"announcement: removing {self.atten_db:.1f} dB hiss (learned between the ticks)"
        return res


class FadeEQ(Block):
    """Selective-fading equaliser. On shortwave the ionosphere delivers several copies of the signal that
    interfere, so notches sweep through the audio and it goes thin / hollow / bassy for seconds at a time.
    This compares the short-term spectral shape of speech (≈0.3 s) with its long-term shape (≈20 s) in 12
    bands and gently restores the long-term tone (bounded, only where the band is above the noise).
    Runs inside the SPECTRAL NR's STFT, so it costs almost nothing."""
    key, name = "fadeeq", "FADE EQUALIZER"
    EDGES = np.geomspace(150, 3600, 13)

    def __init__(self, sr: int) -> None:
        super().__init__(sr)
        self.params = {"depth_db": 6.0}
        nb = len(self.EDGES) - 1
        self.st = np.zeros(nb)
        self.lt = np.zeros(nb)
        self.corr = np.zeros(nb)
        self.n_lt = 0
        self.centers = np.sqrt(self.EDGES[:-1] * self.EDGES[1:])
        self._map = None

    def frame_gain(self, P, noise, vad, freqs, k: float = 1.0) -> np.ndarray:
        """`k`: NR hop / 512 (its time constants were set at 93.75 frames / s)."""
        nb = len(self.st)
        if self._map is None or len(self._map) != len(freqs):
            m = np.digitize(freqs, self.EDGES) - 1
            self._valid = (m >= 0) & (m < nb)
            self._map = m
        mv = self._map[self._valid]
        Bp = np.bincount(mv, P[self._valid], minlength=nb) + EPS
        Bn = np.bincount(mv, noise[self._valid], minlength=nb) + EPS
        speech = vad is None or vad > 0.5
        if speech:
            a_st = 0.95 ** k
            self.st = Bp if not self.st.any() else a_st * self.st + (1 - a_st) * Bp
            a = (0.999 if self.n_lt * k > 300 else 0.98) ** k
            self.lt = Bp if not self.lt.any() else a * self.lt + (1 - a) * Bp
            self.n_lt += 1
            if self.n_lt * k > 100:
                d = 10 * np.log10(self.lt / self.st)
                d -= np.median(d)                               # shape only; loudness is the leveler's job
                dep = self.params["depth_db"]
                d = np.clip(d, -dep * 0.6, dep)
                d[(self.st / Bn) < 2.0] = 0.0                     # don't boost bands that are just noise
                a_c = 0.93 ** k
                self.corr = a_c * self.corr + (1 - a_c) * d
        else:
            self.corr *= 0.995 ** k
        self.activity = min(1.0, float(np.mean(np.abs(self.corr))) / max(1.0, self.params["depth_db"] / 2))
        worst = int(np.argmax(np.abs(self.corr)))
        self.text = (f"restoring {self.corr[worst]:+.1f} dB @ {self.centers[worst]/1000:.1f} kHz" if abs(self.corr[worst]) > 0.5
                     else "tone steady") + ("" if speech else "  (holding: no speech)")
        gdb = np.interp(freqs, self.centers, self.corr, left=0.0, right=0.0)
        return 10 ** (gdb / 20)

    def process(self, x):        # the work happens in SpectralNR._frame
        return x


class LMSEnhancer(Block):
    """Block-normalized LMS adaptive line enhancer ("DSP NR" of classic ham rigs)."""
    key, name = "lms", "LMS ENHANCER"

    def __init__(self, sr: int) -> None:
        super().__init__(sr)
        self.params = {"taps": 48, "delay": 24, "mu": 0.05, "mix": 0.7}
        self.rebuild()

    def rebuild(self) -> None:
        self.w = np.zeros(int(self.params["taps"]))
        self.hist = np.zeros(int(self.params["taps"]) + int(self.params["delay"]))

    def process(self, x):
        L, D = len(self.w), int(self.params["delay"])
        buf = np.concatenate([self.hist, x])          # hist has L + D samples
        # for output n (buf index n+L+D) the reference taps are buf[n+1 .. n+L] (i.e. delayed by >= D),
        # newest first
        idx = np.arange(len(x))[:, None] + 1 + np.arange(L)[None, ::-1]
        Xm = buf[idx]
        yhat = Xm @ self.w
        e = x - yhat
        norm = float(np.sum(Xm * Xm) / len(x)) + 1e-6
        self.w += self.params["mu"] * (Xm.T @ e) / (len(x) * norm)
        self.w = np.clip(self.w, -2, 2)
        self.hist = buf[-(L + D):]
        m = self.params["mix"]
        y = m * yhat + (1 - m) * x
        pe = float(np.mean(e**2)) + EPS
        px = float(np.mean(x**2)) + EPS
        red = max(0.0, 10 * math.log10(px / max(float(np.mean(y**2)), EPS)))
        self.activity = min(1.0, max(0.0, 1 - pe / px) + 0.1)
        self.text = f"predicting {100*max(0.0, 1-pe/px):.0f}% of signal  −{red:.1f} dB"
        return y


class _EnvelopeDyn(Block):
    """Shared chunk-based envelope follower (vectorised over 1 ms chunks)."""

    chunk_ms = 1.0

    def _gain_curve(self, levels: np.ndarray) -> np.ndarray:
        raise NotImplementedError

    def __init__(self, sr):
        super().__init__(sr)
        self.cn = max(1, int(sr * self.chunk_ms / 1000))
        self.env = 0.01
        self.g_prev = 1.0
        self.gr_db = 0.0

    def _follow(self, x, attack_ms, release_ms, rms=False):
        n = len(x) // self.cn * self.cn
        chunks = x[:n].reshape(-1, self.cn) if n else np.zeros((0, self.cn))
        lv = np.sqrt(np.mean(chunks**2, axis=1)) if rms else np.max(np.abs(chunks), axis=1) if len(chunks) else np.array([])
        aa = math.exp(-self.chunk_ms / max(attack_ms, 0.1))
        ar = math.exp(-self.chunk_ms / max(release_ms, 0.1))
        out = np.empty_like(lv)
        e = self.env
        for i, v in enumerate(lv):
            c = aa if v > e else ar
            e = c * e + (1 - c) * v
            out[i] = e
        self.env = e
        return out, n

    def _apply(self, x, gains, n):
        if len(gains) == 0:
            return x * self.g_prev
        pts = np.concatenate([[self.g_prev], gains])
        xs = np.concatenate([[0], (np.arange(len(gains)) + 1) * self.cn]) - 1
        g = np.interp(np.arange(len(x)), xs, pts)
        self.g_prev = float(gains[-1])
        return x * g


GAP_MIN_LA = 0.12   # pause suppression needs at least this much lookahead (word starts must not be clipped)


class SmartLeveler(_EnvelopeDyn):
    """Fade leveler that does not pump hiss.

    The Eton's own AGC already rides the carrier, so on a fade the *hiss* comes up while loudness barely
    changes. A plain AGC then turns the gaps between words (pure noise) up too. This one:
      - only raises gain while the VAD says someone is speaking/singing; in gaps and in deep fades it holds
        (it may still turn down), so noise is never pumped up;
      - uses a lookahead delay (up to ~250 ms) so it turns down *before* a loud burst arrives;
      - ramps up gently (release set from the measured fade period);
      - GAP SUPPRESSION (SPEECH PATTERN): while a station is talking, the static in the pauses between words and
        phrases is pushed down `gap_db` (most of what you hear as "static on the line" sits there). It only starts
        once the pause has lasted longer than the lookahead (the delayed audio is then in the pause too) and comes
        back within one block when speech returns, i.e. ~200 ms before that audio plays: word starts aren't
        clipped. Off for music (it fills the pauses), time stations, and without the lookahead."""
    key, name = "agc", "SMART LEVELER"

    def __init__(self, sr):
        super().__init__(sr)
        self.params = {"target_db": -20.0, "max_gain_db": 18.0, "attack_ms": 5.0, "release_ms": 800.0, "gap_db": 7.0}
        self.lookahead = 0            # samples; set by the chain
        self.gate_prob: float | None = None   # voice / program present (speech detector + pitch tracker), set by the chain
        self.gap_ok = False                   # a talking station right now (set by the engine via the chain)
        self.gap_run = 0.0                    # seconds since the voice was last heard
        self.gap_g = 1.0                      # applied pause gain
        self.delay = Delay(0)
        self.vad_prob: float | None = None
        self.blk_rms: deque[float] = deque(maxlen=150)    # ~3 s of block RMS for the deep-fade test
        self.g = 1.0
        self.held = False

    def process(self, x):
        if len(self.delay.buf) != self.lookahead:
            self.delay = Delay(self.lookahead)
        r = float(np.sqrt(np.mean(x**2)) + 1e-9)
        self.blk_rms.append(r)
        floor = float(np.percentile(self.blk_rms, 10)) if len(self.blk_rms) > 20 else 0.0
        gap = self.vad_prob is not None and self.vad_prob < 0.35
        deep = r < floor * 2.0 and len(self.blk_rms) > 20
        self.held = gap or deep
        env, n = self._follow(x, self.params["attack_ms"], 60.0, rms=True)
        tgt = undb(self.params["target_db"])
        gmax = undb(self.params["max_gain_db"])
        want = np.clip(tgt / np.maximum(env, 1e-6), 1 / 8, gmax)
        up = 10 ** ((3000.0 / max(self.params["release_ms"], 50.0)) / 20 / 1000 * self.chunk_ms)   # dB/s up-rate per chunk
        out = np.empty_like(want)
        g = self.g
        for i, w in enumerate(want):
            if w < g:
                g = max(w, g * 0.7)            # down fast (lookahead hides the attack)
            elif not self.held:
                g = min(w, g * up)
            out[i] = g
        self.g = g
        xd = self.delay(x)
        y = self._apply(xd, out, n) if len(out) else xd * self.g
        y = self._gap(y)
        self.gr_db = db(self.g)
        self.activity = min(1.0, abs(self.gr_db) / 18)
        self.text = (f"gain {self.gr_db:+.1f} dB · " + ("HOLD (gap)" if gap else "HOLD (deep fade)" if deep else "riding")
                     + (f" · LA {self.lookahead / self.sr * 1000:.0f} ms" if self.lookahead else "")
                     + (f" · pauses {db(self.gap_g):.0f} dB" if self.gap_g < 0.95 else ""))
        return np.clip(y, -1.2, 1.2)

    GAP_PRE, GAP_POST = 0.06, 0.10   # s of quiet needed before / after the audio being played to count as a pause

    def _gap(self, y: np.ndarray) -> np.ndarray:
        n = len(y)
        gp = self.gate_prob
        quiet = not (gp is not None and gp >= 0.35)
        self.gap_run = self.gap_run + n / self.sr if quiet else 0.0
        bd = n / self.sr
        la = self.lookahead / self.sr
        hist = self.__dict__.setdefault("_quiet", deque(maxlen=200))
        hist.append(quiet)
        depth = float(self.params.get("gap_db") or 0.0)
        # The audio playing now is LA behind the detectors, so its future is already known: it's a pause when the
        # voice is absent from GAP_PRE before it until GAP_POST after it (syllable gaps from ~160 ms qualify). A word
        # starting later than that is caught by the next blocks with time to spare (the detectors react in ~60-80 ms).
        # weak station: when the detectors hear voice in less of the recent audio than talking normally fills
        # (~30 %), they are missing faint words: suppressing "pauses" would then push real speech down too. The depth
        # follows the coverage (full at ≥ 30 %, never below 30 % of gap_db).
        cover = 1.0 - float(np.mean(hist)) if len(hist) >= 100 else 0.3
        self.gap_scale = float(np.clip(cover / 0.3, 0.3, 1.0))
        depth *= self.gap_scale
        on = False
        if self.gap_ok and depth > 0 and la >= GAP_MIN_LA:
            a = int(round((la + self.GAP_PRE) / bd))
            b = max(0, int(round((la - self.GAP_POST) / bd)))
            if len(hist) > a:
                h = list(hist)
                on = all(h[len(h) - 1 - a: len(h) - b])
        tgt = undb(-depth) if on else 1.0
        g0 = self.gap_g
        if tgt >= g0:                                   # voice back: up within this block (audio is ~LA behind)
            g1 = tgt
        else:                                           # into a pause: down over ~60 ms
            g1 = max(tgt, g0 * undb(-depth * (n / self.sr) / 0.06))
        self.gap_g = g1
        if g0 == 1.0 and g1 == 1.0:
            return y
        return y * np.linspace(g0, g1, n, endpoint=False)


AGC = SmartLeveler   # backwards-compatible name


class SoftLimiter(Block):
    """Last stage: a 2 ms lookahead peak limiter so the PC output never clips after all the gain."""
    key, name, always_on = "limiter", "SOFT LIMITER", True
    LA_MS = 2.0

    def __init__(self, sr):
        super().__init__(sr)
        self.enabled = True
        self.params = {"ceiling_db": -1.0}
        self.cn = max(1, int(sr / 1000))
        self.la = int(self.LA_MS * sr / 1000) // self.cn * self.cn
        self.delay = Delay(self.la)
        self.g = 1.0
        self.pk_hist = np.zeros(self.la // self.cn)
        self.gr_db = 0.0

    def process(self, x):
        n = len(x) // self.cn * self.cn
        if n == 0:
            return self.delay(x) * self.g
        pk = np.max(np.abs(x[:n]).reshape(-1, self.cn), axis=1)
        allpk = np.concatenate([self.pk_hist, pk])
        k = len(self.pk_hist) + 1
        # peak over the lookahead window ahead of each (delayed) chunk
        win = np.lib.stride_tricks.sliding_window_view(allpk, k).max(axis=1)[: len(pk)]
        self.pk_hist = allpk[-(k - 1):] if k > 1 else self.pk_hist
        ceil = undb(self.params["ceiling_db"])
        want = np.minimum(1.0, ceil / np.maximum(win, 1e-9))
        rel = math.exp(-1.0 / 50.0)                       # ~50 ms release
        gains = np.empty_like(want)
        g = self.g
        for i, w in enumerate(want):
            g = w if w < g else w - (w - g) * rel      # instant down (lookahead), ~50 ms back up
            gains[i] = g
        self.g = g
        xd = self.delay(x)
        gi = np.repeat(gains, self.cn)
        if len(gi) < len(xd):
            gi = np.concatenate([gi, np.full(len(xd) - len(gi), g)])
        y = xd * gi
        self.gr_db = -db(float(np.min(gains)))
        self.activity = min(1.0, self.gr_db / 6)
        self.text = f"ceiling {self.params['ceiling_db']:.1f} dBFS" + (f"  limiting {self.gr_db:.1f} dB" if self.gr_db > 0.1 else "  idle")
        return y


class NeuralNR(Block):
    """AI speech enhancer (GTCRN, ~48k-parameter network, MIT licence) run locally with ONNX Runtime.
    Works at 16 kHz on 32 ms frames: the audio is resampled down, enhanced, and resampled back."""
    key, name = "neural", "NEURAL NR"
    N, H = 512, 256          # STFT at 16 kHz (as the model was trained)

    def __init__(self, sr):
        super().__init__(sr)
        self.params = {"mix": 0.8}
        self.sess = None
        self.load_error = ""
        self.last_ms = 0.0        # processing time of the last block (the engine's load guard watches this)
        self.too_slow = False     # set by the engine when this CPU can't run it in real time
        self._reset()

    def _reset(self):
        self.dn_sos = signal.butter(8, 7200, fs=self.sr, output="sos")
        self.dn_zi = np.zeros((self.dn_sos.shape[0], 2))
        self.up_zi = np.zeros((self.dn_sos.shape[0], 2))
        self.phase = 0
        self.win = np.sqrt(np.hanning(self.N + 1)[:-1]).astype(np.float32)
        self.inbuf = np.zeros(self.N, np.float32)
        self.outbuf = np.zeros(self.N, np.float32)
        self.pending = np.zeros(0, np.float32)
        self.out_q = np.zeros(self.H, np.float32)
        self.dry = Delay(self.latency)
        self.caches = None

    def __deepcopy__(self, memo):     # share the ONNX session (thread-safe), copy the state
        new = self.__class__.__new__(self.__class__)
        memo[id(self)] = new
        for k, v in self.__dict__.items():
            setattr(new, k, v if k == "sess" else copy.deepcopy(v, memo))
        return new

    def __getstate__(self):           # the ONNX session can't be pickled (the hunt worker skips racks using it)
        return {**self.__dict__, "sess": None}

    @property
    def latency(self) -> int:
        return self.N * 3        # 512 samples @16 kHz = 1536 @48 kHz

    @property
    def ready(self) -> bool:
        return self.sess is not None

    @property
    def available(self) -> bool:
        """Model file downloaded (it is loaded lazily the first time the module switches on)."""
        if self.sess is not None:
            return True
        from .neural import path
        return path().exists()

    def load(self) -> bool:
        if self.sess is not None:
            return True
        import time as _time
        if _time.monotonic() - getattr(self, "_last_try", -1e9) < 5:
            return False
        self._last_try = _time.monotonic()
        from .neural import load_session
        self.sess, self.load_error = load_session()
        if self.sess is not None:
            self._reset()
        return self.sess is not None

    def _frame(self, frame: np.ndarray) -> np.ndarray:
        X = np.fft.rfft(frame * self.win)
        inp = np.stack([X.real, X.imag], axis=-1).astype(np.float32)[None, :, None, :]   # (1,257,1,2)
        if self.caches is None:
            self.caches = [np.zeros([d if isinstance(d, int) else 1 for d in i.shape], np.float32)
                           for i in self.sess.get_inputs()[1:]]
        names = [i.name for i in self.sess.get_inputs()]
        outs = self.sess.run(None, {names[0]: inp, **{nm: c for nm, c in zip(names[1:], self.caches)}})
        self.caches = list(outs[1:])
        e = outs[0][0, :, 0, :]
        return (np.fft.irfft(e[:, 0] + 1j * e[:, 1], self.N) * self.win).astype(np.float32)

    def process(self, x):
        if not self.ready:
            self.activity, self.text = 0.0, ("model not downloaded: SYSTEM → AI MODELS" if not self.load_error else self.load_error)
            return x
        t0 = time.perf_counter()
        y = self._process(x)
        self.last_ms = (time.perf_counter() - t0) * 1000
        self.text += f" · {self.last_ms:.1f} ms/block"
        return y

    def _process(self, x):
        # 48k -> 16k
        f, self.dn_zi = signal.sosfilt(self.dn_sos, x, zi=self.dn_zi)
        d = f[self.phase::3].astype(np.float32)
        self.phase = (self.phase - len(x)) % 3
        self.pending = np.concatenate([self.pending, d])
        chunks = [self.out_q]
        while len(self.pending) >= self.H:
            hop, self.pending = self.pending[: self.H], self.pending[self.H:]
            self.inbuf = np.concatenate([self.inbuf[self.H:], hop])
            y = self._frame(self.inbuf)
            self.outbuf = np.concatenate([self.outbuf[self.H:], np.zeros(self.H, np.float32)]) + y
            chunks.append(self.outbuf[: self.H].copy())
            self.outbuf[: self.H] = 0
        allout = np.concatenate(chunks)
        e16, self.out_q = allout[: len(d)], allout[len(d):]
        # 16k -> 48k (zero-stuff + the same low-pass, gain 3); audio blocks are multiples of 3 samples
        up = np.zeros(len(x))
        slots = up[::3]
        slots[: len(e16)] = e16[: len(slots)]
        up[::3] = slots
        u, self.up_zi = signal.sosfilt(self.dn_sos, up * 3.0, zi=self.up_zi)
        dry = self.dry(x)
        m = float(self.params["mix"])
        y = m * u + (1 - m) * dry
        red = max(0.0, db(np.sqrt(np.mean(dry**2)) + EPS) - db(np.sqrt(np.mean(u**2)) + EPS))
        self.activity = min(1.0, red / 10)
        self.text = f"AI removing {red:.1f} dB noise · mix {m:.2f}"
        return y


class Compressor(_EnvelopeDyn):
    key, name = "comp", "COMPRESSOR"

    def __init__(self, sr):
        super().__init__(sr)
        self.params = {"threshold_db": -24.0, "ratio": 3.0, "makeup_db": 6.0, "attack_ms": 10.0, "release_ms": 150.0}

    def process(self, x):
        env, n = self._follow(x, self.params["attack_ms"], self.params["release_ms"], rms=True)
        lvl = 20 * np.log10(np.maximum(env, 1e-6))
        over = np.maximum(0.0, lvl - self.params["threshold_db"])
        gr = over * (1 - 1 / self.params["ratio"])
        gains = 10 ** ((self.params["makeup_db"] - gr) / 20)
        y = self._apply(x, gains, n)
        self.gr_db = float(gr[-1]) if len(gr) else 0.0
        self.activity = min(1.0, self.gr_db / 12)
        self.text = f"reducing {self.gr_db:.1f} dB  ratio {self.params['ratio']:.1f}:1"
        return y


class VoiceEQ(Block):
    key, name = "eq", "VOICE EQ"

    def __init__(self, sr):
        super().__init__(sr)
        self.params = {"presence_db": 4.0, "presence_hz": 2000.0, "treble_db": -3.0, "treble_hz": 4000.0}
        self.f = SosFilter(np.zeros((1, 6)))
        self.rebuild()

    def rebuild(self):
        sos = np.vstack([biquad_peak(self.params["presence_hz"], self.params["presence_db"], 0.9, self.sr),
                         biquad_highshelf(self.params["treble_hz"], self.params["treble_db"], self.sr)])
        self.f.set(sos)

    def process(self, x):
        y = self.f(x)
        self.activity = min(1.0, (abs(self.params["presence_db"]) + abs(self.params["treble_db"])) / 12)
        self.text = f"presence {self.params['presence_db']:+.0f} dB @ {self.params['presence_hz']/1000:.1f} kHz, treble {self.params['treble_db']:+.0f} dB"
        return y


class Delay:
    """Fixed sample delay line (keeps RAW aligned with processed path)."""

    def __init__(self, n: int) -> None:
        self.buf = np.zeros(n)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        if len(self.buf) == 0:
            return x
        z = np.concatenate([self.buf, x])
        self.buf = z[len(x):]
        return z[: len(x)]


class TimeFilter(Block):
    """TIME FILTER for time-signal stations (WWV / WWVH / CHU), driven by the hunt's TimeLock.

    Knows, sample by sample, what the station is sending (its schedule, shifted by the measured arrival offset):
      tone minutes  a ±4 Hz band-pass on the scheduled 440 / 500 / 600 Hz tone (≈ +25 dB on the tone vs 2.5 kHz of hiss)
      ticks         a ±150 Hz band-pass on the tick pitch, gated open only for each tick (2 ms raised-cosine edges):
                    a clean metronome, nothing in between; minute / hour marks get their full 800 ms (CHU 500 ms)
      voice / ID    steps aside for the speech chain, but blanks each tick (7 ms) so the clicks don't chop the words
    STRICT passes only tones + ticks; EMPHASIS adds the rest 20 dB down. Without a lock (or > 10 s after losing it)
    the block passes everything: a bad lock must never cause silence."""
    key, name = "timef", "TIME FILTER"
    EDGE_S = 0.002
    LOST_S = 10.0
    # WWV / WWVH stop the tone 10 ms before each tick until 25 ms after it: that 40 ms gap is what makes the tick
    # sound like a metronome "tock". The ±4 Hz tone filter rings straight through it, so the gap is re-cut here.
    TONE_GAP = (-0.010, 0.030)
    TICK_GAIN, TONE_GAIN = 2.0, 0.7     # ticks go out at full modulation, tones at half: keep the tick on top

    def __init__(self, sr: int) -> None:
        super().__init__(sr)
        self.params = {"mode": "strict", "station": "", "offset_s": 0.0, "locked": False, "tone_shift_hz": 0.0,
                       "voice": True, "voice_hold": False}
        self.t_lock = -1e9
        self.tone_f: SosFilter | None = None
        self.tone_hz = 0.0
        self.tick_f: SosFilter | None = None
        self.hour_f: SosFilter | None = None
        self.tick_hz = 0.0
        self.tick_gd = 0.0
        self.segment = ""
        self.rebuild()

    def set_lock(self, station: str | None, offset_s: float, locked: bool) -> None:
        """Called by the hunt (another thread) every ~2 s: plain attribute writes, read once per block."""
        self.params["station"] = station or ""
        self.params["offset_s"] = float(offset_s)
        self.params["locked"] = bool(locked)
        if locked:
            self.t_lock = time.monotonic()
        self.rebuild()

    def rebuild(self) -> None:
        from . import timestation as ts
        st = ts.STATIONS.get(self.params.get("station") or "")
        if st and st["tick_hz"] != self.tick_hz:
            self.tick_hz = st["tick_hz"]
            self.tick_f = SosFilter(signal.butter(2, [self.tick_hz - 150, self.tick_hz + 150], "bandpass",
                                                  fs=self.sr, output="sos"))
            self.hour_f = SosFilter(signal.butter(2, [st["hour_hz"] - 150, st["hour_hz"] + 150], "bandpass",
                                                  fs=self.sr, output="sos"))
            self.tick_gd = 0.003

    def _tone_filter(self, f: float) -> SosFilter:
        f = f + float(self.params.get("tone_shift_hz") or 0.0)
        if self.tone_f is None or abs(f - self.tone_hz) > 0.05:
            self.tone_hz = f
            self.tone_f = SosFilter(signal.butter(2, [f - 4.0, f + 4.0], "bandpass", fs=self.sr, output="sos"))
        return self.tone_f

    def process(self, x, t_start: float | None = None):
        from . import timestation as ts
        p = self.params
        key = p.get("station") or ""
        st = ts.STATIONS.get(key)
        fresh = p.get("locked") or (time.monotonic() - self.t_lock) < self.LOST_S
        if st is None or t_start is None or not fresh or self.tick_f is None:
            self.activity, self.segment = 0.05, "open"
            self.text = "open: no time-station lock yet (passes everything)" if st else "open: not a time station"
            return x
        n = len(x)
        sr = self.sr
        t = (t_start - float(p["offset_s"])) + np.arange(n) / sr          # station time of every sample
        frac = np.mod(t, 1.0)
        sec = np.mod(np.floor(t), 60).astype(int)
        s0, s1 = ts.segment(key, float(t[0])), ts.segment(key, float(t[-1]))
        if s0 == s1 or (s0["kind"] == s1["kind"] and s0["tone"] == s1["tone"] and sec[0] == sec[-1]):
            # the common case: the whole 20 ms block is in one segment of one second (no per-sample schedule lookups)
            kinds_s = np.full(n, s0["kind"], dtype=object)
            tones_s = np.full(n, float(s0["tone"] or 0.0))
            kinds = [s0["kind"]]
            tl = np.full(n, ts.tick_ms(key, int(sec[0])) / 1000.0)
            has_tick = np.full(n, ts.ticks_here(key, int(sec[0])))
        else:
            # a boundary inside the block: segment per millisecond (the schedule changes on ms boundaries)
            step = max(1, sr // 1000)
            kinds, tones = [], []
            for i in range(0, n, step):
                sg = ts.segment(key, float(t[i]))
                kinds.append(sg["kind"])
                tones.append(sg["tone"] or 0.0)
            kinds_s = np.repeat(np.array(kinds, dtype=object), step)[:n]
            tones_s = np.repeat(np.array(tones), step)[:n]
            tl = np.array([ts.tick_ms(key, int(x)) for x in sec[::step]]).repeat(step)[:n] / 1000.0
            has_tick = np.array([ts.ticks_here(key, int(x)) for x in sec[::step]]).repeat(step)[:n]
        # tick gate: open from just before each tick to its end + the band-pass delay
        is_mark = (kinds_s == "minute_mark") | (kinds_s == "hour_mark")
        tl = np.where(is_mark, st["mark_ms"] / 1000.0, tl)
        has_tick = has_tick | is_mark
        e = self.EDGE_S
        end = tl + self.tick_gd + 0.004
        pos = np.where(frac > 1 - e, frac - 1.0, frac)                  # time since tick start, just before = negative
        up = np.clip((pos + e) / e, 0.0, 1.0)
        down = np.clip((end + e - pos) / e, 0.0, 1.0)
        gate = 0.5 - 0.5 * np.cos(np.pi * np.minimum(up, down))
        gate = np.where(has_tick, gate, 0.0)
        voice = (kinds_s == "voice") | (kinds_s == "id")
        if p.get("voice_hold"):                 # YOU GUIDE holds the voice window open (speech still running)
            voice = np.ones(n, dtype=bool)
        y_tick = self.tick_f(x)
        y_hour = self.hour_f(x) if (kinds_s == "hour_mark").any() else np.zeros(n)
        ticks = np.where(kinds_s == "hour_mark", y_hour, y_tick) * gate
        f_now = float(tones_s[tones_s > 0][0]) if (tones_s > 0).any() else 0.0
        if f_now:
            g0, g1 = self.TONE_GAP
            pg = np.where(frac > 1 + g0 - e, frac - 1.0, frac)            # time since tick start, gap-wide wrap
            gin = np.clip((g0 - pg) / e, 0.0, 1.0) + np.clip((pg - g1) / e, 0.0, 1.0)     # 1 outside the gap
            tgate = np.where(has_tick, 0.5 - 0.5 * np.cos(np.pi * np.clip(gin, 0.0, 1.0)), 1.0)
            y_tone = self._tone_filter(f_now)(x) * (tones_s > 0) * tgate * self.TONE_GAIN
        else:
            y_tone = np.zeros(n)
        keep = y_tone + self.TICK_GAIN * ticks
        if p.get("mode") == "emphasis":
            keep = keep + 0.1 * x
        # voice / ID: everything passes except a 7 ms hole at each tick
        blank_end = tl + 0.004
        hole = has_tick & ((pos > -0.001) & (pos < np.minimum(blank_end, 0.012)))
        y_voice = np.where(hole, 0.0, x) if p.get("voice", True) else x
        y = np.where(voice, y_voice, keep)
        self.segment = kinds[-1]
        seg_txt = {"tone": f"TONE {f_now:.0f} Hz + ticks", "ticks": "TICKS only", "voice": "VOICE (ticks blanked)",
                   "id": "STATION ID (ticks blanked)", "fsk": "TICKS (time code muted)",
                   "minute_mark": "MINUTE MARK", "hour_mark": "HOUR MARK"}.get(self.segment, self.segment)
        self.activity = 0.9 if self.segment in ("tone", "ticks", "minute_mark", "hour_mark") else 0.5
        self.text = (f"{st['name']} · {seg_txt} · {p.get('mode', 'strict').upper()} · arrival "
                     f"{float(p['offset_s']) % 1 * 1000:.0f} ms" + ("" if p.get("locked") else " (holding lock)"))
        return y


# order in the rack (signal flow)
RACK_ORDER = [ToneClean, HighPass, HumBuzz, CrashRepair, HetNotch, BandPass, TimeFilter, SpectralNR, NeuralNR, FadeEQ,
              LMSEnhancer, SmartLeveler, Compressor, VoiceEQ, SoftLimiter]
PRE_KEYS = ("tones", "highpass", "hum", "blanker", "het", "bandpass", "timef")
POST_KEYS = ("lms", "agc", "comp", "eq", "limiter")


class Chain:
    """Full processing chain with RAW/PROCESSED crossfade and gain matching."""

    def __init__(self, sr: int, input_gain_db: float = 0.0) -> None:
        self.sr = sr
        self.input = InputGain(sr, input_gain_db)
        self.blocks: dict[str, Block] = {cls.key: cls(sr) for cls in RACK_ORDER}
        self.nr: SpectralNR = self.blocks["nr"]  # type: ignore[assignment]
        self.nr.feq = self.blocks["fadeeq"]        # type: ignore[assignment]
        self.neural: NeuralNR = self.blocks["neural"]  # type: ignore[assignment]
        # sensible smart defaults: detectors decide; AUTO switches each module on only when it helps
        for k in ("tones", "hum", "blanker", "het", "bandpass", "nr", "neural", "fadeeq", "agc"):
            self.blocks[k].auto = True
        self.blocks["highpass"].enabled = self.blocks["highpass"].auto = True
        self._neural_avail_t: tuple[float, bool] = (-1e9, False)
        self.pre_nr: np.ndarray | None = None
        self.vad_prob: float | None = None       # set per block by the engine (Silero VAD)
        self.speech_mode = False                 # a talking station (speech pattern): leveler suppresses the pauses
        self.gate_prob: float | None = None      # unsmoothed voice-present for the pause suppression (engine)
        self.program_prob: float | None = None   # VAD, or "program present" on music stations (leveler / fade EQ)
        self.lookahead_on = True
        self.lookahead_ms = 200.0
        self._lat = self.latency()
        self.raw_delay = Delay(self._lat)
        self.raw_mode = False
        self.gain_match = True
        self.mix = 0.0               # 0 = processed, 1 = raw
        self.fade_len = int(0.010 * sr)
        self.rms_raw = 1e-3
        self.rms_proc = 1e-3
        self.match_gain = 1.0
        self.block_ms: dict[str, float] = {}
        # sample-clock time (epoch s) of the next block's first sample: set by the engine each block (or once by an
        # offline user such as the hunt), advanced here; the TIME FILTER schedules ticks / tones from it
        self.t_next: float | None = None

    def set_protect(self, freqs) -> None:
        """Frequencies that are program, not interference (a time station's 440/500/600/1000/1200 Hz tones): the
        hum, tone-clean and whistle notches skip them whoever sets those notches (AUTO, the hunt, a recipe)."""
        fs = sorted(float(f) for f in (freqs or ()))
        for k in ("tones", "hum", "het"):
            b = self.blocks[k]
            if getattr(b, "protect", None) != fs:
                b.protect = fs
                b.rebuild()

    @property
    def protect(self) -> list[float]:
        return list(self.blocks["hum"].protect)

    def _run(self, key: str, y: np.ndarray) -> np.ndarray:
        b = self.blocks[key]
        if not b.enabled:
            b.activity, b.text = 0.0, "off"
            self.block_ms.pop(key, None)
            return y
        t0 = time.perf_counter()
        y = b.process(y, self.t_next) if key == "timef" else b.process(y)
        self._time(key, t0)
        return y

    def _time(self, key: str, t0: float) -> None:
        """Per-block cost (ms, smoothed) for /api/smart performance.blocks_ms: shows what eats the audio CPU."""
        ms = (time.perf_counter() - t0) * 1000
        self.block_ms[key] = 0.97 * self.block_ms.get(key, ms) + 0.03 * ms

    def latency(self) -> int:
        """Total processed-path delay (samples); the RAW path is delayed by the same amount for glitch-free A/B."""
        lat = self.nr.latency
        if self.neural.enabled and self.neural.ready:
            lat += self.neural.latency
        lev = self.blocks["agc"]
        if lev.enabled:
            lat += int(self.lookahead_ms * self.sr / 1000) if self.lookahead_on else 0
        if self.blocks["limiter"].enabled:
            lat += self.blocks["limiter"].la   # type: ignore[attr-defined]
        return lat

    def process(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Returns (output, raw_aligned, processed)."""
        x = np.asarray(x, dtype=np.float64)
        g = self.input.process(x)
        y = g
        prog = self.program_prob if self.program_prob is not None else self.vad_prob
        self.nr.vad_prob = self.vad_prob
        self.nr.prog_prob = prog
        lev = self.blocks["agc"]
        lev.vad_prob = prog                                               # type: ignore[attr-defined]
        lev.gate_prob = self.gate_prob if self.gate_prob is not None else self.vad_prob   # type: ignore[attr-defined]
        lev.gap_ok = self.speech_mode                                     # type: ignore[attr-defined]
        lev.lookahead = int(self.lookahead_ms * self.sr / 1000) if self.lookahead_on else 0   # type: ignore[attr-defined]
        for key in PRE_KEYS:
            if key == "timef":
                # cleaned of buzz / clicks / out-of-band hiss: what the speech detector listens to. Taken before the
                # TIME FILTER, whose STRICT gate would hide the announcements the detector has to hear
                self.pre_nr = y
            y = self._run(key, y)
        tf = self.blocks["timef"]
        seg = getattr(tf, "segment", "") if tf.enabled else ""
        if seg and seg != "open":       # TIME FILTER working: NR learns the noise from the audio before it
            self.nr.ref = self.pre_nr
            self.nr.tmode = "voice" if seg in ("voice", "id") or tf.params.get("voice_hold") else "gate"
        else:
            self.nr.ref, self.nr.tmode = None, None
        t0 = time.perf_counter()
        y = self.nr.process(y)          # always runs (latency constant); hosts the FADE EQUALIZER
        self._time("nr", t0)
        fe = self.blocks["fadeeq"]
        if not fe.enabled:
            fe.activity, fe.text = 0.0, "off"
        if self.neural.enabled:
            if not self.neural.ready:
                self.neural.load()
            y = self.neural.process(y)
        else:
            now = time.monotonic()
            if self._neural_avail_t[0] + 10 < now:                   # model-file check at most every 10 s
                self._neural_avail_t = (now, self.neural.available)
            self.neural.activity = 0.0
            self.neural.text = ("off · too slow for this CPU (switch ON to retry)" if self.neural.too_slow
                                else "off · model ready" if self._neural_avail_t[1] and not self.neural.load_error
                                else self.neural.load_error or "off · model not downloaded")
        for key in POST_KEYS:
            y = self._run(key, y)
        y = np.clip(y, -1.0, 1.0)
        lat = self.latency()
        if lat != self._lat:                      # a latency-changing block was toggled: re-align RAW
            self._lat = lat
            self.raw_delay = Delay(lat)
        raw = self.raw_delay(g)

        # loudness tracking for fair A/B
        self.rms_raw = 0.95 * self.rms_raw + 0.05 * float(np.sqrt(np.mean(raw**2)) + 1e-6)
        self.rms_proc = 0.95 * self.rms_proc + 0.05 * float(np.sqrt(np.mean(y**2)) + 1e-6)
        target_mg = float(np.clip(self.rms_proc / self.rms_raw, 0.25, 4.0)) if self.gain_match else 1.0
        self.match_gain = 0.9 * self.match_gain + 0.1 * target_mg
        raw_out = raw * self.match_gain if self.gain_match else raw

        target = 1.0 if self.raw_mode else 0.0
        if self.mix == target:
            out = raw_out if target == 1.0 else y
        else:
            step = 1.0 / self.fade_len
            ramp = self.mix + np.sign(target - self.mix) * step * np.arange(1, len(x) + 1)
            ramp = np.clip(ramp, 0.0, 1.0)
            out = ramp * raw_out + (1 - ramp) * y
            self.mix = float(ramp[-1])
        if self.t_next is not None:
            self.t_next += len(x) / self.sr
        return np.clip(out, -1.0, 1.0), raw, y

    def status(self) -> list[dict]:
        return [self.input.status()] + [self.blocks[c.key].status() for c in RACK_ORDER]

    def response_db(self, freqs: np.ndarray) -> np.ndarray:
        """Combined magnitude response (dB) of the enabled filters at `freqs`, including the
        spectral NR's current per-frequency gain - i.e. what the rack is doing to each frequency right now."""
        keys = ("tones", "highpass", "hum", "het", "bandpass", "eq")
        sig = tuple((k, b.enabled, repr(b.params)) for k, b in self.blocks.items() if k in keys)
        if getattr(self, "_resp_sig", None) != sig or len(getattr(self, "_resp_static", [])) != len(freqs):
            total = np.zeros(len(freqs))
            for key in keys:
                b = self.blocks[key]
                if not b.enabled:
                    continue
                if key in ("het", "tones"):
                    soss = [f.sos for f in b.filters.values()]
                else:
                    soss = [b.f.sos]
                for sos in soss:
                    _, h = signal.sosfreqz(sos, worN=freqs, fs=self.sr)
                    total += 20 * np.log10(np.maximum(np.abs(h), 1e-6))
            self._resp_sig, self._resp_static = sig, total
        resp = self._resp_static.copy()
        if self.nr.enabled and self.nr.frames > 10:
            nr_f = np.fft.rfftfreq(self.nr.N, 1 / self.sr)
            resp += np.interp(freqs, nr_f, 20 * np.log10(np.maximum(self.nr.gain, 1e-6)))
        if self.raw_mode:
            resp[:] = 0.0
        return np.clip(resp, -60, 24)
