"""Refresh station databases into the Schedule table.  CLI: python -m dxmonitor.data.sources [--check]"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

from sqlmodel import delete, func, select

from ..db import Schedule, get_meta, init_db, session, set_meta
from . import aoki, eibi, fcc_am, hfcc

# Import order matters: Aoki locates its transmitter sites using the EiBi and HFCC site tables.
SOURCES = {
    "EiBi": {"fetch": eibi.fetch, "desc": "Worldwide SW (and some MW/LW) broadcast schedules by Eike Bierwirth, updated each season (A/B)."},
    "HFCC": {"fetch": hfcc.fetch, "desc": "HFCC operational schedule: what broadcasters filed with the High Frequency Coordination "
                                          "Conference, with transmitter power and antenna azimuth."},
    "Aoki": {"fetch": aoki.fetch, "desc": "Aoki / NDXC shortwave list (Nihon DX Club): an independent schedule, strong on Asia and "
                                          "the Pacific; sites matched to coordinates."},
    "FCC": {"fetch": fcc_am.fetch, "desc": "North American AM (MW) stations with power and transmitter coordinates."},
}


def refresh(name: str, force: bool = False) -> dict:
    src = SOURCES[name]
    rows, meta = src["fetch"](force=force)
    if name == "Aoki":   # borrow coordinates for unmatched sites from the same broadcast in EiBi / HFCC
        with session() as s:
            others = s.exec(select(Schedule).where(Schedule.source.in_(("EiBi", "HFCC")))).all()
        meta["located"] = meta.get("located", 0) + aoki.fill_from_other_lists(rows, others)
    with session() as s:
        s.exec(delete(Schedule).where(Schedule.source == name))
        s.add_all([Schedule(**r) for r in rows])
        s.commit()
    info = {"count": len(rows), "updated": datetime.now(timezone.utc).isoformat(), **meta}
    set_meta(f"source:{name}", json.dumps(info))
    return info


def status() -> dict:
    out = {}
    with session() as s:
        counts = dict(s.exec(select(Schedule.source, func.count()).group_by(Schedule.source)).all())
    for name, src in SOURCES.items():
        info = json.loads(get_meta(f"source:{name}", "{}") or "{}")
        out[name] = {"desc": src["desc"], "count": counts.get(name, 0), **info}
    out["USER"] = {"desc": "Stations you added yourself.", "count": counts.get("USER", 0)}
    return out


def ensure_loaded() -> None:
    """On first start, import any source with no rows (best-effort, needs internet)."""
    st = status()
    for name in SOURCES:
        if st[name]["count"] == 0:
            try:
                refresh(name)
            except Exception as e:  # noqa: BLE001
                set_meta(f"source:{name}", json.dumps({"error": str(e)[:200]}))


if __name__ == "__main__":
    init_db()
    check = "--check" in sys.argv
    for n in SOURCES:
        try:
            r = refresh(n, force=not check)
            print(f"{n}: OK {r['count']} rows")
        except Exception as e:  # noqa: BLE001
            print(f"{n}: FAILED {e}")
    from ..prop.space import space
    s = space.refresh()
    print("Space weather:", {k: v for k, v in s.items() if k != "errors"}, "errors:", s["errors"])
