"""SELF-TUNE: a silent A/B tuner that closes the loop on what you actually hear.

Every few seconds it takes the last ~4 s of real radio audio, runs a copy of the live filter rack over it
several times with one setting nudged up / down (e.g. noise-reduction strength, band-pass top edge, leveler
release, fade-EQ depth, crash-repair threshold), scores each result, and moves the live setting a step toward
the winner. Nothing is audible: it all happens on copies in a background thread.

Score (higher is better), computed with the VAD's per-block speech probability from the live run:
    speech-vs-gap level difference in 300–3000 Hz  (noise pushed down between words)
  + 0.5 × syllabic modulation ratio                (words stand out from the background)
  - 1.0 × speech loss beyond 1 dB vs. the current setting   (don't eat the voice / "underwater" sound)
"""
from __future__ import annotations

import copy
import threading
import time
from collections import deque

import numpy as np
from scipy import signal

from . import offline

# (block, param, step, lo, hi, multiplicative?)
KNOBS = [
    ("nr", "strength", 0.2, 0.3, 2.0, False),
    ("bandpass", "high", 300.0, 2200.0, 5000.0, False),
    ("agc", "release_ms", 1.5, 200.0, 3000.0, True),
    ("fadeeq", "depth_db", 2.0, 0.0, 10.0, False),
    ("nr", "max_atten_db", 3.0, 6.0, 24.0, False),
    ("blanker", "threshold", 1.5, 5.0, 14.0, False),
    # SPEECH PATTERN isolation: more always "measures" cleaner, so the range is capped (moderate) and ▼ WORSE is
    # the brake (it bans that direction for a while)
    ("nr", "comb_db", 2.0, 0.0, 10.0, False),
    ("agc", "gap_db", 2.0, 0.0, 10.0, False),
]


# With YOU's I HEAR MUSIC hint: score the whole program band, never narrow it below 3.8 kHz, keep NR gentle and
# crash repair less eager (drum hits), and ignore syllabic modulation (a voice measure that music doesn't have).
MUSIC_BAND = (150.0, 4500.0)
MUSIC_LIMITS = {"bandpass.high": (3800.0, None), "nr.strength": (None, 1.2), "nr.max_atten_db": (None, 14.0),
                "blanker.threshold": (9.0, None)}
# Time station: judge the tick / tone / announcement band, keep NR gentle (steady tones look like noise to it),
# never cut the band below the 1000 / 1200 Hz ticks, and no syllabic-modulation term.
TIME_BAND = (300.0, 1400.0)
TIME_LIMITS = {"bandpass.high": (1400.0, None), "nr.strength": (None, 0.9), "nr.max_atten_db": (None, 10.0),
               "blanker.threshold": (9.0, None)}


def score_audio(y: np.ndarray, vad: np.ndarray, sr: int, block: int, skip: int = 25,
                band: tuple[float, float] = (300.0, 3000.0)) -> dict:
    bp = signal.butter(4, list(band), "bandpass", fs=sr, output="sos")
    yb = signal.sosfilt(bp, y)
    nb = len(yb) // block
    lv = 10 * np.log10(np.mean(yb[: nb * block].reshape(nb, block) ** 2, axis=1) + 1e-12)
    v = vad[:nb]
    lv, v = lv[skip:], v[skip:]
    sp, gp = v > 0.6, v < 0.2
    if sp.sum() >= 15 and gp.sum() >= 15:
        speech, gap = float(np.median(lv[sp])), float(np.median(lv[gp]))
    else:   # music / no gaps: percentiles of the block levels
        speech, gap = float(np.percentile(lv, 80)), float(np.percentile(lv, 20))
    e = np.sqrt(np.mean(y[: nb * block].reshape(nb, block) ** 2, axis=1))[skip:] + 1e-9
    d = 20 * np.log10(e)
    d -= d.mean()
    S = np.abs(np.fft.rfft(d * np.hanning(len(d)))) ** 2
    f = np.fft.rfftfreq(len(d), block / sr)
    mod = float(10 * np.log10((S[(f >= 2) & (f < 8)].sum() + 1e-9) / (S[(f >= 10) & (f < 25)].sum() + 1e-9)))
    return {"speech": speech, "gap": gap, "snr": speech - gap, "mod": mod}


