"""Adaptive audio (SMART EAR): hum/buzz, tone clean, crash repair, leveler, line detector, tuner, learner, VAD."""
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np

from dxhq.audio.analysis import Analyzer, LineDetector
from dxhq.audio.dsp import Chain, CrashRepair, HumBuzz, SmartLeveler, SoftLimiter, ToneClean
from dxhq.audio.sim import SimSource

SR, B = 48000, 960


def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(x**2)) + 1e-12)


def tone(f, n, a=0.1):
    return a * np.sin(2 * np.pi * f * np.arange(n) / SR)


def run(fn, x):
    return np.concatenate([fn(x[i:i + B]) for i in range(0, len(x), B)])


def buzz(n, f0=60.02, k_max=25, a=0.02):
    t = np.arange(n) / SR
    return sum(a / np.sqrt(k) * np.sin(2 * np.pi * f0 * k * t + k) for k in range(1, k_max + 1))


def test_hum_buzz_removes_harmonics_keeps_voice_tone():
    b = HumBuzz(SR)
    b.set_params(mains=60.02, use=list(range(1, 26)))
    n = SR * 3
    voice = tone(1030, n, 0.1)                 # between harmonics 17 (1020) and 18 (1080)
    y_b = run(b.process, buzz(n))
    b2 = HumBuzz(SR)
    b2.set_params(mains=60.02, use=list(range(1, 26)))
    y_v = run(b2.process, voice)
    assert rms_db(y_b[SR:]) < rms_db(buzz(n)[SR:]) - 15
    assert abs(rms_db(y_v[SR:]) - rms_db(voice[SR:])) < 1.0


def test_tone_clean_notches_usb_whine():
    b = ToneClean(SR)
    b.set_params(freqs=[1017.0], widths=[6.0])
    n = SR * 2
    y = run(b.process, tone(1017, n) + tone(700, n) + 0.05)        # + DC offset
    assert abs(rms_db(y[SR:]) - rms_db(tone(700, SR))) < 1.0
    assert abs(np.mean(y[SR:])) < 1e-3


