"""Several schedule lists: HFCC + Aoki parsing, day conversion, and cross-list merging (no network)."""
import io
import zipfile

from dxhq.data.aoki import fill_from_other_lists, parse_html
from dxhq.data.hfcc import parse_zip, sunday_days_to_monday
from dxhq.data.merge import merge_rows
from dxhq.db import Schedule


def test_sunday_based_days_convert_to_monday_digits():
    assert sunday_days_to_monday("1234567") == ""          # daily
    assert sunday_days_to_monday("23456") == "12345"       # Mon-Fri
    assert sunday_days_to_monday("1") == "7"               # Sunday
    assert sunday_days_to_monday("7") == "6"               # Saturday
    assert sunday_days_to_monday("124-7") == "134567"      # Sun, Mon, Wed-Sat
    assert sunday_days_to_monday("5-3") == "124567"        # Thu..Tue wraps


def _hfcc_zip() -> bytes:
    ruler = ";FREQ STRT STOP CIRAF ZONES                    LOC POWR AZIMUTH SLW ANT DAYS    FDATE  TDATE MOD AFRQ LANGUAGE   ADM BRC FMO REQ# OLD ALT1 ALT2  ALT3  NOTES"
    line = " 9765 0655 1100 61S,62,63W                     RAN   50 35        0 156 1234567 251026 270330 D       Eng        NZL RNZ RNZ  4141                     "
    sites = ";--+\n;Co Site Name                      ADM Lati  Longi\nRAN Rangitaiki                     NZL 38S50 176E25\n"
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("B99all00.TXT", "; B99 ALL\n" + ruler + "\n" + line + "\n")
        z.writestr("site.txt", sites)
        z.writestr("broadcas.txt", ";CO BROADCASTER\nRNZ Radio New Zealand\n")
        z.writestr("language.txt", ";\nEng English\n")
        z.writestr("admin.txt", ";\nNZL New Zealand\n")
    return b.getvalue()


def test_hfcc_fixed_width_parse():
    rows, meta = parse_zip(_hfcc_zip())
    assert len(rows) == 1
    r = rows[0]
    assert (r["freq_khz"], r["start_utc"], r["end_utc"]) == (9765.0, 655, 1100)
    assert r["station"] == "Radio New Zealand" and r["country"] == "New Zealand" and r["language"] == "English"
    assert abs(r["lat"] + 38.833) < 0.01 and abs(r["lon"] - 176.417) < 0.01
    assert r["power_kw"] == 50.0 and r["target"].startswith("AZ35") and r["days"] == ""


AOKI = '''<div class="result-title">7220 R.ROMANIA INT. </div>
<div class="result-data"><span class="mark"></span> <span class="utc">0400-0457</span> <span class="suwsa">23456</span>
<span class="language">Eng</span> <span class="adm">ROU</span> <span class="location"><a href="#">Galbeni-Bac</a></span>
<span class="latitlong"> </span> <span class="power">Power=</span> <span class="azi">Azi=</span> <span class="remarks"></span></div>'''


def test_aoki_parse_and_borrowed_coordinates():
    rows = parse_html(AOKI)
    assert len(rows) == 1
    r = rows[0]
    assert (r["freq_khz"], r["start_utc"], r["end_utc"], r["days"]) == (7220.0, 400, 457, "12345")
    assert r["station"] == "R.ROMANIA INT." and r["language"] == "English" and r["source"] == "Aoki"
    r["lat"] = r["lon"] = None
    other = Schedule(source="EiBi", freq_khz=7220, start_utc=300, end_utc=500, station="Radio Romania International",
                     country=r["country"], lat=46.5, lon=26.9)
    assert fill_from_other_lists(rows, [other]) == 1 and rows[0]["lat"] == 46.5


def _row(src, station, f, s, e, country, lat=None, lon=None, power=None, target=""):
    return Schedule(id=hash((src, station, s)) % 10**6, source=src, station=station, freq_khz=f, start_utc=s, end_utc=e,
                    country=country, lat=lat, lon=lon, power_kw=power, target=target)


def test_merge_same_broadcast_across_lists():
    rows = [
        _row("EiBi", "Radio Romania International", 7220, 400, 500, "Romania", 46.5, 26.9, target="NAm"),
        _row("HFCC", "Radio Romania", 7220, 400, 457, "Romania", 46.53, 26.88, power=300, target="AZ300 CIRAF 4"),
        _row("Aoki", "R.ROMANIA INT.", 7220, 400, 457, "Romania"),
        _row("EiBi", "China Radio Int.", 7220, 400, 500, "China (People's Republic)", 40.0, 116.0),   # different station
        _row("Aoki", "WRMI WRN", 7220, 410, 420, "Romania"),   # a program inside the Romanian block
    ]
    groups = merge_rows(rows)
    assert len(groups) == 2
    ro = groups[0]
    assert ro.sources == ["EiBi", "Aoki", "HFCC"]
    assert ro.row.station == "Radio Romania International"           # readable name
    assert ro.row.power_kw == 300 and ro.row.target.startswith("AZ300")  # HFCC power + beam
    assert (ro.row.start_utc, ro.row.end_utc) == (400, 500)            # detailed listing's own airtime
    assert len(ro.members) == 4


def test_consecutive_blocks_stay_separate():
    rows = [_row("EiBi", "WRMI", 5850, 0, 100, "USA", 27.4, -80.9), _row("EiBi", "WRMI", 5850, 100, 200, "USA", 27.4, -80.9),
            _row("HFCC", "WRMI", 5850, 0, 2400, "USA", 27.4, -80.9)]
    groups = merge_rows(rows)
    assert len(groups) == 2 and (groups[1].row.start_utc, groups[1].row.end_utc) == (100, 200)
