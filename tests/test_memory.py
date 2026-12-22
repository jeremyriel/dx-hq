"""STATION MEMORY: a frequency you return to starts from the rack that worked there, then optimising continues."""
import time

import pytest


@pytest.fixture
def eng(monkeypatch):
    from dxhq.audio.engine import AudioEngine
    import dxhq.audio.guide as g
    e = AudioEngine(lambda *a: None)
    e.events = []
    e.smart.event = lambda m: e.events.append(m)
    monkeypatch.setattr(g.Guide, "_learn", lambda self, *a: None)      # don't write to the real DB
    return e


def set_rack(eng, strength, high):
    eng.chain.blocks["nr"].set_params(strength=strength)
    eng.chain.blocks["bandpass"].enabled = True
    eng.chain.blocks["bandpass"].set_params(high=high)


def stay(mem, f, t0, seconds, q):
    for t in range(0, int(seconds) + 1, 2):
        mem.tick(f, t0 + t, q)
    return t0 + seconds


def test_returning_to_a_frequency_restores_its_rack_and_journals_it(eng):
    mem, g = eng.hunter.memory, eng.guide
    mem.arrive(5000.0, 0.0)
    set_rack(eng, 1.4, 3200.0)
    t = stay(mem, 5000.0, 0.0, 40, 60.0)
    mem.leave(t)
    assert mem.lookup(5000.0)["rack"]["nr"]["params"]["strength"] == pytest.approx(1.4)
    set_rack(eng, 0.5, 5000.0)                        # another station, another rack
    mem.arrive(6000.0, t + 1)
    assert mem.pending is None                       # never been on 6000
    mem.arrive(5000.0, t + 100)
    mem.tick(5000.0, t + 101, None)
    assert eng.chain.blocks["nr"].params["strength"] == pytest.approx(0.5)   # waits for the guide to settle
    mem.tick(5000.0, t + 104, None)
    assert eng.chain.blocks["nr"].params["strength"] == pytest.approx(1.4)
    assert eng.chain.blocks["bandpass"].params["high"] == pytest.approx(3200.0)
    assert g.journal[0]["source"].startswith("MEMORY")
    assert mem.state()["restored"]["source"]
    assert mem.lookup(5000.4) and not mem.lookup(5001.0)          # typed within 0.5 kHz = same station


def test_best_moment_is_remembered_not_a_later_bad_rack(eng):
    mem = eng.hunter.memory
    mem.arrive(9420.0, 0.0)
    set_rack(eng, 1.2, 3000.0)
    t = stay(mem, 9420.0, 0.0, 20, 70.0)              # good, settled
    set_rack(eng, 0.3, 5500.0)
    t = stay(mem, 9420.0, t + 2, 20, 30.0)            # worse rack (e.g. AUTO during a static crash)
    mem.leave(t)
    e = mem.lookup(9420.0)
    assert e["source"] == "best moment of the visit"
    assert e["rack"]["nr"]["params"]["strength"] == pytest.approx(1.2)


def test_your_better_wins(eng):
    from dxhq.audio.guide import rack_state
    mem, g = eng.hunter.memory, eng.guide
    mem.arrive(9420.0, 0.0)
    set_rack(eng, 1.2, 3000.0)
    t = stay(mem, 9420.0, 0.0, 20, 70.0)
    set_rack(eng, 0.9, 3600.0)
    g.good = {"state": rack_state(eng.chain), "ts": time.time()}    # ▲ BETTER on this sound
    t = stay(mem, 9420.0, t + 2, 20, 40.0)
    mem.leave(t)
    e = mem.lookup(9420.0)
    assert e["source"] == "your BETTER" and e["rack"]["bandpass"]["params"]["high"] == pytest.approx(3600.0)


def test_short_visits_and_raw_are_not_remembered(eng):
    mem = eng.hunter.memory
    mem.arrive(7300.0, 0.0)
    mem.leave(stay(mem, 7300.0, 0.0, 20, 60.0))       # 20 s: just passing through
    assert mem.lookup(7300.0) is None
    eng.chain.raw_mode = True
    mem.arrive(7300.0, 100.0)
    mem.leave(stay(mem, 7300.0, 100.0, 60, 60.0))
    assert mem.lookup(7300.0) is None


def test_worse_undoes_the_restore_and_forgets_it(eng):
    mem, g = eng.hunter.memory, eng.guide
    mem.arrive(5000.0, 0.0)
    set_rack(eng, 1.4, 3200.0)
    mem.leave(stay(mem, 5000.0, 0.0, 40, 60.0))
    set_rack(eng, 0.5, 5000.0)
    g.manual()
    eng.hunter.freq = 5000.0
    mem.arrive(5000.0, 200.0)
    mem.tick(5000.0, 204.0, None)
    assert eng.chain.blocks["nr"].params["strength"] == pytest.approx(1.4)
    g.worse()
    assert eng.chain.blocks["nr"].params["strength"] == pytest.approx(0.5)
    assert mem.lookup(5000.0) is None


def test_hold_blocks_the_restore(eng):
    mem, g = eng.hunter.memory, eng.guide
    mem.arrive(5000.0, 0.0)
    set_rack(eng, 1.4, 3200.0)
    mem.leave(stay(mem, 5000.0, 0.0, 40, 60.0))
    set_rack(eng, 0.5, 5000.0)
    g.hold = True
    mem.arrive(5000.0, 200.0)
    mem.tick(5000.0, 204.0, None)
    assert eng.chain.blocks["nr"].params["strength"] == pytest.approx(0.5)
    assert any("HOLD" in e for e in eng.events)


def test_memory_survives_a_restart(eng, tmp_path):
    from dxhq.audio.memory import StationMemory
    mem = eng.hunter.memory
    mem.path = tmp_path / "station_memory.json"
    mem.arrive(5000.0, 0.0)
    set_rack(eng, 1.4, 3200.0)
    mem.leave(stay(mem, 5000.0, 0.0, 40, 60.0))
    again = StationMemory(eng.hunter, mem.path)
    assert again.lookup(5000.0)["rack"]["nr"]["params"]["strength"] == pytest.approx(1.4)
