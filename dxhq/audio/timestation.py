"""Time-signal stations (WWV, WWVH, CHU): what they broadcast when, and a lock on the received seconds.

Broadcast formats, from NIST ("WWV and WWVH digital time code and broadcast format") and NRC ("CHU broadcast codes"):
  WWV   1000 Hz ticks of 5 ms each second, none at seconds 29 and 59; minute mark 800 ms 1000 Hz, hour mark 800 ms
        1500 Hz; each tick sits in 40 ms of silence (10 ms before, 25 ms after). 500 / 600 Hz tones in alternate
        minutes for 45 s (table below), 440 Hz at minute 2 (not in the first UTC hour of the day). Voice time
        announcement at about 52.5 s; no tone in minutes 0, 29, 30, 59 (station identification), 8-10, 18
        (geophysical alert), 43-51.
  WWVH  the same with 1200 Hz ticks and minute mark; tones mostly in the opposite minutes; 440 Hz at minute 1; voice at
        about 45 s (so it never overlaps WWV's on a shared frequency); no tone in 0, 8-10, 14-19, 29, 30, 59;
        geophysical alert in minute 45.
  CHU   1000 Hz pulses of 300 ms each second (second 29 omitted), cut to 10 ms ticks in 31-39 (300 baud FSK time code
        on 2025 / 2225 Hz) and in 51-59 (bilingual voice identification and time, every minute); minute mark 500 ms,
        hour mark 1 s.

`TimeLock` measures, from the raw audio the hunt already buffers (16 kHz, up to 60 s, time-stamped by the engine's
sample clock), where the station's seconds actually arrive (propagation + sound-card delay, to ~1 ms), which station it
is (tick pitch and length + the tone schedule), and which second of the minute it is from the signal itself (the long
minute mark and the missing ticks at 29 / 59), so the schedule does not depend on the PC clock being right."""
from __future__ import annotations

import math
import time

import numpy as np
from scipy import signal

# minute -> tone Hz (NIST table); minutes not listed carry no tone
WWV_TONES = {1: 600, 2: 440, 3: 600, 4: 500, 5: 600, 6: 500, 7: 600, 11: 600, 12: 500, 13: 600, 14: 500, 15: 600,
             16: 500, 17: 600, 19: 600, 20: 500, 21: 600, 22: 500, 23: 600, 24: 500, 25: 600, 26: 500, 27: 600,
             28: 500, 31: 600, 32: 500, 33: 600, 34: 500, 35: 600, 36: 500, 37: 600, 38: 500, 39: 600, 40: 500,
             41: 600, 42: 500, 52: 500, 53: 600, 54: 500, 55: 600, 56: 500, 57: 600, 58: 500}
WWVH_TONES = {1: 440, 2: 600, 3: 500, 4: 600, 5: 500, 6: 600, 7: 500, 11: 500, 12: 600, 13: 500, 20: 600, 21: 500,
              22: 600, 23: 500, 24: 600, 25: 500, 26: 600, 27: 500, 28: 600, 31: 500, 32: 600, 33: 500, 34: 600,
              35: 500, 36: 600, 37: 500, 38: 600, 39: 500, 40: 600, 41: 500, 42: 600, 43: 500, 44: 500, 45: 500,
              46: 600, 47: 500, 48: 500, 49: 500, 50: 500, 51: 500, 52: 600, 53: 500, 54: 600, 55: 500, 56: 600,
              57: 500, 58: 600}

