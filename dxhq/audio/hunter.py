"""SIGNAL HUNT: keep looking for a station you *should* be able to hear but can't.

Runs whenever the audio is only noise (the speech detector has heard essentially nothing for 30 s and the
analyzer sees noise / noisy program with low SNR; dead air with no audio at all doesn't count). Stations the
schedule says should be audible right now (on air, path OPEN or MARGINAL) are shown as "expecting", but an empty
schedule no longer stops the hunt: lists are incomplete and the ionosphere doesn't read them.

Each run takes the last few seconds of real audio and, silently and offline, processes it through a series of
"isolation recipes" (tight voice band-pass + strong noise reduction, LMS line enhancer, wide music band, the
neural denoiser if downloaded...). Each result is scored for *evidence of a signal*:
    VAD   - how sure the speech detector is that someone is talking (top 20 % of 32 ms windows)
    MOD   - syllabic modulation ratio (2-8 Hz vs 10-25 Hz envelope energy) in the voice band
    FLAT  - how much less noise-like (spectrally flat) the voice band became
After a first sweep it refines the best recipe (band-pass edges, NR strength) on later runs.
If a recipe finds evidence it can be applied to the live rack (HUNT APPLY), and the event feed says so.

Every candidate is also compared with the CURRENT rack on the same audio, so a recipe is applied only when it
beats what you are already hearing.

Interval: 20 s at first; doubles after every empty run up to 90 s; back to 20 s when the frequency changes, when
evidence appears, or when a new station comes on air.
When real signal shows up on its own, the hunter hands back to SELF-TUNE and restores the AUTO modules (except on
a time station, where tick / tone scoring is reliable enough to keep refining).

EXPLORE (toggle): on pure static nothing can be measured, so every ~90 s the hunt puts the next isolation recipe
on the live rack for YOU to judge by ear (BETTER keeps it and stops the rotation for 10 min, WORSE bans it).
TRY NEW (button) does the same on demand.

TIME STATIONS (WWV / WWVH / CHU / BPM / RWM...): seconds ticks and steady tones are found far below the noise by
folding the tick band at exactly 1 s and by narrow (2 Hz) tone lines; recipes are scored on those, so the hunt
can optimise a time station it can barely hear, without the speech detector.

AI EAR (when switched on): if there is a hint of a station and the program is speech, Whisper listens to the best
recipe and to the current rack and its word confidence is added to the score.
"""
from __future__ import annotations

import copy
import threading
import time
from collections import deque

import numpy as np
from scipy import signal

from . import offline

RECIPES = [
    ("voice · narrow + strong NR", {"highpass": {"enabled": True, "params": {"cutoff": 250.0}},
                                    "bandpass": {"enabled": True, "params": {"low": 300.0, "high": 2700.0}},
                                    "nr": {"enabled": True, "params": {"strength": 1.6, "max_atten_db": 20.0}},
                                    "hum": {"enabled": True}, "tones": {"enabled": True}}),
    ("voice · very tight + max NR + LMS", {"highpass": {"enabled": True, "params": {"cutoff": 350.0}},
                                           "bandpass": {"enabled": True, "params": {"low": 400.0, "high": 2000.0}},
                                           "nr": {"enabled": True, "params": {"strength": 2.0, "max_atten_db": 24.0}},
                                           "lms": {"enabled": True, "params": {"mu": 0.05, "mix": 0.6}},
                                           "hum": {"enabled": True}, "tones": {"enabled": True}}),
    ("voice · LMS line enhancer", {"bandpass": {"enabled": True, "params": {"low": 300.0, "high": 3000.0}},
                                   "lms": {"enabled": True, "params": {"mu": 0.05, "mix": 0.85}},
                                   "nr": {"enabled": True, "params": {"strength": 1.2, "max_atten_db": 16.0}},
                                   "hum": {"enabled": True}}),
    # SPEECH PATTERN isolation: the harmonic comb keeps the voice's harmonics and cuts the static between them
    ("voice · pitch comb strong", {"bandpass": {"enabled": True, "params": {"low": 250.0, "high": 3200.0}},
                                   "nr": {"enabled": True, "params": {"strength": 1.3, "max_atten_db": 18.0, "comb_db": 12.0}},
                                   "hum": {"enabled": True}}),
    ("voice · pitch comb gentle + wide", {"bandpass": {"enabled": True, "params": {"low": 200.0, "high": 3800.0}},
                                          "nr": {"enabled": True, "params": {"strength": 1.0, "max_atten_db": 14.0, "comb_db": 5.0}},
                                          "hum": {"enabled": True}}),
    ("music · wide + gentle NR", {"highpass": {"enabled": True, "params": {"cutoff": 120.0}},
                                  "bandpass": {"enabled": True, "params": {"low": 150.0, "high": 4000.0}},
                                  "nr": {"enabled": True, "params": {"strength": 1.0, "max_atten_db": 14.0}},
                                  "hum": {"enabled": True}, "tones": {"enabled": True}}),
    ("music · full band + light NR", {"highpass": {"enabled": True, "params": {"cutoff": 80.0}},
                                      "bandpass": {"enabled": True, "params": {"low": 100.0, "high": 4800.0}},
                                      "nr": {"enabled": True, "params": {"strength": 0.7, "max_atten_db": 10.0}},
                                      "blanker": {"enabled": True, "params": {"threshold": 11.0}},
                                      "lms": {"enabled": False}, "neural": {"enabled": False},
                                      "hum": {"enabled": True}}),
    ("AI · neural denoiser", {"bandpass": {"enabled": True, "params": {"low": 250.0, "high": 3500.0}},
                              "neural": {"enabled": True, "params": {"mix": 1.0}},
                              "nr": {"enabled": True, "params": {"strength": 0.8, "max_atten_db": 12.0}}}),
]
# Time stations: seconds ticks (WWV 1000 Hz, WWVH 1200 Hz, CHU/BPM 1000 Hz), steady 440/500/600 Hz tones, and a
# voice announcement every minute. Steady tones are exactly what noise reduction learns as "noise", so NR stays
# gentle; the LMS line enhancer lifts periodic tones; narrow bands trade the voice for tick / tone clarity.
TIME_RECIPES = [
    ("time · voice band + gentle NR", {"highpass": {"enabled": True, "params": {"cutoff": 200.0}},
                                       "bandpass": {"enabled": True, "params": {"low": 300.0, "high": 2600.0}},
                                       "nr": {"enabled": True, "params": {"strength": 0.7, "max_atten_db": 8.0}},
                                       "lms": {"enabled": False}, "neural": {"enabled": False}, "eq": {"enabled": False}}),
    ("time · tone enhancer (LMS)", {"highpass": {"enabled": True, "params": {"cutoff": 250.0}},
                                    "bandpass": {"enabled": True, "params": {"low": 350.0, "high": 1400.0}},
                                    "lms": {"enabled": True, "params": {"mu": 0.03, "mix": 0.85}},
                                    "nr": {"enabled": True, "params": {"strength": 0.5, "max_atten_db": 6.0}},
                                    "neural": {"enabled": False}, "eq": {"enabled": False}}),
    ("time · tick band 800-1400 Hz", {"highpass": {"enabled": True, "params": {"cutoff": 300.0}},
                                      "bandpass": {"enabled": True, "params": {"low": 800.0, "high": 1400.0}},
                                      "nr": {"enabled": True, "params": {"strength": 0.6, "max_atten_db": 8.0}},
                                      "lms": {"enabled": False}, "neural": {"enabled": False}, "eq": {"enabled": False}}),
    ("time · tone band 400-700 Hz", {"highpass": {"enabled": True, "params": {"cutoff": 250.0}},
                                     "bandpass": {"enabled": True, "params": {"low": 400.0, "high": 700.0}},
                                     "lms": {"enabled": True, "params": {"mu": 0.03, "mix": 0.7}},
                                     "nr": {"enabled": True, "params": {"strength": 0.5, "max_atten_db": 6.0}},
                                     "neural": {"enabled": False}, "eq": {"enabled": False}}),
    ("time · wide + light NR", {"highpass": {"enabled": True, "params": {"cutoff": 150.0}},
                                "bandpass": {"enabled": True, "params": {"low": 250.0, "high": 3000.0}},
                                "nr": {"enabled": True, "params": {"strength": 0.5, "max_atten_db": 6.0}},
                                "lms": {"enabled": False}, "neural": {"enabled": False}, "eq": {"enabled": False}}),
]
TIME_TONES = [440.0, 500.0, 600.0, 1000.0, 1200.0, 2025.0, 2225.0]   # program, never notched (CHU FSK 2025/2225)
TIME_TICK_BAND = (800.0, 1400.0)
# standard-frequency / time stations audible on HF (kHz): WWV/WWVH/BPM/YVTO 2500-25000, CHU 3330/7850/14670,
# RWM 4996/9996/14996, HLA 5000 ...
TIME_FREQS_KHZ = (2500, 3330, 4996, 5000, 7850, 9996, 10000, 14670, 14996, 15000, 20000, 25000)


def is_time_freq(f_khz) -> bool:
    try:
        f = float(f_khz or 0)
    except (TypeError, ValueError):
        return False
    return any(abs(f - t) <= 1.0 for t in TIME_FREQS_KHZ)