class Tuner:
    PERIOD = 30.0       # was 8 s: each run is a ~1-3 s CPU burst, too much for a busy 4-core PC
    WINDOW = 3.0

    def __init__(self, engine) -> None:
        self.engine = engine
        self.enabled = True
        self.ring: deque = deque(maxlen=int(self.WINDOW * engine.sr / engine.BLOCK) + 5)
        self.knob_i = 0
        self.last: dict | None = None
        self.history: deque = deque(maxlen=30)
        self.thread: threading.Thread | None = None
        self.stop_ev = threading.Event()
        self.on_result = None          # callback(dict) -> learner
        self._kicked = False
        self.focus: deque = deque(maxlen=12)   # settings you said moved the right way: test those next

    def kick(self) -> None:
        """Run the next test right away (after WORSE / HOLD released)."""
        self._kicked = True

    def push(self, x: np.ndarray, vad: float | None) -> None:
        self.ring.append((x.copy(), -1.0 if vad is None else float(vad)))

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_ev.clear()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="dxhq-tuner")
        self.thread.start()

    def stop(self) -> None:
        self.stop_ev.set()

    def _wait(self) -> bool:
        t0 = time.monotonic()
        while time.monotonic() - t0 < self.PERIOD:
            if self.stop_ev.wait(1.0):
                return True
            if self._kicked and time.monotonic() - t0 > 2.0:
                break
        self._kicked = False
        return False

    def _loop(self) -> None:
        while not self._wait():
            g = getattr(self.engine, "guide", None)
            if not self.enabled or not self.engine.running or getattr(self.engine, "busy", False) or (g and g.paused):
                continue                     # audio thread is loaded: skip this turn rather than cause glitches
            try:
                self.step()
            except Exception as e:  # noqa: BLE001
                self.last = {"error": str(e)[:160], "ts": time.time()}

    def _eligible(self, chain) -> list[tuple]:
        out = []
        g = getattr(self.engine, "guide", None)
        for k in KNOBS:
            b = chain.blocks.get(k[0])
            if b is not None and b.enabled and b.auto:
                out.append(k)
        return out

    def step(self) -> dict | None:
        eng = self.engine
        items = list(self.ring)
        if len(items) < self.ring.maxlen - 5:
            return None
        x = np.concatenate([a for a, _ in items])
        vads = np.array([v for _, v in items])
        m = eng.analyzer.metrics or {}
        if m.get("dropout") or m.get("kind") == "silence":
            return None
        h = getattr(eng, "hunter", None)
        if h is not None and getattr(h, "running", False):
            return None          # a hunt run is using the CPU right now: next turn
        g = getattr(eng, "guide", None)
        if m.get("kind") == "noise" and not (g is not None and g.hinted) \
                and not (h is not None and h.state.get("status") == "found"):
            return None          # pure static and nobody says there's a program: the hunt explores instead
        live = eng.chain
        knobs = self._eligible(live)
        if not knobs:
            return None
        pick = None
        while self.focus and pick is None:       # follow your BETTER first
            key = self.focus.popleft()
            pick = next((k for k in knobs if f"{k[0]}.{k[1]}" == key), None)
        if pick is None:
            pick = knobs[self.knob_i % len(knobs)]
            self.knob_i += 1
        blk, prm, step, lo, hi, mult = pick
        key = f"{blk}.{prm}"
        music = bool(g is not None and getattr(g, "music", False))
        timem = bool(g is not None and getattr(g, "time_station", False))
        limits = TIME_LIMITS if timem else MUSIC_LIMITS if music else {}
        if key in limits:
            mlo, mhi = limits[key]
            lo, hi = (max(lo, mlo) if mlo is not None else lo), (min(hi, mhi) if mhi is not None else hi)
        base_v = float(live.blocks[blk].params[prm])

        def stepped(v, d, n=1):
            for _ in range(n):
                v = v * step if (mult and d > 0) else v / step if mult else v + d * step
            return float(np.clip(v, lo, hi))

        pref = g.prefer(key) if g is not None else 0
        dirs = [d for d in (1, -1) if not (g is not None and g.avoided(key, d)) and (not pref or d == pref)]
        cands = {base_v}
        for d in dirs:
            cands.add(stepped(base_v, d))
            if d == pref:
                cands.add(stepped(base_v, d, 2))     # you liked this direction: look a bit further too
        cands = sorted(cands)
        if len(cands) < 2:
            return None
        snapshot = copy.deepcopy(live)
        snapshot.raw_mode = False
        snapshot.mix = 0.0
        snapshot.neural.enabled = False          # too slow / shared state for offline A/B
        snapshot.input.auto = False
        B = eng.BLOCK
        results = {}
        # SPEECH PATTERN: the raw input's pitch track over this clip; each candidate is also judged by how far the
        # voice's harmonics stand above the noise between them in its output (can't be faked: pitch from the input)
        trk = speech = None
        if getattr(eng, "voicing_on", False) and not timem:
            from .voicing import recent_blocks, recent_track
            trk = recent_track(eng.voicing, len(x) / eng.sr)
            speech = recent_blocks(eng.voicing, len(items))
        for v in cands:
            ch = copy.deepcopy(snapshot)
            ch.blocks[blk].set_params(**{prm: v})
            # judged in the hunt's worker process (the live audio never waits on it), else here
            done = offline.run_chain(ch, [xb for xb, _ in items], [None if vb < 0 else vb for _, vb in items], speech)
            if done is not None:
                y, lat = done
            else:
                outs = []
                for i, (xb, vb) in enumerate(items):
                    ch.vad_prob = None if vb < 0 else vb
                    if speech is not None:
                        ch.nr.f0, ch.nr.vconf = speech[i]
                    outs.append(ch.process(xb)[2])
                    if i % 8 == 7:
                        time.sleep(0.002)        # yield the CPU / GIL so the live audio thread is never starved
                y = np.concatenate(outs)
                lat = ch.latency()
            y = y[lat:]
            vv = np.repeat(vads, 1)[: len(y) // B]
            results[v] = score_audio(y, vv, eng.sr, B, band=TIME_BAND if timem else MUSIC_BAND if music else (300.0, 3000.0))
            if trk is not None:
                from .voicing import harmonic_contrast
                results[v]["harm"] = harmonic_contrast(y, eng.sr, trk, end_offset_s=lat / eng.sr)
        base = results[base_v]

        def total(r):
            loss = max(0.0, base["speech"] - r["speech"] - 1.0)
            t = r["snr"] + (0.0 if music or timem else 0.5) * r["mod"] - 1.0 * loss
            hc, hb = r.get("harm"), base.get("harm")
            if hc is not None and hb is not None:      # harmonics clearer: better; harmonics buried: the voice is eaten
                t += 0.5 * (hc - hb) - 1.0 * max(0.0, hb - hc - 1.0)
            return t

        scores = {v: total(r) for v, r in results.items()}
        best = max(scores, key=scores.get)
        gain = scores[best] - scores[base_v]
        # in the direction you said is right, a step only has to be no worse by the meters
        need = 0.0 if pref and (best - base_v) * pref > 0 else 0.4
        res = {"ts": time.time(), "block": blk, "param": prm, "from": base_v, "to": best if gain > need else base_v,
               "gain": round(gain, 2), "scores": {round(k, 2): round(s, 2) for k, s in scores.items()}, "applied": False,
               "following_you": bool(pref)}
        if best != base_v and gain > need and live.blocks[blk].auto and live.blocks[blk].enabled:
            if getattr(eng, "guide", None) is not None:
                eng.guide.tag("SELF-TUNE (following your BETTER)" if pref else "SELF-TUNE")
            live.blocks[blk].set_params(**{prm: best})
            res["applied"] = True
            eng.smart.event(f"SELF-TUNE: {live.blocks[blk].name} {prm.replace('_', ' ')} {base_v:g} → {best:g} "
                            f"(+{gain:.1f} on the last {self.WINDOW:.0f} s)")
        self.last = res
        self.history.appendleft(res)
        if self.on_result:
            try:
                self.on_result(res)
            except Exception:  # noqa: BLE001
                pass
        return res
