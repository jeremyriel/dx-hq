"""Merge the same broadcast listed by several schedules (EiBi, HFCC, Aoki, FCC, USER) into one entry.

Two rows describe the same broadcast when they share the frequency (to the kHz), their airtimes overlap, and they
come from the same country or from transmitter sites within 150 km of each other. The merged entry takes:
    name        from the list with the most readable names (EiBi > USER > FCC > Aoki > HFCC; HFCC uses legal
                broadcaster names, Aoki abbreviates)
    coordinates HFCC (filed by the broadcaster) > FCC > EiBi > USER > Aoki (matched by site name)
    power       HFCC > FCC > EiBi > USER
    beam        HFCC antenna azimuth ("AZnnn") when known, else the EiBi target area
    airtime     the times and days of the name-giving listing (the most detailed one)
and remembers every list that carries it (`sources`) plus the other names it goes by. Independent lists agreeing
is evidence the broadcast is real and current, which IDENTIFY uses as a small confidence boost.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..geo import haversine_km

NAME_PRI = {"EiBi": 0, "USER": 1, "FCC": 2, "Aoki": 3, "HFCC": 4}
COORD_PRI = {"HFCC": 0, "FCC": 1, "EiBi": 2, "USER": 3, "Aoki": 4}
POWER_PRI = {"HFCC": 0, "FCC": 1, "EiBi": 2, "USER": 3, "Aoki": 9}


@dataclass
class Merged:
    row: object                                   # representative Schedule (a detached copy when merged)
    sources: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    members: list = field(default_factory=list)


def _same_country(a: str, b: str) -> bool:
    a, b = (a or "").lower().strip(" *"), (b or "").lower().strip(" *")
    return bool(a and b) and (a == b or a[:6] == b[:6])


def _overlap(a, b) -> bool:
    ae, be = a.end_utc or 2400, b.end_utc or 2400
    a_wrap, b_wrap = ae <= a.start_utc, be <= b.start_utc   # crosses midnight
    if a_wrap or b_wrap:
        return True   # rare; treat as overlapping rather than splitting the same broadcast
    return a.start_utc < be and b.start_utc < ae


def _within(a, b) -> bool:
    ae, be = a.end_utc or 2400, b.end_utc or 2400
    return b.start_utc <= a.start_utc and ae <= be and ae > a.start_utc and be > b.start_utc


def _near(a, b) -> bool:
    if a.lat is None or b.lat is None:
        return False
    return haversine_km(a.lat, a.lon, b.lat, b.lon) <= 150


def same_broadcast(a, b) -> bool:
    if a.source == b.source:
        return False                              # one list never duplicates itself on purpose
    if int(round(a.freq_khz)) != int(round(b.freq_khz)) or not _overlap(a, b):
        return False
    return _same_country(a.country, b.country) or _near(a, b)


def merge_rows(rows: list) -> list[Merged]:
    """Group rows that are the same broadcast. Order of the input is kept (by first member)."""
    buckets: dict[int, list[Merged]] = {}
    out: list[Merged] = []
    for r in rows:
        key = int(round(r.freq_khz))
        hit = None
        for g in buckets.get(key, []):
            if not any(same_broadcast(r, m) for m in g.members):
                continue
            # a second row from a list already in the group joins only when it fits inside the group's airtime
            # (e.g. Aoki lists each WRMI program separately inside EiBi's one long WRMI block)
            if r.source not in g.sources or _within(r, g.members[0]):
                hit = g
                break
        if hit is None:
            g = Merged(row=r, sources=[r.source], names=[r.station], members=[r])
            buckets.setdefault(key, []).append(g)
            out.append(g)
        else:
            hit.members.append(r)
            if r.source not in hit.sources:
                hit.sources.append(r.source)
            if r.station and r.station not in hit.names:
                hit.names.append(r.station)
    for g in out:
        if len(g.members) > 1:
            g.row = _combine(g.members)
            g.sources = sorted(set(g.sources), key=lambda s: NAME_PRI.get(s, 5))
    return out


def _combine(members: list):
    from ..db import Schedule
    by = lambda pri: sorted(members, key=lambda m: pri.get(m.source, 5))   # noqa: E731
    name = by(NAME_PRI)[0]
    coord = next((m for m in by(COORD_PRI) if m.lat is not None), name)
    power = next((m for m in by(POWER_PRI) if m.power_kw), None)
    azi = next((m for m in members if m.source == "HFCC" and (m.target or "").startswith("AZ")), None)
    d = name.model_dump()
    d.update(lat=coord.lat, lon=coord.lon, site=name.site or coord.site,
             power_kw=power.power_kw if power else name.power_kw)
    if azi:
        d["target"] = azi.target.split()[0] + (f" {name.target}" if name.target and name is not azi else "")
    if not d.get("remarks") and coord.remarks:
        d["remarks"] = coord.remarks
    return Schedule(**d)


def label(sources: list[str]) -> str:
    return "+".join(sources)
