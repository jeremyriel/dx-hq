"""YOU GUIDE: speech hint, change journal, WORSE undo / BETTER credit."""
import pytest


@pytest.fixture()
def eng(monkeypatch):
    from dxhq.audio.engine import AudioEngine
    import dxhq.audio.guide as g
    e = AudioEngine(lambda *a: None)
    e.smart.event = lambda m: None
    monkeypatch.setattr(g.Guide, "_learn", lambda self, *a: None)      # don't write to the real DB
    return e


def test_speech_hint_protects_voice_and_focuses_rack(eng):
    G = eng.guide
    assert G.vad_for_chain(0.02) == 0.02
    G.set_speech(True, 9455)
    assert G.speech
    assert G.vad_for_chain(0.02) >= 0.3            # NR won't learn the voice as "gap" noise
    assert G.program_for_chain(0.1) >= 0.7          # leveler keeps riding
    bp = eng.chain.blocks["bandpass"]
    assert bp.enabled and bp.params["low"] == 300 and bp.params["high"] == 3000 and not bp.auto
    G.set_speech(False)
    assert not G.speech and bp.auto                 # AUTO restored


def test_worse_on_speech_focus_drops_focus_but_keeps_protection(eng):
    G = eng.guide
    G.check()
    G.set_speech(True, 9455)
    r = G.worse()
    assert r["source"].startswith("YOU: speech focus")
    bp = eng.chain.blocks["bandpass"]
    assert bp.auto and not G.held                   # back to AUTO, not stuck
    assert G.speech and G.vad_for_chain(0.0) >= 0.3  # NR still protects the voice


def test_auto_flaps_coalesce(eng):
    G = eng.guide
    G.check()
    bp = eng.chain.blocks["bandpass"]
    h0 = bp.params["high"]
    bp.set_params(high=2900.0); G.check()
    bp.set_params(high=h0); G.check()               # flapped back: no net change
    assert not G.journal
    bp.set_params(high=2500.0); G.check()
    bp.set_params(high=2400.0); G.check()
    assert len(G.journal) == 1 and "2400" in G.journal[0]["changes"][0]


def test_hint_ends_on_frequency_change(eng):
    G = eng.guide
    G.set_speech(True, 9455)
    G.tick(6180)
    assert not G.held and eng.chain.blocks["bandpass"].auto


def test_worse_undoes_last_change_and_avoids_that_direction(eng):
    G = eng.guide
    nr = eng.chain.blocks["nr"]
    nr.enabled = True
    G.check()                                        # baseline
    G.tag("SELF-TUNE")
    nr.set_params(strength=1.6)
    G.check()
    assert G.journal[0]["source"] == "SELF-TUNE"
    r = G.worse()
    assert r["undone"] and nr.params["strength"] == pytest.approx(1.0)
    assert not G.paused                              # WORSE keeps experimenting...
    assert eng.tuner._kicked and eng.hunter.next_run == 0.0
    assert G.avoided("nr.strength", +1) and not G.avoided("nr.strength", -1)   # ...in another direction


def test_worse_returns_to_last_better(eng):
    G = eng.guide
    nr = eng.chain.blocks["nr"]
    nr.enabled = True
    G.check()
    G.tag("SELF-TUNE"); nr.set_params(strength=1.3); G.check()
    G.better()                                       # 1.3 is the reference sound
    G.tag("SELF-TUNE"); nr.set_params(strength=1.6); G.check()
    G.tag("SELF-TUNE"); nr.set_params(max_atten_db=20.0); G.check()
    r = G.worse()
    assert r["source"] == "back to your last BETTER"
    assert nr.params["strength"] == pytest.approx(1.3) and nr.params["max_atten_db"] == pytest.approx(14.0)
    assert G.avoided("nr.strength", +1) and G.avoided("nr.max_atten_db", +1)


def test_tuner_follows_better_direction(eng):
    G = eng.guide
    nr = eng.chain.blocks["nr"]
    nr.enabled = True
    G.check()
    G.tag("SELF-TUNE"); nr.set_params(strength=1.2); G.check()
    r = G.better()
    assert G.prefer("nr.strength") == 1 and "nr.strength" in eng.tuner.focus and "↑" in r["pushing_text"]


