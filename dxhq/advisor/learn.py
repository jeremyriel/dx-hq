"""LEARN: a small predictive model that improves over sessions (numpy only, stored in SQLite).

Every SELF-TUNE decision, detected RF/BASS/TREBLE knob move, guided A/B test, RAW-preference and AI-EAR score
is saved as a TuneSample with its context (band, frequency, UTC + local solar hour, SFI, Kp, noise floor, SNR,
fade period, click rate, knob positions).

1. Starting settings (kernel regression): when you tune to a new frequency, each filter parameter starts at a
   weighted average of the values that *won* in similar situations: same band, similar solar hour (Gaussian,
   σ = 2 h), similar noise/SNR, recent samples weighted more (14-day half-life), wins weighted by how much they
   helped. Needs ≥ 3 effective samples, otherwise the rack's defaults stay.
2. Knob advice (upper-confidence bandit): for each knob the operator's radio has and allows the coach to
   suggest (SYSTEM → RADIO & CONTROLS, e.g. RF GAIN / BASS / TREBLE / TONE) × up/down it keeps the average SQI change
   per band and day/night. It recommends the best-known move, and occasionally an untried one ("explore"), with
   the evidence count, so you can see why.
"""
from __future__ import annotations

import math
import threading
import time
from datetime import datetime, timedelta, timezone

import numpy as np

from .. import radio_templates as rt
from ..db import TuneSample, band_for, select, session

TUNED_PARAMS = ["nr.strength", "nr.max_atten_db", "bandpass.high", "agc.release_ms", "fadeeq.depth_db", "blanker.threshold",
                "nr.comb_db", "agc.gap_db"]


def knob_actions(profile: dict | None = None) -> list[tuple[str, int]]:
    """(knob, direction) pairs the bandit may recommend: the coach-enabled knobs of the operator's radio."""
    if profile is None:
        from ..config import config
        profile = config.radio
    return [(k, d) for k in rt.coach_knobs(profile) for d in (-1, +1)]


KNOB_ACTIONS = knob_actions(rt.apply_template("portable_rf_tone"))   # legacy constant (RF GAIN / BASS / TREBLE / ...)


def _solar_hour(lon: float, t: datetime) -> float:
    return ((t.hour + t.minute / 60) + lon / 15) % 24


def _night(sh: float) -> bool:
    return sh < 6 or sh >= 18


