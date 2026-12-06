"""FCC AM Query importer (North American mediumwave: US + notified Canadian/Mexican/Caribbean stations)."""
from __future__ import annotations

import httpx

from ..config import CACHE

URL = ("https://transition.fcc.gov/fcc-bin/amq?call=&arn=&state=&city=&freq=530&fre2=1710&type=3&facid=&class="
       "&list=4&NS=N&LA=DD&EW=W&LO=DD&size=9&dist=&dlat2=&mlat2=&slat2=&dlon2=&mlon2=&slon2=")
HOURS = {"UNL": (0, 2400, "Unlimited (day+night)"), "DAY": (0, 2400, "Daytime only"),
         "NIG": (0, 2400, "Night pattern"), "CH": (0, 2400, "Critical hours")}


def _dms(d: str, m: str, s: str, hemi: str) -> float | None:
    try:
        v = float(d) + float(m) / 60 + float(s) / 3600
    except ValueError:
        return None
    return -v if hemi.strip() in ("S", "W") else v


def parse(text: str) -> list[dict]:
    seen: dict[tuple, dict] = {}
    for line in text.splitlines():
        f = [c.strip() for c in line.split("|")]
        if len(f) < 28 or not f[1]:
            continue
        try:
            freq = float(f[2].split()[0])
        except (ValueError, IndexError):
            continue
        status = f[9]
        if status not in ("LIC", "STA"):
            continue
        lat = _dms(f[20], f[21], f[22], f[19])
        lon = _dms(f[24], f[25], f[26], f[23])
        try:
            kw = float(f[14].split()[0])
        except (ValueError, IndexError):
            kw = None
        hours = f[5]
        key = (f[1], freq, hours)
        start, end, label = HOURS.get(hours, (0, 2400, hours))
        country = {"US": "United States", "CA": "Canada", "MX": "Mexico"}.get(f[12], f[12])
        row = {
            "source": "FCC", "freq_khz": freq, "start_utc": start, "end_utc": end, "days": "",
            "station": f[1], "country": country, "language": "", "target": "",
            "site": f"{f[10].title()}, {f[11]}".strip(", "), "lat": lat, "lon": lon, "power_kw": kw,
            "remarks": f"{label}; class {f[7]}; {f[15] or 'ND'}".strip(),
        }
        # keep the highest-power record of duplicates
        if key not in seen or (kw or 0) > (seen[key]["power_kw"] or 0):
            seen[key] = row
    return list(seen.values())


def fetch(force: bool = False) -> tuple[list[dict], dict]:
    path = CACHE / "fcc_am.txt"
    if force or not path.exists():
        with httpx.Client(follow_redirects=True, timeout=180) as c:
            r = c.get(URL, headers={"User-Agent": "Mozilla/5.0 (DX-Monitor)"})
            r.raise_for_status()
            path.write_bytes(r.content)
    return parse(path.read_bytes().decode("latin-1")), {"file": path.name}