STATIONS: dict[str, dict] = {
    "wwv": {"name": "WWV", "place": "Fort Collins, Colorado", "freqs": (2500, 5000, 10000, 15000, 20000, 25000),
            "tick_hz": 1000.0, "tick_ms": 5.0, "mark_ms": 800.0, "hour_hz": 1500.0, "skip": (29, 59),
            "tones": WWV_TONES, "tone_s": (1.0, 45.0), "voice": (52.0, 60.0), "id_minutes": (0, 30),
            "special": {18: (1.0, 45.0)},          # geophysical alert (voice)
            "keywords": ("wwv", "fort collins", "colorado"),
            "id_text": "National Institute of Standards and Technology time. This is radio station WWV, Fort Collins, "
                       "Colorado. At the tone, hours, minutes, Coordinated Universal Time."},
    "wwvh": {"name": "WWVH", "place": "Kauai, Hawaii", "freqs": (2500, 5000, 10000, 15000),
             "tick_hz": 1200.0, "tick_ms": 5.0, "mark_ms": 800.0, "hour_hz": 1500.0, "skip": (29, 59),
             "tones": WWVH_TONES, "tone_s": (1.0, 45.0), "voice": (44.0, 52.0), "id_minutes": (29, 59),
             "special": {45: (1.0, 45.0)},
             "keywords": ("wwvh", "kauai", "hawaii"),
             "id_text": "National Institute of Standards and Technology time. This is radio station WWVH, Kauai, "
                        "Hawaii. At the tone, hours, minutes, Coordinated Universal Time."},
    "chu": {"name": "CHU", "place": "Ottawa, Canada", "freqs": (3330, 7850, 14670),
            "tick_hz": 1000.0, "tick_ms": 300.0, "mark_ms": 500.0, "hour_hz": 1000.0, "skip": (29,),
            "short_ticks": ((31, 40), (51, 60)), "tones": {}, "tone_s": (0.0, 0.0), "voice": (50.0, 60.0),
            "id_minutes": tuple(range(60)), "fsk": (31.0, 40.0), "fsk_hz": (2025.0, 2225.0), "special": {},
            "keywords": ("chu", "canada", "ottawa", "national research council", "conseil national"),
            "id_text": "CHU Canada, Eastern Standard Time, hours, minutes. CHU Canada, heure normale de l'Est."},
}
FREQ_TOL_KHZ = 1.0


def stations_on(freq_khz) -> list[str]:
    """Time stations that broadcast on this dial frequency (± 1 kHz)."""
    try:
        f = float(freq_khz or 0)
    except (TypeError, ValueError):
        return []
    return [k for k, s in STATIONS.items() if any(abs(f - x) <= FREQ_TOL_KHZ for x in s["freqs"])]


def tone_at(key: str, minute: int, hour: int = 1) -> float | None:
    st = STATIONS[key]
    f = st["tones"].get(minute)
    if f == 440 and hour == 0:          # "the 440 Hz tone is omitted during the first hour of each UTC day"
        return None
    return float(f) if f else None


def segment(key: str, t_station: float) -> dict:
    """What the station is sending at station time `t_station` (UTC seconds as received)."""
    st = STATIONS[key]
    tm = time.gmtime(math.floor(t_station))
    s = t_station % 60.0
    m, h = tm.tm_min, tm.tm_hour
    out = {"minute": m, "second": round(s, 2), "tone": None, "kind": "ticks"}
    if s < st["mark_ms"] / 1000.0 + 0.05:
        out["kind"] = "hour_mark" if m == 0 else "minute_mark"
        return out
    vs, ve = st["voice"]
    if m in st["id_minutes"] and key != "chu":
        if s >= 1.0:
            out["kind"] = "id"
            return out
    sp = st["special"].get(m)
    if sp and sp[0] <= s < sp[1]:
        out["kind"] = "voice"
        return out
    if vs <= s < ve:
        out["kind"] = "id" if key == "chu" else "voice"
        return out
    if st.get("fsk") and st["fsk"][0] <= s < st["fsk"][1]:
        out["kind"] = "fsk"
        return out
    f = tone_at(key, m, h)
    if f and st["tone_s"][0] <= s < st["tone_s"][1]:
        out["kind"], out["tone"] = "tone", f
    return out


def tick_ms(key: str, second: int) -> float:
    """Length of the tick at this second (CHU shortens its 300 ms pulses to 10 ms around the code and voice)."""
    st = STATIONS[key]
    for a, b in st.get("short_ticks", ()):
        if a <= second < b:
            return 10.0
    return st["tick_ms"]


def ticks_here(key: str, second: int) -> bool:
    return second not in STATIONS[key]["skip"]


# --------------------------------------------------------------------------------------------- measurement
_GD_CACHE: dict = {}


