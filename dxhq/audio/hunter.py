"""SIGNAL HUNT: keep looking for a station you *should* be able to hear but can't.

Runs only when BOTH are true:
  1. the tuned frequency has a station that is scheduled on air AND whose path is predicted OPEN or MARGINAL
     (same deterministic model as Identify), and
  2. the audio is only noise: the speech detector has heard essentially nothing for 30 s and the analyzer sees
     noise / noisy program with low SNR (dead air with no audio at all doesn't count).

Each run takes the last few seconds of real audio and, silently and offline, processes it through a series of
"isolation recipes" (tight voice band-pass + strong noise reduction, LMS line enhancer, wide music band, the
neural denoiser if downloaded...). Each result is scored for *evidence of a signal*:
    VAD   - how sure the speech detector is that someone is talking (top 20 % of 32 ms windows)
    MOD   - syllabic modulation ratio (2-8 Hz vs 10-25 Hz envelope energy) in the voice band
    FLAT  - how much less noise-like (spectrally flat) the voice band became
After a first sweep it refines the best recipe (band-pass edges, NR strength) on later runs.
If a recipe finds evidence it can be applied to the live rack (HUNT APPLY), and the event feed says so.

Interval: 20 s at first; doubles after every empty run up to 5 min (no point burning CPU on a dead band);
back to 20 s when the frequency changes, when evidence appears, or when a new station comes on air.
When real signal shows up on its own, the hunter hands back to SELF-TUNE and restores the AUTO modules.
"""
from __future__ import annotations

import copy
import threading
import time
from collections import deque

import numpy as np
from scipy import signal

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
    ("music · wide + gentle NR", {"highpass": {"enabled": True, "params": {"cutoff": 120.0}},
                                  "bandpass": {"enabled": True, "params": {"low": 150.0, "high": 4000.0}},
                                  "nr": {"enabled": True, "params": {"strength": 1.0, "max_atten_db": 14.0}},
                                  "hum": {"enabled": True}, "tones": {"enabled": True}}),
    ("AI · neural denoiser", {"bandpass": {"enabled": True, "params": {"low": 250.0, "high": 3500.0}},
                              "neural": {"enabled": True, "params": {"mix": 1.0}},
                              "nr": {"enabled": True, "params": {"strength": 0.8, "max_atten_db": 12.0}}}),
]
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


def presence(v16: np.ndarray, vad) -> dict:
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
    present = mod_db >= thr or vad_top >= 0.5
    return {"mod_db": round(mod_db, 2), "vad": round(vad_top, 3), "present": bool(present), "seconds": round(secs, 1),
            "threshold_db": round(thr, 2)}


def evidence(x: np.ndarray, sr: int, vad) -> dict:
    """Deterministic 'is there a station in here?' measures for one clip."""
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
    return {"vad": round(vad_top, 3), "mod": round(mod, 2), "flat": round(flat, 3)}


def score(ev: dict, base: dict) -> float:
    return 100 * ev["vad"] + 2 * max(0.0, ev["mod"] - base["mod"]) + 30 * max(0.0, base["flat"] - ev["flat"])


