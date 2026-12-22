"""SPEECH PATTERN: hear a voice the way a listener does, by its pitch.

A voice in static is recognised long before it is understood: voiced sounds are a comb of harmonics at multiples
of one pitch (F0), that pitch glides smoothly within a speaker's range (~85-255 Hz), and the voiced stretches come
and go at syllable rate (3-6 / s) with phrase pauses between. Static has none of that structure, a whistle or
carrier is one steady line, and music holds steady notes. The speech detector (Silero) is trained on fairly clean
speech and goes quiet in heavy static; harmonic structure survives much deeper because the voice's energy is
concentrated in a few narrow lines while the noise is spread across every bin.

Per 20 ms hop at 16 kHz (one FFT of 64 ms, 15.6 Hz bins):
1. whiten across frequency: log power minus its own smoothed version (~330 Hz wide), so the noise slope, the
   receiver's response and the formant envelope flatten out and only harmonic fine structure is left. (Whitening
   against a slow time average was tried first: it also erases a voice's low harmonics, which barely move.)
2. steady lines (whistles, carriers, the time-station tones) are masked: a bin that has stood ≥ 6 dB above its
   neighbours ≥ 85 % of the last ~2 s is not a voice (a voice's harmonics move and stop);
3. harmonic salience for F0 70-400 Hz (1/24 octave): weighted mean level at the harmonics k·F0 (up to 3.5 kHz)
   minus the level halfway between them (both peak-picked ±1 bin, so pure noise reads 0). Octave errors cancel:
   F0/2 lands on the empty bins between the true harmonics, 2·F0 has true harmonics where its gaps should be;
4. static crackle is not a voice: clicks are zeroed first (declick), and two checks subtract from each candidate:
   a smooth cosine ripple (two clicks Δt apart make one; it is still half-high at the quarter-spacing points where
   a voice's narrow harmonics leave a valley) and a comb running flat up into 2.5-4.5 kHz (voice harmonics are weak
   and smeared up there);
5. normalised per candidate by its spread on pure receiver hiss (`_calibration`, measured once, cached in
   data/cache), then integrated along the best smoothly gliding pitch path (`_track`: ±6 % per hop, leak 0.85,
   ~120 ms memory). A voice's harmonics line up hop after hop and compound; noise peaks don't. Voiced = track score
   above its 1 % false-alarm level on noise AND this hop's own harmonics still there (ends promptly at a pause).

Validated (scratchpad voc_val.py) on 38 of the user's SW recordings, as recorded and with +0 / +6 / +12 dB of added
static: complementary to Silero, which goes quiet on several stations the pattern reads as speech (China Radio
1.00 vs 0.02, WRMI, WWV's voice announcements); Silero holds on better under the heaviest added static on others,
so the engine uses the higher of the two. Hiss / crackle false voicing 1-3 % of hops; WWV tones are not speech.

Over the last seconds (`pattern()`): voiced share, syllable rate (voiced onsets / s), pause structure, pitch range
and contour smoothness -> `speech` (0..1, speech-like voicing) and `music` (0..1, steady notes).
"""
from __future__ import annotations

from collections import deque

import numpy as np
from scipy.ndimage import maximum_filter1d

SR, N, HOP = 16000, 1024, 320
F0_MIN, F0_MAX, STEPS_PER_OCT = 70.0, 400.0, 24
H_MAX_HZ = 2000.0            # voiced energy lives in the low harmonics; above ~2 kHz they're buried / smeared
H_WEIGHT_EXP = 0.5           # harmonic k weighted k**-exp
WHITEN_MEDIAN = False
HI_BAND = (2500.0, 4500.0)
CRACKLE_PENALTY = 1.0        # how hard the click-comb checks (broad ripple, comb up to 4.5 kHz) count against a hop
NOW_MIN = 1.0                # this hop's own salience on the track must still be ≥ this (no voicing lingering into gaps)
HOLD_LAG = 10                # music test: fine structure still the same 10 hops (200 ms) later = held notes
LAM, STEP = 0.85, 2          # track integration: leak per hop (~6 hops ≈ 120 ms memory), max pitch move per hop
FA_PCT = 99.0                # voiced threshold = this percentile of the best track score on pure noise (1 % FA / hop)
SMOOTH_BINS = 21             # frequency smoothing for the whitening (~330 Hz)
LINE_DB, LINE_PERSIST, LINE_TC_HOPS = 6.0, 0.9, 150   # a line standing out ≥ 90 % of ~3 s = whistle / carrier


