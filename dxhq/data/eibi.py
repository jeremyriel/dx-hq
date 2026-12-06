"""EiBi schedule importer (www.eibispace.de).

- discovers the current season file (sked-xNN.csv) from the home page
- parses README.TXT for language, country, target and transmitter-site (lat/lon) tables
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

import httpx

from ..config import CACHE

BASE = "http://www.eibispace.de/"
UA = {"User-Agent": "Mozilla/5.0 (DX-Monitor shortwave logger)"}
COORD = re.compile(r"(\d{1,2})([NS])(\d{2})(?:'(\d{2})\")?-0*(\d{1,3})([EW])(\d{2})(?:'(\d{2})\")?")


def _dms(d: str, m: str, s: str | None, hemi: str) -> float:
    v = int(d) + int(m) / 60 + (int(s) / 3600 if s else 0)
    return -v if hemi in "SW" else v


def parse_coord(text: str) -> tuple[float, float] | None:
    m = COORD.search(text)
    if not m:
        return None
    lat = _dms(m.group(1), m.group(3), m.group(4), m.group(2))
    lon = _dms(m.group(5), m.group(7), m.group(8), m.group(6))
    return round(lat, 4), round(lon, 4)


def parse_readme(text: str) -> dict:
    lines = text.splitlines()
    langs, countries, targets, sites = {}, {}, {}, {}
    section = None
    cur_country = None
    for ln in lines:
        s = ln.strip()
        if re.match(r"^I\) Language codes", s):
            section = "lang"; continue
        if re.match(r"^II\) Country codes", s):
            section = "country"; continue
        if re.match(r"^III\) Target-area codes", s):
            section = "target"; continue
        if re.match(r"^IV\) Transmitter site codes", s):
            section = "site"; continue
        if re.match(r"^V\) ", s):
            section = None
        if not s or section is None:
            continue
        if section == "lang":
            m = re.match(r"^\s{2,4}(-?[A-Za-z0-9]{1,5})\s{2,}([^:\[]+)", ln)
            if m:
                langs[m.group(1)] = m.group(2).strip().rstrip(",")
        elif section == "country":
            m = re.match(r"^\s{2,4}([A-Z0-9]{2,3})\*?\s{2,}(.+)$", ln)
            if m:
                countries[m.group(1)] = m.group(2).strip()
        elif section == "target":
            m = re.match(r"^\s{2,4}(\S+)\s+-\s+(.+)$", ln)
            if m:
                targets[m.group(1)] = m.group(2).strip()
        elif section == "site":
            m = re.match(r"^\s{2,4}([A-Z0-9]{3}):\s*(.*)$", ln)
            rest = None
            if m:
                cur_country = m.group(1)
                rest = m.group(2)
            elif cur_country and re.match(r"^\s{5,}\S", ln):
                rest = s
            if rest is None or cur_country is None:
                continue
            c = parse_coord(rest)
            if not c:
                continue
            mc = re.match(r"^([A-Za-z0-9]{1,3})-(.+)$", rest)
            if mc and COORD.search(mc.group(2)):
                code, name = mc.group(1), mc.group(2)
            else:
                code, name = "", rest
            name = COORD.split(name)[0].strip(" ,;")
            sites.setdefault(cur_country, {})
            if code not in sites[cur_country]:
                sites[cur_country][code] = {"name": name, "lat": c[0], "lon": c[1]}
    return {"languages": langs, "countries": countries, "targets": targets, "sites": sites}


def resolve_site(remark: str, itu: str, sites: dict) -> tuple[str, float | None, float | None]:
    """EiBi remark '' / 'b' / '/UZB' / '/PHL-t' -> (site name, lat, lon)."""
    r = (remark or "").strip()
    country, code = itu, ""
    m = re.match(r"^/([A-Z0-9]{2,3})(?:-([A-Za-z0-9]{1,3}))?", r)
    if m:
        country, code = m.group(1), m.group(2) or ""
    elif re.match(r"^[A-Za-z0-9]{1,3}$", r):
        code = r
    cs = sites.get(country, {})
    site = cs.get(code) or cs.get("") or (next(iter(cs.values())) if cs else None)
    if site:
        return site["name"] + (f" ({country})" if country != itu else ""), site["lat"], site["lon"]
    return "", None, None


def discover(client: httpx.Client) -> str:
    html = client.get(BASE, headers=UA, timeout=30).text
    m = re.search(r'href="(dx/sked-[ab]\d{2}\.csv)"', html, re.I)
    if not m:
        raise RuntimeError("could not find current sked-xNN.csv on eibispace.de")
    return BASE + m.group(1)


def fetch(force: bool = False) -> tuple[list[dict], dict]:
    """Download (cached) and parse. Returns (rows, meta)."""
    with httpx.Client(follow_redirects=True) as client:
        url = discover(client)
        name = url.rsplit("/", 1)[-1]
        csv_path = CACHE / name
        readme_path = CACHE / "eibi_README.TXT"
        if force or not csv_path.exists():
            csv_path.write_bytes(client.get(url, headers=UA, timeout=60).content)
        if force or not readme_path.exists():
            readme_path.write_bytes(client.get(BASE + "dx/README.TXT", headers=UA, timeout=60).content)
    return parse_files(csv_path, readme_path), {"season": name}


def parse_files(csv_path: Path, readme_path: Path) -> list[dict]:
    meta = parse_readme(readme_path.read_bytes().decode("latin-1"))
    (CACHE / "eibi_codes.json").write_text(json.dumps(meta), encoding="utf-8")
    rows = []
    text = csv_path.read_bytes().decode("latin-1")
    rd = csv.reader(io.StringIO(text), delimiter=";")
    next(rd, None)
    for r in rd:
        if len(r) < 8:
            continue
        try:
            f = float(r[0])
        except ValueError:
            continue
        t = r[1].split("-")
        try:
            start, end = int(t[0]), int(t[1]) if len(t) > 1 else 2400
        except ValueError:
            start, end = 0, 2400
        itu = r[3].strip()
        site, lat, lon = resolve_site(r[7], itu, meta["sites"])
        lang = r[5].strip()
        rows.append({
            "source": "EiBi", "freq_khz": f, "start_utc": start, "end_utc": end, "days": r[2].strip(),
            "station": r[4].strip(), "country": meta["countries"].get(itu, itu), "language": meta["languages"].get(lang, lang),
            "target": meta["targets"].get(r[6].strip(), meta["countries"].get(r[6].strip(), r[6].strip())), "site": site, "lat": lat, "lon": lon,
            "remarks": (r[7].strip() + (" " + r[10].strip() if len(r) > 10 and r[10].strip() else "")).strip(),
        })
    return rows