class Hunter:
    WINDOW = 6.0
    BASE_INTERVAL, MAX_INTERVAL = 20.0, 300.0

    def __init__(self, engine) -> None:
        self.engine = engine
        self.enabled = True
        self.apply = True
        self.ring: deque = deque(maxlen=int(self.WINDOW * engine.sr / engine.BLOCK) + 2)
        self.vad_long: deque = deque(maxlen=int(30 * engine.sr / engine.BLOCK))     # 30 s of live VAD
        # 60 s of raw audio at 16 kHz for the presence test (longer listening = deeper detection)
        self.ring16: deque = deque(maxlen=int(60 * engine.sr / engine.BLOCK))
        self.dec = engine.sr // 16000
        self.dsos = signal.butter(8, 7000, fs=engine.sr, output="sos")
        self.dzi = np.zeros((self.dsos.shape[0], 2))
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
        self.knob_i = 0
        self.targets: list = []
        self.t_targets = 0.0
        self.state = {"status": "idle", "why": "starting"}
        self.history: deque = deque(maxlen=20)
        self.on_result = None
        self.stop_ev = threading.Event()
        self.thread: threading.Thread | None = None
        self._vad = None

    # ------------------------------------------------------------------ feed / thread
    def push(self, x: np.ndarray, vad: float | None) -> None:
        self.ring.append(x.copy())
        self.vad_long.append(-1.0 if vad is None else vad)
        if self.enabled:
            f, self.dzi = signal.sosfilt(self.dsos, x, zi=self.dzi)
            d = f[self.dphase::self.dec].astype(np.float32)
            self.dphase = (self.dphase - len(x)) % self.dec
            self.ring16.append(d)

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
                self.state = {"status": "error", "why": str(e)[:160]}

    # ------------------------------------------------------------------ decision
    def _reset(self, why: str) -> None:
        self.interval = self.BASE_INTERVAL
        self.next_run = 0.0
        self.recipe_i = 0
        self.best = None
        self.runs = 0
        self.release_hold(why)

    def release_hold(self, why: str = "") -> None:
        if not self.held:
            return
        ch = self.engine.chain
        g = getattr(self.engine, "guide", None)
        for k, auto in self.held.items():
            b = ch.blocks.get(k)
            if b is not None and not (g and k in g.held):    # the speech focus still holds it; it restores later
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
        g0 = getattr(eng, "guide", None)
        if not eng.running or (not f and not (g0 and g0.speech)):
            self.state = {"status": "idle", "why": "set the tuned frequency on RECEIVE"}
            return
        if f != self.freq:
            self.freq = f
            self.targets, self.t_targets = [], 0.0
            self._reset("frequency changed")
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
        signal_present = (speech_share is not None and speech_share > 0.25) or \
                         (m.get("kind") in ("speech", "music") and (m.get("snr_db") or 0) > 8)
        if signal_present:
            if self.held:
                self.release_hold("signal is coming through; SELF-TUNE takes over")
            self.state = {"status": "listening", "why": "signal present: SELF-TUNE is optimising it", "targets": self._tg()}
            self.interval = self.BASE_INTERVAL
            return
        g = getattr(eng, "guide", None)
        guided = bool(g and g.speech)
        if not self.targets and not guided:
            self.state = {"status": "idle", "why": "no station scheduled here with an open path right now", "targets": []}
            return
        if g and g.paused:
            self.state = {**self.state, "status": "waiting", "why": f"paused {g.state()['paused_s']} s after your WORSE: listen first", "targets": self._tg()}
            return
        if len(self.ring) < self.ring.maxlen - 2 or len(self.vad_long) < self.vad_long.maxlen // 2:
            self.state = {"status": "waiting", "why": "collecting audio…", "targets": self._tg()}
            return
        if getattr(eng, "busy", False):
            self.state = {**self.state, "status": "waiting", "why": "audio thread busy: next test postponed", "targets": self._tg()}
            return
        if now < self.next_run:
            self.state = {**self.state, "status": "hunting", "next_in": round(self.next_run - now), "targets": self._tg()}
            return
        self.run_once()
        self.next_run = time.monotonic() + self.interval

    def _tg(self) -> list:
        return [{"station": t["station"], "state": t["path"]["state"], "freq_khz": t["freq_khz"]} for t in self.targets]

    # ------------------------------------------------------------------ experiments
    def _candidates(self) -> list[tuple[str, dict]]:
        ready = self.engine.chain.neural.ready
        g = getattr(self.engine, "guide", None)
        banned = g.banned_recipes if g else set()
        speech = bool(g and g.speech)
        base = [r for r in RECIPES if (ready or "neural" not in r[1]) and r[0] not in banned
                and not (speech and r[0].startswith("music"))]
        if self.best is None or self.recipe_i < len(base):
            # first sweep: two recipes per run
            out = base[self.recipe_i: self.recipe_i + 2]
            self.recipe_i += len(out)
            return out
        # refinement around the best recipe found so far: optimise isolation
        name, rec = self.best["name"], copy.deepcopy(self.best["recipe"])
        bp = rec.setdefault("bandpass", {"enabled": True, "params": {"low": 300.0, "high": 2700.0}})["params"]
        nr = rec.setdefault("nr", {"enabled": True, "params": {"strength": 1.4, "max_atten_db": 18.0}})["params"]
        k = self.runs % 3
        variants = []
        if k == 0:
            for dl, dh in ((50, -300), (-50, 300)):
                r2 = copy.deepcopy(rec)
                r2["bandpass"]["params"] = {"low": max(100.0, bp["low"] + dl), "high": min(4500.0, max(bp["low"] + 600, bp["high"] + dh))}
                variants.append((f"{name.split(' ·')[0]} · band {r2['bandpass']['params']['low']:.0f}-{r2['bandpass']['params']['high']:.0f} Hz", r2))
        elif k == 1:
            for ds in (-0.3, 0.3):
                r2 = copy.deepcopy(rec)
                r2["nr"]["params"] = {**nr, "strength": float(np.clip(nr.get("strength", 1.4) + ds, 0.4, 2.0))}
                variants.append((f"{name.split(' ·')[0]} · NR {r2['nr']['params']['strength']:.1f}", r2))
        else:
            r2 = copy.deepcopy(rec)
            r2["lms"] = {"enabled": not rec.get("lms", {}).get("enabled", False), "params": {"mu": 0.05, "mix": 0.7}}
            variants.append((f"{name.split(' ·')[0]} · LMS {'on' if r2['lms']['enabled'] else 'off'}", r2))
        return [v for v in variants if v[0] not in banned]

    def run_once(self) -> dict:
        eng = self.engine
        if self._vad is None:
            from .vad import StreamingVAD
            self._vad = StreamingVAD(eng.sr)
        # 1) is anything there at all? (raw audio, up to 60 s: cannot be faked by processing)
        pres = presence(np.concatenate(list(self.ring16)) if self.ring16 else np.zeros(0), self._vad)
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
            eng.smart.event(f"HUNT knob test: {knob_change['change']} → station-modulation {knob_change['mod_before']:+.1f} → "
                            f"{knob_change['mod_after']:+.1f} dB ({'helps' if knob_change['delta'] > 0.3 else 'no clear change' if knob_change['delta'] > -0.3 else 'worse'})")
        prev_present = bool(self.last_presence and self.last_presence.get("present"))
        self.last_knobs, self.last_presence = knobs, pres
        # confirmation: two consecutive positive tests, or one strong one (well above threshold / clear speech)
        strong = pres["present"] and ((pres["vad"] or 0) >= 0.5 or
                                      (pres["mod_db"] or 0) >= (pres["threshold_db"] or 9) + 0.5)
        pres = {**pres, "confirmed": bool(pres["present"] and (prev_present or strong))}
        items = list(self.ring)
        x = np.concatenate(items)
        self.baseline = base = evidence(x[int(eng.sr * 0.5):], eng.sr, self._vad)
        results = []
        # 3) only when there is evidence of a station: try isolation recipes (scored by the speech detector,
        #    which almost never fires on noise; modulation/flatness gains are NOT trusted: NR fakes those on noise)
        g = getattr(eng, "guide", None)
        guided = bool(g and g.speech)          # YOU said it's speech: experiment even without measurable evidence
        for name, rec in (self._candidates() if pres["present"] or guided else []):
            ch = copy.deepcopy(eng.chain)
            ch.raw_mode, ch.mix = False, 0.0
            ch.input.auto = False
            for k, cfg in rec.items():
                b = ch.blocks.get(k)
                if b is None:
                    continue
                b.enabled = bool(cfg.get("enabled", True))
                if "params" in cfg:
                    b.set_params(**cfg["params"])
            ch.vad_prob = 0.05                       # tell NR it is all "gap": learn the noise hard
            ch.program_prob = 0.9                    # but let the leveler ride
            outs = []
            for j, xb in enumerate(items):
                outs.append(ch.process(xb)[2])
                if j % 8 == 7:
                    time.sleep(0.002)            # yield to the live audio thread
            y = np.concatenate(outs)[ch.latency() + int(eng.sr * 0.5):]
            ev = evidence(y, eng.sr, self._vad)
            # normally trust only the speech detector (NR fakes modulation on noise). With your speech hint the
            # detector is exactly what can't hear it, so syllabic modulation / de-flattening count too; your
            # BETTER / WORSE then confirms or rejects what gets applied.
            sc = score(ev, base) if guided else 100 * ev["vad"]
            results.append({"name": name, "recipe": rec, **ev, "score": round(sc, 1)})
        self.runs += 1
        top = max(results, key=lambda r: r["score"]) if results else None
        improved = bool(top and (self.best is None or top["score"] > self.best["score"] + 1))
        if improved:
            self.best = top
        found = bool(pres["confirmed"]) or guided
        tries = getattr(self, "profile_tries", None) or knob_tries()
        hint = tries[self.knob_i % len(tries)]
        self.knob_i += 1
        if found:
            self.interval = 30.0                     # keep optimising isolation while there is something there
            if self.apply and improved and (self.best["vad"] >= 0.2 or (guided and self.best["score"] >= 5)):
                self._apply(self.best)
        elif pres["present"] or (pres["mod_db"] is not None and pres["mod_db"] >= 0.5 * (pres["threshold_db"] or 1)):
            self.interval = self.BASE_INTERVAL       # faint hint: keep looking at the base rate
        else:
            self.interval = min(self.MAX_INTERVAL, self.interval * 2)
            self.best = None if not self.held else self.best
        rec = {"ts": time.time(), "run": self.runs, "presence": pres, "baseline": base, "knob_change": knob_change,
               "tried": [{k: r[k] for k in ("name", "vad", "mod", "flat", "score")} for r in results],
               "best": {k: self.best[k] for k in ("name", "vad", "mod", "flat", "score")} if self.best else None,
               "found": found, "guided": guided,
               "applied": bool(found and self.apply and improved and self.best and (self.best["vad"] >= 0.2 or (guided and self.best["score"] >= 5)))}
        self.history.appendleft(rec)
        md = pres["mod_db"]
        self.state = {"status": ("guided" if guided and not pres["confirmed"] else "found") if found else "hunting",
                      "why": (("YOU hear speech: voice-isolation experiments" + (f"; best so far '{self.best['name']}' (score {self.best['score']:.0f})" if self.best else "")
                               if guided and not pres["confirmed"] else f"station audio detected (modulation {md:+.1f} dB, speech {pres['vad']:.2f})"
                               + (f"; best isolation '{self.best['name']}'" if self.best else ""))
                              if found else
                              (f"only noise: nothing detectable in the last {pres['seconds']:.0f} s"
                               + (f" (modulation {md:+.1f} dB, needs ≥ {pres['threshold_db']:+.1f}; noise alone ≈ 0)" if md is not None else ""))
                               + (" · a hint: re-testing to confirm" if pres["present"] and not found else "")),
                      "targets": self._tg(), "runs": self.runs, "interval_s": round(self.interval), "next_in": round(self.interval),
                      "presence": pres, "best": rec["best"], "knob_change": knob_change, "try_knob": None if found else hint}
        if self.on_result:
            try:
                self.on_result(rec)
            except Exception:  # noqa: BLE001
                pass
        eng.smart.event(f"HUNT #{self.runs}: modulation {md if md is not None else 0:+.1f} dB, speech {pres['vad'] or 0:.2f}"
                        + (" · STATION AUDIO DETECTED · " + ", ".join(f"{r['name']} → speech {r['vad']:.2f}" for r in results) if found
                           else f" · nothing yet, next test in {self.interval:.0f} s · try: {hint}"))
        return rec

    def _apply(self, best: dict) -> None:
        ch = self.engine.chain
        g = getattr(self.engine, "guide", None)
        if g is not None:
            g.tag(f"HUNT: {best['name']}")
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
        self.engine.smart.event(f"HUNT: applied '{best['name']}' to the live rack (speech evidence {best['vad']:.2f}); "
                                "AUTO paused on those modules until the signal comes through or the hunt ends")
