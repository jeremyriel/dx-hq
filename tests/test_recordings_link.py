"""Auto-linking of recordings to log entries (in-memory database; never touches data/dxhq.db)."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from sqlmodel import Session, SQLModel, create_engine

import dxhq.api_data as ad
from dxhq.audio.analysis import Analyzer
from dxhq.db import LogEntry, Recording

T = datetime(2026, 12, 1, 4, 20, tzinfo=timezone.utc)


@pytest.fixture()
def mem(monkeypatch):
    eng = create_engine("sqlite://")
    SQLModel.metadata.create_all(eng)
    monkeypatch.setattr(ad, "session", lambda: Session(eng))
    return eng


def add(eng, *objs):
    with Session(eng) as s:
        for o in objs:
            s.add(o)
        s.commit()


def test_links_recording_to_nearest_log_on_same_frequency(mem):
    add(mem,
        LogEntry(id=1, ts_utc=T + timedelta(minutes=1), freq_khz=6060, station="Radio Marti"),
        LogEntry(id=2, ts_utc=T + timedelta(minutes=4), freq_khz=6060, station="Radio Marti"),
        LogEntry(id=3, ts_utc=T + timedelta(minutes=1), freq_khz=9500, station="Other"),
        Recording(id=10, path="a.flac", started=T, duration_s=40, freq_khz=6060.0),               # -> log 1
        Recording(id=11, path="b.flac", started=T + timedelta(minutes=3, seconds=30), duration_s=30, freq_khz=6060.0),  # -> log 2
        Recording(id=12, path="c.flac", started=T - timedelta(hours=2), duration_s=30, freq_khz=6060.0))           # too far
    links = dict(ad.link_recordings())
    assert links == {10: 1, 11: 2}
    assert ad.link_recordings() == []            # idempotent


def test_manual_link_is_kept_and_frequency_tolerance(mem):
    add(mem, LogEntry(id=1, ts_utc=T, freq_khz=6060, station="X"),
        Recording(id=1, path="a.flac", started=T, duration_s=30, freq_khz=6062.0),             # within ±2 kHz
        Recording(id=2, path="b.flac", started=T, duration_s=30, freq_khz=6065.0),             # outside
        Recording(id=3, path="c.flac", started=T, duration_s=30, freq_khz=6060.0, log_id=99))  # already linked
    assert dict(ad.link_recordings()) == {1: 1}


def test_spoken_word_with_pauses_is_speech():
    a = Analyzer(48000)
    rng = np.random.default_rng(0)
    m = None
    for i in range(750):                         # 1.5 s phrases, 3.5 s pauses: speech only 30 % of the time
        on = (i % 250) < 75
        a.vad_prob = 0.9 if on else 0.05
        t = np.arange(960) / 48000
        x = 0.003 * rng.standard_normal(960) + (0.05 * np.sin(2 * np.pi * 300 * t) if on else 0)
        m = a.feed(x) or m
    assert m["speech_10s"] >= 0.25 and m["kind"] == "speech"
