"""DATABASE page: on-air windows, best chance ("possibility") and open windows."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from dxhq import api_data


def row(start, end, days="", lat=45.0, lon=10.0, freq=9570.0):
    return SimpleNamespace(start_utc=start, end_utc=end, days=days, lat=lat, lon=lon, freq_khz=freq,
                           power_kw=100.0, target="")


@pytest.fixture(autouse=True)
def fresh_memo():
    api_data._win_memo["v"].clear()
    yield
    api_data._win_memo["v"].clear()


def fake_scores(monkeypatch, fn):
    monkeypatch.setattr(api_data, "score_row", lambda r, t, detail=False: {"score": fn(t), "reasons": []})


T = datetime(2026, 12, 2, 10, 7, tzinfo=timezone.utc)      # a Wednesday


def test_later_broadcast_gets_next_on_best_and_clamped_open_window(monkeypatch):
    fake_scores(monkeypatch, lambda t: 40.0)
    w = api_data.window_info(row(1200, 1250), T, 6)
    assert w["next_on_utc"].startswith("2026-12-02T12:00")
    assert w["best"] == 40.0
    assert w["open_from_utc"].startswith("2026-12-02T12:00")
    assert w["open_to_utc"].startswith("2026-12-02T12:50")   # not past the broadcast end


def test_not_on_air_in_window(monkeypatch):
    fake_scores(monkeypatch, lambda t: 80.0)
    w = api_data.window_info(row(2000, 2100), T, 3)
    assert w["next_on_utc"] is None and w["best"] is None and w["open_from_utc"] is None


def test_weak_all_the_way_has_best_but_no_open_window(monkeypatch):
    fake_scores(monkeypatch, lambda t: 4.0)
    w = api_data.window_info(row(1000, 1400), T, 6)
    assert w["best"] == 4.0 and w["open_from_utc"] is None
    assert w["next_on_utc"] == T.isoformat()                  # on air now


def test_best_time_is_when_the_path_peaks(monkeypatch):
    fake_scores(monkeypatch, lambda t: 60.0 if t.hour == 15 else 5.0)
    w = api_data.window_info(row(1000, 1800), T, 12)
    assert w["best"] == 60.0 and datetime.fromisoformat(w["best_utc"]).hour == 15
    assert datetime.fromisoformat(w["open_from_utc"]).hour == 15


def test_day_filter_respected(monkeypatch):
    fake_scores(monkeypatch, lambda t: 50.0)
    assert api_data.window_info(row(1200, 1300, days="Sa"), T, 6)["next_on_utc"] is None   # Wednesday
    assert api_data.window_info(row(1200, 1300, days="We"), T, 6)["next_on_utc"] is not None
