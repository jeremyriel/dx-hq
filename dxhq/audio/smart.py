"""Smart filter rack: detectors -> SUGGESTED badges, AUTO self-tuning, DSP event feed."""
from __future__ import annotations

import time
from collections import deque
from datetime import datetime, timezone

from .dsp import Chain


class Hysteresis:
    """Condition must hold `on_s` seconds to trigger, and be false `off_s` seconds to clear."""

    def __init__(self, on_s: float, off_s: float) -> None:
        self.on_s, self.off_s = on_s, off_s
        self.state = False
        self.since = None

    def update(self, cond: bool, now: float) -> bool:
        if cond != self.state:
            if self.since is None:
                self.since = now
            if now - self.since >= (self.on_s if cond else self.off_s):
                self.state = cond
                self.since = None
        else:
            self.since = None
        return self.state


class SmartRack:
    def __init__(self, chain: Chain) -> None:
        self.chain = chain
        self.suggest: dict[str, str] = {}
        self.events: deque[dict] = deque(maxlen=60)
        keys = ["input", *chain.blocks.keys()]
        self.hyst = {k: Hysteresis(2.0, 10.0) for k in keys}
        self.hyst["input"] = Hysteresis(1.5, 5.0)
        self.hyst["het"] = Hysteresis(1.0, 6.0)
        # slow-changing conditions on SW: hold these modules longer so they don't flap on/off near a threshold
        for k in ("nr", "agc", "fadeeq", "neural"):
            if k in self.hyst:
                self.hyst[k] = Hysteresis(3.0, 30.0)
        self.last_tune: dict[str, float] = {}
        self.tuner_active = False
        self.frozen = False          # HOLD: AUTO modules make no changes
        self.program_hint: str | None = None   # "speech" | "music" | "time" while YOU GUIDE says what the program is

    def event(self, msg: str) -> None:
        ts = datetime.now(timezone.utc).strftime("%H:%M:%SZ")
        self.events.appendleft({"ts": ts, "msg": msg})

    # ----------------------------------------------------------------------------------------
    def update(self, m: dict) -> None:
        now = time.monotonic()
        b = self.chain.blocks
        inp = self.chain.input
        if inp.note:
            self.event(inp.note)
            inp.note = ""
        if m.get("dropout"):
            return      # dead air: keep the rack as it is (no flapping while the signal is gone)
        if self.frozen:
            return      # you pressed HOLD: keep the rack exactly as it is
        reasons: dict[str, str | None] = {k: None for k in self.hyst}
        lines = m.get("lines") or {}
        harm = lines.get("harm") or []
        protect = self.chain.protect
        # a protected frequency (a time station's 500 / 600 / 1000 Hz tone) is program, not a fault to notch
        tones = [t for t in (lines.get("lines") or []) if not any(abs(t["f"] - p) <= 8 for p in protect)]
        if protect:
            mf = float(lines.get("mains_f") or m["mains"])
            harm = [h for h in harm if not any(abs(h[0] * mf - p) <= 4 for p in protect)]
        program = m["kind"] in ("speech", "music", "noisy")

        if m["clip"] > 0.002 or inp.knee_frac > 0.002:
            reasons["input"] = f"peaks hitting the soft-clip knee ({max(m['clip'], inp.knee_frac)*100:.1f}% of samples) — distortion"
        elif m["rms_db"] < -45 and program:
            reasons["input"] = f"weak input ({m['rms_db']:.0f} dBFS)"
        if m["hum_db"] > 10 or len([h for h in harm if h[1] > 8]) >= 2:
            top = ", ".join(f"{k * lines.get('mains_f', 60):.0f}" for k, _ in sorted(harm, key=lambda h: -h[1])[:4])
            reasons["hum"] = f"hum/buzz lines at {top} Hz" if harm else f"{m['mains']} Hz hum, +{m['hum_db']:.0f} dB"
        if tones:
            reasons["tones"] = "steady tone(s) at " + ", ".join(f"{t['f']:.0f} Hz (+{t['db']:.0f} dB)" for t in tones[:3])
        if m["hets"]:
            h = m["hets"][0]
            reasons["het"] = f"whistle at {h['f']/1000:.2f} kHz, +{h['db']:.0f} dB"
        if (m["flatness"] > 0.25 or m["snr_db"] < 10) and m["snr_db"] < 18 and program:
            reasons["nr"] = f"hiss-dominated audio (flatness {m['flatness']:.2f}, SNR {m['snr_db']:.0f} dB)"
        if self.chain.neural.available and m["snr_db"] < 10 and (m.get("speech_frac") or 0) > 0.3:
            reasons["neural"] = f"weak speech in heavy noise (SNR {m['snr_db']:.0f} dB)"
        if m["impulse_rate"] > 3:
            reasons["blanker"] = f"{m['impulse_rate']:.1f} clicks/s (static crashes?)"
        if program and (m["fade_db"] > 3 or (m.get("fade_risk") or 0) > 0.5 or m["snr_db"] < 15):
            reasons["agc"] = (f"fading ±{m['fade_db']:.1f} dB" if m["fade_db"] > 3 else "weak/fading signal") + " — level it without pumping hiss"
        if m["kind"] in ("speech", "music") and m.get("tilt_var", 0) > 3 and m["snr_db"] > 4:
            reasons["fadeeq"] = f"selective fading: tone swinging ±{m['tilt_var']:.1f} dB"
        if m["bw_hi"] < 4200 and m["flatness"] > 0.15:
            reasons["bandpass"] = f"program energy ends near {m['bw_hi']} Hz — cut hiss above"
        if m["hum_db"] > 6 or m["bw_lo"] > 250:
            reasons["highpass"] = "low-frequency rumble/hum below the voice band"
        if m["kind"] == "speech" and m["tilt_db"] < -18:
            reasons["eq"] = f"muffled voice (treble {m['tilt_db']:.0f} dB down) — add presence"
        if m["fade_db"] > 3 and m["kind"] in ("speech", "music"):
            reasons["comp"] = "uneven loudness — level it out"
        if m["kind"] == "speech" and m["snr_db"] < 12:
            reasons["lms"] = f"weak speech in noise (SNR {m['snr_db']:.0f} dB)"
        if self.program_hint == "music":
            # YOU said it's music: held notes are not whistles, drum hits are not static crashes, and the
            # voice-only tools (presence EQ, speech denoiser, line enhancer) would colour or smear it
            for k in ("eq", "neural", "lms"):
                reasons[k] = None
            if m["hets"] and m["hets"][0]["db"] < 20:
                reasons["het"] = None
            if m["impulse_rate"] <= 8:
                reasons["blanker"] = None
            if reasons.get("bandpass") and m["bw_hi"] < 3800:
                reasons["bandpass"] = None      # music's top end comes and goes: don't cut it on a quiet passage

        if self.program_hint == "time":
            # time station: steady tones and 5 ms ticks are the program. No voice EQ / speech denoiser, no AUTO
            # narrowing of the band (the hunt and the voice window handle it), whistles only when strong
            for k in ("eq", "neural", "bandpass", "comp"):
                reasons[k] = None
            hets = [h for h in m["hets"] if not any(abs(h["f"] - p) <= 15 for p in protect)]
            if not hets or hets[0]["db"] < 15:
                reasons["het"] = None

        self.suggest = {}
        for key, why in reasons.items():
            active = self.hyst[key].update(why is not None, now)
            blk = self.chain.input if key == "input" else b.get(key)
            if blk is None:
                continue
            if active and why:
                self.suggest[key] = why
            elif active and key in self.suggest:
                pass
            if blk.auto and key != "input":
                if key == "neural" and (not self.chain.neural.available or self.chain.neural.too_slow):
                    continue
                if active and not blk.enabled:
                    blk.enabled = True
                    self.event(f"{blk.name} engaged (AUTO) — {why or 'condition persists'}")
                elif not active and blk.enabled and key not in ("highpass", "bandpass", "eq", "limiter"):
                    # restore pass-through when the problem is gone (keep tone-shaping filters)
                    blk.enabled = False
                    self.event(f"{blk.name} released (AUTO) — condition cleared")
            if blk.auto and blk.enabled and key != "input":
                self._tune(key, m, now)

    # ----------------------------------------------------------------------------------------
    def _tune(self, key: str, m: dict, now: float) -> None:
        if now - self.last_tune.get(key, 0) < 1.5:
            return
        self.last_tune[key] = now
        b = self.chain.blocks
        lines = m.get("lines") or {}
        if key == "hum":
            f0 = float(lines.get("mains_f") or m["mains"])
            harm = [k for k, e in (lines.get("harm") or []) if e > 6
                    and not any(abs(k * f0 - p) <= 4 for p in self.chain.protect)]
            p = b["hum"].params
            use = sorted(set(harm) | {1, 2}) if harm else []
            # notches are 3 Hz wide: ignore f0 wobble < 0.05 Hz and 1-line flicker; retune at most every 30 s
            changed_lines = len(set(use) ^ set(p["use"])) if use else 0
            first = not p["use"]
            if (first or now - self.last_tune.get("hum_retune", 0) > 30) and \
                    (first or abs(p["mains"] - f0) > 0.05 or changed_lines >= 2):
                self.last_tune["hum_retune"] = now
                b["hum"].set_params(mains=f0, use=use, harmonics=max(use or [12]))
                self.event(f"HUM/BUZZ locked to {f0:.2f} Hz, {len(use) or p['harmonics']} lines"
                           + (f" up to {f0 * max(use):.0f} Hz" if use else ""))
        elif key == "tones":
            t = [x for x in (lines.get("lines") or [])
                 if not any(abs(x["f"] - p) <= 8 for p in self.chain.protect)][:6]
            new = [x["f"] for x in t]
            old = b["tones"].params["freqs"]
            if new and (not old or now - self.last_tune.get("tones_retune", 0) > 30) and \
                    (len(new) != len(old) or any(abs(a - c) > 3 for a, c in zip(sorted(new), sorted(old)))):
                self.last_tune["tones_retune"] = now
                b["tones"].set_params(freqs=new, widths=[max(3.0, x["w"]) for x in t])
                self.event("TONE CLEAN notching " + ", ".join(f"{f:.0f} Hz" for f in new))
        elif key == "het":
            new = [h["f"] for h in m["hets"] if not any(abs(h["f"] - p) <= 15 for p in self.chain.protect)]
            old = b["het"].params["freqs"]
            tol = getattr(self, "het_tol", 15.0)      # DRIFT TRACK: follow a moving whistle in smaller steps
            if new and (len(new) != len(old) or any(abs(a - c) > tol for a, c in zip(sorted(new), sorted(old)))):
                b["het"].set_params(freqs=new)
                self.event("HET-NOTCH locked @ " + ", ".join(f"{f/1000:.2f} kHz" for f in new))
        elif key == "nr":
            if self.tuner_active:      # the SELF-TUNE A/B tuner owns NR strength
                return
            # stronger when SNR is poor, capped to avoid "underwater" sound
            strength = round(min(1.6, max(0.6, 1.8 - m["snr_db"] / 15)), 2)
            if self.program_hint == "music":
                strength = min(strength, 1.0)     # strong NR turns sustained notes watery
            elif self.program_hint == "time":
                strength = min(strength, 0.8)     # steady tones look exactly like noise to NR
            if abs(strength - b["nr"].params["strength"]) > 0.15:
                b["nr"].set_params(strength=strength)
                self.event(f"SPECTRAL-NR strength → {strength:.2f} (SNR {m['snr_db']:.0f} dB)")
        elif key == "bandpass":
            first = self.last_tune.setdefault("bandpass_first", now)
            if self.tuner_active and now - first > 30:
                return       # after the first 30 s the SELF-TUNE tuner refines the top edge
            hi = float(min(4500, max(2400, m["bw_hi"] + 200)))
            lo = float(max(150, min(350, m["bw_lo"])))
            if self.program_hint == "music":     # keep the bass line and the cymbals
                hi, lo = max(hi, 4000.0), min(lo, 120.0)
            p = b["bandpass"].params
            if abs(hi - p["high"]) > 150 or abs(lo - p["low"]) > 60:
                b["bandpass"].set_params(low=lo, high=hi)
                self.event(f"BAND-PASS → {lo:.0f}–{hi:.0f} Hz (program bandwidth)")
        elif key == "agc":
            if self.tuner_active:
                return
            fp = m.get("fade_period_s")
            rel = float(min(2000.0, max(400.0, fp * 80))) if fp else 800.0
            rel = round(rel / 100) * 100
            if abs(rel - b["agc"].params["release_ms"]) >= 200:
                b["agc"].set_params(release_ms=rel)
                self.event(f"LEVELER release → {rel:.0f} ms (fades last ~{fp or 0:.0f} s)")
        elif key == "eq":
            pres = 6.0 if m["tilt_db"] < -24 else 4.0
            if pres != b["eq"].params["presence_db"]:
                b["eq"].set_params(presence_db=pres)
                self.event(f"VOICE-EQ presence → +{pres:.0f} dB")

    def state(self) -> dict:
        return {"suggest": self.suggest, "events": list(self.events)[:25]}
