"""The hunt's worker process gives exactly the in-process result, and falls back cleanly when it can't be used."""
import copy
import pickle

import numpy as np

from dxhq.audio import offline
from dxhq.audio.dsp import Chain


def _chain():
    ch = Chain(48000)
    for k in ("highpass", "hum", "bandpass", "blanker", "nr", "agc", "eq", "limiter"):
        if k in ch.blocks:
            ch.blocks[k].enabled = True
    ch.raw_mode, ch.mix = False, 0.0
    ch.input.auto = False
    ch.vad_prob, ch.program_prob = 0.3, 0.9
    return ch


def _items(seconds=3.0):
    rng = np.random.default_rng(3)
    t = np.arange(int(48000 * seconds)) / 48000
    x = rng.normal(0, 0.05, len(t)) + 0.05 * np.sin(2 * np.pi * 700 * t)
    return [x[i:i + 960] for i in range(0, len(x), 960)]


def test_chain_pickles_with_its_filter_state():
    ch = _chain()
    ch.process(_items(0.2)[0])
    c2 = pickle.loads(pickle.dumps(copy.deepcopy(ch)))
    hp, hp2 = ch.blocks["highpass"].f, c2.blocks["highpass"].f
    assert np.array_equal(hp.zi, hp2.zi) and hp2._lock is not hp._lock


def test_worker_matches_in_process(monkeypatch):
    monkeypatch.setattr(offline, "enabled", True)
    monkeypatch.setattr(offline, "_failures", 0)
    items = _items()
    ref_ch = _chain()
    ref = np.concatenate([ref_ch.process(b)[2] for b in items])
    try:
        got = offline.run_chain(_chain(), items)
    finally:
        offline.shutdown()
    assert got is not None, "worker process did not run"
    y, lat = got
    assert lat == ref_ch.latency()
    assert np.array_equal(y, ref)


def test_falls_back_when_the_ai_denoiser_is_on(monkeypatch):
    monkeypatch.setattr(offline, "enabled", True)
    ch = _chain()
    ch.blocks["neural"].enabled = True
    assert offline.run_chain(ch, _items(0.2)) is None      # caller runs it in-process
    monkeypatch.setattr(offline, "enabled", False)
    assert offline.run_chain(_chain(), _items(0.2)) is None
