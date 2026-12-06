from datetime import datetime, timezone

from dxhq.data.eibi import parse_coord, parse_readme, resolve_site
from dxhq.data.fcc_am import parse as fcc_parse
from dxhq.geo import bearing_deg, haversine_km, maidenhead
from dxhq.prop.model import day_matches, predict, schedule_on_air

HOME = (39.8, -98.6)   # central US


def t(h):
    return datetime(2026, 12, 1, h, 0, tzinfo=timezone.utc)


def test_geodesy():
    assert abs(haversine_km(51.5, -0.13, 40.71, -74.0) - 5570) < 30   # London - New York
    assert abs(bearing_deg(51.5, -0.13, 40.71, -74.0) - 288) < 2
    assert maidenhead(39.1, -94.6) == "EM29qc"


def test_mw_night_beats_day():
    night = predict(40.56, -79.95, *HOME, 1020, t(6), sfi=100, kp=1, power_kw=50)   # ~midnight local
    day = predict(40.56, -79.95, *HOME, 1020, t(18), sfi=100, kp=1, power_kw=50)    # ~noon local
    assert night["score"] > 60 and day["score"] < 10


def test_high_sw_day_beats_night():
    day = predict(52.6, 12.9, *HOME, 15400, t(15), sfi=110, kp=1, target="NAm")
    night = predict(52.6, 12.9, *HOME, 15400, t(5), sfi=110, kp=1, target="NAm")
    assert day["score"] > night["score"] + 30


def test_storm_penalises_polar_path():
    calm = predict(59.0, 10.0, *HOME, 9650, t(4), sfi=100, kp=1)
    storm = predict(59.0, 10.0, *HOME, 9650, t(4), sfi=100, kp=8)
    assert storm["score"] < calm["score"] and storm["kp_loss"] > 5


def test_schedule_matching():
    assert day_matches("Mo-Fr", datetime(2026, 12, 2, tzinfo=timezone.utc))      # Wednesday
    assert not day_matches("Sa,Su", datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert day_matches("67", datetime(2026, 12, 5, tzinfo=timezone.utc))          # Saturday
    assert schedule_on_air(2300, 100, "", datetime(2026, 12, 2, 0, 30, tzinfo=timezone.utc))
    assert not schedule_on_air(1400, 1500, "", datetime(2026, 12, 2, 16, 0, tzinfo=timezone.utc))


README = """   I) Language codes.
   E     English: 1.5b [eng]
   S     Spanish: 500m [spa]
   II) Country codes.
   USA  United States of America
   UZB  Uzbekistan
   III) Target-area codes.
   NAm - North America
   IV) Transmitter site codes.
   USA: g-Greenville, NC 35N28-77W12
        jc-Jim Creek, WA 48N12-121W55
   UZB: Tashkent 41N13-69E09
   V) End
"""


def test_eibi_readme_and_sites():
    m = parse_readme(README)
    assert m["languages"]["E"] == "English" and m["countries"]["UZB"] == "Uzbekistan" and m["targets"]["NAm"] == "North America"
    assert abs(m["sites"]["USA"]["g"]["lat"] - 35.4667) < 1e-3
    name, lat, lon = resolve_site("/UZB", "USA", m["sites"])
    assert "Tashkent" in name and abs(lon - 69.15) < 0.01
    assert resolve_site("jc", "USA", m["sites"])[2] < -121
    assert parse_coord("52N38'55\"-12E54'33\"") == (52.6486, 12.9092)


def test_fcc_parse():
    line = ("|KDKA        |1020  kHz |AM |    |UNL |Unlimited           |A  |A  |LIC    |PITTSBURGH               |PA |US |BL-1 |50.0   kW |"
            "           |H       |-       |25443      |N |40 |33 |33.2  |W |79  |57 |10.2  |AUDACY |   0.00 km |")
    rows = fcc_parse(line)
    assert rows[0]["station"] == "KDKA" and rows[0]["power_kw"] == 50.0 and abs(rows[0]["lon"] + 79.95) < 0.01
