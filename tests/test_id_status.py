"""Uncertain IDs: tentative/unidentified entries are kept but not counted; language steers Identify."""
from datetime import datetime, timezone

import pytest


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from sqlmodel import SQLModel, create_engine
    import dxhq.db as dbm
    eng = create_engine(f"sqlite:///{tmp_path / 't.db'}", connect_args={"check_same_thread": False})
    monkeypatch.setattr(dbm, "ENGINE", eng)
    SQLModel.metadata.create_all(eng)
    return dbm


def test_id_status_rules():
    from dxhq.api_data import _id_status
    assert _id_status({"station": "X", "verified": True}) == "verified"
    assert _id_status({"station": "X"}) == "probable"
    assert _id_status({"station": "X", "id_status": "tentative"}) == "tentative"
    assert _id_status({"station": ""}) == "unidentified"
    assert _id_status({"station": "X", "id_status": "bogus"}) == "probable"


def test_language_mapping_and_match():
    from dxhq.api_data import _lang_match, _lang_name
    assert _lang_name("pt") == "Portuguese"
    assert _lang_name("Spanish") == "Spanish"
    assert _lang_match("Portuguese", "Portuguese") is True
    assert _lang_match("Portuguese", "English") is False
    assert _lang_match("Chinese", "Mandarin (Standard Chinese)") is True
    assert _lang_match("English", "") is None


def test_identify_language_breaks_tie(db):
    from dxhq.api_data import identify
    from dxhq.db import Schedule, session
    with session() as s:
        for st, lang in (("Station PT", "Portuguese"), ("Station EN", "English")):
            s.add(Schedule(source="test", freq_khz=9455, start_utc=0, end_utc=2400, station=st, language=lang,
                           site="Okeechobee", lat=27.46, lon=-80.93))
        s.commit()
    t = datetime(2026, 11, 30, 23, 30, tzinfo=timezone.utc).isoformat()
    base = identify(9455, t=t)
    assert abs(base[0]["confidence"] - base[1]["confidence"]) < 0.01          # equal odds without language
    r = identify(9455, language="pt", lang_prob=0.9, t=t)
    assert r[0]["station"] == "Station PT" and r[0]["lang_match"] is True
    b = base[0]["confidence"]                       # ×1.8 vs ×0.35 (confidence is capped at 100, and the base
    assert r[0]["confidence"] >= min(100.0, b * 1.8) - 0.2      # depends on today's space weather)
    assert abs(r[1]["confidence"] - b * 0.35) < 0.2
    weak = identify(9455, language="pt", lang_prob=0.3, t=t)                    # unsure detection: boost only, no penalty
    en = next(c for c in weak if c["station"] == "Station EN")
    assert en["confidence"] == pytest.approx(next(c for c in base if c["station"] == "Station EN")["confidence"])


def test_tentative_not_counted(db, monkeypatch):
    import dxhq.api_data as api
    from dxhq.db import LogEntry, Wish, session
    with session() as s:
        s.add(LogEntry(freq_khz=9455, station="A", country="USA", id_status="probable"))
        s.add(LogEntry(freq_khz=9455, station="B", country="ARG", id_status="tentative"))
        s.add(LogEntry(freq_khz=6180, station="", id_status="unidentified"))
        s.add(Wish(station="B"))
        s.commit()
    st = api.log_stats()
    assert st["total"] == 3 and st["counted"] == 1 and st["stations"] == 1 and st["countries"] == 1
    assert st["by_status"]["tentative"] == 1
