"""DRIFT TRACK, RE-ACQUIRE (ride-through + nudges), STABILIZE, FAINT SIGNAL band location, voice capture."""
import time

import numpy as np
import pytest

SR = 48000


@pytest.fixture
def eng(monkeypatch):
    from dxhq.audio.engine import AudioEngine
    import dxhq.audio.guide as g
    e = AudioEngine(lambda *a: None)
    e.events = []
    e.smart.event = lambda m: e.events.append(m)
    monkeypatch.setattr(g.Guide, "_learn", lambda self, *a: None)      # don't write to the real DB
    return e


def good_metrics(**kw):
    m = {"sqi": 70.0, "impulse_rate": 0.5, "noise_db": -60.0, "kind": "speech", "snr_db": 15.0}
    m.update(kw)
    return m


def anchored(eng, now=1000.0):
    h, g = eng.hunter, eng.guide
    h.last_found = True
    for i in range(17):                                  # 32 s of good reception → anchor
        h._reacquire_tick(now + 2 * i, g, good_metrics(), None)
    assert h.anchor is not None
    return now + 34


# ------------------------------------------------------------------------------------------- drift
def test_tone_offset_is_measured_to_a_tenth_of_a_hertz():
    from dxhq.audio.drift import tone_offset_hz
    sr = 16000
    t = np.arange(6 * sr) / sr
    noise = np.random.default_rng(0).normal(0, 0.05, len(t))
    off, h = tone_offset_hz(0.05 * np.sin(2 * np.pi * 500.8 * t) + noise, sr, 500.0)
    assert abs(off - 0.8) < 0.1 and h > 10
    off0, _ = tone_offset_hz(0.05 * np.sin(2 * np.pi * 500.0 * t) + noise, sr, 500.0)
    assert abs(off0) < 0.1
    assert tone_offset_hz(noise, sr, 500.0)[0] is None              # no line, no guess


# ------------------------------------------------------------------------------------------- re-acquire
def test_good_reception_becomes_the_anchor(eng):
    anchored(eng)
    assert eng.hunter.anchor["q"] == pytest.approx(70.0, abs=1)


def test_static_burst_is_ridden_out_and_restored_exactly(eng):
    h, g = eng.hunter, eng.guide
    bl, nr = eng.chain.blocks["blanker"], eng.chain.blocks["nr"]
    th0, st0, on0 = bl.params["threshold"], nr.params["strength"], bl.enabled
    now = anchored(eng)
    assert h._reacquire_tick(now, g, good_metrics(impulse_rate=12.0), None) is True       # burst: handled
    assert h.ride and bl.enabled and bl.params["threshold"] == max(4.0, th0 - 2) and nr.params["strength"] > st0
    assert not any("bandpass" in c for j in g.journal for c in j["changes"])               # not an experiment
    assert h._reacquire_tick(now + 2, g, good_metrics(impulse_rate=12.0), None) is True
    assert h._reacquire_tick(now + 4, g, good_metrics(), None) is True                     # clear, waiting 3 s
    assert h._reacquire_tick(now + 8, g, good_metrics(), None) is True                     # clear 4 s → restore
    assert h.ride is None
    assert (bl.params["threshold"], nr.params["strength"], bl.enabled) == (th0, st0, on0)
    assert not g.journal or all(not j["source"].startswith("HUNT") for j in g.journal)


def test_sustained_drop_gets_small_retunes_and_worse_bans_one(eng, monkeypatch):
    h, g = eng.hunter, eng.guide
    now = anchored(eng)
    seen = []

    def fake_compare(cands, goal):
        seen.append([c[0] for c in cands])
        name, rec = cands[0]
        return {"name": name, "recipe": rec, "score": 50.0}, {"name": "current rack", "score": 40.0}
    monkeypatch.setattr(h, "compare", fake_compare)
    low = good_metrics(sqi=30.0)
    assert h._reacquire_tick(now, g, low, None) is False                  # not yet 20 s
    for i in range(1, 12):
        h._reacquire_tick(now + 2 * i, g, low, None)
    assert seen, "a nudge round should have run"
    j = g.journal[0]
    assert j["source"].startswith("HUNT (RE-ACQUIRE): nudge")
    name = j["source"].split(":", 1)[1].strip()
    g.worse()
    assert name in g.banned_recipes
    assert all(name not in n for n in (c for c, _ in h._nudges("speech", 0)))


def test_hold_freezes_reacquire(eng):
    h, g = eng.hunter, eng.guide
    now = anchored(eng)
    g.set_hold(True)
    bl = eng.chain.blocks["blanker"]
    th0 = bl.params["threshold"]
    h._reacquire_tick(now, g, good_metrics(impulse_rate=20.0), None)
    assert h.ride is None and bl.params["threshold"] == th0


