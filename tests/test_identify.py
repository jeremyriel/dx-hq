"""Identify path verdicts and deterministic re-prediction of edited log entries."""
import json
from datetime import datetime, timezone

from dxhq.api_data import _path_verdict, _recompute_prediction
from dxhq.db import LogEntry
from dxhq.prop.model import predict

HOME = (41.87, -87.65)   # UIC, Chicago (the demo station)
NIGHT = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)
NOON = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)


def test_havana_6180_at_night_is_open():
    p = predict(23.0, -82.5, *HOME, 6180, NIGHT, 103, 1.3, None, detail=True)
    v = _path_verdict(p, 6180)
    assert v["state"] == "OPEN" and "ionosphere open" in v["text"]


def test_above_muf_is_closed_for_that_frequency():
    p = predict(23.0, -82.5, *HOME, 21600, NIGHT, 103, 1.3, None, detail=True)
    v = _path_verdict(p, 21600)
    assert v["state"] in ("CLOSED", "MARGINAL") and "above the path MUF" in v["text"]


def test_mw_daytime_skywave_not_open():
    # 1000 km MW path at local noon: D-layer absorption kills skywave
    p = predict(36.0, -98.0, *HOME, 1000, NOON, 103, 1.3, None, detail=True)
    assert _path_verdict(p, 1000)["state"] != "OPEN"


def test_verdict_without_coordinates():
    assert _path_verdict(None, 6180)["state"] == "UNKNOWN"


def test_station_plan_fallback_windows_and_best_slot(monkeypatch):
    import dxhq.api_data as ad
    monkeypatch.setattr(ad, "home", lambda: HOME)
    monkeypatch.setattr(ad, "conditions", lambda: {"sfi": 103.0, "kp": 1.3, "xray": None})
    monkeypatch.setattr(ad.space, "ionos", lambda *a, **k: [])
    p = ad.station_plan("", 23.0, -82.5, 6180, None, hours=24)      # no schedule: assumed always on air
    assert p["assumed_always_on"] and len(p["slots"]) == 48
    b = p["best"]
    assert b and b["band"] == "49m" and b["score"] == max(s["score"] for s in p["slots"])
    for w in p["windows"]:                                            # every window slot is on air and open/marginal
        assert w["band"] == "49m" and w["quality"] in ("OPEN", "MARGINAL")
    # the night side of the day must be open on 49 m for this path
    assert any(w["quality"] == "OPEN" for w in p["windows"])


def test_recompute_uses_stored_space_weather_deterministically():
    cond = {"space": {"summary": {"sfi": 103, "kp": 1.3}}, "home": {"lat": HOME[0], "lon": HOME[1]}}
    e = LogEntry(ts_utc=NIGHT, freq_khz=6180, band="49m", station="X", lat=23.0, lon=-82.5, schedule_id=None,
                 distance_km=2142, bearing=161, conditions_json=json.dumps(cond))
    c1, c2 = json.loads(e.conditions_json), json.loads(e.conditions_json)
    _recompute_prediction(e, c1)
    _recompute_prediction(e, c2)
    assert c1["prediction"]["recomputed_after_edit"] and c1["pred_score"] == c2["pred_score"]   # same inputs, same answer
    direct = predict(23.0, -82.5, *HOME, 6180, NIGHT, 103, 1.3, None)
    assert c1["pred_score"] == direct["score"]
    e.lat = e.lon = None
    _recompute_prediction(e, c1)
    assert c1["pred_score"] is None
