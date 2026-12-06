"""SIGNAL HUNT: gating, presence detection (no fake finds on noise), recipes, back-off, knob experiments."""
from types import SimpleNamespace

import numpy as np
from scipy import signal as sg

from dxhq.audio.analysis import Analyzer
from dxhq.audio.dsp import Chain
from dxhq.audio.hunter import Hunter, presence

SR, B = 48000, 960
OPEN = [{"station": "China Radio Int.", "on_air": True, "freq_khz": 6180, "path": {"state": "OPEN"}}]
NOISE = {"kind": "noise", "snr_db": 2, "dropout": False}


def speechlike(n, seed=2):
    """Smooth speech-like program limited to ~3 kHz (syllables at ~4 Hz)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n) / SR
    ph = 2 * np.pi * np.cumsum(140 + 30 * np.sin(2 * np.pi * 0.7 * t)) / SR
    voiced = sum(np.sin(k * ph) / k for k in range(1, 20))
    env = np.clip(np.sin(2 * np.pi * 4 * t + rng.uniform(0, 6)), 0, None) ** 2
    return sg.sosfilt(sg.butter(6, 3000, fs=SR, output="sos"), env * voiced)


def make(targets, metrics, program=None, snr_db=0.0, seconds=30):
    ch = Chain(SR)
    events = []
    eng = SimpleNamespace(sr=SR, BLOCK=B, chain=ch, running=True, analyzer=SimpleNamespace(metrics=metrics),
                          smart=SimpleNamespace(event=events.append))
    h = Hunter(eng)
    from dxhq import radio_templates as rt
    from dxhq.audio.hunter import knob_tries, tracked_knobs
    prof = rt.apply_template("portable_rf_tone")
    h.profile_knobs, h.profile_tries = tracked_knobs(prof), knob_tries(prof)
    radio = {"freq_khz": 6180, "rf_gain": 10, "bass": 5, "treble": 5}
    h.radio_fn = lambda: dict(radio)
    h.targets_fn = lambda f: targets
    rng = np.random.default_rng(0)
    n = SR * seconds
    noise = sg.sosfilt(sg.butter(2, 4500, fs=SR, output="sos"), rng.standard_normal(n))   # radio IF-shaped hiss
    noise = noise / np.sqrt(np.mean(noise**2)) * 0.05
    x = noise
    if program is not None:
        p = program(n)
        x = noise + p / np.sqrt(np.mean(p**2)) * 0.05 * 10 ** (snr_db / 20)
    for i in range(0, n - B + 1, B):
        h.push(x[i:i + B], 0.02)
    return h, events, radio


def test_noise_only_is_never_reported_as_found_and_backs_off():
    h, events, _ = make(OPEN, NOISE)
    h.tick()
    rec = h.history[0]
    assert h.runs == 1 and not rec["found"] and rec["tried"] == []       # no recipes applied to pure noise
    assert rec["presence"]["mod_db"] is not None and rec["presence"]["mod_db"] < 1.0
    assert h.interval == 40.0
    h.next_run = 0
    h.tick()
    assert h.interval == 80.0 and h.state["try_knob"]
    assert any("HUNT #1" in e for e in events)


def test_buried_program_is_detected_then_isolation_recipes_run():
    h, events, _ = make(OPEN, NOISE, program=speechlike, snr_db=-6)
    h.tick()
    rec = h.history[0]
    assert rec["presence"]["present"] and rec["found"]
    assert rec["tried"]                                                    # recipes only once something is there
    assert h.interval == 30.0
    for _ in range(3):                                                     # sweep, then refinement variants
        h.next_run = 0
        h.tick()
    names = [t["name"] for t in h.history[0]["tried"]]
    assert names


def test_knob_experiment_is_measured():
    h, events, radio = make(OPEN, NOISE)
    h.tick()
    radio["rf_gain"] = 8
    h.next_run = 0
    h.tick()
    kc = h.history[0]["knob_change"]
    assert kc and "RF GAIN 10→8" in kc["change"] and "delta" in kc
    assert any("knob test" in e for e in events)


def test_idle_without_receivable_station():
    closed = [{**OPEN[0], "path": {"state": "CLOSED"}}]
    h, _, _ = make(closed, NOISE)
    h.tick()
    assert h.runs == 0 and h.state["status"] == "idle"


def test_stands_down_when_signal_present_and_restores_auto():
    h, _, _ = make(OPEN, {"kind": "speech", "snr_db": 15, "dropout": False})
    h.held = {"nr": True}
    h.engine.chain.blocks["nr"].auto = False
    h.tick()
    assert h.state["status"] == "listening" and h.runs == 0
    assert h.engine.chain.blocks["nr"].auto is True and not h.held


def test_dead_air_is_not_hunted():
    h, _, _ = make(OPEN, {"kind": "silence", "snr_db": 0, "dropout": True})
    h.tick()
    assert h.runs == 0 and "dead air" in h.state["why"]


def test_presence_statistic_separates_noise_from_buried_program():
    rng = np.random.default_rng(5)
    n = 16000 * 20
    noise = sg.sosfilt(sg.butter(2, 4500, fs=16000, output="sos"), rng.standard_normal(n))
    t48 = speechlike(n * 3)[::3]
    prog = t48 / np.sqrt(np.mean(t48**2)) * np.sqrt(np.mean(noise**2)) * 10 ** (-8 / 20)
    assert presence(noise.astype(np.float32), None)["mod_db"] < 1.0
    assert presence((noise + prog).astype(np.float32), None)["mod_db"] >= 1.0


def test_analyzer_noise_classification_feeds_gate():
    a = Analyzer(SR)
    rng = np.random.default_rng(1)
    m = None
    for _ in range(150):
        m = a.feed(0.05 * rng.standard_normal(B)) or m
    assert m["kind"] in ("noise", "noisy")
