import numpy as np

from dxhq.audio.analysis import Analyzer
from dxhq.audio.dsp import Chain, HetNotch, HumNotch, NoiseBlanker, SpectralNR
from dxhq.audio.sim import SimSource
from dxhq.audio.smart import SmartRack

SR = 48000
B = 960


def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(x**2)) + 1e-12)


def tone(f, n, a=0.3):
    return a * np.sin(2 * np.pi * f * np.arange(n) / SR)


def run_blocks(fn, x):
    return np.concatenate([fn(x[i:i + B]) for i in range(0, len(x), B)])


def test_hum_notch_removes_60hz():
    b = HumNotch(SR)
    x = tone(60, SR * 2) + tone(120, SR * 2, 0.15)
    y = run_blocks(b.process, x)
    assert rms_db(y[SR:]) < rms_db(x[SR:]) - 20


def test_het_notch_removes_whistle_keeps_rest():
    b = HetNotch(SR)
    b.set_params(freqs=[1470.0])
    x = tone(1470, SR * 2) + tone(700, SR * 2)
    y = run_blocks(b.process, x)
    # remaining energy ≈ the 700 Hz tone only
    assert abs(rms_db(y[SR:]) - rms_db(tone(700, SR))) < 1.0


def test_blanker_removes_impulses():
    rng = np.random.default_rng(0)
    x = 0.01 * rng.standard_normal(SR * 2)
    clicks = np.zeros_like(x)
    for p in range(5000, len(x), 9000):
        clicks[p:p + 20] = 0.8
    b = NoiseBlanker(SR)
    y = run_blocks(b.process, x + clicks)
    assert np.max(np.abs(y[SR // 2:])) < 0.2
    assert b.rate > 1


def test_nr_latency_and_passthrough_when_disabled():
    nr = SpectralNR(SR)
    x = tone(1000, SR)
    y = run_blocks(nr.process, x)
    L = nr.latency
    assert np.allclose(y[L + 2000:], x[2000:len(x) - L], atol=1e-6)


def test_nr_reduces_hiss():
    rng = np.random.default_rng(1)
    nr = SpectralNR(SR)
    nr.enabled = True
    x = 0.05 * rng.standard_normal(SR * 4)
    y = run_blocks(nr.process, x)
    assert rms_db(y[SR * 3:]) < rms_db(x[SR * 3:]) - 6


def test_raw_mode_bit_identical_with_gain_match_off():
    ch = Chain(SR, input_gain_db=0.0)
    ch.input.params["soft_clip"] = False
    ch.input.auto = False
    ch.gain_match = False
    ch.raw_mode = True
    ch.mix = 1.0
    for k in ("highpass", "nr", "agc"):
        ch.blocks[k].enabled = True
    x = tone(500, SR, 0.2)
    out = np.concatenate([ch.process(x[i:i + B])[0] for i in range(0, len(x), B)])
    L = ch.latency()      # NR + leveler lookahead + limiter lookahead
    assert np.array_equal(out[L:], x[: len(x) - L])


def _sim_metrics(seconds=4, **kw):
    s = SimSource(SR)
    s.set_params(**kw)
    a = Analyzer(SR)
    m = None
    for _ in range(int(seconds * SR / B)):
        r = a.feed(s.read(B).astype(np.float64))
        m = r or m
    return m, a


def test_detects_hum_and_whistle():
    m, _ = _sim_metrics(hum_db=-30, het_hz=1850, het_db=-26)
    assert m["hum_db"] > 10 and m["mains"] == 60
    assert m["hets"] and abs(m["hets"][0]["f"] - 1850) < 20


def test_smart_auto_tunes_notch_within_20hz():
    s = SimSource(SR)
    s.set_params(het_hz=2310, het_db=-24)
    ch = Chain(SR, 0.0)
    rack = SmartRack(ch)
    ch.blocks["het"].auto = True
    a = Analyzer(SR)
    import time as _t
    t0 = [0.0]
    real = _t.monotonic
    _t.monotonic = lambda: t0[0]   # simulated clock for hysteresis
    try:
        for _ in range(int(6 * SR / B)):
            t0[0] += B / SR
            _, raw, _ = ch.process(s.read(B))
            m = a.feed(raw)
            if m:
                rack.update(m)
    finally:
        _t.monotonic = real
    assert ch.blocks["het"].enabled
    assert any(abs(f - 2310) < 20 for f in ch.blocks["het"].params["freqs"])
    assert "het" in rack.suggest


def test_no_false_impulses_on_clean_speech():
    m, _ = _sim_metrics(seconds=5, hiss_db=-50)
    assert m["impulse_rate"] < 1.0


def test_detects_real_impulses():
    m, _ = _sim_metrics(seconds=5, impulses=8)
    assert m["impulse_rate"] > 3


def test_blanker_leaves_clean_speech_alone():
    s = SimSource(SR)
    b = NoiseBlanker(SR)
    x = np.concatenate([s.read(B) for _ in range(150)]).astype(np.float64)
    y = run_blocks(b.process, x)
    assert b.rate < 1.0
    assert np.allclose(y[SR:], x[SR:], atol=1e-9)


def test_program_bandwidth_edges():
    # simulator program audio is low-passed at 3.5 kHz over broadband hiss
    m, _ = _sim_metrics(seconds=6, hiss_db=-50)
    assert 100 <= m["bw_lo"] <= 400
    assert 2800 <= m["bw_hi"] <= 4500


def test_ui_spectra_and_filter_response():
    ch = Chain(SR, 0.0)
    ch.blocks["het"].enabled = True
    ch.blocks["het"].set_params(freqs=[1500.0])
    a = Analyzer(SR)
    s = SimSource(SR)
    s.set_params(het_hz=1500, het_db=-25)
    for _ in range(150):
        out, raw, _ = ch.process(s.read(B))
        a.push_out(out)
        a.feed(raw)
    f = a.ui_freqs()
    resp = ch.response_db(f)
    i = int(np.argmin(abs(f - 1500)))
    assert len(a.spectrum_for_ui()) == len(a.out_spectrum_for_ui()) == len(a.floor_for_ui()) == len(f)
    assert resp[i] < -6 and abs(resp[int(np.argmin(abs(f - 700)))]) < 1     # notch only at the whistle
    assert a.spectrum_for_ui()[i] - a.out_spectrum_for_ui()[i] > 20        # whistle removed in output


def test_sqi_better_for_clean_signal():
    clean, _ = _sim_metrics(hiss_db=-60)
    noisy, _ = _sim_metrics(hiss_db=-22, hum_db=-30, impulses=5)
    assert clean["sqi"] > noisy["sqi"] + 15


def test_retuning_from_another_thread_never_breaks_the_audio_thread():
    """Regression: the hunter / guide / API change hum harmonics (section count) while the DSP thread filters.
    SosFilter used to swap sos and zi in two steps -> "Invalid zi shape" in sosfilt, every block after, audio dead."""
    import copy
    import threading

    ch = Chain(48000)
    hum = ch.blocks["hum"]
    stop = threading.Event()
    errors = []

    def retune():
        i = 0
        while not stop.is_set():
            ch.set_protect([600.0] if i % 2 else [])        # 12 <-> 11 notch sections
            hum.set_params(harmonics=6 + i % 9)
            i += 1

    t = threading.Thread(target=retune, daemon=True)
    t.start()
    x = np.random.default_rng(0).normal(0, 0.1, 960)
    try:
        for _ in range(3000):
            try:
                y = hum.process(x)
                assert np.all(np.isfinite(y))
                copy.deepcopy(hum.f)                           # hunter / SELF-TUNE snapshot the live chain
            except Exception as e:  # noqa: BLE001
                errors.append(e)
                break
    finally:
        stop.set()
        t.join(2)
    assert not errors, errors
    c = copy.deepcopy(hum.f)
    assert c.zi.shape == (c.sos.shape[0], 2) and c.zi is not hum.f.zi


def test_voice_top_edge_ignores_static_that_is_there_between_words_too():
    """High-end static (3-5 kHz) on a radio whose audio rolls off above ~5 kHz used to count as 'program', so the
    band-pass stayed wide open. Speech-vs-gap contrast finds the top of the voice (~2.6 kHz here) instead."""
    from scipy import signal as sg
    rng = np.random.default_rng(11)
    secs = 30
    n = secs * SR
    voice = sg.sosfilt(sg.butter(6, [250, 2600], "bandpass", fs=SR, output="sos"), rng.normal(0, 1, n))
    words = (np.floor(np.arange(n) / SR / 0.6) % 2 == 0)            # 0.6 s on / 0.6 s off "words"
    voice *= words * 0.15
    # static that comes and goes in bursts (minimum-statistics floors sit under it), in words and gaps alike
    burst = np.repeat(rng.random(n // 4800 + 1) < 0.5, 4800)[:n] * 1.0
    burst = sg.sosfilt(sg.butter(1, 20, fs=SR, output="sos"), burst)
    static = sg.sosfilt(sg.butter(4, [2800, 5000], "bandpass", fs=SR, output="sos"), rng.normal(0, 1, n)) * 0.08 * burst
    crack = (rng.random(n) < 3e-4) * rng.normal(0, 0.5, n)
    crack = sg.sosfilt(sg.butter(2, [2500, 5000], "bandpass", fs=SR, output="sos"), crack)
    rolloff = sg.butter(8, 5200, fs=SR, output="sos")                # the radio's own audio bandwidth
    x = sg.sosfilt(rolloff, voice + static + crack + rng.normal(0, 0.002, n))
    a = Analyzer(SR)
    m = None
    for i in range(0, n, B):
        a.vad_prob = 0.9 if words[i] else 0.05
        m = a.feed(x[i:i + B]) or m
    assert m["bw_hi"] <= 3400, m["bw_hi"]          # was ~5000 (the top of the static)
