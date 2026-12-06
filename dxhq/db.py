"""SQLite models (SQLModel)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Index, event
from sqlmodel import Field, Session, SQLModel, create_engine, select  # noqa: F401

from .config import DATA

ENGINE = create_engine(f"sqlite:///{DATA / 'dxhq.db'}", connect_args={"check_same_thread": False, "timeout": 20})


@event.listens_for(ENGINE, "connect")
def _sqlite_pragmas(dbapi_conn, _rec) -> None:
    """WAL lets the page read while background threads (quality samples, learner, ranking) write."""
    cur = dbapi_conn.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=20000")
    finally:
        cur.close()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Schedule(SQLModel, table=True):
    """A broadcast schedule entry from EiBi / Aoki / HFCC / FCC / user."""
    id: Optional[int] = Field(default=None, primary_key=True)
    source: str = Field(index=True)
    freq_khz: float = Field(index=True)
    start_utc: int = 0          # HHMM
    end_utc: int = 2400         # HHMM
    days: str = ""              # "" = daily, else e.g. "1-5" or "Sa"
    station: str = ""
    country: str = ""           # ITU code or name
    language: str = ""
    target: str = ""
    site: str = ""
    lat: Optional[float] = None
    lon: Optional[float] = None
    power_kw: Optional[float] = None
    remarks: str = ""

    __table_args__ = (Index("ix_sched_freq_time", "freq_khz", "start_utc"),)


class AntennaProfile(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    kind: str = ""                  # radio_templates.ANTENNA_TYPES key (wire, loop_active, telescopic, ...)
    length_m: Optional[float] = None
    wire_ft: Optional[float] = None
    unun: str = ""
    coax_ft: Optional[float] = None
    choke: bool = False
    ground: str = ""
    notes: str = ""
    active: bool = False


class LogEntry(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    ts_utc: datetime = Field(default_factory=utcnow, index=True)
    freq_khz: float = Field(index=True)
    band: str = ""
    station: str = ""
    country: str = ""
    language: str = ""
    site: str = ""
    lat: Optional[float] = None
    lon: Optional[float] = None
    distance_km: Optional[float] = None
    bearing: Optional[float] = None
    sinpo: str = ""
    sqi: Optional[float] = None
    notes: str = ""
    settings_json: str = "{}"
    conditions_json: str = "{}"     # full environment snapshot (see snapshot.py)
    antenna_id: Optional[int] = None
    schedule_id: Optional[int] = None
    verified: bool = False
    logger: str = Field(default="", index=True)      # who logged it (DX-HQ is shared by several listeners)
    # how sure the ID is: verified | probable | tentative | unidentified. Only verified/probable count in totals.
    id_status: str = Field(default="probable", index=True)
    alternates_json: str = "[]"                      # other stations it could have been [{station, schedule_id, confidence, language, ...}]
    language_heard: str = ""                         # language detected/heard (e.g. "pt (Whisper 92%)")


class Recording(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    path: str
    started: datetime = Field(default_factory=utcnow)
    duration_s: float = 0
    freq_khz: Optional[float] = None
    station: str = ""
    notes: str = ""
    log_id: Optional[int] = Field(default=None, index=True)
    processed: bool = True
    transcript: str = ""
    language: str = ""
    snapshot_json: str = "{}"


class RadioPreset(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    settings_json: str = "{}"


class QualitySample(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    ts: datetime = Field(default_factory=utcnow, index=True)
    freq_khz: Optional[float] = None
    band: str = ""
    sqi: float = 0
    snr_db: float = 0
    noise_db: float = 0
    settings_json: str = "{}"
    antenna_id: Optional[int] = None


class Wish(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    station: str
    freq_khz: Optional[float] = None
    country: str = ""
    lat: Optional[float] = None
    lon: Optional[float] = None
    notes: str = ""
    schedule_id: Optional[int] = None
    achieved: bool = False
    added: datetime = Field(default_factory=utcnow)


class CheckAttempt(SQLModel, table=True):
    """A re-check attempt for a previously logged station."""
    id: Optional[int] = Field(default=None, primary_key=True)
    log_id: int = Field(index=True)
    logger: str = ""
    ts: datetime = Field(default_factory=utcnow)
    heard: bool = False
    sqi: Optional[float] = None
    pred_score: Optional[float] = None
    notes: str = ""
    snapshot_json: str = "{}"


class Experiment(SQLModel, table=True):
    """Guided A/B knob experiment result."""
    id: Optional[int] = Field(default=None, primary_key=True)
    ts: datetime = Field(default_factory=utcnow)
    freq_khz: Optional[float] = None
    band: str = ""
    control: str = ""
    change: str = ""
    baseline_sqi: float = 0
    after_sqi: float = 0
    kept: bool = False


class TuneSample(SQLModel, table=True):
    """One learning sample: a setting (filter parameter or radio knob) tried in a context and how much it helped.
    Sources: 'tuner' (SELF-TUNE A/B), 'knob' (detected / confirmed radio knob move), 'ab' (guided A/B),
    'raw_pref' (operator preferred RAW), 'ai_ear' (Whisper intelligibility)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    ts: datetime = Field(default_factory=utcnow, index=True)
    source: str = ""
    freq_khz: Optional[float] = None
    band: str = Field(default="", index=True)
    hour_utc: float = 0
    solar_hour: float = 0
    sfi: Optional[float] = None
    kp: Optional[float] = None
    noise_db: Optional[float] = None
    snr_db: Optional[float] = None
    fade_period_s: Optional[float] = None
    impulse_rate: Optional[float] = None
    rf_gain: Optional[float] = None
    bass: Optional[float] = None
    treble: Optional[float] = None
    tone: Optional[float] = None
    volume: Optional[float] = None
    param: str = Field(default="", index=True)    # e.g. "nr.strength" or "knob.treble"
    value: float = 0                              # chosen value (or +1/-1 for a knob direction)
    delta: float = 0                              # improvement (score / SQI points); negative = worse


class Meta(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value: str = ""


def init_db() -> None:
    SQLModel.metadata.create_all(ENGINE)
    _migrate()


def _migrate() -> None:
    """Add columns introduced by newer versions to existing tables (SQLite ALTER TABLE ADD COLUMN)."""
    from sqlalchemy import inspect, text
    insp = inspect(ENGINE)
    with ENGINE.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have:
                    ctype = col.type.compile(dialect=ENGINE.dialect)
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ctype}'))


def session() -> Session:
    return Session(ENGINE)


def get_meta(key: str, default: str = "") -> str:
    with session() as s:
        m = s.get(Meta, key)
        return m.value if m else default


def set_meta(key: str, value: str) -> None:
    with session() as s:
        m = s.get(Meta, key) or Meta(key=key)
        m.value = value
        s.add(m)
        s.commit()


def band_for(freq_khz: float) -> str:
    """Broadcast band name for a frequency."""
    f = freq_khz
    if f < 520:
        return "LW"
    if f <= 1710:
        return "MW"
    bands = [(2300, 2495, "120m"), (3200, 3400, "90m"), (3900, 4000, "75m"), (4750, 5060, "60m"),
             (5900, 6200, "49m"), (7200, 7450, "41m"), (9400, 9900, "31m"), (11600, 12100, "25m"),
             (13570, 13870, "22m"), (15100, 15800, "19m"), (17480, 17900, "16m"), (18900, 19020, "15m"),
             (21450, 21850, "13m"), (25670, 26100, "11m")]
    for lo, hi, name in bands:
        if lo <= f <= hi:
            return name
    return "SW" if f < 30000 else "VHF"