def _band_sos(sr: int, f0: float, half_bw: float):
    """Band-pass f0 ± half_bw and its group delay at f0 in ms (a narrow filter delays the tick by several ms; the lock
    subtracts it so `phase_ms` is when the tick really starts)."""
    key = (sr, f0, half_bw)
    if key not in _GD_CACHE:
        lo, hi = max(50.0, f0 - half_bw), min(sr / 2 - 100, f0 + half_bw)
        sos = signal.butter(4, [lo, hi], "bandpass", fs=sr, output="sos")
        w = np.array([f0 - 1.0, f0 + 1.0])
        _, h = signal.sosfreqz(sos, worN=w, fs=sr)
        ph = np.unwrap(np.angle(h))
        gd = float(-(ph[1] - ph[0]) / (2 * np.pi * (w[1] - w[0]))) * 1000.0
        _GD_CACHE[key] = (sos, gd)
    return _GD_CACHE[key]


def _band_env_ms(v: np.ndarray, sr: int, f0: float, half_bw: float) -> tuple[np.ndarray, float]:
    """Energy envelope in f0 ± half_bw, one value per millisecond, and the filter's group delay (ms)."""
    sos, gd = _band_sos(sr, f0, half_bw)
    e = signal.sosfilt(sos, np.asarray(v, dtype=np.float64)) ** 2
    d = sr // 1000
    m = len(e) // d
    return e[: m * d].reshape(m, d).mean(axis=1), gd


def _robust_z(p: np.ndarray, i: int) -> float:
    med = float(np.median(p))
    mad = float(np.median(np.abs(p - med))) * 1.4826 + 1e-18
    return float((p[i] - med) / mad)


