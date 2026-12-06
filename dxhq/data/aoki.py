"""Aoki / NDXC importer: Nobuo Aoki's shortwave broadcast schedule, published by the Nihon DX Club (ndxc.info).

The NDXC frequency database answers queries at
    https://ndxc.info/wordpress/wp-content/themes/ndxctheme/freqdb/print_result.php
One query for 0-30000 kHz at all times returns the whole season (about 5,000 entries, ~5 MB of HTML) in a single
request; DX-HQ makes that request at most once a week and caches the answer. Each entry gives frequency, station,
UTC times, days (Aoki notation 1 = Sunday ... 7 = Saturday), language, ITU country code and the transmitter site
NAME. Aoki publishes no coordinates or power, so sites are located by matching their names against the HFCC and
EiBi site tables (and, failing that, the same broadcast in those lists).
"""
from __future__ import annotations

import html as htmllib
import json
import re

import httpx

from ..config import CACHE
from .hfcc import site_gazetteer, sunday_days_to_monday

QUERY = "https://ndxc.info/wordpress/wp-content/themes/ndxctheme/freqdb/print_result.php"
UA = {"User-Agent": "DX-HQ/1.0 (shortwave listening app; weekly schedule import)"}
CACHE_FILE = CACHE / "aoki_full.html"

# Aoki language abbreviations that differ from the HFCC / ISO 639 table
LANG = {"Chi": "Chinese (Mandarin)", "Can": "Cantonese", "Rom": "Romanian", "Tib": "Tibetan", "Yui": "Uyghur",
        "Kaz": "Kazakh", "Kor": "Korean", "Jpn": "Japanese", "Vie": "Vietnamese", "Per": "Persian (Farsi)",
        "Ara": "Arabic", "Eng": "English", "Spa": "Spanish", "Fre": "French", "Ger": "German", "Rus": "Russian",
        "Mon": "Mongolian", "Por": "Portuguese", "Ind": "Indonesian", "Tha": "Thai", "Bur": "Burmese", "Hin": "Hindi",
        "Urd": "Urdu", "Ben": "Bengali", "Tur": "Turkish", "Ukr": "Ukrainian", "Pol": "Polish", "Ita": "Italian",
        "Dut": "Dutch", "Swa": "Swahili", "Hau": "Hausa", "Amh": "Amharic", "Som": "Somali", "Pas": "Pashto",
        "Dar": "Dari", "Uzb": "Uzbek", "Tam": "Tamil", "Mal": "Malay", "Fil": "Filipino", "Khm": "Khmer", "Lao": "Lao",
        "A1B": "Time signal", "PWM": "Time signal", "CW": "Morse"}


def _norm_site(name: str) -> str:
    s = re.sub(r"[\s(]*\d*\s*$", "", (name or "").strip())   # 'Okeechobee8', 'Xianyang 59', 'Kostinbrod(' -> base
    return re.sub(r"[^a-z]", "", s.lower())


def _first_word(name: str) -> str:
    w = re.split(r"[-\s/(,]", (name or "").strip())[0]
    return re.sub(r"[^a-z]", "", w.lower())