def tick_z(v: np.ndarray, sr: int, band: tuple[float, float] = TIME_TICK_BAND) -> float:
    """Seconds-tick lock: energy in the tick band folded at exactly 1 s into 100 bins of 10 ms. A station that
    ticks every second piles up in one bin; noise spreads evenly. Robust z of the peak bin (median / MAD):
    noise alone ≈ 2.8 (max ~5 on 10 s, ~3.7 on 60 s); measured on synthetic WWV it passes 6 at about −15 dB SNR
    over 20-60 s. Processing can't fake it: nothing in the rack is locked to a 1 s period."""
    bp = signal.butter(4, list(band), "bandpass", fs=sr, output="sos")
    e = signal.sosfilt(bp, np.asarray(v, dtype=np.float64)) ** 2
    d = max(1, sr // 1000)
    m = len(e) // d
    e = e[: m * d].reshape(m, d).mean(axis=1)            # 1 kHz envelope
    secs = m // 1000
    if secs < 4:
        return 0.0
    f = e[: secs * 1000].reshape(secs, 100, 10).sum(axis=2).sum(axis=0)
    med = float(np.median(f))
    mad = float(np.median(np.abs(f - med))) * 1.4826 + 1e-15
    return float((f.max() - med) / mad)


def tone_db(v: np.ndarray, sr: int, tones=TIME_TONES[:5], mains: float = 60.0) -> tuple[float, float | None]:
    """Strongest steady station tone: power in ±3 Hz vs the median of ±6-40 Hz around it (2 Hz resolution).
    Noise alone: ≤ 1.8 dB on 10 s, ≤ 0.8 dB on 60 s; synthetic WWV 500 Hz still gives ~4 dB at −30 dB SNR.
    Tones that are also mains harmonics (600 Hz on 60 Hz mains, 500 / 1000 Hz on 50 Hz) are skipped: hum would
    look like a station."""
    v = np.asarray(v, dtype=np.float64)
    nper = 1 << int(round(np.log2(sr / 2.0)))             # ~2 Hz bins (8192 at 16 kHz, 32768 at 48 kHz)
    if len(v) < nper * 2:
        return 0.0, None
    f, P = signal.welch(v, sr, nperseg=nper)
    best, at = 0.0, None
    for t in tones:
        if mains and abs(t / mains - round(t / mains)) * mains < 3:
            continue
        c = (f > t - 3) & (f < t + 3)
        nb = (np.abs(f - t) < 40) & (np.abs(f - t) > 6)
        if not c.any() or nb.sum() < 4:
            continue
        x = float(10 * np.log10(P[c].max() / (np.median(P[nb]) + 1e-30)))
        if x > best:
            best, at = x, t
    return best, at


def time_presence(v16: np.ndarray, mains: float = 60.0) -> dict:
    """Is a time station there? Ticks folded at 1 s, plus steady tone lines; both far more sensitive than the
    speech detector on tones."""
    sr = 16000
    secs = len(v16) / sr
    if secs < 8:
        return {"tick_z": None, "tone_db": None, "tone_hz": None, "present": False, "strong": False, "seconds": round(secs, 1)}
    z = tick_z(v16, sr)
    tdb, thz = tone_db(v16, sr, mains=mains)
    present = z >= 6.0 or tdb >= 3.0
    strong = z >= 9.0 or tdb >= 6.0
    return {"tick_z": round(z, 1), "tone_db": round(tdb, 1), "tone_hz": thz, "present": bool(present),
            "strong": bool(strong), "seconds": round(secs, 1)}


def score_time(ev: dict) -> float:
    """Time station: clearer ticks and tones (absolute, so the current rack is scored the same way)."""
    return 2.0 * (ev.get("tick") or 0.0) + 1.5 * (ev.get("tone") or 0.0)


KNOB_TRIES = ["RF GAIN down 2 steps (less front-end noise / overload)", "RF GAIN back to max",
              "TREBLE down (cuts hiss above the voice)", "BASS down (cuts hum / rumble)"]   # legacy (RF/BASS/TREBLE radio)


def knob_tries(profile: dict | None = None) -> list[str]:
    """Hints for the operator's own radio: only controls it has and the coach may suggest."""
    from .. import radio_templates as rt
    if profile is None:
        from ..config import config
        profile = config.radio
    lab = lambda k: rt.label(profile, k)   # noqa: E731
    out = []
    if rt.can(profile, "rf_gain"):
        out += [f"{lab('rf_gain')} down 2 steps (less front-end noise / overload)", f"{lab('rf_gain')} back to max"]
    if rt.can(profile, "attenuator"):
        out.append(f"{lab('attenuator')} on, then off (overload test)")
    if rt.can(profile, "treble"):
        out.append(f"{lab('treble')} down (cuts hiss above the voice)")
    elif rt.can(profile, "tone"):
        out.append(f"{lab('tone')} darker (cuts hiss above the voice)")
    if rt.can(profile, "bass"):
        out.append(f"{lab('bass')} down (cuts hum / rumble)")
    if rt.can(profile, "bandwidth"):
        out.append(f"a narrower {lab('bandwidth')} (cuts hiss and splatter)")
    if rt.can(profile, "ferrite_rotate"):
        out.append("rotating the radio a quarter turn (MW ferrite null)")
    return out or ["fine-tuning a little either side of the frequency"]


def tracked_knobs(profile: dict | None = None) -> list[tuple[str, str]]:
    """(key, label) of the radio's knobs and switches, to notice that the operator changed one."""
    from .. import radio_templates as rt
    if profile is None:
        from ..config import config
        profile = config.radio
    return [(k, c.get("label", k)) for k, c in (profile.get("controls") or {}).items()
            if c.get("has") and rt.CONTROLS.get(k, {}).get("type") in ("knob", "switch")]


def _modband(v: np.ndarray, sr: int, lo: float, hi: float) -> float:
    bp = signal.butter(4, [lo, hi], "bandpass", fs=sr, output="sos")
    b = signal.sosfilt(bp, v)
    blk = sr // 100
    n = len(b) // blk
    if n < 300:
        return 1.0
    e = np.sqrt(np.mean(b[: n * blk].reshape(n, blk) ** 2, axis=1)) + 1e-12
    e = e / e.mean() - 1.0                       # normalised envelope fluctuation
    f, P = signal.welch(e, 100, nperseg=256)
    return float(P[(f >= 2) & (f <= 8)].sum() / (P[(f >= 15) & (f <= 40)].sum() + 1e-12))


def presence(v16: np.ndarray, vad, pattern: dict | None = None) -> dict:
    """Is a station's audio present at all? Measured on the RAW audio (16 kHz), so filtering can't fake it.

    mod_db: syllabic (2-8 Hz) envelope modulation in three voice sub-bands relative to the same measure in a
            3.5-5 kHz reference band that only carries noise (AM station audio stops near 3 kHz). Noise alone
            gives ~0.2 ± 0.3 dB; speech/music pushes it up. Validated offline: detects real speech down to about
            −14 dB speech-to-noise on 18 s; below ~−18 dB nothing in the audio distinguishes a station from noise.
    vad:    speech-detector confidence (top 20 % of 32 ms windows); ~0.05 on noise, rarely false-positive."""
    sr = 16000
    secs = len(v16) / sr
    if secs < 10:
        return {"mod_db": None, "vad": None, "present": False, "seconds": round(secs, 1), "threshold_db": None}
    ref = np.mean([_modband(v16, sr, a, b) for a, b in ((3300, 3900), (3900, 4500), (4500, 5100))])
    voice = np.mean([_modband(v16, sr, a, b) for a, b in ((300, 800), (800, 1500), (1500, 2500))])
    mod_db = float(10 * np.log10(voice / max(ref, 1e-12)))
    # noise alone measured offline: mean ≈ 0 dB, σ ≈ 0.35 dB on 20 s, 0.24 dB on 60 s -> threshold ≈ 3.5 σ
    thr = max(0.6, 3.5 * 0.35 * float(np.sqrt(20.0 / secs)))
    probs = vad.probs16(v16) if vad is not None and vad.ok else np.zeros(0)
    vad_top = float(np.mean(np.sort(probs)[-max(1, len(probs) // 5):])) if len(probs) else 0.0
    # SPEECH PATTERN (live pitch tracker, voicing.py): talking = gliding harmonic pitch at syllable rate; it hears a
    # voice in static that neither the 2-8 Hz modulation nor the speech detector can confirm
    pat = pattern or {}
    sp, mu = float(pat.get("speech") or 0.0), float(pat.get("music") or 0.0)
    present = mod_db >= thr or vad_top >= 0.5 or sp >= 0.5 or mu >= 0.6
    return {"mod_db": round(mod_db, 2), "vad": round(vad_top, 3), "present": bool(present), "seconds": round(secs, 1),
            "threshold_db": round(thr, 2), "pattern": {"speech": sp, "music": mu, "f0": pat.get("f0")} if pat else None}


def evidence(x: np.ndarray, sr: int, vad, time_mode: bool = False, mains: float = 60.0,
             track: np.ndarray | None = None, end_offset_s: float = 0.0) -> dict:
    """Deterministic 'is there a station in here?' measures for one clip. `track`: the raw input's pitch per 20 ms
    hop (SPEECH PATTERN) -> `harm`, how far the voice's harmonics stand above the noise between them in this clip."""
    bp = signal.butter(4, [300, 3000], "bandpass", fs=sr, output="sos")
    v = signal.sosfilt(bp, x)
    blk = sr // 50
    n = len(v) // blk
    e = np.sqrt(np.mean(v[: n * blk].reshape(n, blk) ** 2, axis=1)) + 1e-9
    d = 20 * np.log10(e)
    d -= d.mean()
    S = np.abs(np.fft.rfft(d * np.hanning(len(d)))) ** 2
    f = np.fft.rfftfreq(len(d), 1 / 50)
    mod = float(10 * np.log10((S[(f >= 2) & (f < 8)].sum() + 1e-9) / (S[(f >= 10) & (f < 25)].sum() + 1e-9)))
    _, P = signal.welch(v, sr, nperseg=2048)
    band = P[int(300 / (sr / 2048)): int(3000 / (sr / 2048))] + 1e-20
    flat = float(np.exp(np.mean(np.log(band))) / np.mean(band))
    probs = vad.probs(x) if vad is not None and vad.ok else np.zeros(0)
    vad_top = float(np.mean(np.sort(probs)[-max(1, len(probs) // 5):])) if len(probs) else 0.0
    ev = {"vad": round(vad_top, 3), "mod": round(mod, 2), "flat": round(flat, 3)}
    if track is not None and not time_mode:
        from .voicing import harmonic_contrast
        ev["harm"] = harmonic_contrast(x, sr, track, end_offset_s)
    if time_mode:
        ev["tick"] = round(tick_z(x, sr), 2)
        ev["tone"] = round(tone_db(x, sr, mains=mains)[0], 2)
    return ev


def _harm(ev: dict, base: dict, gain: float) -> float:
    """SPEECH PATTERN term: harmonics standing clearer above the noise than in the raw clip score up; harmonics
    buried below it (the rack ate the voice) cost twice as much."""
    hc, hb = ev.get("harm"), base.get("harm")
    if hc is None or hb is None:
        return 0.0
    return gain * max(0.0, hc - hb) - 2 * gain * max(0.0, hb - hc - 1.0)


def score(ev: dict, base: dict) -> float:
    return (100 * ev["vad"] + 2 * max(0.0, ev["mod"] - base["mod"]) + 30 * max(0.0, base["flat"] - ev["flat"])
            + _harm(ev, base, 4.0))


def score_music(ev: dict, base: dict) -> float:
    """With YOU's music hint the speech detector says nothing useful: reward tonal structure coming out of the hiss
    (a less flat spectrum) and any rise in envelope rhythm. BETTER / WORSE confirm what actually sounds right."""
    return 60 * max(0.0, base["flat"] - ev["flat"]) + 1.0 * max(0.0, ev["mod"] - base["mod"]) + _harm(ev, base, 2.0)


class Hunter:
    WINDOW = 10.0                 # seconds kept for experiments: time stations use all of it (more ticks)
    CLIP = 6.0                    # speech / music recipes are judged on the last 6 s
    BASE_INTERVAL, MAX_INTERVAL = 20.0, 90.0
    EXPLORE_AFTER = 45.0          # nothing found on this frequency for this long → start live exploration
    EXPLORE_EVERY = 90.0          # then put a new recipe on the live rack this often, for YOU to judge
    KEEP_SECONDS = 600.0          # after your BETTER on a hunt recipe, stop rotating for this long
    ANCHOR_AFTER = 30.0           # good reception this long → it becomes the re-acquire anchor
    LOW_FOR = 20.0                # quality below 70 % of the anchor this long → small re-tunes
    RIDE_MAX = 20.0               # a static burst longer than this is treated as a lasting drop
    ANCHOR_FRESH = 600.0          # re-anchor at most this often automatically; EXPLORE waits while it's fresh
    NUDGE_ROUNDS = 4
    ROUND_EVERY = 10.0

    def __init__(self, engine) -> None:
        self.engine = engine
        self.enabled = True
        self.apply = True
        self.explore = True
        self.ring: deque = deque(maxlen=int(self.WINDOW * engine.sr / engine.BLOCK) + 2)
        self.vad_long: deque = deque(maxlen=int(30 * engine.sr / engine.BLOCK))     # 30 s of live VAD
        # 60 s of raw audio at 16 kHz for the presence test (longer listening = deeper detection)
        self.ring16: deque = deque(maxlen=int(60 * engine.sr / engine.BLOCK))      # (16 kHz block, t_end)
        self.out16: deque = deque(maxlen=int(40 * engine.sr / engine.BLOCK))       # processed, for voice capture
        self.dec = engine.sr // 16000
        self.dsos = signal.butter(8, 7000, fs=engine.sr, output="sos")
        self.dzi = np.zeros((self.dsos.shape[0], 2))
        self.ozi = np.zeros((self.dsos.shape[0], 2))
        self.dphase = 0
        self.last_presence: dict | None = None
        self.last_knobs: tuple | None = None
        self.radio_fn = lambda: {}
        self.targets_fn = lambda f: []
        self.interval = self.BASE_INTERVAL
        self.next_run = 0.0
        self.freq = None
        self.runs = 0
        self.recipe_i = 0
        self.best: dict | None = None
        self.baseline: dict | None = None
        self.held: dict = {}          # blocks whose AUTO we paused while a hunt recipe is applied
        self.current: dict | None = None    # {"name", "recipe"} now on the live rack (applied by the hunt)
        self.knob_i = 0
        self.targets: list = []
        self.t_targets = 0.0
        self.last_found = False
        self.quiet_since: float | None = None
        self.last_explore = 0.0
        self.keep_until = 0.0
        self.live_tried: deque = deque(maxlen=12)
        self.running = False          # a run is in progress: SELF-TUNE waits (CPU)
        self.t_ear = 0.0
        self.rng = np.random.default_rng()
        self.state = {"status": "idle", "why": "starting"}
        self.history: deque = deque(maxlen=20)
        self.on_result = None
        from .timestation import TimeLock
        self.timelock = TimeLock()
        self.reacquire = True
        self.anchor: dict | None = None
        self.reacq = {"phase": None, "low_since": None, "rounds": 0, "t_round": 0.0, "note": ""}
        self.q_ema: float | None = None
        self.good_since: float | None = None
        self.ride: dict | None = None
        self.stab: dict | None = None
        self.faint: dict | None = None
        from .drift import DriftTracker
        self.drift = DriftTracker(engine)
        from .memory import StationMemory
        self.memory = StationMemory(self, getattr(engine, "memory_path", None))
        self.stop_ev = threading.Event()
        self.thread: threading.Thread | None = None
        self._vad = None

    # ------------------------------------------------------------------ feed / thread
    def push(self, x: np.ndarray, vad: float | None, t_end: float | None = None, out: np.ndarray | None = None) -> None:
        """One audio block from the DSP thread. `t_end`: sample-clock time of its last sample (time-station lock);
        `out`: what the rack made of it (kept 40 s at 16 kHz for voice / station-ID capture)."""
        if t_end is None:
            t_end = time.time()
        self.ring.append((x.copy(), t_end))
        self.vad_long.append(-1.0 if vad is None else vad)
        if self.enabled:
            f, self.dzi = signal.sosfilt(self.dsos, x, zi=self.dzi)
            d = f[self.dphase::self.dec].astype(np.float32)
            if out is not None and len(out) == len(x):
                g, self.ozi = signal.sosfilt(self.dsos, out, zi=self.ozi)
                self.out16.append((g[self.dphase::self.dec].astype(np.float32), t_end))
            self.dphase = (self.dphase - len(x)) % self.dec
            self.ring16.append((d, t_end))

    def audio16(self, seconds: float | None = None, processed: bool = False) -> tuple[np.ndarray, float]:
        """Raw (or processed) audio at 16 kHz, the last `seconds` of it, and the sample-clock time of its last
        sample. One snapshot of the deque, so samples and time stamp always belong together."""
        items = list(self.out16 if processed else self.ring16)
        if not items:
            return np.zeros(0, np.float32), time.time()
        if seconds is not None:
            keep = int(seconds * 16000 / max(1, len(items[-1][0]))) + 1
            items = items[-keep:]
        return np.concatenate([a for a, _ in items]), items[-1][1]

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_ev.clear()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="dxhq-hunter")
        self.thread.start()

    def _loop(self) -> None:
        while not self.stop_ev.wait(2.0):
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001
                self.running = False
                self.state = {"status": "error", "why": str(e)[:160]}

    # ------------------------------------------------------------------ helpers
    def _guide(self):
        return getattr(self.engine, "guide", None)

    def _mode(self) -> str | None:
        """What the program is, if YOU said so (or a time frequency did): 'speech' | 'music' | 'time' | None."""
        g = self._guide()
        return g.mode if g is not None and g.hinted else None

    def _mains(self) -> float:
        m = self.engine.analyzer.metrics or {}
        return float((m.get("lines") or {}).get("mains_f") or m.get("mains") or 60.0)

    def _pool(self) -> list[tuple[str, dict]]:
        """The recipes that fit the program, minus the ones you rejected."""
        mode = self._mode()
        g = self._guide()
        banned = g.banned_recipes if g else set()
        ready = self.engine.chain.neural.ready
        if mode == "time":
            base = TIME_RECIPES
        elif mode == "music":
            base = [r for r in RECIPES if r[0].startswith("music")]
        elif mode == "speech":
            base = [r for r in RECIPES if not r[0].startswith("music")]
        else:
            base = RECIPES
        return [r for r in base if (ready or not r[1].get("neural", {}).get("enabled", False))
                and r[0] not in banned]

    # ------------------------------------------------------------------ decision
    def _reset(self, why: str) -> None:
        self.interval = self.BASE_INTERVAL
        self.next_run = 0.0
        self.recipe_i = 0
        self.best = None
        self.runs = 0
        self.last_found = False
        self.quiet_since = None
        self.last_explore = 0.0
        self.keep_until = 0.0
        self.live_tried.clear()
        if getattr(self, "ride", None):
            self._ride_end(why)
        self.anchor = None
        self.reacq = {"phase": None, "low_since": None, "rounds": 0, "t_round": 0.0, "note": ""}
        self.q_ema = self.good_since = None
        self.faint = None
        if hasattr(self, "drift"):
            self.drift.reset()
        self.release_hold(why)

    def release_hold(self, why: str = "") -> None:
        self.current = None
        if not self.held:
            return
        ch = self.engine.chain
        g = self._guide()
        for k, auto in self.held.items():
            b = ch.blocks.get(k)
            if b is not None and not (g and k in g.held):    # the program focus still holds it; it restores later
                b.auto = auto
        self.held = {}
        self.engine.smart.event(f"HUNT: rack back to AUTO ({why})")

    def tick(self) -> None:
        eng = self.engine
        now = time.monotonic()
        if not self.enabled:
            self.state = {"status": "off", "why": "SIGNAL HUNT is switched off"}
            self.release_hold("hunt off")
            return
        radio = self.radio_fn() or {}
        f = float(radio.get("freq_khz") or 0)
        g = self._guide()
        if not eng.running or (not f and not (g and g.hinted)):
            self.state = {"status": "idle", "why": "set the tuned frequency on RECEIVE"}
            return
        if f != self.freq:
            self.memory.leave(now)                  # remember the station you are leaving (its rack is still on)
            self.freq = f
            self.targets, self.t_targets = [], 0.0
            self._reset("frequency changed")
            self.memory.arrive(f, now)              # been here before: its rack comes back in ~3 s
        self._time_lock(f, g)
        try:
            self.memory.tick(f, now, self._memory_q())
        except Exception:  # noqa: BLE001 - memory is a convenience, never a reason to stop hunting
            pass
        if self.stab and self.stab.get("running"):
            self.state = {**self.state, "status": "stabilizing", "why": f"STABILIZE: {self.stab['note']}",
                          "stabilize": self.stab_state()}
            return
        if now - self.t_targets > 120:                     # who could be here right now (deterministic model)
            self.t_targets = now
            old = {t["station"] for t in self.targets}
            self.targets = [c for c in (self.targets_fn(f) or [])
                            if c.get("on_air") and (c.get("path") or {}).get("state") in ("OPEN", "MARGINAL")][:3]
            if {t["station"] for t in self.targets} - old and old:
                self.interval, self.next_run = self.BASE_INTERVAL, 0.0
        m = eng.analyzer.metrics or {}
        v = np.array(self.vad_long)
        speech_share = float(np.mean(v > 0.5)) if len(v) and v[0] >= 0 else None
        if m.get("dropout"):
            self.state = {"status": "idle", "why": "no audio at all (dead air / radio muted): nothing to hunt in"}
            return
        mode = self._mode()
        try:
            self.drift.tick(f, g, m)
        except Exception:  # noqa: BLE001 - drift tracking is advisory
            pass
        if self._reacquire_tick(now, g, m, mode):
            self.state = {**self.state, "status": "found" if self.state.get("status") == "found" else "hunting",
                          "why": self._reacq_text(), "reacquire": self.reacq_state(), "targets": self._tg()}
            return
        signal_present = (speech_share is not None and speech_share > 0.25) or \
                         (m.get("kind") in ("speech", "music") and (m.get("snr_db") or 0) > 8)
        if signal_present and mode != "time":
            if self.held:
                self.release_hold("signal is coming through; SELF-TUNE takes over")
            self.state = {"status": "listening", "why": "signal present: SELF-TUNE is optimising it", "targets": self._tg()}
            self.interval = self.BASE_INTERVAL
            self.quiet_since = None
            return
        if g and g.paused:
            self.state = {**self.state, "status": "waiting", "why": "HOLD: rack frozen, no experiments", "targets": self._tg()}
            return
        if len(self.ring) < self.ring.maxlen - 2 or len(self.vad_long) < self.vad_long.maxlen // 2:
            self.state = {"status": "waiting", "why": "collecting audio…", "targets": self._tg()}
            return
        if getattr(eng, "busy", False):
            self.state = {**self.state, "status": "waiting", "why": "audio thread busy: next test postponed", "targets": self._tg()}
            return
        if self.quiet_since is None:
            self.quiet_since = now
        # pure static: nothing measurable to optimise, so put a new recipe on the live rack for YOU to judge
        anchor_fresh = self.anchor is not None and now - self.anchor["ts"] < self.ANCHOR_FRESH
        if self.explore and self.apply and not self.last_found and mode in (None, "time") and not anchor_fresh \
                and now - self.quiet_since >= self.EXPLORE_AFTER and now - self.last_explore >= self.EXPLORE_EVERY \
                and now >= self.keep_until:
            self.try_new(reason="explore")
        if now < self.next_run:
            st = self.state.get("status")
            stale = str(self.state.get("why", "")).startswith(("audio thread busy", "collecting audio", "HOLD:"))
            self.state = {**self.state, "status": st if st in ("hunting", "found", "guided") else "hunting",
                          **({"why": "between tests: the next one is queued"} if stale else {}),
                          "next_in": round(self.next_run - now), "targets": self._tg(), **self._explore_state(now)}
            return
        self.run_once()
        self.next_run = time.monotonic() + self.interval

    def _time_lock(self, f: float, g) -> None:
        """Time stations: lock on the received seconds (30 s of raw audio) and steer the TIME FILTER."""
        tf = self.engine.chain.blocks.get("timef")
        if not (g and getattr(g, "time_station", False)):
            if self.timelock.freq is not None:
                self.timelock.reset(None)
                if tf is not None:
                    tf.set_lock(None, 0.0, False)
            return
        if getattr(self.engine, "busy", False):
            return
        v, t_end = self.audio16(50.0)       # ≥ 35 s needed to number the seconds from the minute mark
        st = self.timelock.update(v, t_end, f)
        if tf is not None:
            tf.set_lock(self.timelock.station, self.timelock.offset_s, self.timelock.locked)
        was = getattr(self, "_lock_was", False)
        if st.get("locked") and not was:
            self.engine.smart.event(f"TIME LOCK: {st['name']} seconds arrive {st['phase_ms']} ms after the clock's "
                                    f"(propagation + audio delay), ticks {st['tick_z']}σ; TIME FILTER now follows "
                                    f"its schedule" + (f"; PC clock off by {st['clock_s']} s" if st.get("clock_s") else ""))
        self._lock_was = bool(st.get("locked"))

    def reacq_state(self) -> dict | None:
        A = self.anchor
        if A is None and not self.ride:
            return None
        return {"anchor": A["name"] if A else None, "anchor_q": None if not A or A["q"] is None else round(A["q"], 1),
                "q": None if self.q_ema is None else round(self.q_ema, 1), "phase": self.reacq["phase"],
                "rounds": self.reacq["rounds"], "note": self.reacq["note"],
                "anchor_age_s": round(time.monotonic() - A["ts"]) if A else None}

    def _reacq_text(self) -> str:
        if self.ride:
            return "RIDE-THROUGH: burst of static, holding steady until it passes"
        R = self.reacq
        return f"RE-ACQUIRE: reception dropped, small re-tunes around the last good settings · {R['note'] or 'listening'}"

    def _explore_state(self, now: float | None = None) -> dict:
        now = time.monotonic() if now is None else now
        if not (self.explore and self.apply) or self.quiet_since is None or self.last_found:
            nxt = None
        elif now < self.keep_until:
            nxt = round(self.keep_until - now)
        else:
            nxt = round(max(self.quiet_since + self.EXPLORE_AFTER, self.last_explore + self.EXPLORE_EVERY) - now)
        return {"explore_in": None if nxt is None else max(0, nxt), "keeping": now < self.keep_until,
                "current": self.current["name"] if self.current else None}

    def _tg(self) -> list:
        return [{"station": t["station"], "state": t["path"]["state"], "freq_khz": t["freq_khz"]} for t in self.targets]

    # ------------------------------------------------------------------ experiments
    def _candidates(self) -> list[tuple[str, dict]]:
        mode = self._mode()
        music, timem = mode == "music", mode == "time"
        g = self._guide()
        banned = g.banned_recipes if g else set()
        base = self._pool()
        if mode == "faint":                    # YOU hear something faint: hug the bands that carry it
            fc = self._faint_candidates()
            return fc + [r for r in base[self.recipe_i % max(1, len(base)):][:1]] if fc else base[:2]
        if self.best is None or self.recipe_i < len(base):
            # first sweep: two recipes per run
            out = base[self.recipe_i: self.recipe_i + 2]
            self.recipe_i += len(out)
            if out:
                return out
            self.recipe_i = 0                  # every recipe heard and none stood out: sweep again
            return base[:2]
        # refinement around the best recipe found so far: optimise isolation
        name, rec = self.best["name"], copy.deepcopy(self.best["recipe"])
        bp = rec.setdefault("bandpass", {"enabled": True, "params": {"low": 300.0, "high": 2700.0}})["params"]
        nr = rec.setdefault("nr", {"enabled": True, "params": {"strength": 1.4, "max_atten_db": 18.0}})["params"]
        nr_max = 1.0 if timem else 1.2 if music else 2.0
        k = self.runs % 3
        variants = []
        if k == 0:
            for dl, dh in (((50, -150), (-50, 150)) if timem else ((50, -300), (-50, 300))):
                r2 = copy.deepcopy(rec)
                lo_ = max(100.0, bp["low"] + dl)
                hi_ = min(4500.0, max(bp["low"] + (250 if timem else 600), bp["high"] + dh))
                if music:                          # music keeps its bass line and top end
                    lo_, hi_ = min(lo_, 200.0), max(hi_, 3800.0)
                r2["bandpass"]["params"] = {"low": lo_, "high": hi_}
                variants.append((f"{name.split(' ·')[0]} · band {lo_:.0f}-{hi_:.0f} Hz", r2))
        elif k == 1:
            for ds in ((-0.2, 0.2) if timem else (-0.3, 0.3)):
                r2 = copy.deepcopy(rec)
                r2["nr"]["params"] = {**nr, "strength": float(np.clip(nr.get("strength", 1.0) + ds, 0.3 if timem else 0.4, nr_max))}
                variants.append((f"{name.split(' ·')[0]} · NR {r2['nr']['params']['strength']:.1f}", r2))
        elif music:                                # no line enhancer on music: try the NR depth instead
            for dm in (-3.0, 3.0):
                r2 = copy.deepcopy(rec)
                r2["nr"]["params"] = {**nr, "max_atten_db": float(np.clip(nr.get("max_atten_db", 10.0) + dm, 6.0, 14.0))}
                variants.append((f"{name.split(' ·')[0]} · NR depth {r2['nr']['params']['max_atten_db']:.0f} dB", r2))
        else:
            r2 = copy.deepcopy(rec)
            r2["lms"] = {"enabled": not rec.get("lms", {}).get("enabled", False),
                         "params": {"mu": 0.03 if timem else 0.05, "mix": 0.8 if timem else 0.7}}
            variants.append((f"{name.split(' ·')[0]} · LMS {'on' if r2['lms']['enabled'] else 'off'}", r2))
        return [v for v in variants if v[0] not in banned]

    def _variant(self) -> tuple[str, dict]:
        """A new random setting near a recipe that fits the program (TRY NEW after every recipe was heard)."""
        mode = self._mode()
        pool = self._pool() or (TIME_RECIPES if mode == "time" else RECIPES)
        src = self.best if self.best and self.rng.random() < 0.5 else None
        name, rec = (src["name"], src["recipe"]) if src else pool[int(self.rng.integers(len(pool)))]
        rec = copy.deepcopy(rec)
        bp = rec.setdefault("bandpass", {"enabled": True, "params": {"low": 300.0, "high": 2700.0}})["params"]
        nr = rec.setdefault("nr", {"enabled": True, "params": {"strength": 1.0, "max_atten_db": 12.0}})["params"]
        if mode == "time":
            lo = float(self.rng.choice([250, 300, 350, 400, 800]))
            hi = float(self.rng.choice([700, 1400, 1800, 2400, 2800])) if lo < 800 else 1400.0
            st, at = float(self.rng.uniform(0.3, 0.9)), float(self.rng.uniform(5, 10))
        elif mode == "music":
            lo, hi = float(self.rng.uniform(80, 200)), float(self.rng.uniform(3800, 5000))
            st, at = float(self.rng.uniform(0.5, 1.1)), float(self.rng.uniform(6, 14))
        else:
            lo, hi = float(self.rng.uniform(150, 450)), float(self.rng.uniform(1800, 3800))
            st, at = float(self.rng.uniform(0.6, 2.0)), float(self.rng.uniform(8, 24))
        lo = round(lo / 10) * 10
        hi = round(max(hi, lo + 250) / 50) * 50
        bp.update({"low": float(lo), "high": float(hi)})
        nr.update({"strength": round(st, 1), "max_atten_db": float(round(at))})
        rec["nr"]["enabled"] = True
        if mode != "music" and self.rng.random() < 0.4:
            rec["lms"] = {"enabled": not rec.get("lms", {}).get("enabled", False), "params": {"mu": 0.04, "mix": 0.75}}
        lms = " + LMS" if rec.get("lms", {}).get("enabled") else ""
        return f"{name.split(' ·')[0]} · try {lo:.0f}-{hi:.0f} Hz, NR {st:.1f}/{at:.0f} dB{lms}", rec

    def try_new(self, reason: str = "you") -> dict | None:
        """Put something not heard yet on the live rack (your TRY NEW, or EXPLORE on static). BETTER keeps it,
        WORSE undoes and bans it."""
        g = self._guide()
        banned = g.banned_recipes if g else set()
        cur = self.current["name"] if self.current else None
        # only settings you would actually hear: a recipe identical to the rack (e.g. the program preset) is skipped
        fresh = [r for r in self._pool() if r[0] not in self.live_tried and r[0] != cur and self._changes(r[1])]
        name, rec = fresh[0] if fresh else self._variant()
        for _ in range(8):
            if name not in banned and self._changes(rec):
                break
            name, rec = self._variant()
        self.live_tried.append(name)
        self.last_explore = time.monotonic()
        if self.quiet_since is None:
            self.quiet_since = self.last_explore
        why = "you asked for something new" if reason == "you" else "static: nothing to measure, so judge this one by ear"
        self._apply({"name": name, "recipe": rec}, note=why, source="HUNT" if reason != "you" else "HUNT (TRY NEW)")
        self.state = {**self.state, **self._explore_state()}
        return {"name": name, "reason": reason}

    def _changes(self, rec: dict) -> bool:
        """Would putting this recipe on the live rack change anything?"""
        ch = self.engine.chain
        for k, cfg in rec.items():
            b = ch.blocks.get(k)
            if b is None:
                continue
            if bool(cfg.get("enabled", True)) != bool(b.enabled):
                return True
            if not cfg.get("enabled", True):
                continue
            for p, v in (cfg.get("params") or {}).items():
                v0 = b.params.get(p)
                if isinstance(v, (int, float)) and isinstance(v0, (int, float)):
                    if abs(float(v) - float(v0)) > 1e-6 * max(1.0, abs(float(v0))):
                        return True
                elif v != v0:
                    return True
        return False

    def _run_chain(self, rec: dict | None, items: list, vad_set: float) -> tuple[np.ndarray, int]:
        ch = copy.deepcopy(self.engine.chain)
        ch.raw_mode, ch.mix = False, 0.0
        ch.input.auto = False
        for k, cfg in (rec or {}).items():
            b = ch.blocks.get(k)
            if b is None:
                continue
            b.enabled = bool(cfg.get("enabled", True))
            if "params" in cfg:
                b.set_params(**cfg["params"])
        ch.t_next = getattr(self, "_clip_t0", None)      # replay the clip at the time it was received
        # recipes are judged with the TIME FILTER out of the loop: its 1 s gate would itself create the "ticks" the
        # time-station score measures (no recipe touches it, so the comparison stays fair)
        if "timef" in ch.blocks:
            ch.blocks["timef"].enabled = False
        ch.vad_prob = vad_set                    # 0.05 = "it is all gap": learn the noise hard (not on tones / hints)
        ch.program_prob = 0.9                    # but let the leveler ride
        ch.speech_mode = False                   # pause suppression is a level change: not what recipes are judged on
        speech = None
        if getattr(self.engine, "voicing_on", False):    # the HARMONIC COMB follows the live pitch track
            from .voicing import recent_blocks
            speech = recent_blocks(self.engine.voicing, len(items))
        done = offline.run_chain(ch, items, None, speech)   # another process: the live audio never waits on this
        if done is not None:
            return done
        outs = []
        for j, xb in enumerate(items):
            if speech is not None:
                ch.nr.f0, ch.nr.vconf = speech[j]
            outs.append(ch.process(xb)[2])
            if j % 8 == 7:
                time.sleep(0.002)            # yield to the live audio thread
        return np.concatenate(outs), ch.latency()

    def run_once(self) -> dict:
        self.running = True
        try:
            return self._run_once()
        finally:
            self.running = False

    def _run_once(self) -> dict:
        eng = self.engine
        sr = eng.sr
        if self._vad is None:
            from .vad import StreamingVAD
            self._vad = StreamingVAD(sr)
        mode = self._mode()
        timem, music = mode == "time", mode == "music"
        guided = mode is not None              # YOU (or a time frequency) said what it is: experiment anyway
        mains = self._mains()
        v16, _ = self.audio16()
        # 1) is anything there at all? (raw audio, up to 60 s: cannot be faked by processing)
        pres = presence(v16, self._vad, getattr(eng, "vpat", None))
        tp = time_presence(v16, mains) if timem else None
        # 2) knob experiment bookkeeping: did a change on the radio since the last test move the needle?
        radio = self.radio_fn() or {}
        tk = getattr(self, "profile_knobs", None) or tracked_knobs()
        knobs = tuple((k, radio.get(k)) for k, _ in tk)
        knob_change = None
        if self.last_knobs and knobs != self.last_knobs and self.last_presence and pres["mod_db"] is not None \
                and self.last_presence.get("mod_db") is not None:
            names = dict(tk)
            before = dict(self.last_knobs)
            changed = [f"{names[k]} {before.get(k)}→{v}" for k, v in knobs if k in before and before[k] != v]
            knob_change = {"change": ", ".join(changed), "mod_before": self.last_presence["mod_db"], "mod_after": pres["mod_db"],
                           "delta": round(pres["mod_db"] - self.last_presence["mod_db"], 2)}
            if tp and self.last_presence.get("time"):
                knob_change["tick_before"] = self.last_presence["time"].get("tick_z")
                knob_change["tick_after"] = tp.get("tick_z")
            verdict = "helps" if knob_change["delta"] > 0.3 else "no clear change" if knob_change["delta"] > -0.3 else "worse"
            eng.smart.event(f"HUNT knob test: {knob_change['change']} → station-modulation {knob_change['mod_before']:+.1f} → "
                            f"{knob_change['mod_after']:+.1f} dB ({verdict})"
                            + (f"; tick lock {knob_change['tick_before']} → {knob_change['tick_after']}"
                               if knob_change.get("tick_after") is not None else ""))
        prev_present = bool(self.last_presence and self.last_presence.get("present"))
        # confirmation: two consecutive positive tests, or one strong one (well above threshold / clear speech)
        strong = pres["present"] and ((pres["vad"] or 0) >= 0.5 or
                                      (pres["mod_db"] or 0) >= (pres["threshold_db"] or 9) + 0.5 or
                                      ((pres.get("pattern") or {}).get("speech") or 0) >= 0.7)
        if tp:
            pres = {**pres, "time": tp, "present": bool(pres["present"] or tp["present"])}
            strong = strong or tp["strong"]
        pres = {**pres, "confirmed": bool(pres["present"] and (prev_present or strong))}
        self.last_knobs, self.last_presence = knobs, pres
        ring = list(self.ring)
        if not timem:
            ring = ring[-int(self.CLIP * sr / eng.BLOCK):]
        items = [a for a, _ in ring]
        x = np.concatenate(items)
        self._clip_t0 = ring[-1][1] - len(x) / sr       # sample-clock time of the clip's first sample (TIME FILTER)
        skip = int(sr * 0.5)
        trk = None
        if getattr(eng, "voicing_on", False) and not timem:
            from .voicing import recent_track
            trk = recent_track(eng.voicing, len(x) / sr)
        self.baseline = base = evidence(x[skip:], sr, self._vad, timem, mains, trk)

        def scored(ev: dict) -> float:
            if timem:
                return score_time(ev)
            if music:
                return score_music(ev, base)
            if mode == "faint":
                return max(score(ev, base), score_music(ev, base))
            if guided:
                return score(ev, base)
            return 100 * ev["vad"]
        results, outs = [], {}
        # 3) only when there is evidence of a station (or YOU said what it is): try isolation recipes, with the
        #    current rack on the same audio as the reference to beat
        cands = self._candidates() if pres["present"] or guided else []
        current = None
        if cands:
            vad_set = 0.3 if guided else 0.05
            y, lat = self._run_chain(None, items, vad_set)
            y = y[lat + skip:]
            ev = evidence(y, sr, self._vad, timem, mains, trk, lat / sr)
            current = {"name": "current rack", **ev, "score": round(scored(ev), 1)}
            outs["current rack"] = y
            for name, rec in cands:
                y, lat = self._run_chain(rec, items, vad_set)
                y = y[lat + skip:]
                ev = evidence(y, sr, self._vad, timem, mains, trk, lat / sr)
                results.append({"name": name, "recipe": rec, **ev, "score": round(scored(ev), 1)})
                outs[name] = y
        top = max(results, key=lambda r: r["score"]) if results else None
        # 4) AI EAR: when it is on and the program could be speech, Whisper judges the best recipe vs the current rack
        ai = None
        ear = getattr(eng, "ear", None)
        if top and current and ear is not None and getattr(ear, "enabled", False) and mode in (None, "speech") \
                and time.monotonic() - self.t_ear > 45 and not getattr(eng, "busy", False):
            try:
                self.t_ear = time.monotonic()
                jt, jc = ear.judge(outs[top["name"]], sr), ear.judge(outs["current rack"], sr)
                if jt and jc:
                    bonus = float(np.clip(40.0 * (jt["logprob"] - jc["logprob"]), -20, 20))
                    top["score"] = round(top["score"] + bonus, 1)
                    ai = {"recipe": top["name"], "lp_recipe": jt["logprob"], "lp_current": jc["logprob"],
                          "bonus": round(bonus, 1), "text": jt.get("text") or "", "reliable": jt.get("reliable")}
            except Exception as e:  # noqa: BLE001
                ai = {"error": str(e)[:120]}
        self.runs += 1
        improved = bool(top and (self.best is None or top["score"] > self.best["score"] + 1))
        if improved:
            self.best = top
        found = bool(pres["confirmed"]) or guided
        tries = getattr(self, "profile_tries", None) or knob_tries()
        hint = tries[self.knob_i % len(tries)]
        self.knob_i += 1
        margin = 2.0 if timem else 3.0
        beats_now = bool(top and current and top["score"] > current["score"] + margin)
        if timem:
            evidence_ok = bool(top and (pres["present"] or (top.get("tick") or 0) >= 6.0 or (top.get("tone") or 0) >= 3.0))
        else:
            evidence_ok = bool(top and (top["vad"] >= 0.2 or (guided and top["score"] >= 5)
                                        or (ai and (ai.get("bonus") or 0) >= 4)))
        applied = bool(found and self.apply and beats_now and evidence_ok and self._changes(top["recipe"])
                       and not (self.current and top and self.current["name"] == top["name"]))
        if found:
            self.interval = 45.0 if timem and pres["confirmed"] else 30.0   # keep optimising while there is something
            if applied:
                self._apply(top, note=f"beats the current rack ({top['score']:.0f} vs {current['score']:.0f})")
        elif pres["present"] or (pres["mod_db"] is not None and pres["mod_db"] >= 0.5 * (pres["threshold_db"] or 1)):
            self.interval = self.BASE_INTERVAL       # faint hint: keep looking at the base rate
        else:
            self.interval = min(self.MAX_INTERVAL, self.interval * 2)
            self.best = None if not self.held else self.best
        self.last_found = bool(pres["confirmed"])
        if self.last_found:
            self.quiet_since = None
        keys = ("name", "vad", "mod", "flat", "tick", "tone", "score")
        rec = {"ts": time.time(), "run": self.runs, "presence": pres, "baseline": base, "knob_change": knob_change,
               "tried": [{k: r.get(k) for k in keys} for r in results],
               "current": {k: current.get(k) for k in keys} if current else None,
               "best": {k: self.best.get(k) for k in keys} if self.best else None,
               "found": found, "guided": guided, "mode": mode, "ai": ai, "applied": applied}
        self.history.appendleft(rec)
        md = pres["mod_db"]
        if found and timem:
            if tp and tp["tick_z"] is not None:
                why = f"time station: ticks {tp['tick_z']:.1f}σ (lock ≥ 6), tone {tp['tone_db']:+.1f} dB" \
                      + (f" at {tp['tone_hz']:.0f} Hz" if tp.get("tone_hz") else "")
            else:
                why = "time station: listening for ticks…"
            why += "" if pres["confirmed"] else " · not locked yet: testing tick / tone recipes"
        elif found and guided and not pres["confirmed"]:
            why = "YOU hear music: music recipes" if music else "YOU hear speech: voice-isolation experiments"
        elif found:
            why = f"station audio detected (modulation {md:+.1f} dB, speech {pres['vad']:.2f})"
        else:
            why = (f"only noise: nothing detectable in the last {pres['seconds']:.0f} s"
                   + (f" (modulation {md:+.1f} dB, needs ≥ {pres['threshold_db']:+.1f}; noise alone ≈ 0)" if md is not None else "")
                   + (" · a hint: re-testing to confirm" if pres["present"] else "")
                   + ("" if self.targets else " · nothing scheduled here: scanning anyway"))
        if self.best and found:
            why += f"; best '{self.best['name']}' ({self.best['score']:.0f}" \
                   + (f" vs current {current['score']:.0f})" if current else ")")
        self.state = {"status": ("guided" if guided and not pres["confirmed"] else "found") if found else "hunting",
                      "why": why, "mode": mode,
                      "targets": self._tg(), "runs": self.runs, "interval_s": round(self.interval), "next_in": round(self.interval),
                      "presence": pres, "best": rec["best"], "knob_change": knob_change, "ai": ai, "applied": applied,
                      "try_knob": None if found else hint, **self._explore_state()}
        if self.on_result:
            try:
                self.on_result(rec)
            except Exception:  # noqa: BLE001
                pass
        if timem and tp:
            msg = f"HUNT #{self.runs} (time): ticks {tp['tick_z'] or 0:.1f}σ, tone {tp['tone_db'] or 0:+.1f} dB"
        else:
            msg = f"HUNT #{self.runs}: modulation {md if md is not None else 0:+.1f} dB, speech {pres['vad'] or 0:.2f}"
        if results:
            msg += " · tried " + ", ".join(f"{r['name']} {r['score']:.0f}" for r in results) + f" vs current {current['score']:.0f}"
            msg += " → applied" if applied else " → kept current"
        elif not found:
            msg += f" · nothing yet, next test in {self.interval:.0f} s · try: {hint}"
        if ai and ai.get("bonus") is not None:
            msg += f" · AI EAR {ai['bonus']:+.0f}"
        eng.smart.event(msg)
        return rec

    # ------------------------------------------------------------------ shared: settings vs the current rack
    def _ensure_vad(self) -> None:
        if self._vad is None:
            from .vad import StreamingVAD
            self._vad = StreamingVAD(self.engine.sr)

    @staticmethod
    def _goal_score(goal: str, ev: dict, base: dict) -> float:
        if goal == "time":
            return score_time(ev)
        if goal == "music":
            return score_music(ev, base)
        if goal == "faint":                      # type unknown: whichever reading (voice or music) improves most
            return max(score(ev, base), score_music(ev, base))
        return score(ev, base)

    def compare(self, cands: list, goal: str) -> tuple[dict | None, dict | None]:
        """Score candidate settings against the current rack on the same recent audio (silent, on copies)."""
        eng = self.engine
        sr = eng.sr
        self._ensure_vad()
        timem = goal == "time"
        ring = list(self.ring)
        if len(ring) < 50:
            return None, None
        if not timem:
            ring = ring[-int(self.CLIP * sr / eng.BLOCK):]
        items = [a for a, _ in ring]
        x = np.concatenate(items)
        self._clip_t0 = ring[-1][1] - len(x) / sr
        skip = int(sr * 0.5)
        mains = self._mains()
        trk = None
        if getattr(eng, "voicing_on", False) and not timem:
            from .voicing import recent_track
            trk = recent_track(eng.voicing, len(x) / sr)
        base = evidence(x[skip:], sr, self._vad, timem, mains, trk)
        y, lat = self._run_chain(None, items, 0.3)
        ev = evidence(y[lat + skip:], sr, self._vad, timem, mains, trk, lat / sr)
        cur = {"name": "current rack", **ev, "score": round(self._goal_score(goal, ev, base), 1)}
        res = []
        for name, rec in cands:
            y, lat = self._run_chain(rec, items, 0.3)
            ev = evidence(y[lat + skip:], sr, self._vad, timem, mains, trk, lat / sr)
            res.append({"name": name, "recipe": rec, **ev, "score": round(self._goal_score(goal, ev, base), 1)})
        top = max(res, key=lambda r: r["score"]) if res else None
        return top, cur

    def _goal(self) -> str:
        mode = self._mode()
        return mode if mode in ("time", "music", "faint") else "speech"

    def _nudges(self, goal: str, group: int) -> list[tuple[str, dict]]:
        """Small shifts around the live rack (re-acquire / STABILIZE): band edges, NR strength, crash repair, LMS."""
        B = self.engine.chain.blocks
        g = self._guide()
        banned = g.banned_recipes if g else set()
        out: list[tuple[str, dict]] = []
        k = group % 3
        if k == 0 and goal == "time" and B["timef"].enabled:
            k = 1                                   # the TIME FILTER decides the band on a time station
        if k == 0:
            bp = B["bandpass"].params
            lo, hi = float(bp["low"]), float(bp["high"])
            for dl, dh in ((0, 150), (0, -150), (-50, 0), (50, 0)):
                l2 = max(100.0, lo + dl)
                h2 = min(4500.0, max(l2 + 250.0, hi + dh))
                if goal == "music":
                    l2, h2 = min(l2, 200.0), max(h2, 3800.0)
                out.append((f"nudge · band {l2:.0f}-{h2:.0f} Hz", {"bandpass": {"enabled": True, "params": {"low": l2, "high": h2}}}))
        elif k == 1:
            s = float(B["nr"].params["strength"])
            lo_, hi_ = (0.2, 0.8) if goal == "time" else (0.4, 1.1) if goal == "music" else (0.4, 2.0)
            for d in (-0.1, 0.1, 0.25):
                v = round(float(np.clip(s + d, lo_, hi_)), 2)
                out.append((f"nudge · NR {v:.2f}", {"nr": {"enabled": True, "params": {"strength": v}}}))
        else:
            th = float(B["blanker"].params["threshold"])
            for d in (-1.0, 1.0):
                v = float(np.clip(th + d, 4.0, 14.0))
                out.append((f"nudge · crash repair {v:.0f}", {"blanker": {"enabled": True, "params": {"threshold": v}}}))
            if goal != "music":
                on = not B["lms"].enabled
                out.append((f"nudge · LMS {'on' if on else 'off'}",
                            {"lms": {"enabled": on, "params": {"mu": 0.03 if goal == "time" else 0.05,
                                                               "mix": 0.8 if goal == "time" else 0.7}}}))
        seen, res = set(), []
        for n, r in out:
            if n in seen or n in banned or not self._changes(r):
                continue
            seen.add(n)
            res.append((n, r))
        return res

    # ------------------------------------------------------------------ RE-ACQUIRE after it was good
    def _quality(self, m: dict) -> float | None:
        if self._mode() == "time":
            # capped: a strong lock saturates (its z swings ±50 % as minute marks pass through the window)
            return min(40.0, float(self.timelock.z)) if self.timelock.station else None
        q = m.get("sqi")
        return float(q) if q is not None else None

    def _memory_q(self) -> float | None:
        """How good the station sounds through the rack right now, for STATION MEMORY: the tick lock on time
        stations (tones + ticks are the goal), otherwise the heard (after-rack) quality."""
        if self._mode() == "time":
            return self._quality({})
        h = getattr(getattr(self.engine, "out_analyzer", None), "metrics", None) or {}
        q = h.get("sqi")
        return float(q) if q is not None else None

    def set_anchor(self, why: str) -> None:
        """Remember the rack + reception quality of a good moment: what re-acquire returns to / searches around."""
        from .guide import rack_state
        m = self.engine.analyzer.metrics or {}
        q = self.q_ema if self.q_ema is not None else self._quality(m)
        self.anchor = {"rack": rack_state(self.engine.chain), "q": q, "ts": time.monotonic(), "why": why,
                       "noise": m.get("noise_db"), "imp": float(m.get("impulse_rate") or 0.0),
                       "name": self.current["name"] if self.current else "the rack as it was"}
        self.reacq = {"phase": None, "low_since": None, "rounds": 0, "t_round": 0.0, "note": ""}
        self.engine.smart.event(f"RE-ACQUIRE anchor: {why}; quality {q if q is None else round(q, 1)} kept as the "
                                f"reference (bursts of static are ridden out, a lasting drop gets small re-tunes)")

    def _reacquire_tick(self, now: float, g, m: dict, mode) -> bool:
        """True when re-acquire handled this tick (the normal hunt / EXPLORE wait)."""
        q = self._quality(m)
        if q is not None:
            self.q_ema = q if self.q_ema is None else 0.6 * self.q_ema + 0.4 * q
        if not (self.reacquire and self.apply) or g is None or self.q_ema is None:
            if self.ride:
                self._ride_end("re-acquire switched off")
            return False
        R, A = self.reacq, self.anchor
        good = self.last_found or (mode == "time" and self.timelock.locked)
        if good and R["phase"] is None and (A is None or self.q_ema >= 0.9 * (A["q"] or 0)):
            self.good_since = self.good_since or now
            if (A is None or now - A["ts"] > self.ANCHOR_FRESH) and now - self.good_since >= self.ANCHOR_AFTER:
                self.set_anchor("good reception for 30 s")
                R, A = self.reacq, self.anchor
        elif not good:
            self.good_since = None
        if A is None:
            return False
        if g.paused:
            return R["phase"] is not None
        imp = float(m.get("impulse_rate") or 0.0)
        noise = m.get("noise_db")
        burst = imp > max(3.0, 3.0 * A["imp"] + 1.0) or (noise is not None and A["noise"] is not None and noise > A["noise"] + 6.0)
        ratio = self.q_ema / A["q"] if A["q"] else 1.0
        if self.ride:
            if burst:
                self.ride["clear"] = None
                if now - self.ride["since"] > self.RIDE_MAX:
                    self._ride_end("the static lasted > 20 s: searching with small re-tunes instead")
                    R["low_since"] = now - self.LOW_FOR
                return True
            self.ride["clear"] = self.ride["clear"] or now
            if now - self.ride["clear"] >= 3.0:
                self._ride_end("burst over")
            return True
        if burst and R["rounds"] == 0 and R["low_since"] is None:
            self._ride_start(mode)
            return True
        if ratio < 0.7:
            R["low_since"] = R["low_since"] or now
            if now - R["low_since"] < self.LOW_FOR:
                return False
            if R["rounds"] >= self.NUDGE_ROUNDS:
                self.engine.smart.event(f"RE-ACQUIRE: {self.NUDGE_ROUNDS} rounds of small re-tunes didn't bring it "
                                        "back; the full hunt and EXPLORE take over")
                self.anchor = None
                self.reacq = {"phase": None, "low_since": None, "rounds": 0, "t_round": 0.0, "note": ""}
                return False
            if now - R["t_round"] >= self.ROUND_EVERY and not getattr(self.engine, "busy", False):
                R["phase"] = "search"
                self._nudge_round(self._goal(), "HUNT (RE-ACQUIRE)")
            return True
        if R["low_since"] is not None and ratio >= 0.9:
            if R["rounds"]:
                self.engine.smart.event(f"RE-ACQUIRE: reception back ({ratio * 100:.0f}% of the anchor)")
            R.update({"low_since": None, "phase": None, "rounds": 0})
        return False

    def _nudge_round(self, goal: str, source: str) -> dict | None:
        R = self.reacq
        cands = self._nudges(goal, R["rounds"])
        R["rounds"] += 1
        R["t_round"] = time.monotonic()
        if not cands:
            R["note"] = f"nudge {R['rounds']}/{self.NUDGE_ROUNDS}: nothing to shift"
            return None
        self.running = True
        try:
            top, cur = self.compare(cands, goal)
        finally:
            self.running = False
        margin = 2.0 if goal == "time" else 3.0
        ok = bool(top and cur and top["score"] > cur["score"] + margin)
        R["note"] = (f"nudge {R['rounds']}/{self.NUDGE_ROUNDS}: "
                     + (f"{top['name']} ({top['score']:.0f} vs {cur['score']:.0f})" if ok
                        else f"none beat the rack ({cur['score']:.0f})" if cur else "not enough audio yet"))
        if ok:
            self._apply(top, note=f"re-acquire: beats the rack {top['score']:.0f} vs {cur['score']:.0f}", source=source)
        self.engine.smart.event(f"RE-ACQUIRE {R['note']}" + (" → applied" if ok else ""))
        return top if ok else None

    def _ride_start(self, mode) -> None:
        g = self._guide()
        ch = self.engine.chain
        bl, nr = ch.blocks["blanker"], ch.blocks["nr"]
        if g is not None:
            g.check()
        self.ride = {"since": time.monotonic(), "clear": None, "bl": (bool(bl.enabled), float(bl.params["threshold"])),
                     "nr": float(nr.params["strength"])}
        bl.enabled = True
        bl.set_params(threshold=max(4.0, self.ride["bl"][1] - 2.0))
        cap = 0.8 if mode == "time" else 1.1 if mode == "music" else 1.8
        nr.set_params(strength=min(cap, self.ride["nr"] + 0.15))
        self.ride["set"] = (float(bl.params["threshold"]), float(nr.params["strength"]))
        if g is not None:
            g.manual()                      # temporary and restored exactly: not an experiment for WORSE to undo
        self.reacq["phase"] = "ride"
        self.engine.smart.event(f"RIDE-THROUGH: burst of static; crash repair {self.ride['bl'][1]:.0f}→"
                                f"{self.ride['set'][0]:.0f}, NR {self.ride['nr']:.2f}→{self.ride['set'][1]:.2f} until it "
                                "passes, then exactly back")

    def _ride_end(self, why: str) -> None:
        r, self.ride = self.ride, None
        self.reacq["phase"] = None
        if not r:
            return
        g = self._guide()
        ch = self.engine.chain
        bl, nr = ch.blocks["blanker"], ch.blocks["nr"]
        if g is not None:
            g.check()
        if abs(float(bl.params["threshold"]) - r["set"][0]) < 1e-6:      # nobody else moved it meanwhile
            bl.set_params(threshold=r["bl"][1])
            bl.enabled = r["bl"][0]
        if abs(float(nr.params["strength"]) - r["set"][1]) < 1e-6:
            nr.set_params(strength=r["nr"])
        if g is not None:
            g.manual()
        self.engine.smart.event(f"RIDE-THROUGH over ({why}): back to the anchor settings")

    # ------------------------------------------------------------------ STABILIZE (YOU: the station shifted)
    def stabilize(self, goal: str) -> dict:
        g = self._guide()
        if g is not None and g.paused:
            return {"started": False, "why": "HOLD is on: release it first"}
        if self.stab and self.stab.get("running"):
            return {"started": False, "why": "already stabilizing"}
        self.stab = {"running": True, "goal": goal, "step": 0, "steps": 6, "applied": [], "note": "starting",
                     "until": time.monotonic() + 120.0}
        if self.ride:
            self._ride_end("STABILIZE")
        threading.Thread(target=self._stabilize_run, args=(goal,), daemon=True, name="dxhq-stabilize").start()
        return {"started": True, "goal": goal}

    def _stabilize_run(self, goal: str) -> None:
        S = self.stab
        g = self._guide()
        margin = 2.0 if goal == "time" else 3.0
        try:
            self.running = True
            for r in range(4):                       # small shifts first: the station moved, the rack was fine
                if g is not None and g.paused:
                    break
                S["step"] = r + 1
                cands = self._nudges(goal, r)
                if not cands:
                    continue
                top, cur = self.compare(cands, goal)
                if top and cur and top["score"] > cur["score"] + margin:
                    self._apply(top, note=f"STABILIZE {top['score']:.0f} vs {cur['score']:.0f}", source="YOU: STABILIZE")
                    S["applied"].append(top["name"])
                S["note"] = f"step {r + 1}/6: " + (S["applied"][-1] if S["applied"] else "rack holds up")
            for i in range(2):                       # then two wider tries
                if g is not None and g.paused:
                    break
                S["step"] = 5 + i
                name, rec = self._variant()
                if not self._changes(rec):
                    continue
                top, cur = self.compare([(name, rec)], goal)
                if top and cur and top["score"] > cur["score"] + margin:
                    self._apply(top, note=f"STABILIZE {top['score']:.0f} vs {cur['score']:.0f}", source="YOU: STABILIZE")
                    S["applied"].append(top["name"])
            self.running = False
            self.set_anchor(f"STABILIZE for {goal.upper()}")
            S["note"] = ("kept: " + ", ".join(S["applied"][-3:])) if S["applied"] else "nothing beat the rack: kept it, new reference set"
            self.engine.smart.event(f"STABILIZE ({goal}) done: {S['note']}")
        except Exception as e:  # noqa: BLE001
            S["note"] = f"error: {e}"[:120]
        finally:
            S["running"] = False
            self.running = False

    def stab_state(self) -> dict | None:
        S = self.stab
        if not S:
            return None
        return {"running": S["running"], "goal": S["goal"], "step": S["step"], "steps": S["steps"], "note": S["note"],
                "fast_drift": time.monotonic() < S["until"]}

    # ------------------------------------------------------------------ FAINT SIGNAL: where in the band is it?
    def _faint_candidates(self) -> list[tuple[str, dict]]:
        v16, _ = self.audio16(45.0)
        loc = locate_bands(v16)
        self.faint = loc
        if not loc["active"]:
            return []
        lo, hi = loc["lo"], loc["hi"]
        lo2, hi2 = max(150.0, lo), min(4500.0, max(hi, lo + 600.0))
        out = [(f"faint · keep {lo2:.0f}-{hi2:.0f} Hz, NR focus",
                {"bandpass": {"enabled": True, "params": {"low": lo2, "high": hi2}},
                 "nr": {"enabled": True, "params": {"strength": 1.1, "max_atten_db": 14.0, "focus_lo": lo2,
                                                    "focus_hi": hi2, "focus_relief": 0.4}},
                 "blanker": {"enabled": True}, "lms": {"enabled": True, "params": {"mu": 0.04, "mix": 0.7}}}),
               (f"faint · keep {lo2:.0f}-{hi2:.0f} Hz, gentle",
                {"bandpass": {"enabled": True, "params": {"low": max(120.0, lo2 - 100), "high": min(4800.0, hi2 + 300)}},
                 "nr": {"enabled": True, "params": {"strength": 0.8, "max_atten_db": 10.0, "focus_lo": lo2,
                                                    "focus_hi": hi2, "focus_relief": 0.3}},
                 "blanker": {"enabled": True}, "lms": {"enabled": False}})]
        g = self._guide()
        banned = g.banned_recipes if g else set()
        return [c for c in out if c[0] not in banned]

    def _apply(self, best: dict, note: str = "", source: str = "HUNT") -> None:
        ch = self.engine.chain
        g = self._guide()
        if g is not None:
            g.tag(f"{source}: {best['name']}")
        for k, cfg in best["recipe"].items():
            b = ch.blocks.get(k)
            if b is None:
                continue
            if k not in self.held:
                self.held[k] = g.held.get(k, b.auto) if g else b.auto
            b.auto = False                            # hold it: AUTO would release it again on a "noise" verdict
            b.enabled = bool(cfg.get("enabled", True))
            if "params" in cfg:
                b.set_params(**cfg["params"])
        self.current = {"name": best["name"], "recipe": copy.deepcopy(best["recipe"])}
        if g is not None:
            g.check()                                 # journal it now, so WORSE can undo exactly this
        self.engine.smart.event(f"HUNT: applied '{best['name']}' to the live rack" + (f" ({note})" if note else "")
                                + "; AUTO paused on those modules · ▲ BETTER keeps it, ▼ WORSE undoes it")


# pure-noise reading of each band (dB, measured offline on 8 × 40 s of white noise): narrow low bands have slow
# envelopes even in noise, so each band is judged against its own baseline, not against 0
FAINT_NOISE_DB = (3.25, 2.67, 2.10, 1.28, 1.33, 0.68, 0.45, 0.31, 0.11, 0.03, 0.06, -0.29)


def locate_bands(v16: np.ndarray, sr: int = 16000) -> dict:
    """Which 1/3-octave bands (200-3200 Hz) carry station-like rhythm: syllabic / musical 2-8 Hz envelope modulation
    in each band against the 3.3-5.1 kHz noise-only reference (the measure the presence test validates) and against
    that band's own pure-noise baseline, so neither the receiver's response nor the band width can fake it. A program
    spans several bands: at least two adjacent ones must agree. Needs ≥ 15 s; longer listening finds fainter signals."""
    secs = len(v16) / sr
    if secs < 15:
        return {"active": [], "bands": [], "lo": None, "hi": None, "seconds": round(secs, 1)}
    ref = float(np.mean([_modband(v16, sr, a, b) for a, b in ((3300, 3900), (3900, 4500), (4500, 5100))]))
    edges = [200.0 * 2 ** (k / 3) for k in range(13)]            # 200 … 3200 Hz
    thr = max(1.0, 3.0 * 0.45 * float(np.sqrt(40.0 / secs)))     # noise spread per band ≈ 0.35-0.48 dB on 40 s
    bands = []
    for i, (a, b) in enumerate(zip(edges[:-1], edges[1:])):
        dbv = float(10 * np.log10(_modband(v16, sr, a, b) / max(ref, 1e-12))) - FAINT_NOISE_DB[i]
        prior = 1.0 if 300 <= a <= 2500 else 0.0                  # AM program range gets the benefit of the doubt
        bands.append({"lo": round(a), "hi": round(b), "db": round(dbv, 2), "active": dbv >= thr - 0.3 * prior})
    best, run = [], []
    for x in bands + [{"active": False}]:                         # longest run of adjacent active bands
        if x["active"]:
            run.append(x)
        else:
            if len(run) > len(best):
                best = run
            run = []
    if len(best) < 2:
        return {"active": [], "bands": bands, "lo": None, "hi": None, "seconds": round(secs, 1), "threshold_db": round(thr, 2)}
    return {"active": [(x["lo"], x["hi"]) for x in best], "bands": bands, "lo": float(best[0]["lo"]),
            "hi": float(best[-1]["hi"]), "seconds": round(secs, 1), "threshold_db": round(thr, 2)}
