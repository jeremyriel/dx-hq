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
