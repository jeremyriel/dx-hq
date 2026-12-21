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


def test_hunts_even_without_a_scheduled_station():
    """Schedules are incomplete: an empty or closed list no longer stops the hunt (it used to sit idle)."""
    closed = [{**OPEN[0], "path": {"state": "CLOSED"}}]
    h, _, _ = make(closed, NOISE)
    h.tick()
    assert h.runs == 1 and h.state["status"] == "hunting"
    assert "nothing scheduled here: scanning anyway" in h.state["why"]


def test_backoff_is_capped_at_90_s():
    h, _, _ = make(OPEN, NOISE)
    for _ in range(5):
        h.next_run = 0
        h.tick()
    assert h.interval == 90.0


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


# ---------------------------------------------------------------- live exploration, TRY NEW, time stations
def wwv(n, sr=SR, t0=0.37, tone=500.0, tick_f=1000.0):
    """Synthetic WWV: 5 ms 1000 Hz tick every second (none at :29 / :59), 500 Hz tone with 40 ms gaps."""
    t = np.arange(n) / sr + t0
    frac, s_ = t % 1.0, np.floor(t) % 60
    tick = ((frac < 0.005) & (s_ != 29) & (s_ != 59)) * np.sin(2 * np.pi * tick_f * t)
    gate = (frac > 0.030) & (frac < 0.990) & (s_ >= 1) & (s_ < 45)
    return tick + gate * 0.5 * np.sin(2 * np.pi * tone * t)


def test_explore_puts_a_new_recipe_on_the_rack_after_quiet_static():
    import time as _t
    h, events, _ = make(OPEN, NOISE)
    h.tick()                                                # first run: nothing found
    assert h.current is None
    h.quiet_since = _t.monotonic() - 100                    # 100 s of static on this frequency
    h.tick()
    assert h.current and h.current["name"] == h.live_tried[-1]
    assert any("applied" in e for e in events)
    first = h.current["name"]
    h.last_explore = _t.monotonic() - 100
    h.tick()
    assert h.current["name"] != first                       # rotates to something not heard yet


def test_explore_waits_after_better_keep_and_can_be_switched_off():
    import time as _t
    h, _, _ = make(OPEN, NOISE)
    h.tick()
    h.quiet_since = _t.monotonic() - 100
    h.keep_until = _t.monotonic() + 600                     # you said BETTER on a hunt recipe
    h.tick()
    assert h.current is None and h.state["keeping"]
    h.keep_until, h.explore = 0.0, False
    h.tick()
    assert h.current is None


def test_try_new_never_repeats_until_variants():
    h, _, _ = make(OPEN, NOISE)
    names = [h.try_new()["name"] for _ in range(len(h._pool()) + 3)]
    assert len(set(names[: len(h._pool())])) == len(h._pool())
    assert all("try" in n for n in names[len(h._pool()):])  # then random variations
    assert h.held                                           # AUTO paused on the touched modules


def test_time_presence_finds_buried_ticks_and_tones_not_noise():
    from dxhq.audio.hunter import time_presence
    rng = np.random.default_rng(3)
    n = 16000 * 30
    noise = sg.sosfilt(sg.butter(2, 4500, fs=16000, output="sos"), rng.standard_normal(n))
    noise /= np.sqrt(np.mean(noise ** 2))
    assert not time_presence(noise.astype(np.float32))["present"]
    p = wwv(n, sr=16000)
    x = noise + p / np.sqrt(np.mean(p ** 2)) * 10 ** (-20 / 20)       # station 20 dB below the hiss
    tp = time_presence(x.astype(np.float32))
    assert tp["present"] and tp["tone_hz"] == 500.0
    x = noise + p / np.sqrt(np.mean(p ** 2)) * 10 ** (-10 / 20)
    assert time_presence(x.astype(np.float32))["tick_z"] >= 9


def test_600_hz_tone_is_not_a_station_on_60_hz_mains():
    from dxhq.audio.hunter import tone_db
    t = np.arange(16000 * 10) / 16000
    hum = np.sin(2 * np.pi * 600 * t) + 0.01 * np.random.default_rng(0).standard_normal(len(t))
    assert tone_db(hum, 16000, mains=60.0)[0] < 3.0          # 10th harmonic of 60 Hz: hum, not WWV


def test_time_mode_hunt_scores_tick_recipes_against_current_rack():
    h, events, _ = make([], NOISE, program=lambda n: wwv(n), snr_db=-12)
    h.engine.guide = SimpleNamespace(mode="time", hinted=True, paused=False, held={}, banned_recipes=set(),
                                     tag=lambda s: None, check=lambda: None)
    h.tick()
    rec = h.history[0]
    assert rec["mode"] == "time" and rec["presence"]["time"]["present"]
    assert rec["tried"] and all(t["name"].startswith("time") for t in rec["tried"])
    assert rec["current"] and rec["current"]["tick"] is not None
    assert "time station: ticks" in h.state["why"]
