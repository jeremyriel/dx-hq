"""COACH: tells you which control on *your* radio to turn next, tracks whether reception is improving,
runs guided A/B experiments and the MW ferrite-rotation sweep.

Radio-agnostic: the controls it may suggest come from the operator's radio profile (SYSTEM → RADIO &
CONTROLS, see radio_templates.py). A control the radio does not have, or that the operator switched off for
the coach, is never suggested."""
from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime, timezone

import numpy as np

from .. import radio_templates as rt
from ..db import Experiment, band_for, session


def _profile() -> dict:
    from ..config import config
    return config.radio


def _antenna() -> dict:
    from ..config import config
    return config.data.get("antenna") or {}


def default_state(profile: dict | None = None) -> dict:
    """Radio state (entered/updated in the UI): frequency + one value per control the radio has."""
    p = profile if profile is not None else _profile()
    st: dict = {"freq_khz": 0.0, "band": "", "heading": None}
    for k, c in (p.get("controls") or {}).items():
        if not c.get("has"):
            continue
        d = rt.CONTROLS.get(k, {})
        if d.get("type") == "knob":
            lo, hi = c.get("min", 0), c.get("max", 10)
            st[k] = hi if k == "rf_gain" else round((lo + hi) / 2)
        elif d.get("type") == "switch" and c.get("choices"):
            st[k] = c["choices"][0]
    return st


DEFAULT_RADIO = default_state(rt.apply_template("portable_rf_tone"))   # legacy constant


# Steady advice: rules look at the last WINDOW_S seconds (medians / shares, not the instantaneous meters),
# are evaluated every EVAL_S, a tip appears only when it won VOTE_SHOW of the evaluations in the last VOTE_S,
# and once shown it stays at least HOLD_S (unless you act on it). After you turn a knob, tips about that knob
# wait SETTLE_S while the effect is measured on fresh audio only.
WINDOW_S, EVAL_S, VOTE_S, VOTE_SHOW, VOTE_KEEP, HOLD_S, SETTLE_S = 45.0, 5.0, 30.0, 0.6, 0.3, 60.0, 30.0
NUMERIC = ("sqi", "snr_db", "flatness", "rms_db", "hum_db", "low_db", "tilt_db", "clip", "noise_db")


def knob_control(profile: dict | None = None) -> dict[str, str]:
    """Every adjustable control the radio has (knobs + switches) -> its label. Used to notice that the
    operator changed something, so the coach judges only fresh audio afterwards."""
    p = profile if profile is not None else _profile()
    return {k: c.get("label", k) for k, c in (p.get("controls") or {}).items()
            if c.get("has") and rt.CONTROLS.get(k, {}).get("type") in ("knob", "switch")}