def test_manual_changes_are_never_undone(eng):
    G = eng.guide
    G.check()
    eng.chain.blocks["lms"].enabled = True
    G.manual()                                       # what the rack endpoint does after your click
    r = G.worse()
    assert r["undone"] is None and eng.chain.blocks["lms"].enabled


def test_better_credits_and_keeps(eng):
    G = eng.guide
    G.check()
    G.tag("HUNT: voice · narrow + strong NR")
    eng.chain.blocks["bandpass"].enabled = True
    eng.chain.blocks["bandpass"].set_params(high=2700.0)
    r = G.better()
    assert r["credited"] and G.good is not None and G.prefer("bandpass.high") == -1


def test_worse_bans_hunt_recipe(eng):
    G = eng.guide
    G.check()
    eng.hunter._apply({"name": "voice · narrow + strong NR", "vad": 0.3, "recipe": {"bandpass": {"enabled": True, "params": {"low": 300.0, "high": 2700.0}}}})
    G.check()
    G.worse()
    assert "voice · narrow + strong NR" in G.banned_recipes
    assert all(n != "voice · narrow + strong NR" for n, _ in eng.hunter._candidates())
    assert not eng.hunter.held


def test_hold_freezes_everything(eng):
    G = eng.guide
    G.set_hold(True)
    assert G.paused and eng.smart.frozen
    G.set_hold(False)
    assert not G.paused and not eng.smart.frozen and eng.tuner._kicked


def test_music_hint_opens_band_and_drops_voice_tools(eng):
    G = eng.guide
    G.set_music(True, 6070)
    assert G.music and not G.speech and G.state()["hint"] == "music"
    assert G.vad_for_chain(0.02) >= 0.3             # NR won't learn held notes as noise
    b = eng.chain.blocks
    assert b["bandpass"].params["low"] <= 100 and b["bandpass"].params["high"] >= 4500 and not b["bandpass"].auto
    assert not b["eq"].enabled and not b["lms"].enabled and not b["neural"].enabled
    assert b["nr"].params["strength"] <= 1.0
    assert eng.smart.program_hint == "music"
    G.set_music(False)
    assert not G.music and b["bandpass"].auto and eng.smart.program_hint is None


def test_speech_and_music_hints_are_exclusive(eng):
    G = eng.guide
    G.set_speech(True, 6070)
    G.set_music(True, 6070)
    assert G.music and not G.speech
    assert eng.chain.blocks["bandpass"].params["high"] >= 4500       # music focus, not the voice band
    G.set_speech(True, 6070)
    assert G.speech and not G.music and eng.chain.blocks["bandpass"].params["high"] == 3000
    G.set_music(False)                              # clearing the other hint changes nothing
    assert G.speech


def test_music_hint_keeps_auto_from_notching_notes_or_drums(eng):
    G = eng.guide
    G.set_music(True, 6070)
    sr = eng.smart
    assert sr.program_hint == "music"
    m = {"kind": "music", "clip": 0.0, "rms_db": -20, "hum_db": 0, "lines": {}, "flatness": 0.1, "snr_db": 20,
         "hets": [{"f": 1200.0, "db": 14.0}], "impulse_rate": 5.0, "fade_db": 1, "tilt_var": 0, "bw_hi": 3000,
         "bw_lo": 200, "tilt_db": -10, "speech_frac": 0.0}
    for k in ("het", "blanker"):
        eng.chain.blocks[k].auto, eng.chain.blocks[k].enabled = True, False
    for _ in range(30):
        sr.update(m)
    assert "het" not in sr.suggest and "blanker" not in sr.suggest


def test_music_hint_ends_on_frequency_change(eng):
    G = eng.guide
    G.set_music(True, 6070)
    G.tick(9455)
    assert not G.held and eng.smart.program_hint is None


