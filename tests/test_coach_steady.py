"""Coach advice must be steady: judged over ~45 s, voted, held, and settled after a knob change."""
import itertools

import pytest

import dxhq.advisor.coach as cm
from dxhq import radio_templates as rt

PROF = rt.apply_template("portable_rf_tone")


def metrics(flat=0.2, imp=0.5, kind="speech", dropout=False, **kw):
    m = {"sqi": 40, "snr_db": 14, "flatness": flat, "rms_db": -30, "hum_db": 3, "low_db": -10, "tilt_db": -10,
         "impulse_rate": imp, "clip": 0.0, "noise_db": -60, "kind": kind, "dropout": dropout, "mains": 60}
    m.update(kw)
    return m


@pytest.fixture()
def clock(monkeypatch):
    t = {"now": 1000.0}
    monkeypatch.setattr(cm.time, "monotonic", lambda: t["now"])
    return t


def run(c, clock, seconds, gen):
    for _ in range(int(seconds * 10)):
        clock["now"] += 0.1
        c.feed(gen())


def ids(c):
    return [a["id"] for a in c.advice]


def test_flicker_does_not_change_advice(clock):
    c = cm.Coach(PROF)
    c.radio.update(treble=6)
    # hiss condition true only 1 reading in 3 (a fading signal): never a majority over the window
    cyc = itertools.cycle([0.4, 0.2, 0.2])
    seen = set()
    for _ in range(12):
        run(c, clock, 5, lambda: metrics(flat=next(cyc)))
        seen.add(tuple(ids(c)))
    assert seen == {()}


def test_persistent_condition_appears_and_holds(clock):
    c = cm.Coach(PROF)
    c.radio.update(treble=6)
    run(c, clock, 30, lambda: metrics(flat=0.45))
    assert "treble_down" in ids(c)
    run(c, clock, 15, lambda: metrics(flat=0.1))        # condition goes away briefly
    assert "treble_down" in ids(c)                       # held at least a minute
    run(c, clock, 90, lambda: metrics(flat=0.1))
    assert "treble_down" not in ids(c)                   # really gone


def test_knob_change_settles(clock):
    c = cm.Coach(PROF)
    c.radio.update(treble=6)
    run(c, clock, 30, lambda: metrics(flat=0.45))
    assert "treble_down" in ids(c)
    c.radio["treble"] = 5                                # you turned it
    run(c, clock, 10, lambda: metrics(flat=0.45))
    assert "treble_down" not in ids(c) and c.window_info["settle_knob"] == "TREBLE"
    run(c, clock, 40, lambda: metrics(flat=0.45))        # still hissy after settling: advice returns
    assert "treble_down" in ids(c)


def test_brief_dropout_is_not_no_audio(clock):
    c = cm.Coach(PROF)
    run(c, clock, 30, lambda: metrics())
    run(c, clock, 5, lambda: metrics(dropout=True, kind="silence"))
    assert "noaudio" not in ids(c)


def test_only_controls_the_radio_has(clock):
    """A basic portable (volume + tone, headphone out) never gets RF GAIN / TREBLE / BASS tips."""
    c = cm.Coach(rt.apply_template("portable_basic"))
    c.radio.update(freq_khz=6000, tone=8, volume=5)
    run(c, clock, 30, lambda: metrics(flat=0.45, imp=6, hum_db=14))
    got = ids(c)
    assert "tone_down" in got
    assert not {"treble_down", "rf_down", "bass_down", "rf_up"} & set(got)


def test_coach_switch_off_hides_control(clock):
    prof = rt.apply_template("portable_rf_tone")
    prof["controls"]["treble"]["coach"] = False
    c = cm.Coach(prof)
    c.radio.update(treble=6)
    run(c, clock, 30, lambda: metrics(flat=0.45))
    assert "treble_down" not in ids(c)


def test_knob_answer_clamps_to_custom_scale(clock):
    prof = rt.apply_template("portable_rf_tone")
    prof["controls"]["rf_gain"].update(min=1, max=5)
    c = cm.Coach(prof)
    c.radio["rf_gain"] = 5
    c.knob_prompt = {"id": 7, "knob": "rf_gain", "dir": 1, "t": clock["now"], "sqi_before": 40}
    c.knob_answer(7, True)
    assert c.radio["rf_gain"] == 5
