"""Signal tape -> reception capture (used to carry the signal into the log)."""
import numpy as np
import pytest

from dxhq.audio import tape as tp


def _snap(sqi, kind="speech", raw=False):
    spec = list(np.linspace(-60, -100, 384))
    out = list(np.linspace(-62, -110, 384))
    return {"spectrum": spec, "out_spectrum": out, "floor": [-100.0] * 384, "filter_db": [0.0] * 384,
            "spec_fmax": 6000.0, "source": "sim", "raw_mode": raw,
            "metrics": {"sqi": sqi, "snr_db": 25.0, "fade_db": 2.0, "hum_db": 3.0, "impulse_rate": 0.5,
                        "kind": kind, "hets": [{"f": 1470.0}], "bw_lo": 200, "bw_hi": 3800, "mains": 60}}


def test_capture_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "CAPTURES", tmp_path)
    t = tp.SignalTape()
    for i in range(50):
        t.push(_snap(40 + i % 20, "music" if i % 5 == 0 else "speech"))
    cap = t.capture(30, radio={"bandwidth": "narrow", "rf_gain": 7}, dsp={"nr": {"enabled": True}})
    assert (tmp_path / f"{cap['id']}.npz").exists() and (tmp_path / f"{cap['id']}.json").exists()
    assert cap["frames"] == 50 and cap["sqi_min"] == 40 and cap["sqi_max"] == 59
    assert cap["content_main"] == "speech" and cap["content"]["music"] == 0.2
    assert cap["radio"]["bandwidth"] == "narrow" and cap["whistles_hz"] == [1470]
    s = cap["sinpo_suggested"]["code"]
    assert len(s) == 5 and s[0] == "4" and s[1] == "4"      # SNR 25 dB -> S4; one whistle -> I4
    full = tp.load_capture(cap["id"])
    assert len(full["raw"]) == 50 and len(full["raw"][0]) == 384 and len(full["kind_series"]) == 50
    assert full["clean"][0][0] == pytest.approx(-62, abs=0.1)


def test_capture_rejects_bad_ids_and_empty_tape(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "CAPTURES", tmp_path)
    with pytest.raises(FileNotFoundError):
        tp.load_capture("../../config")
    assert not tp.capture_exists("..\\x")
    with pytest.raises(ValueError):
        tp.SignalTape().capture()


def test_capture_window_only_recent(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "CAPTURES", tmp_path)
    t = tp.SignalTape()
    for _ in range(5):
        t.push(_snap(10))
    # age those frames past the window
    t.frames = type(t.frames)([(f[0] - 100, *f[1:]) for f in t.frames], maxlen=t.frames.maxlen)
    t.push(_snap(90))
    cap = t.capture(30)
    assert cap["frames"] == 1 and cap["sqi_avg"] == 90