# ------------------------------------------------------------------------------------------- STABILIZE
def test_stabilize_blames_nothing_and_sets_a_new_anchor(eng, monkeypatch):
    h, g = eng.hunter, eng.guide
    eng.chain.blocks["nr"].set_params(strength=1.0)
    g.tag("HUNT: some recipe")
    eng.chain.blocks["bandpass"].enabled = True
    eng.chain.blocks["bandpass"].set_params(low=300.0, high=2500.0)
    g.check()
    n_before = len(g.journal)
    calls = []

    def fake_compare(cands, goal):
        calls.append(goal)
        name, rec = cands[0]
        better = len(calls) == 1                         # only the first round's shift beats the rack
        return ({"name": name, "recipe": rec, "score": 60.0 if better else 10.0}, {"name": "current rack", "score": 40.0})
    monkeypatch.setattr(h, "compare", fake_compare)
    r = g.stabilize()
    assert r["stabilize"] == "speech"
    for _ in range(100):
        if not h.stab["running"]:
            break
        time.sleep(0.05)
    assert not h.stab["running"]
    assert calls and set(calls) == {"speech"}
    assert any(j["source"].startswith("YOU: STABILIZE") for j in g.journal)
    shifted = [j for j in g.journal if j.get("station_shift")]
    assert shifted and shifted[0]["source"].startswith("HUNT: some recipe")
    assert not g.banned_recipes                          # nothing blamed
    assert h.anchor and h.anchor["why"].startswith("STABILIZE")
    assert len(g.journal) >= n_before


def test_stabilize_goal_follows_the_station_type(eng, monkeypatch):
    h, g = eng.hunter, eng.guide
    monkeypatch.setattr(h, "compare", lambda c, goal: (None, None))
    g.tick(10000)                                        # time station
    assert g.stabilize()["stabilize"] == "time"
    for _ in range(100):
        if not h.stab["running"]:
            break
        time.sleep(0.05)
    g.set_hold(True)
    assert g.stabilize()["stabilize"] == "hold"          # HOLD wins: nothing runs


# ------------------------------------------------------------------------------------------- FAINT SIGNAL
def test_locate_bands_finds_a_buried_voice_band_and_nothing_in_noise():
    from dxhq.audio.hunter import locate_bands
    from scipy import signal
    sr = 16000
    n = 40 * sr
    rng = np.random.default_rng(4)
    t = np.arange(n) / sr
    syl = 0.5 * (1 + np.sign(np.sin(2 * np.pi * 4.0 * t + 2 * np.sin(2 * np.pi * 0.7 * t))))   # ~4 Hz syllables
    voice = signal.sosfilt(signal.butter(4, [600, 1800], "bandpass", fs=sr, output="sos"), rng.normal(0, 1, n)) * syl
    noise = rng.normal(0, 1, n)
    voice *= np.sqrt(np.mean(noise ** 2) / np.mean(voice ** 2)) * 10 ** (-12 / 20)            # −12 dB vs the hiss
    loc = locate_bands((voice + noise).astype(np.float32))
    assert loc["active"], loc
    assert 400 <= loc["lo"] <= 800 and 1500 <= loc["hi"] <= 2600, loc
    assert not locate_bands(noise.astype(np.float32))["active"]


def test_faint_hint_builds_band_hugging_candidates(eng, monkeypatch):
    import dxhq.audio.hunter as hm
    g, h = eng.guide, eng.hunter
    g.set_faint(True, 9500)
    assert g.state()["faint"] and h._mode() == "faint"
    monkeypatch.setattr(hm, "locate_bands", lambda v, sr=16000: {"active": [(504, 635), (635, 800), (800, 1008)],
                                                                   "lo": 504.0, "hi": 1008.0, "bands": []})
    c = h._candidates()
    names = [n for n, _ in c]
    assert names[0].startswith("faint · keep 504-1104 Hz")
    nr = c[0][1]["nr"]["params"]
    assert nr["focus_lo"] == 504.0 and nr["focus_relief"] > 0


def test_nr_focus_band_is_lighter_inside_stronger_outside():
    from dxhq.audio.dsp import SpectralNR
    nr = SpectralNR(SR)
    nr.set_params(focus_lo=500.0, focus_hi=1500.0, focus_relief=0.4)
    w = nr._focus_weights()
    f = nr.freqs
    assert np.all(w[(f > 600) & (f < 1400)] == pytest.approx(0.6))
    assert np.all(w[f > 2000] == pytest.approx(1.4))
    nr.set_params(focus_relief=0.0)
    assert nr._focus_weights() == 1.0