class Learner:
    def __init__(self) -> None:
        self.enabled = True             # apply learned starting settings on frequency change
        self.lock = threading.Lock()
        self.last_applied: dict = {}
        self._cache: dict = {"t": 0, "rows": []}

    # ------------------------------------------------------------------ context
    def context(self, radio: dict, metrics: dict) -> dict:
        from ..config import config
        from ..prop.space import space
        t = datetime.now(timezone.utc)
        lon = float(config.data["home"]["lon"])
        f = float(radio.get("freq_khz") or 0)
        sm = space.summary()
        return {"freq_khz": f or None, "band": band_for(f) if f else "", "hour_utc": t.hour + t.minute / 60,
                "solar_hour": round(_solar_hour(lon, t), 2), "sfi": sm.get("sfi"), "kp": sm.get("kp"),
                "noise_db": metrics.get("noise_db"), "snr_db": metrics.get("snr_db"),
                "fade_period_s": metrics.get("fade_period_s"), "impulse_rate": metrics.get("impulse_rate"),
                **{k: radio.get(k) for k in rt.KNOBS if isinstance(radio.get(k), (int, float))}}

    def record(self, source: str, param: str, value: float, delta: float, ctx: dict) -> None:
        try:
            with session() as s:
                s.add(TuneSample(source=source, param=param, value=float(value), delta=float(delta),
                                 **{k: v for k, v in ctx.items() if k in TuneSample.model_fields}))
                s.commit()
            self._cache["t"] = 0
        except Exception:  # noqa: BLE001
            pass

    def _rows(self) -> list[TuneSample]:
        if time.time() - self._cache["t"] > 60:
            since = datetime.now(timezone.utc) - timedelta(days=120)
            with session() as s:
                self._cache = {"t": time.time(), "rows": s.exec(select(TuneSample).where(TuneSample.ts >= since)).all()}
        return self._cache["rows"]

    # ------------------------------------------------------------------ 1. starting settings
    def predict_params(self, ctx: dict) -> dict[str, dict]:
        out: dict[str, dict] = {}
        now = datetime.now(timezone.utc)
        rows = [r for r in self._rows() if r.source in ("tuner", "ai_ear", "operator") and r.band == ctx.get("band") and r.delta > 0]
        for p in TUNED_PARAMS:
            rs = [r for r in rows if r.param == p]
            if not rs:
                continue
            w, v = [], []
            for r in rs:
                ts = r.ts if r.ts.tzinfo else r.ts.replace(tzinfo=timezone.utc)
                age_d = (now - ts).total_seconds() / 86400
                dh = abs(((r.solar_hour - (ctx.get("solar_hour") or 0)) + 12) % 24 - 12)
                ww = 0.5 ** (age_d / 14) * math.exp(-(dh**2) / (2 * 2.0**2)) * min(3.0, 0.5 + r.delta)
                if ctx.get("snr_db") is not None and r.snr_db is not None:
                    ww *= math.exp(-((r.snr_db - ctx["snr_db"]) ** 2) / (2 * 8.0**2))
                w.append(ww)
                v.append(r.value)
            w = np.array(w)
            n_eff = float(w.sum() ** 2 / (np.sum(w**2) + 1e-12))
            if n_eff >= 3 and w.sum() > 0.3:
                out[p] = {"value": float(np.sum(w * np.array(v)) / w.sum()), "n": len(rs), "n_eff": round(n_eff, 1)}
        return out

    def apply_start(self, chain, ctx: dict, event) -> list[str]:
        if not self.enabled or not ctx.get("band"):
            return []
        msgs = []
        for p, info in self.predict_params(ctx).items():
            blk, prm = p.split(".")
            b = chain.blocks.get(blk)
            if b is None or not b.auto:
                continue
            v = info["value"]
            if prm in ("high",):
                v = round(v / 50) * 50
            elif prm in ("release_ms",):
                v = round(v / 50) * 50
            else:
                v = round(v, 2)
            b.set_params(**{prm: v})
            msgs.append(f"{b.name} {prm.replace('_', ' ')} → {v:g} (n={info['n']})")
        # operator preferred RAW here recently -> start noise reduction a little gentler
        cutoff = datetime.now(timezone.utc) - timedelta(days=14)
        n_raw = sum(1 for r in self._rows() if r.source == "raw_pref" and r.band == ctx["band"]
                    and (r.ts if r.ts.tzinfo else r.ts.replace(tzinfo=timezone.utc)) >= cutoff)
        nr = chain.blocks.get("nr")
        if n_raw and nr is not None and nr.auto:
            s = round(max(0.3, nr.params["strength"] - 0.1 * min(3, n_raw)), 2)
            nr.set_params(strength=s)
            msgs.append(f"SPECTRAL NR gentler ({s:g}): you chose RAW here {n_raw}×")
        if msgs:
            event(f"LEARNED for {ctx['band']} at solar {ctx['solar_hour']:.0f}h: " + "; ".join(msgs))
        self.last_applied = {"ctx": ctx, "msgs": msgs, "ts": time.time()}
        return msgs

    # ------------------------------------------------------------------ 2. knob bandit
    def knob_stats(self, band: str, night: bool, profile: dict | None = None) -> list[dict]:
        stats = {a: [] for a in knob_actions(profile)}
        for r in self._rows():
            if r.source in ("knob", "ab") and r.param.startswith("knob.") and r.band == band and _night(r.solar_hour) == night:
                a = (r.param[5:], 1 if r.value > 0 else -1)
                if a in stats:
                    stats[a].append(r.delta)
        total = sum(len(v) for v in stats.values()) + 1
        out = []
        for (knob, d), vals in stats.items():
            n = len(vals)
            mean = float(np.mean(vals)) if n else 0.0
            ucb = mean + 6.0 * math.sqrt(math.log(total + 1) / (n + 1))
            out.append({"knob": knob, "dir": d, "n": n, "mean": round(mean, 1), "ucb": round(ucb, 1)})
        out.sort(key=lambda s: -s["ucb"])
        return out

    def knob_advice(self, radio: dict, ctx: dict, profile: dict | None = None) -> dict | None:
        band = ctx.get("band")
        if not band:
            return None
        if profile is None:
            from ..config import config
            profile = config.radio
        knobs = rt.coach_knobs(profile)
        night = _night(ctx.get("solar_hour") or 12)
        for s in self.knob_stats(band, night, profile):
            cur = radio.get(s["knob"])
            k = knobs.get(s["knob"], {})
            if cur is None or not (k.get("min", 0) <= cur + s["dir"] <= k.get("max", 10)):
                continue
            if s["n"] >= 2 and s["mean"] > 2:
                return {**s, "kind": "learned", "night": night}
            if s["n"] == 0:
                return {**s, "kind": "explore", "night": night}
        return None

    def summary(self) -> dict:
        rows = self._rows()
        by = {}
        for r in rows:
            by[r.source] = by.get(r.source, 0) + 1
        return {"samples": len(rows), "by_source": by, "last_applied": self.last_applied}


learner = Learner()
