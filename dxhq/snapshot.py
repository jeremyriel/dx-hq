"""Comprehensive environment snapshot captured with every log entry, re-check attempt and recording.

The goal is a rich, consistent dataset for later analysis / ML / AI propagation inference:
time (UTC, local, solar), local + transmitter weather, full space weather, ionosondes,
solar geometry along the path, the model's prediction, live audio metrics, DSP state,
radio settings, antenna profile and the operator's notes.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import httpx

from . import __version__
from .config import config
from .db import AntennaProfile, band_for, select, session
from .geo import bearing_deg, haversine_km, maidenhead, solar_position, solar_zenith
from .prop.space import space, weather_at

SCHEMA_VERSION = 1


def _season(lat: float, month: int) -> str:
    north = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
             6: "summer", 7: "summer", 8: "summer", 9: "autumn", 10: "autumn", 11: "autumn"}[month]
    if lat >= 0:
        return north
    return {"winter": "summer", "summer": "winter", "spring": "autumn", "autumn": "spring"}[north]


def _fresh_home_weather() -> dict | None:
    """Use cached home weather if < 15 min old, otherwise fetch now."""
    if time.time() - space.updated.get("weather", 0) > 900:
        try:
            space.refresh("weather")
        except Exception:  # noqa: BLE001
            pass
    return space.state.get("weather")


def capture(freq_khz: float | None = None, tx_lat: float | None = None, tx_lon: float | None = None,
            when: datetime | None = None, notes: str = "", extra: dict | None = None,
            power_kw: float | None = None, target: str = "") -> dict:
    from .app import coach, engine  # late import (avoid cycle)
    t = (when or datetime.now(timezone.utc))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    h = config.data["home"]
    hl, ho = float(h["lat"]), float(h["lon"])
    local = t.astimezone()
    slat, slon = solar_position(t)

    snap: dict = {
        "schema": SCHEMA_VERSION, "app_version": __version__, "captured_utc": datetime.now(timezone.utc).isoformat(),
        "time": {
            "utc": t.isoformat(), "unix": t.timestamp(), "local": local.isoformat(), "tz": str(local.tzinfo),
            "weekday_utc": t.strftime("%A"), "day_of_year": t.timetuple().tm_yday, "hour_utc": t.hour + t.minute / 60,
            "local_hour": local.hour + local.minute / 60, "month": t.month,
            # true local solar time (includes the equation of time): noon when the Sun crosses your meridian
            "local_solar_hour": round((12 + ((ho - slon + 540) % 360 - 180) / 15) % 24, 2),
            "season_home": _season(hl, t.month),
        },
        "home": {"lat": hl, "lon": ho, "grid": maidenhead(hl, ho), "label": h.get("label")},
        "sun": {"subsolar_lat": round(slat, 3), "subsolar_lon": round(slon, 3),
                "home_elevation": round(90 - solar_zenith(hl, ho, t), 2)},
        "notes": notes,
    }
    try:
        from astral import Observer
        from astral.sun import sun
        from datetime import timedelta as _td
        sd = sun(Observer(latitude=hl, longitude=ho), date=t.date(), tzinfo=timezone.utc)
        snap["sun"].update({k: sd[k].isoformat() for k in ("dawn", "sunrise", "noon", "sunset", "dusk")})
        snap["sun"]["note"] = "dawn..dusk are for the UTC date; use last_sunset / next_sunrise for 'how long since dark'"

        def events(lat, lon):
            ev = []
            for dd in (-1, 0, 1):
                try:
                    s_ = sun(Observer(latitude=lat, longitude=lon), date=(t + _td(days=dd)).date(), tzinfo=timezone.utc)
                    ev += [("sunrise", s_["sunrise"]), ("sunset", s_["sunset"])]
                except Exception:  # noqa: BLE001  (polar day/night)
                    pass
            last_set = max((x for k, x in ev if k == "sunset" and x <= t), default=None)
            next_rise = min((x for k, x in ev if k == "sunrise" and x > t), default=None)
            return {"last_sunset": last_set.isoformat() if last_set else None,
                    "next_sunrise": next_rise.isoformat() if next_rise else None,
                    "minutes_since_sunset": round((t - last_set).total_seconds() / 60) if last_set else None}
        snap["sun"].update(events(hl, ho))
        if tx_lat is not None and tx_lon is not None:
            from .geo import intermediate as _mid
            snap["sun"]["tx"] = events(tx_lat, tx_lon)
            snap["sun"]["path_mid"] = events(*_mid(hl, ho, tx_lat, tx_lon, 0.5))
    except Exception:  # noqa: BLE001
        pass

    # ---------------- space weather (everything we hold) ----------------
    st = space.state
    kp = st.get("kp") or {}
    snap["space"] = {
        "summary": {k: v for k, v in space.summary().items() if k != "errors"},
        "kp_recent": (kp.get("series") or [])[-8:], "kp_forecast_next": (kp.get("forecast") or [])[:8],
        "flux": {k: v for k, v in (st.get("flux") or {}).items() if k != "series"},
        "flux_30d": (st.get("flux") or {}).get("series"),
        "xray": {k: v for k, v in (st.get("xray") or {}).items() if k != "series"},
        "xray_recent": ((st.get("xray") or {}).get("series") or [])[-24:],
        "solar_wind": {k: v for k, v in (st.get("wind") or {}).items() if not k.endswith("series")},
        "alerts_recent": [{"t": a.get("t"), "id": a.get("id"), "headline": a.get("headline")} for a in (st.get("alerts") or [])[:10]],
        "data_age_s": {k: round(time.time() - v) for k, v in space.updated.items()},
        "fetch_errors": space.errors,
    }
    aur = st.get("aurora") or {}
    if aur.get("points"):
        lats = [p[1] for p in aur["points"] if p[2] >= 20]
        snap["space"]["aurora"] = {"time": aur.get("time"), "equatorward_edge_n": min((x for x in lats if x > 0), default=None),
                                   "equatorward_edge_s": max((x for x in lats if x < 0), default=None)}

    # ---------------- ionosphere ----------------
    iono = [i for i in (st.get("iono") or []) if i.get("fof2")]
    near_home = sorted(iono, key=lambda i: haversine_km(hl, ho, i["lat"], i["lon"]))[:3]
    snap["ionosphere"] = {"nearest_home": [{**i, "distance_km": round(haversine_km(hl, ho, i["lat"], i["lon"]))} for i in near_home],
                          "all_stations": iono}

    # ---------------- weather: home (fresh) + transmitter site ----------------
    snap["weather_home"] = _fresh_home_weather()
    if tx_lat is not None and tx_lon is not None:
        try:
            with httpx.Client(timeout=8) as c:
                snap["weather_tx"] = weather_at(c, tx_lat, tx_lon)
        except Exception as e:  # noqa: BLE001
            snap["weather_tx"] = {"error": str(e)[:120]}

    # ---------------- path + prediction ----------------
    if freq_khz:
        snap["frequency"] = {"khz": freq_khz, "mhz": freq_khz / 1000, "band": band_for(freq_khz)}
    if tx_lat is not None and tx_lon is not None:
        from .prop.model import geomag_lat, layer_profile, predict
        sm = space.summary()
        d = haversine_km(hl, ho, tx_lat, tx_lon)
        snap["path"] = {
            "tx_lat": tx_lat, "tx_lon": tx_lon, "tx_grid": maidenhead(tx_lat, tx_lon), "distance_km": round(d, 1),
            "bearing_from_home": round(bearing_deg(hl, ho, tx_lat, tx_lon), 1),
            "bearing_from_tx": round(bearing_deg(tx_lat, tx_lon, hl, ho), 1),
            "tx_sun_elevation": round(90 - solar_zenith(tx_lat, tx_lon, t), 2),
            "geomag_lat_home": round(geomag_lat(hl, ho), 1), "geomag_lat_tx": round(geomag_lat(tx_lat, tx_lon), 1),
        }
        if freq_khz:
            try:
                snap["prediction"] = predict(tx_lat, tx_lon, hl, ho, freq_khz, t, sm.get("sfi") or 100,
                                             sm.get("kp") if sm.get("kp") is not None else 2, sm.get("xray_flux"),
                                             power_kw, target, iono=space.ionos(), now=datetime.now(timezone.utc), detail=True)
            except Exception as e:  # noqa: BLE001
                snap["prediction"] = {"error": str(e)}
        try:
            snap["layers"] = {"home": layer_profile(hl, ho, t, sm.get("sfi") or 100),
                              "tx": layer_profile(tx_lat, tx_lon, t, sm.get("sfi") or 100)}
        except Exception:  # noqa: BLE001
            pass

    # ---------------- receiver side ----------------
    snap["audio"] = {"metrics": dict(engine.analyzer.metrics), "source": engine.source, "raw_mode": engine.chain.raw_mode,
                     "levels": dict(engine.levels)}
    snap["dsp"] = {b["key"]: {"enabled": b["enabled"], "auto": b["auto"], "params": b["params"], "text": b["text"]}
                   for b in engine.chain.status()}
    prof = config.radio
    has = {k for k, c in prof.get("controls", {}).items() if c.get("has")}
    snap["radio"] = {**{k: v for k, v in coach.radio.items() if k in has or k in ("freq_khz", "band", "heading")},
                     "model": prof.get("model", ""), "kind": prof.get("kind", ""), "has_ssb": prof.get("has_ssb", False),
                     "labels": {k: prof["controls"][k].get("label", k) for k in has}}
    snap["coach"] = {"trend": coach.trend, "advice": [a["id"] for a in coach.advice]}
    with session() as s:
        a = s.exec(select(AntennaProfile).where(AntennaProfile.active == True)).first()  # noqa: E712
        snap["antenna"] = a.model_dump() if a else (config.data.get("antenna") or None)
    if extra:
        snap["extra"] = extra
    return json.loads(json.dumps(snap, default=str))