def test_hunter_uses_music_recipes_under_music_hint(eng):
    G = eng.guide
    G.set_music(True, 6070)
    names = [n for n, _ in eng.hunter._candidates()]
    while eng.hunter.recipe_i < 10 and len(names) < 4:
        more = [n for n, _ in eng.hunter._candidates()]
        if not more:
            break
        names += more
    assert names and all(n.startswith("music") for n in names)


def test_time_station_auto_engages_protects_tones_and_ends_on_retune(eng):
    from dxhq.audio.hunter import TIME_TONES
    eng.guide.tick(10000)
    g = eng.guide.state()
    assert g["time"] and g["time_auto"] and g["hint"] == "time"
    assert eng.smart.program_hint == "time" and eng.chain.protect == sorted(TIME_TONES)
    hum = eng.chain.blocks["hum"]
    hum.set_params(mains=60.0, use=[], harmonics=24)
    assert 10 not in hum.harmonic_list() and 20 not in hum.harmonic_list()    # 600 / 1200 Hz left alone
    assert 9 in hum.harmonic_list()
    eng.chain.blocks["tones"].set_params(freqs=[1000.0, 1016.0])
    assert list(eng.chain.blocks["tones"].filters) == [1016.0]               # USB whine still notched, tick kept
    assert not eng.chain.blocks["neural"].enabled and eng.chain.blocks["nr"].params["strength"] <= 0.8
    eng.guide.tick(9420)
    assert not eng.guide.state()["time"] and eng.chain.protect == []


def test_time_station_off_by_you_stays_off_on_that_frequency(eng):
    eng.guide.tick(5000)
    eng.guide.set_time(False, 5000)
    eng.guide.tick(5000)
    assert not eng.guide.state()["time"]
    eng.guide.tick(6000)
    eng.guide.tick(5000)
    assert eng.guide.state()["time"]                                         # re-tuned later: back on


def test_voice_window_opens_narrow_band_then_restores(eng, monkeypatch):
    import dxhq.audio.guide as gm
    monkeypatch.setattr(gm.time, "time", lambda: 1_700_000_052.5 - (1_700_000_052.5 % 60) + 20.0)   # not a voice second
    eng.guide.tick(10000)
    bp = eng.chain.blocks["bandpass"]
    bp.set_params(low=800.0, high=1400.0)            # a tick-band recipe
    eng.guide.manual()
    monkeypatch.setattr(gm.time, "time", lambda: 1_700_000_052.5 - (1_700_000_052.5 % 60) + 52.5)
    eng.guide.tick(10000)
    assert (bp.params["low"], bp.params["high"]) == (300.0, 2800.0) and eng.guide.state()["voice_window"]
    monkeypatch.setattr(gm.time, "time", lambda: 1_700_000_052.5 - (1_700_000_052.5 % 60) + 61.0)
    eng.guide.tick(10000)
    assert (bp.params["low"], bp.params["high"]) == (800.0, 1400.0) and not eng.guide.state()["voice_window"]
    assert not eng.guide.journal or not any("bandpass" in c for j in eng.guide.journal for c in j["changes"]
                                            if j["source"] == "AUTO module")


def test_try_new_then_worse_bans_it_and_better_keeps_it(eng):
    r = eng.guide.try_new()
    name = r["tried"]
    assert name and eng.hunter.current["name"] == name
    assert eng.guide.journal[0]["source"] == f"HUNT (TRY NEW): {name}"
    eng.guide.worse()
    assert name in eng.guide.banned_recipes and eng.hunter.current is None
    r2 = eng.guide.try_new()
    assert r2["tried"] != name
    eng.guide.better()
    assert eng.hunter.keep_until > 0 and eng.hunter.best["name"] == r2["tried"]


def test_try_new_skips_a_recipe_identical_to_the_rack(eng):
    eng.guide.time_mode = "focus"              # no TIME FILTER: the plain time focus equals that recipe
    eng.guide.tick(10000)                      # TIME STATION focus ≈ 'time · voice band + gentle NR'
    r = eng.guide.try_new()
    assert r["tried"] != "time · voice band + gentle NR"
    assert eng.guide.journal[0]["source"].startswith("HUNT (TRY NEW)")      # audible, so WORSE undoes the try
