"""SPEECH PATTERN phase 2: harmonic comb in noise reduction, pause suppression in the leveler."""
import numpy as np

SR, B = 48000, 960


def spectrum_db(y, f, n=8192):
    """Average power (dB) near frequency f over the clip."""
    from scipy import signal
    fr, P = signal.welch(y, SR, nperseg=n)
    i = int(round(f / (fr[1] - fr[0])))
    return 10 * np.log10(P[i - 1:i + 2].mean())


def run_nr(comb_db, f0=150.0, secs=6):
    from dxhq.audio.dsp import SpectralNR
    rng = np.random.default_rng(3)
    t = np.arange(SR * secs) / SR
    voice = sum(np.sin(2 * np.pi * k * f0 * t) / k for k in range(1, 15)) * 0.05
    x = voice + 0.02 * rng.standard_normal(len(t))
    nr = SpectralNR(SR)
    nr.enabled = True
    nr.set_params(comb_db=comb_db)
    out = []
    for i in range(0, len(x), B):
        nr.f0, nr.vconf, nr.music = f0, 1.0, 0.0
        out.append(nr.process(x[i:i + B]))
    return np.concatenate(out)[nr.latency + SR:]


def test_comb_cuts_between_the_harmonics_and_keeps_them():
    off, on = run_nr(0.0), run_nr(7.0)
    for k in (3, 5, 8):
        h, mid = 150.0 * k, 150.0 * (k + 0.5)
        assert spectrum_db(on, h) > spectrum_db(off, h) - 1.0               # harmonics kept (< 1 dB)
        assert spectrum_db(on, mid) < spectrum_db(off, mid) - 5.0           # static between them: ~comb_db down


def test_comb_is_off_without_a_voice_and_reduced_over_music():
    from dxhq.audio.dsp import SpectralNR
    nr = SpectralNR(SR)
    nr.set_params(comb_db=10.0)
    P = np.ones(nr.N // 2 + 1)
    nr.f0, nr.vconf = 0.0, 1.0
    assert nr._comb(P) == 1.0
    nr.f0, nr.music = 150.0, 1.0
    for _ in range(20):
        g = nr._comb(P)
    assert 20 * np.log10(np.min(g)) > -10 * 0.3 - 1.0                    # music: 30 % of the depth


def leveler_run(gap_ok, gap_db=8.0):
    """Tone bursts (300 ms on, 500 ms off) over steady hiss; the detector (ahead of the delayed audio) sees the bursts."""
    from dxhq.audio.dsp import SmartLeveler
    rng = np.random.default_rng(5)
    n = SR * 8
    t = np.arange(n) / SR
    on = (t % 0.8) < 0.3
    x = 0.1 * np.sin(2 * np.pi * 300 * t) * on + 0.01 * rng.standard_normal(n)
    lev = SmartLeveler(SR)
    lev.enabled = True
    lev.lookahead = int(0.2 * SR)
    lev.set_params(gap_db=gap_db, max_gain_db=0.0)
    lev.gap_ok = gap_ok
    out = []
    for i in range(0, n, B):
        talk = bool(on[i:i + B].any())
        lev.gate_prob = lev.vad_prob = 0.9 if talk else 0.0
        out.append(lev.process(x[i:i + B]))
    y = np.concatenate(out)[lev.lookahead:]
    return y, on[: len(y)], t[: len(y)]


def test_pauses_pushed_down_word_starts_untouched():
    y, on, t = leveler_run(True)
    y0, _, _ = leveler_run(False)
    keep = t > 2.0
    lvl = lambda v, m: 20 * np.log10(np.sqrt(np.mean(v[m] ** 2)))   # noqa: E731
    mid_pause = keep & ~on & ((t % 0.8) > 0.45) & ((t % 0.8) < 0.7)
    assert lvl(y, mid_pause) < lvl(y0, mid_pause) - 6.0
    starts = keep & on & ((t % 0.8) < 0.02)                         # first 20 ms of every burst
    assert lvl(y, starts) > lvl(y0, starts) - 1.0


def test_no_pause_suppression_on_music():
    y, on, t = leveler_run(False)
    y0, _, _ = leveler_run(False, gap_db=0.0)
    assert np.allclose(y, y0)