_CAL: dict | None = None
CLICK_SIGMA = 6.0


def declick(frame: np.ndarray) -> np.ndarray:
    """Static crackle would fake a voice: two clicks Δt apart inside one frame make a spectral ripple at 1/Δt, i.e.
    a perfect harmonic comb. Samples beyond CLICK_SIGMA × the frame's robust spread (MAD), ±4 samples, are zeroed
    (a voice's own peaks stay below that: a loud voice raises the spread with it)."""
    s = 1.4826 * float(np.median(np.abs(frame))) + 1e-12
    m = np.abs(frame) > CLICK_SIGMA * s
    if not m.any():
        return frame
    m = np.convolve(m.astype(float), np.ones(9), mode="same") > 0
    out = frame.copy()
    out[m] = 0.0
    return out


def _track(prev: np.ndarray, sal: np.ndarray) -> np.ndarray:
    """Best smooth pitch path ending at each candidate: this hop's salience plus the leaked best score within
    ±STEP grid steps on the previous hop. A voice's harmonics line up hop after hop and the score compounds;
    noise peaks jump around and don't."""
    return sal + LAM * maximum_filter1d(prev, 2 * STEP + 1, mode="nearest")


def _cal_key() -> str:
    import hashlib
    k = repr((SR, N, HOP, F0_MIN, F0_MAX, STEPS_PER_OCT, H_MAX_HZ, H_WEIGHT_EXP, WHITEN_MEDIAN, HI_BAND, CRACKLE_PENALTY,
              LAM, STEP, FA_PCT, SMOOTH_BINS, LINE_DB, LINE_PERSIST, LINE_TC_HOPS, CLICK_SIGMA, 2))
    return hashlib.sha1(k.encode()).hexdigest()[:12]


