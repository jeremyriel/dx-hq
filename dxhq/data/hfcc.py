"""HFCC importer: the High Frequency Coordination Conference public operational schedule.

The HFCC (hfcc.org) publishes the coordinated global HF broadcast schedule every season as a zip:
    http://www.hfcc.org/data/<season>/<season>allx2.zip     e.g. b26/b26allx2.zip
It holds a fixed-width schedule (`<SEASON>all00.TXT`) plus reference tables (`site.txt` with coordinates,
`broadcas.txt` broadcaster names, `language.txt`, `admin.txt`). This is what broadcasters actually filed, so it
adds transmitter power and antenna azimuth (beam direction) that the other lists usually lack.

Notes on the format (ruler in the file header):
    FREQ STRT STOP CIRAF-ZONES LOC POWR AZIMUTH SLW ANT DAYS FDATE TDATE MOD AFRQ LANGUAGE ADM BRC FMO REQ# ...
    - DAYS uses the ITU convention 1 = Sunday ... 7 = Saturday (converted here to DX-HQ's 1 = Monday digits).
    - FDATE/TDATE (ddmmyy) give the validity period of each line.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

import httpx

from ..config import CACHE

BASE = "http://www.hfcc.org/data/"
UA = {"User-Agent": "DX-HQ/1.0 (shortwave listening app; schedule import)"}


def season_codes(today: date | None = None) -> list[str]:
    """Candidate HFCC season codes for today, newest first (A = last Sunday of March, B = last Sunday of October)."""
    d = today or datetime.now(timezone.utc).date()
    yy = d.year % 100
    if d.month >= 11 or (d.month == 10 and d.day >= 25):
        cur = [f"b{yy:02d}"]
    elif d.month >= 4 or (d.month == 3 and d.day >= 25):
        cur = [f"a{yy:02d}"]
    else:
        cur = [f"b{(yy - 1) % 100:02d}"]
    # around season changes the new file may not exist yet: also try the neighbours
    s = cur[0]
    prev = f"a{s[1:]}" if s[0] == "b" else f"b{(int(s[1:]) - 1) % 100:02d}"
    nxt = f"b{s[1:]}" if s[0] == "a" else f"a{(int(s[1:]) + 1) % 100:02d}"
    return [nxt, s, prev] if (d.month in (3, 10) and d.day >= 20) else [s, prev]


def _coord(text: str) -> float | None:
    """'43N17' / '077E00' -> decimal degrees."""
    m = re.match(r"\s*(\d{1,3})([NSEW])(\d{2})", text or "")
    if not m:
        return None
    v = int(m.group(1)) + int(m.group(3)) / 60
    return -v if m.group(2) in "SW" else v


def sunday_days_to_monday(days: str) -> str:
    """ITU/HFCC/Aoki day digits (1=Sun..7=Sat, ranges like '2-6' or '124-7') -> DX-HQ digits (1=Mon..7=Sun).
    Every day of the week -> '' (daily)."""
    d = (days or "").strip()
    if not d:
        return ""
    sun: set[int] = set()
    for part in d.replace(" ", "").split(","):
        i = 0
        while i < len(part):
            c = part[i]
            if c.isdigit():
                if i + 2 < len(part) and part[i + 1] == "-" and part[i + 2].isdigit():
                    a, b = int(c), int(part[i + 2])
                    x = a
                    while True:
                        sun.add(x)
                        if x == b:
                            break
                        x = x % 7 + 1
                    i += 3
                    continue
                sun.add(int(c))
            i += 1
    sun &= set(range(1, 8))
    if not sun or len(sun) == 7:
        return ""
    mon = sorted(((x + 5) % 7) + 1 for x in sun)   # Sun(1)->7, Mon(2)->1, ..., Sat(7)->6
    return "".join(str(x) for x in mon)


def _ref_table(text: str, code_width: int) -> dict[str, str]:
    out = {}
    for ln in text.splitlines():
        if not ln.strip() or ln.lstrip().startswith(";") or ln.startswith("﻿;"):
            continue
        out[ln[:code_width].strip()] = ln[code_width:].strip()
    return out


def parse_zip(data: bytes, country_names: dict[str, str] | None = None) -> tuple[list[dict], dict]:
    z = zipfile.ZipFile(io.BytesIO(data))
    names = {n.lower(): n for n in z.namelist()}
    read = lambda n: z.read(names[n]).decode("latin-1")   # noqa: E731
    sched_name = next(n for n in z.namelist() if re.match(r"[ab]\d\dall00\.txt$", n, re.I))
    sites = {}
    for ln in read("site.txt").splitlines():
        if not ln.strip() or ln.startswith(";"):
            continue
        code, name, adm = ln[0:3].strip(), ln[4:34].strip(), ln[35:38].strip()
        lat, lon = _coord(ln[39:44]), _coord(ln[45:51])
        sites[code] = {"name": name, "adm": adm, "lat": lat, "lon": lon}
    brc = _ref_table(read("broadcas.txt"), 3)
    langs = {}
    for ln in read("language.txt").splitlines():
        s = ln.lstrip("﻿")
        if s.strip() and not s.startswith(";"):
            langs[s[:3].strip()] = s[4:].strip()
    admins = {}
    for ln in read("admin.txt").splitlines():
        if ln.strip() and not ln.startswith(";"):
            admins[ln[:3].strip()] = ln[4:54].strip()
    countries = {**admins, **(country_names or {})}
    today = datetime.now(timezone.utc).date()
    rows = []
    for ln in read(sched_name.lower()).splitlines():
        if not ln.strip() or ln.startswith(";") or len(ln) < 120:
            continue
        try:
            f = float(ln[0:5])
            start, end = int(ln[6:10]), int(ln[11:15])
        except ValueError:
            continue
        loc = ln[47:50].strip()
        power = ln[51:55].strip()
        azi = ln[56:63].strip()
        days = ln[72:79].strip()
        fdate, tdate = ln[80:86].strip(), ln[87:93].strip()
        lang = ln[102:112].strip()
        adm = ln[113:116].strip()
        b = ln[117:120].strip()
        try:   # skip lines whose validity period has already ended
            if tdate and datetime.strptime(tdate, "%d%m%y").date() < today:
                continue
        except ValueError:
            pass
        site = sites.get(loc, {})
        try:
            az = int(azi.split()[0]) if azi and azi.split()[0].isdigit() else None
        except ValueError:
            az = None
        lang_name = langs.get(lang, lang)
        rows.append({
            "source": "HFCC", "freq_khz": f, "start_utc": start, "end_utc": 2400 if end == 0 and start > 0 else end,
            "days": sunday_days_to_monday(days), "station": brc.get(b, b),
            "country": countries.get(adm, adm), "language": lang_name,
            "target": (f"AZ{az}" if az else "") + (f" CIRAF {ln[16:46].strip()}" if ln[16:46].strip() else ""),
            "site": site.get("name", loc), "lat": site.get("lat"), "lon": site.get("lon"),
            "power_kw": float(power) if power.replace(".", "").isdigit() else None,
            "remarks": f"HFCC {b}/{adm} {loc} {ln[64:67].strip()}° slew ant {ln[68:71].strip()} {fdate}-{tdate}".strip(),
        })
    meta = {"file": sched_name, "sites": len(sites), "header": read(sched_name.lower()).splitlines()[0].strip("; ")}
    (CACHE / "hfcc_sites.json").write_text(json.dumps(sites), encoding="utf-8")
    (CACHE / "hfcc_languages.json").write_text(json.dumps(langs), encoding="utf-8")
    return rows, meta


def _country_names() -> dict[str, str]:
    p = CACHE / "eibi_codes.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("countries", {})
    except Exception:  # noqa: BLE001
        return {}


def fetch(force: bool = False) -> tuple[list[dict], dict]:
    cached = sorted(CACHE.glob("hfcc_*allx2.zip"))
    data, used = None, None
    for code in season_codes():
        path = CACHE / f"hfcc_{code}allx2.zip"
        if path.exists() and not force:
            data, used = path.read_bytes(), code
            break
        try:
            with httpx.Client(follow_redirects=True, timeout=120, headers=UA) as c:
                r = c.get(f"{BASE}{code}/{code}allx2.zip")
            if r.status_code == 200 and r.content[:2] == b"PK":
                path.write_bytes(r.content)
                data, used = r.content, code
                break
        except httpx.HTTPError:
            continue
    if data is None and cached:          # offline: last good copy
        data, used = cached[-1].read_bytes(), cached[-1].stem.split("_")[1][:3]
    if data is None:
        raise RuntimeError("HFCC schedule not available (no network and no cached copy)")
    rows, meta = parse_zip(data, _country_names())
    return rows, {**meta, "season": used.upper(), "url": f"{BASE}{used}/{used}allx2.zip"}


def site_gazetteer() -> dict[str, dict]:
    """HFCC transmitter sites (code -> name/adm/lat/lon) from the last import, for other importers."""
    try:
        return json.loads((CACHE / "hfcc_sites.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


if __name__ == "__main__":
    import sys
    rows, meta = parse_zip(Path(sys.argv[1]).read_bytes())
    print(meta, len(rows))
    for r in rows[:5]:
        print(r)