def smooth_speech(n, seed=2):
    """Speech-like test signal with smooth syllable envelopes (the simulator's gated syllables contain real steps)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n) / SR
    f0 = 140 + 30 * np.sin(2 * np.pi * 0.7 * t)
    ph = 2 * np.pi * np.cumsum(f0) / SR
    voiced = sum(np.sin(k * ph) / k for k in range(1, 20))
    env = np.clip(np.sin(2 * np.pi * 4 * t + rng.uniform(0, 6)), 0, None) ** 2
    from scipy import signal as sg
    sib = sg.sosfilt(sg.butter(4, [3500, 6000], "bandpass", fs=SR, output="sos"), rng.standard_normal(n))
    sib_env = np.clip(np.sin(2 * np.pi * 1.3 * t), 0.6, None) - 0.6
    return 0.15 * env * voiced + 0.08 * sib_env * sib + 10 ** (-45 / 20) * rng.standard_normal(n)


def test_crash_repair_no_false_hits_on_speech_and_fixes_clicks():
    x = smooth_speech(SR * 6)
    b = CrashRepair(SR)
    y0 = run(b.process, x)
    assert b.rate < 1.0
    assert rms_db(y0[SR:] - x[SR:]) < rms_db(x[SR:]) - 25        # speech essentially untouched
    clicks = np.zeros_like(x)
    pos = list(range(SR + 3000, len(x) - 2000, 4800))
    for p in pos:
        clicks[p:p + 12] = 0.7
    b2 = CrashRepair(SR)
    y = run(b2.process, x + clicks)
    fixed = sum(np.max(np.abs(y[p:p + 12])) < 0.35 for p in pos)
    assert fixed / len(pos) >= 0.9


def test_leveler_does_not_raise_gain_in_gaps():
    lev = SmartLeveler(SR)
    lev.lookahead = 0
    rng = np.random.default_rng(3)
    lev.vad_prob = 0.0                         # gap: only noise
    run(lev.process, 0.003 * rng.standard_normal(SR * 3))
    assert lev.g <= 1.0 + 1e-9
    lev.vad_prob = 0.9                         # speech: allowed to ride up
    run(lev.process, 0.01 * np.sin(2 * np.pi * 300 * np.arange(SR * 3) / SR))
    assert lev.g > 1.5


def test_limiter_keeps_peaks_under_ceiling():
    lim = SoftLimiter(SR)
    x = tone(500, SR, 1.4)
    y = run(lim.process, x)
    assert np.max(np.abs(y[2000:])) <= 10 ** (-1 / 20) + 0.01


def test_line_detector_finds_buzz_and_usb_tone():
    d = LineDetector(SR)
    rng = np.random.default_rng(5)
    n = SR * 12
    x = buzz(n, 60.03, 12, 0.01) + tone(1017, n, 0.004) + 0.003 * rng.standard_normal(n)
    for i in range(0, n, B):
        d.feed(x[i:i + B])
        if (i // B) % 100 == 99:
            d.update()
    r = d.update()
    assert abs(r["mains_f"] - 60.03) < 0.05
    ks = [k for k, _ in r["harm"]]
    assert {2, 6, 8, 10}.issubset(set(ks))
    assert any(abs(l["f"] - 1017) < 3 for l in r["lines"])


def test_disabled_chain_is_delayed_passthrough():
    ch = Chain(SR, 0.0)
    ch.input.auto = False
    ch.input.params["soft_clip"] = False
    for b in ch.blocks.values():
        b.enabled = False
        b.auto = False
    x = tone(440, SR, 0.3)
    y = np.concatenate([ch.process(x[i:i + B])[2] for i in range(0, len(x), B)])
    L = ch.latency()
    assert np.allclose(y[L + 2000:], x[2000:len(x) - L], atol=1e-6)


def test_chain_cpu_budget():
    ch = Chain(SR)
    for k in ("tones", "hum", "blanker", "nr", "fadeeq", "agc", "comp", "eq"):
        ch.blocks[k].enabled = True
    ch.blocks["tones"].set_params(freqs=[1017.0])
    s = SimSource(SR)
    blocks = [s.read(B) for _ in range(100)]
    ch.vad_prob = 0.8
    t0 = time.perf_counter()
    for xb in blocks:
        ch.process(xb)
    ms = (time.perf_counter() - t0) / len(blocks) * 1000
    print(f"chain: {ms:.2f} ms per 20 ms block")
    assert ms < 12


def test_tuner_step_runs_and_respects_bounds():
    from dxhq.audio.smart import SmartRack
    from dxhq.audio.tuner import KNOBS, Tuner
    ch = Chain(SR)
    for k in ("nr", "bandpass", "agc"):
        ch.blocks[k].enabled = True
    events = []
    eng = SimpleNamespace(sr=SR, BLOCK=B, chain=ch, running=True, analyzer=SimpleNamespace(metrics={"kind": "speech"}),
                          smart=SimpleNamespace(event=events.append))
    _ = SmartRack
    t = Tuner(eng)
    s = SimSource(SR)
    s.set_params(hiss_db=-30)
    for i in range(t.ring.maxlen):
        t.push(s.read(B).astype(np.float64), 0.9 if (i // 40) % 2 else 0.05)
    for _ in range(3):
        r = t.step()
        assert r is not None and not r.get("error")
    for blk, prm, _st, lo, hi, _m in KNOBS:
        if blk in ch.blocks and prm in ch.blocks[blk].params:
            assert lo - 1e-6 <= ch.blocks[blk].params[prm] <= hi + 1e-6 or not ch.blocks[blk].enabled


def test_learner_kernel_prediction_and_knob_bandit():
    from dxhq.advisor.learn import Learner
    from dxhq.db import TuneSample
    L = Learner()
    now = datetime.now(timezone.utc)
    rows = []
    for i in range(12):   # 49m at night: NR strength ~1.3 keeps winning
        rows.append(TuneSample(ts=now, source="tuner", band="49m", solar_hour=22.0, snr_db=6, param="nr.strength",
                               value=1.3 + 0.02 * (i % 3), delta=1.5))
    rows.append(TuneSample(ts=now, source="tuner", band="49m", solar_hour=10.0, snr_db=6, param="nr.strength", value=0.5, delta=1.5))
    for d in (5, 6, 4):
        rows.append(TuneSample(ts=now, source="knob", band="49m", solar_hour=23.0, param="knob.treble", value=-1, delta=d))
    L._cache = {"t": time.time() + 1e6, "rows": rows}
    p = L.predict_params({"band": "49m", "solar_hour": 22.5, "snr_db": 6})
    assert abs(p["nr.strength"]["value"] - 1.32) < 0.1
    from dxhq import radio_templates as rt
    prof = rt.apply_template("portable_rf_tone")
    adv = L.knob_advice({"rf_gain": 10, "bass": 5, "treble": 5}, {"band": "49m", "solar_hour": 22.5}, prof)
    assert adv and adv["knob"] == "treble" and adv["dir"] == -1 and adv["kind"] == "learned"
    # a radio without a treble knob never gets treble advice, even with that history
    basic = rt.apply_template("portable_basic")
    adv2 = L.knob_advice({"volume": 5, "tone": 5}, {"band": "49m", "solar_hour": 22.5}, basic)
    assert adv2 is None or adv2["knob"] in ("volume", "tone")   # headphone-out radio: volume counts
    from dxhq.advisor.learn import knob_actions
    assert {a[0] for a in knob_actions(basic)} == {"volume", "tone"}


def test_vad_loads_and_rejects_noise():
    from dxhq.audio.vad import StreamingVAD
    v = StreamingVAD(SR)
    if not v.ok:
        return   # faster-whisper not installed on this machine: callers fall back to heuristics
    rng = np.random.default_rng(0)
    ps = [v.feed(0.05 * rng.standard_normal(B)) for _ in range(100)]
    assert np.mean(ps[30:]) < 0.3


def test_hum_retune_has_hysteresis():
    from dxhq.audio.smart import SmartRack
    ch = Chain(SR)
    rack = SmartRack(ch)
    ch.blocks["hum"].enabled = ch.blocks["hum"].auto = True
    m = {"mains": 60, "lines": {"mains_f": 59.99, "harm": [[k, 10.0] for k in (2, 3, 6, 7, 8)]}}
    rack._tune("hum", m, 10.0)
    assert abs(ch.blocks["hum"].params["mains"] - 59.99) < 1e-6
    n0 = len(rack.events)
    for i, f in enumerate((59.98, 60.01, 59.99, 60.0)):        # wobble < 0.05 Hz, 1-line flicker
        m2 = {"mains": 60, "lines": {"mains_f": f, "harm": [[k, 10.0] for k in (2, 3, 6, 7, 8, 10 if i % 2 else 9)]}}
        rack._tune("hum", m2, 10.0 + 40.0 * (i + 1))
    assert len(rack.events) == n0                               # no re-lock spam
    m3 = {"mains": 60, "lines": {"mains_f": 60.10, "harm": [[k, 10.0] for k in (2, 3, 6, 7, 8)]}}
    rack._tune("hum", m3, 510.0)
    assert len(rack.events) == n0 + 1                           # a real change still retunes


def test_neural_available_follows_model_file(tmp_path, monkeypatch):
    from dxhq.audio import neural
    monkeypatch.setattr(neural, "MODELS", tmp_path)
    ch = Chain(SR)
    assert not ch.neural.available
    (tmp_path / neural.MODEL["file"]).write_bytes(b"x")
    assert ch.neural.available and not ch.neural.ready          # downloaded but loaded lazily -> AUTO may engage it


def test_heard_sqi_capped_without_speech_contrast():
    a = Analyzer(SR, lines=False, heard=True)
    a.ref = {"snr_db": 4.0, "mod_db": 0.0}
    rng = np.random.default_rng(2)
    m = None
    for i in range(300):                                        # loud/quiet alternation, no VAD: 'pct' SNR mode
        g = 0.05 if (i // 10) % 2 else 0.002
        m = a.feed(g * rng.standard_normal(B)) or m
    assert m["snr_src"] == "pct" and m["snr_db"] <= 16.0 + 1e-6


def test_heard_analyzer_reports_vad_snr():
    a = Analyzer(SR, lines=False, heard=True)
    rng = np.random.default_rng(1)
    m = None
    for i in range(400):
        speech = (i // 25) % 2 == 0
        a.vad_prob = 0.9 if speech else 0.05
        x = 0.002 * rng.standard_normal(B) + (tone(500, B, 0.05) if speech else 0)
        m = a.feed(x) or m
    assert m["snr_src"] == "vad" and m["snr_db"] > 15