def _tables() -> tuple[dict, dict, dict]:
    countries, sites_by_country, langs = {}, {}, {}
    try:
        m = json.loads((CACHE / "eibi_codes.json").read_text(encoding="utf-8"))
        countries = m.get("countries", {})
        for itu, d in (m.get("sites") or {}).items():
            for v in d.values():
                sites_by_country.setdefault(itu, []).append(v)
    except Exception:  # noqa: BLE001
        pass
    for v in site_gazetteer().values():
        if v.get("lat") is not None:
            sites_by_country.setdefault(v.get("adm", ""), []).append(v)
    try:
        langs = json.loads((CACHE / "hfcc_languages.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    return countries, sites_by_country, langs


def _prepare(sites_by_country: dict) -> dict:
    """Normalise every known site name once (a full import matches ~5,000 rows against ~3,000 sites)."""
    prep = {}
    for itu, vs in sites_by_country.items():
        prep[itu] = [(_norm_site(v["name"].split("/")[0].split("(")[0]), _first_word(v["name"]), v["lat"], v["lon"])
                     for v in vs if v.get("lat") is not None]
    prep["*"] = [x for k, xs in prep.items() for x in xs]
    return prep


def locate(site: str, itu: str, prep: dict) -> tuple[float | None, float | None]:
    """Match an Aoki site name to a known transmitter site (same country first, then anywhere)."""
    key = _norm_site(site)
    if len(key) < 3:
        return None, None
    first = _first_word(site)
    cache = prep.setdefault("_hits", {})
    if (key, itu) in cache:
        return cache[(key, itu)]
    res = (None, None)
    for pool in (prep.get(itu, []), prep["*"]):
        best = None
        for n, fw, lat, lon in pool:
            if not n:
                continue
            if n == key:
                best = (lat, lon)
                break
            if best is None and len(key) >= 5 and len(n) >= 5 and (n.startswith(key) or key.startswith(n)):
                best = (lat, lon)
            elif best is None and len(first) >= 5 and fw == first:
                best = (lat, lon)
        if best:
            res = best
            break
    cache[(key, itu)] = res
    return res


def fill_from_other_lists(rows: list[dict], others: list) -> int:
    """Rows still without coordinates borrow them from the same broadcast in another list (same frequency,
    overlapping airtime, same country). Returns how many were filled."""
    idx: dict[int, list] = {}
    for o in others:
        if o.lat is not None:
            idx.setdefault(int(round(o.freq_khz)), []).append(o)
    n = 0
    for r in rows:
        if r["lat"] is not None:
            continue
        for o in idx.get(int(round(r["freq_khz"])), []):
            overlap = o.start_utc < (r["end_utc"] or 2400) and r["start_utc"] < (o.end_utc or 2400)
            if overlap and (o.country == r["country"] or o.country[:4] == r["country"][:4]):
                r["lat"], r["lon"] = o.lat, o.lon
                n += 1
                break
    return n


def _span(cls: str, s: str) -> str:
    m = re.search(rf'<span class="{cls}">(.*?)</span>', s, re.S)
    return htmllib.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip() if m else ""


def parse_html(text: str) -> list[dict]:
    countries, sites_by_country, langs = _tables()
    prep = _prepare(sites_by_country)
    rows = []
    for title, data in re.findall(r'<div class="result-title">(.*?)</div>\s*<div class="result-data">(.*?)</div>', text, re.S):
        title = htmllib.unescape(re.sub(r"<[^>]+>", "", title)).strip()
        m = re.match(r"^(\d+(?:\.\d+)?)\s+(.*)$", title)
        if not m:
            continue
        f = float(m.group(1))
        utc = _span("utc", data)
        tm = re.match(r"(\d{4})-(\d{4})", utc)
        start, end = (int(tm.group(1)), int(tm.group(2))) if tm else (0, 2400)
        itu = _span("adm", data)
        lang = _span("language", data)
        site = _span("location", data)
        lat, lon = locate(site, itu, prep)
        rows.append({
            "source": "Aoki", "freq_khz": f, "start_utc": start, "end_utc": end,
            "days": sunday_days_to_monday(_span("suwsa", data)), "station": m.group(2).strip(),
            "country": countries.get(itu, itu), "language": LANG.get(lang) or langs.get(lang) or lang,
            "target": "", "site": site, "lat": lat, "lon": lon, "power_kw": None,
            "remarks": ("Aoki " + _span("remarks", data)).strip(),
        })
    return rows


def fetch(force: bool = False) -> tuple[list[dict], dict]:
    import time
    fresh = CACHE_FILE.exists() and time.time() - CACHE_FILE.stat().st_mtime < 6 * 86400
    if force or not fresh:
        try:
            with httpx.Client(follow_redirects=True, timeout=180, headers=UA) as c:
                r = c.get(QUERY, params={"FREQFrom": "0", "FREQTo": "30000", "TIME": "all", "ResultStyle": "Table"})
            r.raise_for_status()
            if r.text.count('class="result-title"') > 500:
                CACHE_FILE.write_text(r.text, encoding="utf-8")
        except httpx.HTTPError:
            if not CACHE_FILE.exists():
                raise
    if not CACHE_FILE.exists():
        raise RuntimeError("Aoki/NDXC schedule not available")
    rows = parse_html(CACHE_FILE.read_text(encoding="utf-8-sig"))
    located = sum(1 for r in rows if r["lat"] is not None)
    return rows, {"located": located, "url": "https://ndxc.info/freqdb/"}