def _compute_calibration(vc: "Voicing") -> dict:
    from scipy import signal
    r = np.random.default_rng(12345)
    x = signal.sosfilt(signal.butter(4, [100, 5000], "bandpass", fs=SR, output="sos"), r.normal(0, 1, SR * 30))
    cal = Voicing.__new__(Voicing)
    cal.__dict__.update(vc.__dict__)               # same index tables; fresh state below
    cal.persist = np.zeros(N // 2 + 1)
    rows = []
    for i in range(0, len(x) - N + 1, HOP):
        P = np.abs(np.fft.rfft(declick(x[i:i + N]) * cal.win)) ** 2 + 1e-14
        rows.append(cal._salience(cal.whiten(10 * np.log10(P))))
    a = np.array(rows[50:])
    mu, sd = a.mean(axis=0), a.std(axis=0) + 1e-6
    D, prev = [], np.zeros(a.shape[1])
    for row in (a - mu) / sd:
        prev = _track(prev, row)
        D.append(prev)
    D = np.array(D[50:])
    dmu, dsd = D.mean(axis=0), D.std(axis=0) + 1e-6
    thr = float(np.percentile(((D - dmu) / dsd).max(axis=1), FA_PCT))
    return {"mu": mu, "sd": sd, "dmu": dmu, "dsd": dsd, "thr": np.array(thr)}


def _calibration(vc: "Voicing", wait: bool = True) -> dict | None:
    """Per-candidate mean / spread of the salience and of the track score on pure receiver hiss (band-limited
    100-5000 Hz noise, fixed seed, 30 s), and the voiced threshold (FA_PCT of the best track z on that noise).
    Neighbouring bins are correlated (window, peak-picking), so it is measured, not assumed. It takes ~3 s, so it
    is cached in data/cache (keyed by every setting that changes it); the live engine computes it in the background
    (`wait=False` returns None until it's ready), offline analysis / tests wait for it."""
    global _CAL
    if _CAL is not None:
        return _CAL
    path = None
    try:
        from ..config import CACHE
        path = CACHE / f"voicing_cal_{_cal_key()}.npz"
        if path.exists():
            with np.load(path) as z:
                _CAL = {k: z[k] for k in z.files}
                _CAL["thr"] = float(_CAL["thr"])
            return _CAL
    except Exception:  # noqa: BLE001 - no cache dir / damaged file: compute it
        path = None
    if not wait:
        _start_bg(vc, path)
        return None
    cal = _compute_calibration(vc)
    _save(cal, path)
    cal["thr"] = float(cal["thr"])
    _CAL = cal
    return _CAL


_bg = {"started": False}


def _save(cal: dict, path) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(path, **cal)
    except Exception:  # noqa: BLE001
        pass


def _start_bg(vc: "Voicing", path) -> None:
    if _bg["started"]:
        return
    _bg["started"] = True
    import threading

    def run():
        global _CAL
        cal = _compute_calibration(vc)
        _save(cal, path)
        cal["thr"] = float(cal["thr"])
        _CAL = cal
    threading.Thread(target=run, daemon=True, name="voicing-cal").start()


def _grid() -> np.ndarray:
    n = int(np.floor(STEPS_PER_OCT * np.log2(F0_MAX / F0_MIN))) + 1
    return F0_MIN * 2 ** (np.arange(n) / STEPS_PER_OCT)


class Voicing:
    def __init__(self, wait_cal: bool = True) -> None:
        self.wait_cal = wait_cal
        self.f0s = _grid()
        self.win = np.hanning(N)
        self.df = SR / N
        nb = N // 2 + 1
        kmax = int(H_MAX_HZ // F0_MIN)
        # harmonic / in-between bin indices per candidate (padded with a dummy bin + zero weight)
        H = np.zeros((len(self.f0s), kmax), int)
        B = np.zeros((len(self.f0s), kmax), int)
        Wt = np.zeros((len(self.f0s), kmax))
        lo_bin = int(100 / self.df)
        for i, f0 in enumerate(self.f0s):
            for k in range(1, kmax + 1):
                fh, fb = k * f0, (k + 0.5) * f0
                if fb > H_MAX_HZ:
                    break
                hb = int(round(fh / self.df))
                if hb < lo_bin:
                    continue
                H[i, k - 1], B[i, k - 1] = hb, int(round(fb / self.df))
                Wt[i, k - 1] = k ** -H_WEIGHT_EXP
        Wt /= Wt.sum(axis=1, keepdims=True) + 1e-12
        self.H, self.B, self.Wt = H, B, Wt
        # quarter-spacing points beside each harmonic: a voice's harmonics are narrow (valley there), the smooth
        # cosine ripple two clicks make is still half-high there
        self.Q1 = np.where(Wt > 0, np.round((np.arange(1, kmax + 1) - 0.25)[None, :] * self.f0s[:, None] / self.df), 0).astype(int)
        self.Q2 = np.where(Wt > 0, np.round((np.arange(1, kmax + 1) + 0.25)[None, :] * self.f0s[:, None] / self.df), 0).astype(int)
        # the same comb in 2.5-4.5 kHz: AM voice harmonics are weak / smeared up there, a click-pair comb is not
        km = int(HI_BAND[1] // F0_MIN) + 1
        Hh, Bh, Wh = (np.zeros((len(self.f0s), km), int), np.zeros((len(self.f0s), km), int), np.zeros((len(self.f0s), km)))
        for i, f0 in enumerate(self.f0s):
            for k in range(1, km + 1):
                fh, fb = k * f0, (k + 0.5) * f0
                if fb > HI_BAND[1]:
                    break
                if fh >= HI_BAND[0]:
                    Hh[i, k - 1], Bh[i, k - 1], Wh[i, k - 1] = round(fh / self.df), round(fb / self.df), 1.0
        Wh /= Wh.sum(axis=1, keepdims=True) + 1e-12
        self.Hh, self.Bh, self.Wh = Hh, Bh, Wh
        self.kern = np.ones(SMOOTH_BINS) / SMOOTH_BINS
        self.persist = np.zeros(nb)              # share of recent hops each bin stood out (steady-line mask)
        self.buf = np.zeros(N)
        self.pending = np.zeros(0)
        self.D = np.zeros(len(self.f0s))       # track scores
        self.run = 0
        self.conf = 0.0
        self.hist: deque = deque(maxlen=int(10 * SR / HOP))   # (f0 or 0, z, voiced) per hop, last 10 s
        self.holds: deque = deque(maxlen=int(10 * SR / HOP))  # spectral hold per hop (NaN while unknown)
        self.probs: deque = deque(maxlen=int(10 * SR / HOP))  # voicing probability per hop
        self.wring: deque = deque(maxlen=HOLD_LAG + 1)
        self.hold_sl = slice(int(100 / self.df), int(3000 / self.df))
        self.prob = 0.0
        self.f0 = 0.0
        self.z = 0.0
        self.hops = 0

    # ------------------------------------------------------------------ per hop
    def _salience(self, W: np.ndarray) -> np.ndarray:
        # peak-pick ±1 bin at the harmonics AND between them (same statistic both sides: zero mean on noise)
        Wp = np.maximum(W, np.maximum(np.roll(W, 1), np.roll(W, -1)))
        sal = ((Wp[self.H] - Wp[self.B]) * self.Wt).sum(axis=1)
        broad = ((0.5 * (W[self.Q1] + W[self.Q2]) - W[self.B]) * self.Wt).sum(axis=1)   # ripple, not harmonics
        high = ((Wp[self.Hh] - Wp[self.Bh]) * self.Wh).sum(axis=1)                        # flat-to-the-top comb
        return sal - CRACKLE_PENALTY * (np.maximum(0.0, broad) + np.maximum(0.0, high))

    def whiten(self, L: np.ndarray) -> np.ndarray:
        pad = SMOOTH_BINS // 2
        if WHITEN_MEDIAN:
            from scipy.ndimage import median_filter
            sm = median_filter(L, size=SMOOTH_BINS, mode="nearest")
        else:
            sm = np.convolve(np.pad(L, pad, mode="edge"), self.kern, mode="valid")
        W = np.clip(L - sm, -6.0, 12.0)
        up = W > LINE_DB
        self.persist += (up - self.persist) / LINE_TC_HOPS        # ~3 s: a voice's harmonic never stays that long
        line = self.persist > LINE_PERSIST
        if line.any():
            line = line | np.roll(line, 1) | np.roll(line, -1)
            W = np.where(line, 0.0, W)
        return W

    def hop(self, frame: np.ndarray) -> float:
        """One 64 ms frame (the last N samples); returns the voicing probability for this hop."""
        frame = declick(frame)
        P = np.abs(np.fft.rfft(frame * self.win)) ** 2 + 1e-14
        W = self.whiten(10 * np.log10(P))
        self.hops += 1
        # MUSIC: held notes keep the same harmonic fine structure for hundreds of ms (several at once, even when the
        # tracker hops between them); a voice glides / stops within ~100 ms and noise never repeats
        w = W[self.hold_sl] - W[self.hold_sl].mean()
        self.wring.append(w)
        if len(self.wring) > HOLD_LAG:
            a0 = self.wring[0]
            self.holds.append(float((w @ a0) / (np.sqrt((w @ w) * (a0 @ a0)) + 1e-9)))
        else:
            self.holds.append(float("nan"))
        c = _calibration(self, wait=self.wait_cal)
        if c is None:                                   # live engine, calibration still being computed (~3 s)
            self.prob, self.f0, self.z = 0.0, 0.0, 0.0
            self.hist.append((0.0, 0.0, False))
            self.probs.append(0.0)
            return 0.0
        sal = (self._salience(W) - c["mu"]) / c["sd"]
        self.D = _track(self.D, sal)
        dz = (self.D - c["dmu"]) / c["dsd"]
        j = int(np.argmax(dz))
        z = float(dz[j])
        voiced = z >= c["thr"] and float(sal[max(0, j - STEP):j + STEP + 1].max()) >= NOW_MIN
        self.run = self.run + 1 if voiced else 0
        self.conf = 0.8 * self.conf + 0.2 * (1.0 if voiced else 0.0)
        self.z, self.f0 = z, float(self.f0s[j]) if voiced else 0.0
        # unvoiced = 0: anything above noise reduction's 0.25 "pause" line would stop it learning the static
        self.prob = float(np.clip((z - c["thr"]) / 3.0 + 0.5, 0.0, 1.0)) if voiced else 0.0
        self.hist.append((self.f0, z, voiced))
        self.probs.append(self.prob)
        return self.prob

    def feed16(self, x16: np.ndarray) -> float:
        """Stream 16 kHz audio (any block size); returns the latest voicing probability."""
        self.pending = np.concatenate([self.pending, np.asarray(x16, float)])
        while len(self.pending) >= HOP:
            self.buf = np.concatenate([self.buf[HOP:], self.pending[:HOP]])
            self.pending = self.pending[HOP:]
            self.hop(self.buf)
        return self.prob

    # ------------------------------------------------------------------ phrase-level pattern
    def pattern(self, seconds: float = 6.0) -> dict:
        n = int(seconds * SR / HOP)
        h = list(self.hist)[-n:]
        if len(h) < n // 2:
            return {"speech": 0.0, "music": 0.0, "voiced": 0.0, "f0": None, "syl_rate": 0.0, "seconds": len(h) * HOP / SR}
        f0 = np.array([a for a, _, _ in h])
        v = np.array([c for _, _, c in h], bool)
        hl = np.array(list(self.holds)[-len(h):])
        both = v.copy()
        both[HOLD_LAG:] &= v[:-HOLD_LAG]
        both[:HOLD_LAG] = False
        hv = hl[both & np.isfinite(hl)]
        hold = float(np.median(hv)) if len(hv) >= 20 else None
        secs = len(h) * HOP / SR
        voiced = float(v.mean())
        on = np.flatnonzero(v[1:] & ~v[:-1])
        # voiced segments and the pitch movement inside them
        segs, start = [], None
        for i, x in enumerate(np.append(v, False)):
            if x and start is None:
                start = i
            elif not x and start is not None:
                segs.append((start, i))
                start = None
        lens = np.array([(b - a) * HOP / SR for a, b in segs]) if segs else np.zeros(0)
        glide, steady = [], []
        for a, b in segs:
            if b - a >= 4:
                c = 12 * np.log2(f0[a:b] / np.median(f0[a:b]))      # semitones
                d = np.abs(np.diff(c))
                glide.append(float(np.std(c)))
                steady.append(float(np.mean(d < 0.15)))
        syl = len(on) / secs
        med = float(np.median(f0[v])) if v.any() else None
        rng = float(np.percentile(f0[v], 90) / np.percentile(f0[v], 10)) if v.sum() > 10 else 1.0
        g = float(np.median(glide)) if glide else 0.0
        st = float(np.median(steady)) if steady else 0.0
        seg_len = float(np.median(lens)) if len(lens) else 0.0

        def bump(x, lo, hi, soft):           # 1 inside [lo, hi], falling off outside over `soft`
            return float(np.clip(1 - max(lo - x, x - hi, 0) / soft, 0, 1))
        speech = (bump(voiced, 0.15, 0.92, 0.1) * bump(syl, 1.5, 7.0, 1.5) * bump(seg_len, 0.06, 0.6, 0.4)
                  * bump(g, 0.5, 4.0, 0.3) * bump(st, 0.0, 0.5, 0.3)          # speech glides; notes hold
                  * (1.0 if med is None else bump(med, 75, 320, 40)))
        music = bump(voiced, 0.3, 1.0, 0.2) * bump(st, 0.6, 1.0, 0.25) * bump(seg_len, 0.15, 10.0, 0.1)
        # held fine structure (user's WTWW 5920 music 0.14-0.30 per 6 s, talk stations 0.11-0.17, hiss 0.08) and a
        # pitch span wider than one talker (melody / chords: 2.7-4.4x; a speaker 1.3-2x, two speakers ~2.2x)
        m_hold = float(np.clip((hold - 0.15) / 0.07, 0, 1)) if hold is not None else 0.0
        m_rng = float(np.clip((rng - 2.3) / 1.0, 0, 1))
        music = max(music, bump(voiced, 0.3, 1.0, 0.2) * max(m_hold, 0.8 * m_rng))
        speech *= (1 - m_hold) * (1 - 0.7 * m_rng)
        return {"speech": round(speech, 3), "music": round(music, 3), "voiced": round(voiced, 3),
                "hold": None if hold is None else round(hold, 3),
                "f0": None if med is None else round(med, 1), "f0_range": round(rng, 2), "syl_rate": round(syl, 2),
                "seg_s": round(seg_len, 3), "glide_st": round(g, 2), "steady": round(st, 2), "seconds": round(secs, 1)}


def analyse16(v16: np.ndarray) -> tuple[Voicing, np.ndarray]:
    """Run a fresh tracker over a whole 16 kHz clip; returns it and the per-hop z values."""
    vc = Voicing()
    zs = []
    for i in range(0, len(v16) - N + 1, HOP):
        vc.hop(v16[i:i + N])
        zs.append(vc.z)
    return vc, np.array(zs)


def recent_track(vc: Voicing, seconds: float) -> np.ndarray:
    """The live tracker's pitch per hop over the last `seconds` (0 = unvoiced), oldest first."""
    n = int(seconds * SR / HOP)
    return np.array([f for f, _, _ in list(vc.hist)[-n:]], float)


def recent_blocks(vc: Voicing, n: int) -> list[tuple[float, float]]:
    """(pitch, voicing probability) for the last `n` hops = the last `n` audio blocks (one 20 ms hop per 48 kHz
    block of 960), oldest first, padded with (0, 0): replayed into a rack copy so its HARMONIC COMB follows the
    voice exactly as it did live."""
    f = [a for a, _, _ in list(vc.hist)[-n:]]
    p = list(vc.probs)[-len(f):] if f else []
    out = list(zip(f, p))
    return [(0.0, 0.0)] * (n - len(out)) + out


def harmonic_contrast(y: np.ndarray, sr: int, track: np.ndarray, end_offset_s: float = 0.0) -> float | None:
    """How far the voice's harmonics stand above the bins halfway between them in `y` (dB, mean over voiced hops),
    at the pitch track measured on the RAW input (`track`, one value per 20 ms hop, its last hop = the end of the
    input). Racks are judged by it: noise pushed down between the harmonics raises it, a rack that eats the voice
    lowers it, and since the pitch comes from the raw input a filter can't fake a voice that isn't there.
    `end_offset_s`: how much earlier than the input's end `y` ends (a rack's output trimmed by its latency)."""
    if track is None or len(track) == 0 or not np.any(track > 0):
        return None
    from scipy import signal
    y16 = signal.resample_poly(np.asarray(y, float), 1, sr // SR) if sr != SR else np.asarray(y, float)
    win = np.hanning(N)
    df = SR / N
    off = int(round(end_offset_s * SR / HOP))
    vals = []
    for i, f0 in enumerate(track[::-1]):
        if f0 <= 0 or i < off:
            continue
        end = len(y16) - (i - off) * HOP
        if end - N < 0:
            break
        P = np.abs(np.fft.rfft(y16[end - N:end] * win)) ** 2 + 1e-14
        Pp = np.maximum(P, np.maximum(np.roll(P, 1), np.roll(P, -1)))
        k = np.arange(1, int(H_MAX_HZ // f0) + 1)
        k = k[k * f0 >= 100]
        if len(k) < 3:
            continue
        h = np.round(k * f0 / df).astype(int)
        b = np.round((k + 0.5) * f0 / df).astype(int)
        vals.append(float(10 * np.log10(Pp[h].sum() / Pp[b].sum())))   # power ratio: the strong harmonics lead
    return round(float(np.mean(vals)), 2) if len(vals) >= 10 else None
