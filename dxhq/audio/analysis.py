"""Real-time audio analysis: spectrum, noise floor, SNR, hum, heterodynes, impulses, fading, SQI."""
from __future__ import annotations

import math
from collections import deque

import numpy as np

EPS = 1e-12


class LineDetector:
    """High-resolution (0.5 Hz) long-average spectrum of the input, updated every 2 s, to find
    (a) the exact mains frequency and which of its harmonics (hum + buzz up to ~2 kHz) are present, and
    (b) other steady narrow tones (USB-dongle 1 kHz whine, carriers) for the DC / TONE CLEAN module.
    Speech and music average out over ~10 s; only stationary lines survive."""
    FS = 8000
    NSEG = 16000                 # 2 s @ 8 kHz -> 0.5 Hz bins

    def __init__(self, sr: int) -> None:
        from scipy import signal as sg
        self.sg = sg
        self.dec = sr // self.FS
        self.sos = sg.butter(8, 3600, fs=sr, output="sos")
        self.zi = np.zeros((self.sos.shape[0], 2))
        self.phase = 0
        self.buf: deque[float] = deque(maxlen=self.NSEG)
        self.avg: np.ndarray | None = None
        self.win = np.hanning(self.NSEG)
        self.f = np.fft.rfftfreq(self.NSEG, 1 / self.FS)
        self.seen: dict[int, int] = {}
        self.result = {"mains_f": 60.0, "family": 60, "harm": [], "lines": []}

    def feed(self, x: np.ndarray) -> None:
        y, self.zi = self.sg.sosfilt(self.sos, x, zi=self.zi)
        d = y[self.phase::self.dec]
        self.phase = (self.phase - len(x)) % self.dec
        self.buf.extend(d.tolist())

    def _peak(self, Pd: np.ndarray, f0: float, span: float) -> tuple[float, float]:
        i0, i1 = int((f0 - span) * 2), int((f0 + span) * 2) + 1
        seg = Pd[i0:i1]
        k = int(np.argmax(seg))
        if 0 < k < len(seg) - 1:
            a, b, c = seg[k - 1], seg[k], seg[k + 1]
            p = 0.5 * (a - c) / (a - 2 * b + c + EPS)
        else:
            p = 0.0
        return (i0 + k + p) / 2.0, float(seg[k])

    def _excess(self, Pd: np.ndarray, f: float) -> float:
        i = int(round(f * 2))
        if i < 50 or i > len(Pd) - 50:
            return 0.0
        pk = float(np.max(Pd[i - 2: i + 3]))
        ref = float(np.median(np.concatenate([Pd[i - 40: i - 8], Pd[i + 8: i + 40]])))
        return pk - ref

    def update(self) -> dict:
        if len(self.buf) < self.NSEG:
            return self.result
        x = np.array(self.buf)
        P = np.abs(np.fft.rfft((x - x.mean()) * self.win)) ** 2 + EPS
        self.avg = P if self.avg is None else 0.8 * self.avg + 0.2 * P
        Pd = 10 * np.log10(self.avg)
        # mains family: which of 50/60 has more harmonic excess
        best = None
        for fam in (60, 50):
            ex = [self._excess(Pd, fam * k) for k in range(1, 11)]
            s = sum(sorted(ex)[-4:])
            if best is None or s > best[0]:
                best = (s, fam)
        fam = best[1]
        # exact fundamental from the strongest of the first harmonics (parabolic peak / k)
        cands = []
        for k in (2, 1, 3, 6):
            fk, _ = self._peak(Pd, fam * k, 0.6)
            ex = self._excess(Pd, fam * k)
            cands.append((ex, fk / k))
        ex, f0 = max(cands)
        f0 = f0 if ex > 6 and abs(f0 - fam) < 0.3 else float(fam)
        harm = []
        for k in range(1, 34):
            e = self._excess(Pd, f0 * k)
            if e > 6:
                harm.append([k, round(e, 1)])
        # other steady narrow lines (not mains harmonics) 150..3800 Hz
        from scipy.ndimage import median_filter
        base = median_filter(Pd, size=81, mode="nearest")
        exs = Pd - base
        lo, hi = int(150 * 2), int(3800 * 2)
        seg = exs[lo:hi]
        pk = np.flatnonzero((seg > 10) & (seg >= np.roll(seg, 1)) & (seg >= np.roll(seg, -1))) + lo
        pk = [i for i in pk if min(abs(self.f[i] - f0 * k) for k in range(1, 70)) > 1.5]
        clusters: list[list[int]] = []
        for i in pk:
            if clusters and self.f[i] - self.f[clusters[-1][-1]] < 8:
                clusters[-1].append(i)
            else:
                clusters.append([i])
        lines, seen = [], {}
        for c in clusters:
            w = self.avg[c]
            fc = float(np.sum(self.f[c] * w) / np.sum(w))
            key = int(round(fc / 5))
            seen[key] = self.seen.get(key, 0) + 1
            if seen[key] >= 2:       # present in 2 consecutive updates (≥ 4 s)
                lines.append({"f": round(fc, 1), "w": round(float(self.f[c[-1]] - self.f[c[0]]) + 3.0, 1),
                              "db": round(float(np.max(exs[c])), 1)})
        self.seen = seen
        lines.sort(key=lambda l: -l["db"])
        self.result = {"mains_f": round(f0, 3), "family": fam, "harm": harm, "lines": lines[:6]}
        return self.result


