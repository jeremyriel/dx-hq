"""Logbook search: numbers are frequencies (kHz or MHz), words match station / country / notes, all terms must match."""
import pytest


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from sqlmodel import SQLModel, create_engine
    import dxhq.db as dbm
    eng = create_engine(f"sqlite:///{tmp_path / 't.db'}", connect_args={"check_same_thread": False})
    monkeypatch.setattr(dbm, "ENGINE", eng)
    SQLModel.metadata.create_all(eng)
    from dxhq.db import LogEntry, session
    with session() as s:
        for f, st, c in ((5000, "WWV", "USA"), (10000, "WWV", "USA"), (9420, "ERT Voice of Greece", "GRC"),
                         (9420.5, "Unknown", ""), (5950, "WRMI", "USA"), (15000, "WWVH", "HWA")):
            s.add(LogEntry(freq_khz=f, station=st, country=c))
        s.commit()
    return dbm


def found(q):
    from dxhq.api_data import log_list
    return sorted((e["freq_khz"], e["station"]) for e in log_list(q=q))


@pytest.mark.parametrize("q", ["5000", "5000khz", "5000 kHz", "5 MHz", "5mhz"])
def test_frequency_forms(db, q):
    assert found(q) == [(5000.0, "WWV")]


def test_mhz_decimal_and_exact_decimal_khz(db):
    assert [s for _, s in found("9.42")] == ["ERT Voice of Greece", "Unknown"]      # 9420 ± 0.5 kHz
    assert found("9420.5") == [(9420.5, "Unknown")]


def test_words_and_frequency_combine(db):
    assert found("WWV 10000") == [(10000.0, "WWV")]
    assert found("wwv") == [(5000.0, "WWV"), (10000.0, "WWV"), (15000.0, "WWVH")]
    assert found("greece") == [(9420.0, "ERT Voice of Greece")]
    assert found("12345") == []