def fold_phase(env: np.ndarray, t0: float, width_ms: float) -> tuple[float, float, np.ndarray]:
    """Fold a 1 ms envelope (first sample at clock time t0) at exactly 1 s, smooth with the tick length (energy
    matched filter) and find where in the second the ticks start. Returns (phase_ms, z, profile)."""
    n = len(env)
    if n < 4000:
        return 0.0, 0.0, np.zeros(1000)
    # ms bin of every envelope sample relative to the clock's whole seconds
    start = (t0 % 1.0) * 1000.0
    bins = (np.floor(start + np.arange(n)) % 1000).astype(int)
    prof = np.bincount(bins, weights=env, minlength=1000)[:1000] / max(1, n // 1000)
    w = max(1, int(round(width_ms)))
    k = np.ones(w) / w
    sm = np.convolve(np.concatenate([prof, prof[: w - 1]]), k, mode="valid")[:1000]   # circular, window starts at i
    i = int(np.argmax(sm))
    # contrast of the pulse window against the rest of the second (works for 5 ms ticks and 300 ms pulses alike):
    # noise per bin from the bins well away from the pulse, then the z of a w-bin mean
    idx = (np.arange(1000) - i) % 1000
    out = prof[(idx > w + 30) & (idx < 1000 - 15)]
    if len(out) < 100:
        return float(i), 0.0, sm
    med = float(np.median(out))
    sig = float(np.median(np.abs(out - med))) * 1.4826 + 1e-18
    return float(i), float((sm[i] - med) / (sig / math.sqrt(w))), sm


class TimeLock:
    """Lock on a time station's seconds. `update()` runs on the hunt thread (every ~2 s); `state` is read by the
    guide, the TIME FILTER and the UI."""
    MIN_SECONDS = 8.0
    LOCK_Z = 14.0                # noise alone: mean ~7, max 11.5 in 40 trials of 30 s; WWV at −18 dB SNR ~16
    HOLD_Z = 9.0                 # once locked, stay locked down to this (fades)

    def __init__(self) -> None:
        self.reset(None)

    def reset(self, freq_khz) -> None:
        self.freq = freq_khz
        self.cands = stations_on(freq_khz)
        self.score = {k: 0.0 for k in self.cands}
        self.station: str | None = None
        self.phase_ms = 0.0
        self.clock_s = 0               # whole seconds the PC clock is off (station time = clock - offset)
        self.clock_conf = 0.0
        self.z = 0.0
        self.locked = False
        self.t_locked = 0.0
        self.sched = {k: 0.0 for k in self.cands}
        self.tone_seen: dict = {}
        self.state: dict = {"station": None, "locked": False}

    def confirm(self, key: str) -> None:
        """A transcript named the station: trust it over the tick / schedule evidence."""
        if key in self.score:
            top = max(self.score.values())
            self.score[key] = max(self.score[key], top + 5.0)
            self.station = key

    @property
    def offset_s(self) -> float:
        """Station time = sample-clock time − offset_s (propagation + audio delay + PC clock error)."""
        return self.clock_s + self.phase_ms / 1000.0

    def station_time(self, t_clock: float) -> float:
        return t_clock - self.offset_s

    def update(self, v16: np.ndarray, t_end: float, freq_khz) -> dict:
        """v16: raw audio at 16 kHz, its last sample at sample-clock time t_end."""
        if freq_khz != self.freq:
            self.reset(freq_khz)
        if not self.cands:
            self.state = {"station": None, "locked": False, "why": "not a time-station frequency"}
            return self.state
        sr = 16000
        secs = len(v16) / sr
        if secs < self.MIN_SECONDS:
            self.state = {"station": self.station, "locked": False, "why": f"listening ({secs:.0f} s)"}
            return self.state
        t0 = t_end - secs
        res = {}
        envs = {}
        for k in self.cands:
            st = STATIONS[k]
            hb = 100.0 if st["tick_ms"] < 50 else 60.0
            key = (st["tick_hz"], hb)
            if key not in envs:
                envs[key] = _band_env_ms(v16, sr, st["tick_hz"], hb)
            env, gd = envs[key]
            ph, z, _ = fold_phase(env, t0 - gd / 1000.0, st["tick_ms"])   # energy at env[i] left the air gd ms earlier
            res[k] = (ph, z)
        # schedule evidence: is the tone this station should be sending now actually there?
        self._schedule_evidence(v16, t0, sr)
        for k in self.cands:
            self.score[k] = 0.7 * self.score[k] + 0.3 * (res[k][1] + 2.0 * self.sched.get(k, 0.0))
        best = max(self.cands, key=lambda k: self.score[k])
        if self.station is None or self.station not in self.score or \
                self.score[best] > self.score[self.station] + 2.0:
            self.station = best
        ph, z = res[self.station]
        self.z = z
        self.phase_ms = ph
        self.locked = z >= (self.HOLD_Z if self.locked else self.LOCK_Z)
        if self.locked:
            self.t_locked = time.monotonic()
            st = STATIONS[self.station]
            env, gd = envs[(st["tick_hz"], 100.0 if st["tick_ms"] < 50 else 60.0)]
            self._second_numbering(env, t0 - gd / 1000.0)
        tot = sum(max(0.0, self.score[k]) for k in self.cands) or 1.0
        conf = {STATIONS[k]["name"]: round(max(0.0, self.score[k]) / tot, 2) for k in self.cands}
        seg = segment(self.station, self.station_time(t_end))
        self.state = {"station": self.station, "name": STATIONS[self.station]["name"], "conf": conf,
                      "locked": self.locked, "tick_z": round(z, 1), "phase_ms": round(self.phase_ms),
                      "clock_s": self.clock_s, "clock_conf": round(self.clock_conf, 2),
                      "offset_s": round(self.offset_s, 3), "segment": seg, "seconds": round(secs, 1),
                      "candidates": [STATIONS[k]["name"] for k in self.cands]}
        return self.state

    def _schedule_evidence(self, v16: np.ndarray, t0: float, sr: int) -> None:
        """Per station: +1 when the tone it should be sending this minute (500 or 600 Hz) is there and the other is
        not, −1 for the opposite. WWV and WWVH send opposite tones most minutes, so this tells them apart even when
        their ticks are hard to separate (and a minute without any scheduled tone that has one counts against)."""
        dur = len(v16) / sr
        ts0 = self.station_time(t0) if self.clock_conf >= 0.5 else t0 - self.phase_ms / 1000.0
        ts1 = ts0 + dur
        best = None                                   # the longest tone stretch of one minute inside the buffer
        m = math.floor(ts0 / 60.0) * 60.0
        while m < ts1:
            a, b = max(ts0, m + 2.0), min(ts1, m + 44.0)
            if b - a >= 6.0 and (best is None or b - a > best[2] - best[1]):
                best = (m, a, b)
            m += 60.0
        if best is None:
            return
        m, a, b = best
        seg = v16[int((a - ts0) * sr): int((b - ts0) * sr)]
        tm = time.gmtime(m + 30.0)
        p500, p600 = _tone_line_db(seg, sr, 500.0), _tone_line_db(seg, sr, 600.0)
        for k in self.cands:
            if not STATIONS[k]["tones"]:
                continue
            want = tone_at(k, tm.tm_min, tm.tm_hour)
            if want in (500.0, 600.0):
                have, other = (p500, p600) if want == 500.0 else (p600, p500)
                ev = 1.0 if have > 3.0 and have > other + 2.0 else -1.0 if other > 3.0 and other > have + 2.0 else 0.0
            elif want is None:
                ev = -0.5 if max(p500, p600) > 6.0 else 0.0
            else:
                ev = 0.0
            self.sched[k] = 0.8 * self.sched.get(k, 0.0) + 0.2 * ev * 3.0

    def _second_numbering(self, env: np.ndarray, t0: float) -> None:
        """Which received second is second 0 of the minute: the minute mark is 800 ms (CHU 500 ms) of tick tone
        instead of 5 ms, and seconds 29 / 59 carry no tick. Needs ≥ 35 s of audio including a minute mark."""
        st = STATIONS[self.station]
        n_s = int(len(env) // 1000) - 1
        if n_s < 35:
            return
        ph = self.phase_ms / 1000.0
        long_e, tick_e, sec_ids = [], [], []
        first = math.ceil(t0 - ph) + 0          # first whole received second (clock seconds) fully in the buffer
        for j in range(n_s):
            s_clock = first + j
            i0 = int(round((s_clock + ph - t0) * 1000))
            if i0 < 0 or i0 + 900 > len(env):
                continue
            tick_e.append(float(env[i0: i0 + int(max(5, min(st["tick_ms"], 300)) + 3)].mean()))
            long_e.append(float(env[i0 + 350: i0 + int(st["mark_ms"]) - 50].mean()))
            sec_ids.append(s_clock)
        if len(sec_ids) < 35:
            return
        long_e, tick_e = np.array(long_e), np.array(tick_e)
        med_l = float(np.median(long_e)) + 1e-18
        med_t = float(np.median(tick_e)) + 1e-18
        best, best_sc, second = None, -1e9, -1e9
        for shift in range(60):          # candidate: received second s is station second (s - shift) mod 60
            sc = 0.0
            for idx, s in enumerate(sec_ids):
                k = (s - shift) % 60
                if k == 0:
                    sc += math.log((long_e[idx] + med_l) / (2 * med_l))
                elif k in st["skip"]:
                    sc += math.log((2 * med_t) / (tick_e[idx] + med_t))
            if sc > best_sc:
                best, best_sc, second = shift, sc, best_sc
            elif sc > second:
                second = sc
        margin = best_sc - second
        if best is None or margin < 1.0:
            self.clock_conf *= 0.9
            return
        # shift = how many whole seconds the clock runs ahead of the station's numbering, wrapped to ±30 s
        sh = ((best + 30) % 60) - 30
        if sh == self.clock_s:
            self.clock_conf = min(1.0, self.clock_conf + 0.25)
        elif self.clock_conf < 0.5 or margin > 4.0:
            self.clock_s, self.clock_conf = sh, 0.25


def _tone_line_db(v: np.ndarray, sr: int, f: float) -> float:
    """Narrow line at f (± 3 Hz) above the median of ± 6-40 Hz around it (dB)."""
    nper = min(len(v), 1 << int(round(np.log2(sr / 2.0))))
    if nper < 2048:
        return 0.0
    fr, P = signal.welch(v, sr, nperseg=nper)
    c = (fr > f - 3) & (fr < f + 3)
    nb = (np.abs(fr - f) < 40) & (np.abs(fr - f) > 6)
    if not c.any() or nb.sum() < 4:
        return 0.0
    return float(10 * np.log10(P[c].max() / (np.median(P[nb]) + 1e-30)))


def matches_id(text: str) -> str | None:
    """Station named in a transcript (WWVH is checked first: 'WWVH' contains 'WWV')."""
    t = " " + (text or "").lower().replace("w w v h", "wwvh").replace("w w v", "wwv").replace("w.w.v.", "wwv") + " "
    for k in ("wwvh", "chu", "wwv"):
        if any(w in t for w in STATIONS[k]["keywords"]):
            return k
    return None