class Coach:
    def __init__(self, profile: dict | None = None) -> None:
        self._fixed_profile = profile           # tests pass a profile; the app follows the live config
        self.radio = default_state(self.profile)
        self.lock = threading.Lock()
        self.sqi: deque[tuple[float, float]] = deque(maxlen=900)   # 90 s @10 Hz
        self.metrics: dict = {}
        self.advice: list[dict] = []
        self.alerts: deque[dict] = deque(maxlen=20)
        self.trend = {"label": "steady", "d2": 0.0, "d10": 0.0, "d60": 0.0}
        self._trend_t = -1e9
        self.exp: dict | None = None          # guided A/B state
        self.sweep: dict | None = None        # ferrite sweep state
        self.last_alert = 0.0
        self.dismissed: dict[str, float] = {}
        self.kh: deque = deque(maxlen=120)        # ~12 s of (t, tilt, low, noise, signal, sqi)
        self.knob_prompt: dict | None = None
        self.pending_knob: dict | None = None
        self.last_knob = 0.0
        self.learned: dict | None = None          # learner's knob advice for this band/time (set by the app)
        self.on_knob = None                       # callback(knob, dir, sqi_delta)
        self.win: deque = deque(maxlen=int(WINDOW_S * 10) + 20)   # (t, metrics) for the advice window
        self.win_since = 0.0                      # only judge audio after the last knob change
        self.votes: deque = deque()               # (t, {tip_id: tip}) per evaluation
        self.shown: dict[str, dict] = {}          # tip_id -> {"tip", "since"}
        self.last_eval = 0.0
        self.settle_until = 0.0
        self.settle_knob = ""
        self._knobs_seen: tuple | None = None
        self.window_info: dict = {}

    @property
    def profile(self) -> dict:
        return self._fixed_profile if self._fixed_profile is not None else _profile()

    def sync_profile(self) -> None:
        """Add state for controls newly ticked in SYSTEM (keeps the values already entered)."""
        for k, v in default_state(self.profile).items():
            self.radio.setdefault(k, v)

    def _frac(self, key: str) -> float:
        """Position of a knob on its own scale, 0..1 (so rules work for 0-10, 1-9, 0-100 ... scales)."""
        c = (self.profile.get("controls") or {}).get(key) or {}
        lo, hi = float(c.get("min", 0)), float(c.get("max", 10))
        v = self.radio.get(key)
        if not isinstance(v, (int, float)) or hi <= lo:
            return 0.5
        return max(0.0, min(1.0, (float(v) - lo) / (hi - lo)))

    # --------------------------------------------------------------- feed (audio thread, 10 Hz)
    def feed(self, m: dict) -> None:
        now = time.monotonic()
        with self.lock:
            self.metrics = m
            self.sqi.append((now, m["sqi"]))
            if now - self._trend_t >= 1.0:        # 10-40 s averages: once a second is plenty (was every frame)
                self._trend_t = now
                self._trend(now)
            self._experiment_tick(now)
            self._sweep_tick(now)
            self._knob_detect(now, m)
            self._knob_followup(now)
            if self.knob_prompt and now - self.knob_prompt["t"] > 30:
                self.knob_prompt = None
            self.win.append((now, m))
            if now - self.last_eval >= EVAL_S:
                self.last_eval = now
                self._evaluate(now)

    def _avg(self, now: float, a: float, b: float) -> float | None:
        v = [s for t, s in self.sqi if now - b <= t <= now - a]
        return float(np.mean(v)) if v else None

    def _trend(self, now: float) -> None:
        # last 10 s vs. 20-40 s ago (fades of a few seconds no longer flip it), with hysteresis on the label
        cur = self._avg(now, 0, 10)
        if cur is None:
            return
        p30, p60 = self._avg(now, 20, 40), self._avg(now, 50, 70)
        d10 = cur - p30 if p30 is not None else 0.0
        d60 = cur - p60 if p60 is not None else 0.0
        prev = self.trend.get("label", "steady")
        if prev == "improving":
            label = "improving" if d10 > 2 else "steady"
        elif prev == "worsening":
            label = "worsening" if d10 < -2 else "steady"
        else:
            label = "improving" if d10 > 6 else "worsening" if d10 < -6 else "steady"
        self.trend = {"label": label, "now": round(cur, 1), "d10": round(d10, 1), "d60": round(d60, 1)}
        if d60 < -15 and now - self.last_alert > 60 and not self.exp and not self.sweep:
            self.last_alert = now
            self.alert("warn", f"Signal worsening: SQI down {abs(d60):.0f} points in the last minute. "
                               "Possible fading, a changing path (dusk/dawn), or new interference. Check the COACH tips.")
        elif d60 > 15 and now - self.last_alert > 60:
            self.last_alert = now
            self.alert("good", f"Signal improving: SQI up {d60:.0f} points in the last minute — good time to log/record!")

    def alert(self, level: str, msg: str) -> None:
        self.alerts.appendleft({"ts": datetime.now(timezone.utc).strftime("%H:%M:%SZ"), "level": level, "msg": msg})

    # --------------------------------------------------------------- steady advice
    def _window(self, now: float) -> dict | None:
        """Typical conditions over the last WINDOW_S s (since the last knob change): medians of the meters,
        the share of time with dead air / clipping, and the most common content type."""
        since = max(now - WINDOW_S, self.win_since)
        rows = [m for t, m in self.win if t >= since]
        if len(rows) < 100:                       # need ~10 s of audio before saying anything
            return None
        agg: dict = {}
        for k in NUMERIC:
            v = [float(r[k]) for r in rows if isinstance(r.get(k), (int, float))]
            agg[k] = float(np.median(v)) if v else 0.0
        dead = [bool(r.get("dropout")) or r.get("kind") == "silence" for r in rows]
        agg["dead_share"] = float(np.mean(dead))
        agg["clip_share"] = float(np.mean([(r.get("clip") or 0) > 0.002 for r in rows]))
        live = [r.get("kind") for r in rows if not (r.get("dropout") or r.get("kind") == "silence")]
        agg["kind"] = max(set(live), key=live.count) if live else "silence"
        agg["speech_share"] = float(np.mean([k == "speech" for k in live])) if live else 0.0
        agg["impulse_rate"] = float(np.percentile([float(r.get("impulse_rate") or 0) for r in rows], 60))
        agg["mains"] = rows[-1].get("mains", 60)
        agg["seconds"] = round(len(rows) / 10)
        return agg

    def _evaluate(self, now: float) -> None:
        kc = knob_control(self.profile)
        knobs = tuple((k, self.radio.get(k)) for k in kc)
        if self._knobs_seen is not None and knobs != self._knobs_seen:
            # you turned something: judge only fresh audio, and give that knob time before advising on it again
            before = dict(self._knobs_seen)
            changed = [kc[k] for k, v in knobs if k in before and before[k] != v]
            self.win_since = now
            self.settle_until = now + SETTLE_S
            self.settle_knob = ", ".join(changed)
            for tid in [tid for tid, s in self.shown.items() if s["tip"]["control"] in changed]:
                del self.shown[tid]
            self.votes.clear()
        self._knobs_seen = knobs
        agg = self._window(now)
        settling = now < self.settle_until
        self.window_info = {"seconds": agg["seconds"] if agg else 0, "window_s": WINDOW_S,
                            "settle_s": max(0, round(self.settle_until - now)),
                            "settle_knob": self.settle_knob if settling else ""}
        if agg is None:
            self.advice = [dict(s["tip"], since_s=round(now - s["since"])) for s in self.shown.values()]
            return
        cands = {t["id"]: t for t in self._rules(agg)}
        self.votes.append((now, cands))
        while self.votes and now - self.votes[0][0] > VOTE_S:
            self.votes.popleft()
        n = len(self.votes)
        ids = {i for _, c in self.votes for i in c}
        share = {tid: sum(1 for _, c in self.votes if tid in c) / n for tid in ids}
        urgent = {"noaudio", "clip"}
        for tid, tip in cands.items():
            if tid in self.shown:
                self.shown[tid]["tip"] = tip              # refresh the wording, keep the position
            elif (n >= 4 and share.get(tid, 0) >= VOTE_SHOW) or (tid in urgent and n >= 2 and share.get(tid, 0) >= 0.5):
                if settling and tip["control"] in self.settle_knob:
                    continue                              # still measuring your last turn of this knob
                self.shown[tid] = {"tip": tip, "since": now}
        for tid in list(self.shown):
            s = self.shown[tid]
            if time.monotonic() - self.dismissed.get(tid, 0) < 120:
                del self.shown[tid]
            elif now - s["since"] >= HOLD_S and share.get(tid, 0) < VOTE_KEEP:
                del self.shown[tid]                       # the condition has really gone, not just a fade
        tips = sorted((dict(s["tip"], since_s=round(now - s["since"])) for s in self.shown.values()),
                      key=lambda t: -t["priority"])
        self.advice = tips[:4]

    # --------------------------------------------------------------- rules
    def _rules(self, m: dict) -> list[dict]:
        r = self.radio
        f = float(r.get("freq_khz") or 0)
        mw = 0 < f <= 1710
        tips: list[dict] = []

        def add(id_, control, action, why, prio):
            if time.monotonic() - self.dismissed.get(id_, 0) < 120:
                return
            tips.append({"id": id_, "control": control, "action": action, "why": why, "priority": prio})

        # Only controls this operator's radio has and allows the coach to suggest (radio profile). With a fixed
        # line out the radio's volume does nothing, so level is handled by the app's INPUT AUTO-LEVEL instead.
        p = self.profile
        can = lambda k: rt.can(p, k)            # noqa: E731
        lab = lambda k: rt.label(p, k)          # noqa: E731
        frac = self._frac
        ant = _antenna()
        big_wire = ant.get("type") in ("wire", "longwire", "dipole", "vertical") or (ant.get("length_m") or 0) >= 10
        if m["dead_share"] > 0.6:
            add("noaudio", "INPUT", f"Mostly dead air for the last {m['seconds']} s",
                "Dead air: check the radio is on and tuned, and the audio cable. (Fades this deep are often the band, not you.)", 100)
            return tips
        if m["clip_share"] > 0.2:
            if can("volume") and frac("volume") > 0.2:
                add("clip", lab("volume"), f"Input is clipping: turn {lab('volume')} down a few steps",
                    "Distortion before any filter can help. Audio comes from the headphone jack, so the radio's volume sets the level.", 95)
            else:
                add("clip", "INPUT", "Input is clipping: let INPUT AUTO-LEVEL settle; if it persists, lower the input level in your OS sound settings",
                    "Distortion before any filter can help. The radio's line-out level is fixed, so the computer side must come down.", 95)
        elif can("volume") and m["rms_db"] < -45 and m["snr_db"] > 6 and frac("volume") < 0.8:
            add("vol_up", lab("volume"), f"Turn {lab('volume')} up a little",
                "The audio reaching the computer is very quiet; a bit more level from the radio gives the filters more to work with.", 40)
        weak = m["snr_db"] < 8 and m["impulse_rate"] < 3
        overload = m["snr_db"] < 12 and m["flatness"] < 0.3 and m["kind"] in ("noisy", "music") and m["rms_db"] > -25
        crashes = m["impulse_rate"] > 4
        why_over = ("Lots of static crashes: less gain lowers the crashes and noise as much as the signal." if crashes else
                    ("Loud but garbled: the big outdoor antenna may be overloading the receiver (intermod 'mush')." if big_wire
                     else "Loud but garbled: a strong nearby signal may be overloading the receiver (intermod 'mush')."))
        if can("rf_gain"):
            if frac("rf_gain") < 0.9 and weak:
                add("rf_up", lab("rf_gain"), f"Turn {lab('rf_gain')} up toward max", "Weak signal on a quiet band: more front-end gain helps.", 70)
            if frac("rf_gain") >= 0.7 and (crashes or overload):
                add("rf_down", lab("rf_gain"), f"Back {lab('rf_gain')} off by 2–3 steps", why_over, 60)
        if crashes or overload:
            if can("attenuator") and r.get("attenuator") == "off":
                add("att_on", lab("attenuator"), f"Switch {lab('attenuator')} ON", why_over, 55)
            elif can("dx_local") and r.get("dx_local") == "dx" and overload:
                add("local", lab("dx_local"), f"Try {lab('dx_local')} → LOCAL", why_over, 52)
            elif can("preamp") and r.get("preamp") == "on":
                add("preamp_off", lab("preamp"), f"Switch {lab('preamp')} OFF", why_over, 54)
        elif weak:
            if can("preamp") and r.get("preamp") == "off":
                add("preamp_on", lab("preamp"), f"Switch {lab('preamp')} ON", "Weak signal on a quiet band: the preamp adds front-end gain.", 62)
            if can("dx_local") and r.get("dx_local") == "local":
                add("dx", lab("dx_local"), f"Switch {lab('dx_local')} → DX", "Weak signal: LOCAL throws away sensitivity you need.", 66)
            if can("attenuator") and r.get("attenuator") == "on":
                add("att_off", lab("attenuator"), f"Switch {lab('attenuator')} OFF", "Weak signal: the attenuator is cutting it further.", 66)
        hiss = m["flatness"] > 0.3
        muffled = m["kind"] == "speech" and m.get("tilt_db", 0) < -16 and m["snr_db"] > 15
        if can("treble"):
            if hiss and frac("treble") > 0.3:
                add("treble_down", lab("treble"), f"Turn {lab('treble')} down", "Hiss lives in the treble; voice intelligibility is in 300–3000 Hz.", 50)
            elif muffled and frac("treble") < 0.8:
                add("treble_up", lab("treble"), f"Turn {lab('treble')} up a step", "The voice sounds muffled and the signal is clean enough to afford more top end.", 35)
        elif can("tone"):
            if hiss and frac("tone") > 0.3:
                add("tone_down", lab("tone"), f"Turn {lab('tone')} toward darker / bass", "Hiss lives in the treble; a darker tone hides it while keeping the voice.", 50)
            elif muffled and frac("tone") < 0.8:
                add("tone_up", lab("tone"), f"Turn {lab('tone')} a step brighter", "The voice sounds muffled and the signal is clean enough to afford more top end.", 35)
        if can("bass") and (m["hum_db"] > 12 or m.get("low_db", -99) > 3) and frac("bass") > 0.3:
            add("bass_down", lab("bass"), f"Turn {lab('bass')} down", "Reduces audible hum, buzz and rumble below the voice.", 45)
        if can("bandwidth"):
            ch = (p["controls"]["bandwidth"].get("choices") or [])
            i = ch.index(r.get("bandwidth")) if r.get("bandwidth") in ch else 0
            if hiss and m["snr_db"] < 10 and i < len(ch) - 1 and m["kind"] != "music":
                add("bw_narrow", lab("bandwidth"), f"Try a narrower {lab('bandwidth')} ({ch[i + 1]})",
                    "A narrower filter cuts hiss and splatter from neighbouring stations; voices stay clear down to ~3 kHz.", 48)
            elif muffled and i > 0:
                add("bw_wide", lab("bandwidth"), f"Try a wider {lab('bandwidth')} ({ch[i - 1]})",
                    "The signal is clean: a wider filter gives fuller, more natural audio.", 30)
        if can("agc") and r.get("agc") == "fast" and m["kind"] in ("speech", "music") and m.get("snr_db", 0) < 14:
            ch = p["controls"]["agc"].get("choices") or []
            if "slow" in ch:
                add("agc_slow", lab("agc"), f"Set {lab('agc')} to SLOW",
                    "Slow AGC rides shortwave fading more smoothly and pumps the background noise less.", 28)
        if mw and can("ferrite_rotate") and (m["snr_db"] < 10 or m["hum_db"] > 12):
            add("rotate", lab("ferrite_rotate"), "Rotate the radio slowly (MW ferrite bar) — or run the ROTATE sweep",
                "On MW the internal ferrite bar is directional: turning the radio nulls noise and interference and peaks the station.", 42)
        if m["hum_db"] > 15:
            add("hum_hw", "HARDWARE", "Hum/buzz is strong: try a ground-loop isolator on the audio cable",
                f"{m['mains']} Hz family at +{m['hum_db']:.0f} dB. The HUM / BUZZ filter removes most of it, but stopping it at the source is better.", 30)
        if self.learned and m["kind"] != "silence" and can(self.learned.get("knob", "")):
            la = self.learned
            nm = lab(la["knob"])
            when = "at night" if la["night"] else "by day"
            if la["kind"] == "learned":
                add("learned", nm, f"{'Up' if la['dir'] > 0 else 'Down'} one step: it helped before",
                    f"Learned on this band {when}: average {la['mean']:+.0f} SQI over {la['n']} tries.", 58)
            else:
                add("explore", nm, f"Try {nm} {'up' if la['dir'] > 0 else 'down'} one step (A/B TEST)",
                    f"Not tried yet on this band {when}; one A/B test teaches DX-HQ what works here.", 20)
        tips.sort(key=lambda t: -t["priority"])
        return tips[:5]

    # --------------------------------------------------------------- knob-move detection
    def _knob_detect(self, now: float, m: dict) -> None:
        """A sudden step in treble tilt / bass level / noise floor (without a fade) is probably a knob turn."""
        if m.get("dropout") or m["kind"] == "silence":
            return
        self.kh.append((now, m.get("tilt_db", 0.0), m.get("low_db", 0.0), m.get("noise_db", 0.0), m.get("signal_db", 0.0), m["sqi"]))
        if self.knob_prompt or now - self.last_knob < 12 or len(self.kh) < 60:
            return
        a = np.array([k for k in self.kh if now - 1.5 <= k[0] <= now])
        b = np.array([k for k in self.kh if now - 6 <= k[0] <= now - 3])
        if len(a) < 8 or len(b) < 15:
            return
        d = a[:, 1:].mean(0) - b[:, 1:].mean(0)
        sd = b[:, 1:].std(0) + 0.5
        cand = None
        knobs = rt.coach_knobs(self.profile)
        top = "treble" if "treble" in knobs else "tone" if "tone" in knobs else None
        if top and abs(d[0]) > 4 and abs(d[0]) > 2.5 * sd[0] and abs(d[2]) < 4:
            cand = (top, 1 if d[0] > 0 else -1)
        elif "bass" in knobs and abs(d[1]) > 4 and abs(d[1]) > 2.5 * sd[1] and abs(d[2]) < 4:
            cand = ("bass", 1 if d[1] > 0 else -1)
        elif "rf_gain" in knobs and abs(d[2]) > 5 and abs(d[3]) > 3 and np.sign(d[2]) == np.sign(d[3]) and abs(d[2]) > 2.5 * sd[2]:
            cand = ("rf_gain", 1 if d[2] > 0 else -1)
        if cand:
            self.last_knob = now
            self.knob_prompt = {"id": int(now * 10), "knob": cand[0], "dir": cand[1], "t": now,
                                "sqi_before": float(b[:, 5].mean())}

    def knob_answer(self, pid: int, yes: bool) -> dict:
        with self.lock:
            p = self.knob_prompt
            if not p or p["id"] != pid:
                return self.state()
            self.knob_prompt = None
            if yes:
                k = p["knob"]
                c = (self.profile.get("controls") or {}).get(k) or {}
                lo, hi = c.get("min", 0), c.get("max", 10)
                cur = self.radio.get(k)
                cur = (lo + hi) / 2 if not isinstance(cur, (int, float)) else cur
                self.radio[k] = int(max(lo, min(hi, cur + p["dir"])))
                self.pending_knob = {**p, "t_yes": time.monotonic()}
            return self.state()

    def _knob_followup(self, now: float) -> None:
        """8 s after a confirmed knob move, record how much SQI changed (learning sample)."""
        pk = self.pending_knob
        if not pk or now - pk["t"] < 8:
            return
        after = self._avg(now, 0, 3)
        self.pending_knob = None
        if after is None or self.on_knob is None:
            return
        try:
            self.on_knob(pk["knob"], pk["dir"], after - pk["sqi_before"])
        except Exception:  # noqa: BLE001
            pass

    def dismiss(self, tip_id: str) -> None:
        self.dismissed[tip_id] = time.monotonic()

    # --------------------------------------------------------------- guided A/B experiment
    def start_experiment(self, control: str, change: str) -> dict:
        with self.lock:
            self.exp = {"control": control, "change": change, "phase": "baseline", "t0": time.monotonic(),
                        "base": [], "after": [], "msg": "Hold still — measuring baseline (5 s)…"}
            return self.state()

    def exp_changed(self) -> dict:
        with self.lock:
            if self.exp and self.exp["phase"] == "change":
                self.exp.update(phase="settle", t0=time.monotonic(), msg="Settling (2 s)…")
            return self.state()

    def cancel_experiment(self) -> None:
        with self.lock:
            self.exp = None

    def _experiment_tick(self, now: float) -> None:
        e = self.exp
        if not e:
            return
        dt = now - e["t0"]
        s = self.metrics.get("sqi", 0)
        if e["phase"] == "baseline":
            e["base"].append(s)
            if dt > 5:
                e.update(phase="change", msg=f"Now: {e['change']} on {e['control']}, then press DONE.")
        elif e["phase"] == "settle" and dt > 2:
            e.update(phase="measure", t0=now, msg="Measuring result (5 s)…")
        elif e["phase"] == "measure":
            e["after"].append(s)
            if dt > 5:
                b, a = float(np.mean(e["base"])), float(np.mean(e["after"]))
                keep = a > b + 2
                e.update(phase="done", baseline=round(b, 1), result=round(a, 1), keep=keep,
                         msg=(f"KEEP IT: SQI {b:.0f} → {a:.0f} (+{a-b:.0f})" if keep else
                              f"REVERT: SQI {b:.0f} → {a:.0f} ({a-b:+.0f}) — no real improvement"))
                f = float(self.radio.get("freq_khz") or 0)
                knob = next((k for k, c in rt.coach_knobs(self.profile).items()
                             if c.get("label", "").upper() == str(e["control"]).upper() or k == e["control"]), None)
                if knob and self.on_knob:
                    d = -1 if any(w in e["change"].lower() for w in ("down", "-", "less", "lower", "decrease")) else 1
                    try:
                        self.on_knob(knob, d, a - b, "ab")
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    with session() as ss:
                        ss.add(Experiment(freq_khz=f or None, band=band_for(f) if f else "", control=e["control"],
                                          change=e["change"], baseline_sqi=b, after_sqi=a, kept=keep))
                        ss.commit()
                except Exception:  # noqa: BLE001
                    pass

    # --------------------------------------------------------------- ferrite sweep (MW)
    def start_sweep(self, step: int = 30) -> dict:
        with self.lock:
            self.sweep = {"step": step, "headings": list(range(0, 360, step)), "idx": 0, "phase": "wait",
                          "results": {}, "buf": [], "t0": time.monotonic(),
                          "msg": "Point the radio's FRONT toward 0° (north) and press MEASURE."}
            return self.state()

    def sweep_measure(self) -> dict:
        with self.lock:
            if self.sweep and self.sweep["phase"] == "wait":
                self.sweep.update(phase="measure", buf=[], t0=time.monotonic(), msg="Measuring (3 s)…")
            return self.state()

    def cancel_sweep(self) -> None:
        with self.lock:
            self.sweep = None

    def _sweep_tick(self, now: float) -> None:
        sw = self.sweep
        if not sw or sw["phase"] != "measure":
            return
        sw["buf"].append(self.metrics.get("sqi", 0))
        if now - sw["t0"] > 3:
            h = sw["headings"][sw["idx"]]
            sw["results"][h] = round(float(np.mean(sw["buf"])), 1)
            sw["idx"] += 1
            if sw["idx"] >= len(sw["headings"]):
                best = max(sw["results"], key=sw["results"].get)
                worst = min(sw["results"], key=sw["results"].get)
                sw.update(phase="done", best=best, worst=worst,
                          msg=f"Best heading {best}° (SQI {sw['results'][best]}). Null at {worst}° — "
                              "use the null to reject an interfering station.")
                self.radio["heading"] = best
            else:
                sw.update(phase="wait", msg=f"Rotate the radio's front to {sw['headings'][sw['idx']]}° and press MEASURE.")

    # --------------------------------------------------------------- state
    def state(self) -> dict:
        return {"radio": self.radio, "profile": self.profile, "advice": self.advice, "trend": self.trend, "window": self.window_info, "alerts": list(self.alerts)[:8],
                "knob_prompt": {k: v for k, v in self.knob_prompt.items() if k != "t"} if self.knob_prompt else None,
                "experiment": {k: v for k, v in (self.exp or {}).items() if k not in ("base", "after", "t0")} or None,
                "sweep": {k: v for k, v in (self.sweep or {}).items() if k not in ("buf", "t0")} or None,
                "sqi_history": [round(s, 1) for _, s in list(self.sqi)[::5]][-120:]}


def experiment_stats() -> list[dict]:
    """Learned: average SQI change per band/control/change."""
    from collections import defaultdict

    from sqlmodel import select
    agg: dict = defaultdict(list)
    with session() as s:
        for e in s.exec(select(Experiment)).all():
            agg[(e.band, e.control, e.change)].append(e.after_sqi - e.baseline_sqi)
    return [{"band": k[0], "control": k[1], "change": k[2], "n": len(v), "avg_delta": round(float(np.mean(v)), 1)}
            for k, v in sorted(agg.items(), key=lambda kv: -np.mean(kv[1]))]