class Analyzer:
    NFFT = 4096

    def __init__(self, sr: int, lines: bool = True, heard: bool = False) -> None:
        self.sr = sr
        self.heard = heard                       # True for the instance fed with the OUTPUT (what you hear)
        self.ref: dict | None = None             # HEARD instance: the RADIO analyzer's metrics, to keep scores honest
        self.vad_prob: float | None = None       # set per block by the engine
        self.program_prob: float | None = None
        self.lines = LineDetector(sr) if lines else None
        self.lvl_vad: deque[tuple[float, float]] = deque(maxlen=150)   # (speech-band level, vad) 15 s
        self.speech_spec: np.ndarray | None = None
        self.gap_spec: np.ndarray | None = None    # spectrum between words (speech detector < 0.2): noise + static only
        self.speech_n = 0
        self.gap_n = 0
        self.blk_env: deque[float] = deque(maxlen=200)                 # 20 ms block RMS, 4 s (modulation)
        self.env1s: deque[float] = deque(maxlen=180)                   # 1 s speech-band level, 3 min
        self.tilt_hist: deque[float] = deque(maxlen=50)
        self.imp_sig: deque[float] = deque(maxlen=50)
        self.nframes = 0
        self.extra = {"mod_db": 0.0, "fade_period_s": None, "fade_risk": 0.0}
        self.lines_result = {"mains_f": 60.0, "family": 60, "harm": [], "lines": []}
        self.buf = np.zeros(self.NFFT)
        self.win = np.hanning(self.NFFT)
        self.freqs = np.fft.rfftfreq(self.NFFT, 1 / sr)
        self.df = sr / self.NFFT
        self.hop = sr // 10                     # 10 frames/s
        self.since = 0
        self.frame_db: deque[float] = deque(maxlen=100)    # 10 s of speech-band levels
        self.env_db: deque[float] = deque(maxlen=50)       # 5 s envelope for fading
        self.sqi_hist: deque[tuple[float, float]] = deque(maxlen=600)  # (t, sqi) 60 s
        self.avg_spec = None
        self.floor_db: np.ndarray | None = None
        self.floor_smooth: np.ndarray | None = None
        self.out_buf = np.zeros(0)
        self.peak_tracks: list[dict] = []
        self.imp_env = 0.01
        self.imp_rate = 0.0
        self.clip_frac = 0.0
        self.t = 0.0
        self.metrics: dict = {}
        self.latest_spec: np.ndarray | None = None
        self.mod_hist: deque[float] = deque(maxlen=40)
        # 1 kHz decimated stream for high-resolution hum analysis
        from scipy import signal as _sig
        self._sig = _sig
        self.hum_sos = _sig.butter(6, 400, fs=sr, output="sos")
        self.hum_zi = np.zeros((self.hum_sos.shape[0], 2))
        self.hum_dec = sr // 1000
        self.hum_phase = 0
        self.hum_buf: deque[float] = deque(maxlen=1000)
        self.hum_frames = 0
        self.hum_cache: tuple[float, int] | None = None
        self.imp_sos = _sig.butter(4, 4500, "highpass", fs=sr, output="sos")
        self.imp_zi = np.zeros((self.imp_sos.shape[0], 2))

    # --------------------------------------------------------------------------
    def feed(self, x: np.ndarray, clip_frac: float = 0.0) -> dict | None:
        """Feed audio (post input gain, pre filters). Returns metrics when a new frame is ready."""
        n = len(x)
        self.t += n / self.sr
        self.clip_frac = 0.8 * self.clip_frac + 0.2 * clip_frac
        # impulse detection: clicks are broadband, demodulated AM speech has little energy > 4.5 kHz,
        # so detect on the high-passed signal (avoids counting voice peaks as clicks)
        hp, self.imp_zi = self._sig.sosfilt(self.imp_sos, x, zi=self.imp_zi)
        a = np.abs(hp)
        # robust threshold: 9 x the median-based sigma of the >4.5 kHz band, never below -66 dBFS
        self.imp_sig.append(float(np.median(a)))
        sigma = float(np.median(self.imp_sig)) / 0.6745 + 1e-9
        thr = max(9 * sigma, 10 ** (-66 / 20))
        hits = a > thr
        events = 0
        if hits.any():   # merge hits closer than 2 ms into one event
            idx = np.flatnonzero(hits)
            events = 1 + int(np.sum(np.diff(idx) > int(0.002 * self.sr)))
        self.imp_rate = 0.92 * self.imp_rate + 0.08 * (events / (n / self.sr))
        self.blk_env.append(float(np.sqrt(np.mean(x**2)) + EPS))
        if self.lines is not None:
            self.lines.feed(x)
        # envelope for syllabic modulation (speech vs music)
        self.mod_hist.append(float(np.sqrt(np.mean(x**2)) + EPS))
        lf, self.hum_zi = self._sig.sosfilt(self.hum_sos, x, zi=self.hum_zi)
        dec = lf[self.hum_phase::self.hum_dec]
        self.hum_phase = (self.hum_phase - n) % self.hum_dec
        self.hum_buf.extend(dec.tolist())

        self.buf = np.concatenate([self.buf[n:], x])[-self.NFFT:]
        self.since += n
        if self.since < self.hop:
            return None
        self.since = 0
        return self._frame()

    # --------------------------------------------------------------------------
    def _band(self, lo: float, hi: float) -> slice:
        return slice(int(lo / self.df), int(hi / self.df) + 1)

    def _frame(self) -> dict:
        X = np.fft.rfft(self.buf * self.win)
        P = (np.abs(X) ** 2) / (np.sum(self.win**2) * self.NFFT) * 4 + EPS
        Pdb = 10 * np.log10(P)
        self.latest_spec = Pdb
        self.avg_spec = Pdb if self.avg_spec is None else 0.97 * self.avg_spec + 0.03 * Pdb
        # per-frequency noise floor (minimum statistics on a smoothed spectrum): falls quickly, rises ~0.5 dB/s
        sm = Pdb if self.floor_smooth is None else 0.6 * self.floor_smooth + 0.4 * Pdb
        self.floor_smooth = sm
        if self.floor_db is None:
            self.floor_db = sm.copy()
        else:
            self.floor_db = np.where(sm < self.floor_db, 0.5 * self.floor_db + 0.5 * sm, self.floor_db + 0.05)

        sb = self._band(300, 3000)
        speech_pow = float(np.mean(P[sb]))
        lvl = 10 * math.log10(speech_pow)
        self.frame_db.append(lvl)
        rms = float(np.sqrt(np.mean(self.buf[-self.hop:] ** 2)) + EPS)
        rms_db = 20 * math.log10(rms)
        self.env_db.append(rms_db)

        self.nframes += 1
        vad = self.vad_prob
        self.lvl_vad.append((lvl, -1.0 if vad is None else vad))
        arr = np.array(self.frame_db)
        # dropout: dead air / radio muted / lost signal (30 dB under the 3-minute typical level)
        typical = float(np.median(self.env1s)) if len(self.env1s) > 10 else lvl
        dropout = lvl < typical - 30 or rms_db < -80
        # SNR: speech-vs-gap when the VAD has seen both recently, else percentiles (ignoring dropout frames)
        lv = np.array(self.lvl_vad)
        sp, gp = lv[lv[:, 1] > 0.6, 0], lv[(lv[:, 1] >= 0) & (lv[:, 1] < 0.2), 0]
        if len(sp) >= 10 and len(gp) >= 10:
            sig_db, noise_db = float(np.median(sp)), float(np.median(gp))
            snr_src = "vad"
        else:
            live = arr[arr > typical - 30] if len(self.env1s) > 10 else arr
            live = live if len(live) > 10 else arr
            noise_db, sig_db = float(np.percentile(live, 10)), float(np.percentile(live, 90))
            snr_src = "pct"
        snr = max(0.0, sig_db - noise_db)
        if self.heard and snr_src == "pct" and self.ref:
            # without speech/gap contrast the loud-vs-quiet measure rewards the leveler/NR for squashing the quiet
            # parts; what you hear can't honestly be more than the radio SNR plus what NR can remove (≤ 12 dB)
            snr = min(snr, (self.ref.get("snr_db") or 0) + 12.0)
        speech_frac = float(np.mean(lv[-20:, 1] > 0.5)) if vad is not None else None
        speech_10s = float(np.mean(lv[-100:, 1] > 0.5)) if vad is not None else None

        seg = P[sb]
        flat = float(np.exp(np.mean(np.log(seg))) / np.mean(seg))

        hum_db, mains = self._hum(Pdb)
        hets = self._hets(Pdb)
        fade_db = float(np.std(self.env_db)) if len(self.env_db) > 10 else 0.0
        if vad is None or vad > 0.5:     # spectrum of the program only (for the band-pass edges)
            self.speech_spec = Pdb.copy() if self.speech_spec is None else 0.98 * self.speech_spec + 0.02 * Pdb
            self.speech_n += vad is not None
        elif vad < 0.2:
            self.gap_spec = Pdb.copy() if self.gap_spec is None else 0.98 * self.gap_spec + 0.02 * Pdb
            self.gap_n += 1
        bw_lo, bw_hi = self._program_bw()   # (low edge, high edge) of the station's audio
        tilt = float(np.mean(Pdb[self._band(2000, 3500)]) - np.mean(Pdb[self._band(300, 1200)]))
        low_db = float(np.mean(Pdb[self._band(150, 300)]) - np.mean(Pdb[self._band(300, 1000)]))
        self.tilt_hist.append(tilt)
        if self.nframes % 10 == 0:
            self.env1s.append(float(np.mean(arr[-10:])))
            self._slow_stats()
        if self.lines is not None and self.nframes % 20 == 0:
            try:
                self.lines_result = self.lines.update()
            except Exception:  # noqa: BLE001
                pass
        # spoken word has pauses: call it speech if ≥ 40 % of the last 2 s or ≥ 25 % of the last 10 s is speech
        sf_eff = None if speech_frac is None else max(speech_frac, 0.41 if (speech_10s or 0) >= 0.25 else 0.0)
        kind = "silence" if dropout else self._classify(flat, snr, rms_db, sf_eff)

        sqi = 0.0 if dropout else self._sqi(snr, flat, hum_db, hets, fade_db, rms_db)
        self.sqi_hist.append((self.t, sqi))
        trend, d10 = self._trend()

        self.metrics = {
            "t": round(self.t, 2),
            "rms_db": round(rms_db, 1),
            "noise_db": round(noise_db, 1),
            "signal_db": round(sig_db, 1),
            "snr_db": round(snr, 1),
            "flatness": round(flat, 3),
            "hum_db": round(hum_db, 1),
            "mains": mains,
            "hets": hets,
            "impulse_rate": round(self.imp_rate, 2),
            "fade_db": round(fade_db, 2),
            "clip": round(self.clip_frac, 4),
            "bw_lo": bw_lo,
            "bw_hi": bw_hi,
            "tilt_db": round(tilt, 1),
            "kind": kind,
            "sqi": round(sqi, 1),
            "trend": trend,
            "trend_delta": round(d10, 1),
            "low_db": round(low_db, 1),
            "tilt_var": round(float(np.std(self.tilt_hist)), 2) if len(self.tilt_hist) > 10 else 0.0,
            "vad": None if vad is None else round(vad, 2),
            "speech_frac": None if speech_frac is None else round(speech_frac, 2),
            "speech_10s": None if speech_10s is None else round(speech_10s, 2),
            "snr_src": snr_src,
            "dropout": bool(dropout),
            "mod_db": self.extra["mod_db"],
            "fade_period_s": self.extra["fade_period_s"],
            "fade_risk": self.extra["fade_risk"],
            "lines": self.lines_result if self.lines is not None else None,
        }
        return self.metrics

    # --------------------------------------------------------------------------
    def _slow_stats(self) -> None:
        """1x/s: syllabic modulation ratio, fade period (envelope autocorrelation) and a fade forecast."""
        e = np.array(self.blk_env)
        if len(e) >= 100:     # 50 Hz envelope, last 2-4 s
            d = 20 * np.log10(e + EPS)
            d = d - np.mean(d)
            S = np.abs(np.fft.rfft(d * np.hanning(len(d)))) ** 2
            f = np.fft.rfftfreq(len(d), 1 / 50)
            syl = float(np.sum(S[(f >= 2) & (f < 8)])) + EPS
            fast = float(np.sum(S[(f >= 10) & (f < 25)])) + EPS
            self.extra["mod_db"] = round(10 * np.log10(syl / fast), 1)
        L = np.array(self.env1s)
        if len(L) >= 40:
            z = L[-120:] - np.mean(L[-120:])
            ac = np.correlate(z, z, "full")[len(z) - 1:]
            if ac[0] > 0:
                ac = ac / ac[0]
                below = np.flatnonzero(ac < 0.5)
                self.extra["fade_period_s"] = float(below[0]) if len(below) else None
            # AR(3) one-step model fitted on the last 60 s, iterated 8 s ahead -> risk of a deep fade
            y = L[-60:]
            if len(y) >= 30 and np.std(y) > 0.5:
                Xm = np.column_stack([y[2:-1], y[1:-2], y[:-3], np.ones(len(y) - 3)])
                coef, *_ = np.linalg.lstsq(Xm, y[3:], rcond=None)
                hist = list(y[-3:])
                preds = []
                for _ in range(8):
                    v = float(coef[0] * hist[-1] + coef[1] * hist[-2] + coef[2] * hist[-3] + coef[3])
                    preds.append(v)
                    hist.append(v)
                drop = float(np.median(y[-5:]) - min(preds))
                self.extra["fade_risk"] = round(float(np.clip((drop - 3) / 10, 0, 1)), 2)

    UI_FMAX, UI_BINS = 6000.0, 384

    def _ui_bins(self, arr: np.ndarray | None, how: str = "max") -> list[float]:
        if arr is None:
            return []
        s = arr[: int(self.UI_FMAX / self.df)]
        k = max(1, len(s) // self.UI_BINS)
        s = s[: len(s) // k * k].reshape(-1, k)
        s = s.max(axis=1) if how == "max" else s.mean(axis=1)
        return [round(float(v), 1) for v in s]

    def ui_freqs(self) -> np.ndarray:
        """Centre frequency (Hz) of each UI display bin."""
        n = int(self.UI_FMAX / self.df)
        k = max(1, n // self.UI_BINS)
        return (np.arange(n // k) * k + k / 2) * self.df

    def spectrum_for_ui(self) -> list[float]:
        return self._ui_bins(self.latest_spec, "max")

    def floor_for_ui(self) -> list[float]:
        return self._ui_bins(self.floor_db, "mean")

    def push_out(self, y: np.ndarray) -> None:
        """Feed the audio you actually hear (output) for the 'cleaned out' spectrum."""
        self.out_buf = np.concatenate([self.out_buf, y])[-self.NFFT:]

    def out_spectrum_for_ui(self) -> list[float]:
        """Spectrum of the output audio (same FFT/scaling as the input spectrum)."""
        if len(self.out_buf) < self.NFFT:
            return []
        X = np.fft.rfft(self.out_buf * self.win)
        P = (np.abs(X) ** 2) / (np.sum(self.win**2) * self.NFFT) * 4 + EPS
        return self._ui_bins(10 * np.log10(P), "max")

    # --------------------------------------------------------------------------
    def _hum(self, Pdb: np.ndarray) -> tuple[float, int]:  # noqa: ARG002
        """Hum needs ~1 Hz resolution to tell 50 from 60 Hz: decimated 1 s buffer, updated 1x/s."""
        self.hum_frames += 1
        if self.hum_frames % 10 and self.hum_cache is not None:
            return self.hum_cache
        x = np.array(self.hum_buf)
        if len(x) < 400:
            return 0.0, 60
        S = 10 * np.log10(np.abs(np.fft.rfft(x * np.hanning(len(x)), 4000)) ** 2 + EPS)  # 0.25 Hz bins @1 kHz
        res = 1000 / 4000
        best = (0.0, 60)
        for mains in (50, 60):
            ex = []
            for h in (1, 2, 3):
                i = int(round(mains * h / res))
                peak = float(np.max(S[i - 4: i + 5]))
                ref = float(np.median(np.concatenate([S[i - 40: i - 16], S[i + 16: i + 40]])))
                ex.append(peak - ref)
            v = float(np.mean(sorted(ex)[-2:]))
            if v > best[0]:
                best = (v, mains)
        self.hum_cache = (max(0.0, best[0]), best[1])
        return self.hum_cache

    def _hets(self, Pdb: np.ndarray) -> list[dict]:
        """Persistent narrow peaks (whistles) in 200..5500 Hz."""
        lo, hi = int(200 / self.df), int(5500 / self.df)
        seg = Pdb[lo:hi]
        found = []
        if len(seg) > 20:
            from scipy.ndimage import median_filter
            base = median_filter(seg, size=41, mode="nearest")
            excess = seg - base
            cand = np.where((excess > 14) & (excess >= np.roll(excess, 1)) & (excess >= np.roll(excess, -1)))[0]
            for c in cand:
                # narrowness: the peak must fall >8 dB within 4 bins (~47 Hz) on both sides
                if c < 4 or c > len(seg) - 5:
                    continue
                if excess[c] - excess[c - 4] > 8 and excess[c] - excess[c + 4] > 8:
                    # parabolic interpolation for accurate frequency
                    a, b, g = seg[c - 1], seg[c], seg[c + 1]
                    p = 0.5 * (a - g) / (a - 2 * b + g + EPS)
                    found.append(((lo + c + p) * self.df, float(excess[c])))
        # update tracks
        for tr in self.peak_tracks:
            tr["seen"] = False
        for f, ex in found:
            tr = next((t for t in self.peak_tracks if abs(t["f"] - f) < 25), None)
            if tr:
                tr["f"] = 0.8 * tr["f"] + 0.2 * f
                tr["db"] = 0.7 * tr["db"] + 0.3 * ex
                tr["age"] += 1
                tr["seen"] = True
                tr["miss"] = 0
            else:
                self.peak_tracks.append({"f": f, "db": ex, "age": 1, "seen": True, "miss": 0})
        for tr in self.peak_tracks:
            if not tr["seen"]:
                tr["miss"] += 1
        self.peak_tracks = [t for t in self.peak_tracks if t["miss"] < 8][:12]
        # hum harmonics are not heterodynes
        return [{"f": round(t["f"], 1), "db": round(t["db"], 1)} for t in sorted(self.peak_tracks, key=lambda t: -t["db"])
                if t["age"] >= 12 and t["f"] > 400 and not self._near_mains(t["f"])][:4]

    @staticmethod
    def _near_mains(f: float) -> bool:
        return any(abs(f - m * h) < 6 for m in (50, 60) for h in range(1, 12))

    def _program_bw(self) -> tuple[int, int]:
        s = self.speech_spec if self.speech_spec is not None else self.avg_spec
        if s is None:
            return 300, 3400
        if self.floor_db is not None:
            # where the program (speech/music) spectrum stands clearly above the per-frequency noise floor
            diff = s - self.floor_db
            bias = float(np.median(diff[self._band(6000, 8000)]))   # hiss vs its minimum-statistics floor
            sb = diff[: int(6000 / self.df)]
            above = np.where(sb > bias + 6)[0]
        else:
            floor = float(np.percentile(s[self._band(5500, 8000)], 50))
            above = np.where(s[: int(6000 / self.df)] > floor + 8)[0]
        if len(above) < 5:
            return 300, 3400
        hi = int(np.clip(above[int(len(above) * 0.97)] * self.df, 2200, 5500))
        lo = int(np.clip(above[int(len(above) * 0.02)] * self.df, 100, 400))
        hv = self._voice_top()
        if hv is not None:
            hi = min(hi, hv)
        return lo, hi

    def _voice_top(self) -> int | None:
        """Top of the VOICE from speech-vs-gap contrast: static and hiss are there between the words too, so they
        cancel; only what the voice adds stands out. The floor method alone counted 3-5 kHz static as program on
        radios whose audio rolls off above ~5 kHz (its 6-8 kHz hiss reference was quieter than the static).
        None until ~5 s of speech and of gaps have been heard (speech stations only)."""
        if self.speech_spec is None or self.gap_spec is None or self.speech_n < 50 or self.gap_n < 50:
            return None
        k = max(1, int(150 / self.df))                      # smooth over ~150 Hz (single bins are noisy)
        d = np.convolve(self.speech_spec - self.gap_spec, np.ones(k) / k, mode="same")
        top = int(5500 / self.df)
        idx = np.where(d[: top] > 6.0)[0]                 # voice ≥ 3× the gap level: cutting above costs more static than voice
        idx = idx[idx * self.df >= 300]
        if len(idx) < 5:
            return None
        return int(np.clip(idx[int(len(idx) * 0.97)] * self.df, 2200, 5500))

    def speech_excess(self) -> np.ndarray | None:
        """dB the voice stands above the pauses at each analyzer bin (smoothed ~150 Hz), or None until ~5 s of each
        have been heard. Static is in both and cancels: what is left is where the voice actually lives."""
        if self.speech_spec is None or self.gap_spec is None or self.speech_n < 50 or self.gap_n < 50:
            return None
        k = max(1, int(150 / self.df))
        return np.convolve(self.speech_spec - self.gap_spec, np.ones(k) / k, mode="same")

    def _classify(self, flat: float, snr: float, rms_db: float, speech_frac: float | None = None) -> str:
        if rms_db < -75:
            return "silence"
        if speech_frac is not None and speech_frac > 0.4:
            return "speech"
        if flat > 0.45 and snr < 6:
            return "noise"
        m = np.array(self.mod_hist)
        if len(m) > 20:
            md = 20 * np.log10(m + EPS)
            var = float(np.std(md))
            if speech_frac is None and var > 7:
                return "speech"
            return "music" if snr > 8 and flat < 0.35 else "noisy"
        return "unknown"

    def _sqi(self, snr, flat, hum_db, hets, fade_db, rms_db) -> float:
        if rms_db < -80:
            return 0.0
        if self.heard:   # HEARD SQI: intelligibility of what comes out of the rack
            score = min(55.0, snr * 2.2)                                   # speech-vs-gap SNR
            mod = self.extra["mod_db"]
            if self.ref and self.ref.get("mod_db") is not None:           # NR / leveling can fake envelope modulation
                mod = min(mod, self.ref["mod_db"] + 3.0)
            score += 20 * float(np.clip((mod + 2) / 10, 0, 1))             # syllabic modulation (words stand out)
            score += 25
            score -= min(10.0, max(0.0, hum_db - 6) * 0.8)
            score -= min(12.0, sum(max(0.0, h["db"] - 12) * 0.5 for h in hets))
            score -= min(10.0, self.imp_rate * 0.8)
            return float(np.clip(score, 0, 100))
        score = min(60.0, snr * 2.2)                       # SNR up to ~27 dB -> 60 pts
        score += 20 * max(0.0, 1 - flat / 0.5)             # program-like spectrum
        score += 20
        score -= min(10.0, max(0.0, hum_db - 6) * 0.8)
        score -= min(12.0, sum(max(0.0, h["db"] - 12) * 0.5 for h in hets))
        score -= min(10.0, self.imp_rate * 0.8)
        score -= min(10.0, max(0.0, fade_db - 3) * 1.5)
        score -= min(15.0, self.clip_frac * 2000)
        return float(np.clip(score, 0, 100))

    def _trend(self) -> tuple[str, float]:
        h = self.sqi_hist
        if len(h) < 40:
            return "steady", 0.0
        now = np.mean([v for _, v in list(h)[-20:]])          # last 2 s
        prev = np.mean([v for t, v in h if self.t - 12 < t <= self.t - 8] or [now])
        d = float(now - prev)
        if d > 4:
            return "improving", d
        if d < -4:
            return "worsening", d
        return "steady", d