# ------------------------------------------------------------------------------------------- voice capture
def test_voice_capture_saves_the_window_and_a_transcript_confirms_the_station(eng, monkeypatch, tmp_path):
    import dxhq.config as cfg
    monkeypatch.setattr(cfg, "RECORDINGS", tmp_path)
    h = eng.hunter
    t = 1797742800.0 + 30 * 60
    blk = 960
    for i in range(int(20 * SR / blk)):
        x = np.random.default_rng(i).normal(0, 0.05, blk)
        h.push(x, 0.1, t_end=t + (i + 1) * blk / SR, out=x)
    got = {}
    eng.voicecap.on_capture = lambda info, prompt: got.update(info=info, prompt=prompt)
    info = eng.voicecap.save(t + 5, t + 12, kind="id", station="wwv", freq=10000)
    for _ in range(50):
        if got:
            break
        time.sleep(0.02)
    assert info and (tmp_path / info["file"]).exists() and "WWV-ID" in info["file"]
    assert 7.0 <= info["duration_s"] <= 8.5
    assert "Fort Collins" in got["prompt"]
    lk = h.timelock
    lk.reset(10000)
    assert eng.voicecap.heard(info["file"], "This is radio station WWV Fort Collins Colorado") == "wwv"
    assert lk.station == "wwv" and eng.voicecap.history[0]["matched"] == "WWV"


def test_voice_window_follows_the_lock_and_stays_open_while_talking(eng, monkeypatch):
    import dxhq.audio.guide as gm
    g = eng.guide
    g.tick(10000)
    lk = eng.hunter.timelock
    lk.reset(10000)
    lk.station, lk.locked, lk.t_locked, lk.phase_ms, lk.clock_s = "wwv", True, time.monotonic(), 0.0, 0
    base = 1797742800.0 + 4 * 60
    tf = eng.chain.blocks["timef"]
    monkeypatch.setattr(gm.time, "time", lambda: base + 40.0)
    g.tick(10000)
    assert not g.voice_on
    monkeypatch.setattr(gm.time, "time", lambda: base + 53.0)         # WWV announcement
    g.tick(10000)
    assert g.voice_on and tf.params["voice_hold"]
    g.speech_t = time.monotonic()                                    # still talking past the slot
    monkeypatch.setattr(gm.time, "time", lambda: base + 61.0)
    g.tick(10000)
    assert g.voice_on
    g.speech_t = time.monotonic() - 5
    g.tick(10000)
    assert not g.voice_on and not tf.params["voice_hold"]


def test_station_id_minute_is_captured_automatically(eng, monkeypatch):
    import dxhq.audio.guide as gm
    g = eng.guide
    g.tick(10000)
    lk = eng.hunter.timelock
    lk.reset(10000)
    lk.station, lk.locked, lk.t_locked, lk.phase_ms, lk.clock_s = "wwv", True, time.monotonic(), 0.0, 0
    saved = []
    monkeypatch.setattr(eng.voicecap, "save", lambda t0, t1, kind="manual", station=None, freq=None:
                        saved.append((kind, station, round(t1 - t0))))
    base = 1797742800.0 + 30 * 60                                   # WWV :30 = station ID minute
    monkeypatch.setattr(gm.time, "time", lambda: base + 5.0)
    g.tick(10000)
    assert not g.voice_on                                           # ID minute opens on the voice itself
    g.speech_t = time.monotonic()
    g.tick(10000)
    assert g.voice_on and g.voice_kind == "id"
    monkeypatch.setattr(gm.time, "time", lambda: base + 14.0)
    g.speech_t = time.monotonic() - 5
    g.tick(10000)
    assert saved and saved[0][0] == "id" and saved[0][1] == "wwv" and saved[0][2] >= 9


def test_hunt_scores_recipes_without_the_time_filter(eng):
    """Regression: the TIME FILTER's 1 s gate made gated copies score 51824 vs 36 (it fakes the tick measure)."""
    h = eng.hunter
    eng.guide.tick(10000)
    assert eng.chain.blocks["timef"].enabled                      # STRICT on the live rack
    items = [np.random.default_rng(i).normal(0, 0.05, 960) for i in range(60)]
    seen = {}
    orig = type(eng.chain).process

    def spy(self, x):
        seen["timef"] = self.blocks["timef"].enabled
        return orig(self, x)
    type(eng.chain).process = spy
    try:
        h._run_chain(None, items, 0.3)
    finally:
        type(eng.chain).process = orig
    assert seen["timef"] is False and eng.chain.blocks["timef"].enabled   # copy only; live rack untouched


def test_tone_reading_rejects_a_window_running_past_the_tone():
    """Regression (seen live: +0.73 Hz on an exact tone): a window across second 45 reads a partial tone."""
    import sys
    sys.path.insert(0, "tests")
    from test_timestation import station_audio
    from dxhq.audio.drift import tone_offset_hz
    sr = 16000
    a = station_audio("wwv", 1797742800.0 + 4 * 60, 60, delay_s=0.0, snr_db=-8, seed=42)
    off, h = tone_offset_hz(a[44 * sr: 50 * sr], sr, 500.0)
    assert off is None or h < 20.0                 # DriftTracker only accepts ≥ 20 dB lines…
    off, h = tone_offset_hz(a[30 * sr: 36 * sr], sr, 500.0)
    assert abs(off) < 0.05 and h >= 20.0           # …which a full tone window gives, on frequency
