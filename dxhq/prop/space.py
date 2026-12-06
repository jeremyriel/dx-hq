"""Space-weather and ionosphere feeds (NOAA SWPC, KC2G, Open-Meteo). Tolerant parsing + disk cache."""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from ..config import CACHE, config

SWPC = "https://services.swpc.noaa.gov/"
UA = {"User-Agent": "DX-HQ/1.0 (personal shortwave logger)"}
STATE_FILE = CACHE / "space_state.json"


def _get(client: httpx.Client, url: str) -> Any:
    r = client.get(url, headers=UA, timeout=40)
    r.raise_for_status()
    return r.json()


def _rows(data: Any) -> list[dict]:
    """SWPC switched from arrays-with-header-row to arrays-of-objects in 2026; accept both."""
    if not data:
        return []
    if isinstance(data[0], dict):
        return data
    hdr = [str(h) for h in data[0]]
    return [dict(zip(hdr, r)) for r in data[1:]]


def _num(v: Any) -> float | None:
    try:
        f = float(v)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _pick(d: dict, *keys: str) -> Any:
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return None


def xray_class(flux: float | None) -> str:
    if not flux or flux <= 0:
        return "—"
    for letter, base in (("X", 1e-4), ("M", 1e-5), ("C", 1e-6), ("B", 1e-7), ("A", 1e-8)):
        if round(flux / base, 1) >= 1.0 and (letter == "X" or round(flux / (base * 10), 1) < 1.0):
            return f"{letter}{flux / base:.1f}"
    return f"A{flux / 1e-8:.1f}"


WEATHER_VARS = ("temperature_2m,relative_humidity_2m,dew_point_2m,apparent_temperature,pressure_msl,surface_pressure,"
                "wind_speed_10m,wind_direction_10m,wind_gusts_10m,precipitation,rain,showers,snowfall,cloud_cover,"
                "weather_code,cape,lifted_index,visibility,is_day")


def weather_at(c: httpx.Client, lat: float, lon: float) -> dict:
    """Full current weather + thunderstorm (QRN) risk for a point, from Open-Meteo (no key)."""
    # a rolling window around now (6 h back, 18 h ahead) instead of the UTC calendar day
    url = (f"https://api.open-meteo.com/v1/forecast?latitude={lat:.2f}&longitude={lon:.2f}"
           f"&current={WEATHER_VARS}&hourly=cape,weather_code,lightning_potential&past_hours=6&forecast_hours=18&timezone=UTC")
    d = _get(c, url)
    cur = dict(d.get("current", {}))
    code = cur.get("weather_code") or 0
    cape = cur.get("cape") or 0
    hourly = d.get("hourly", {})
    storms_window = sum(1 for wc in hourly.get("weather_code", []) if wc and wc >= 95)
    lp = [x for x in hourly.get("lightning_potential", []) or [] if x is not None]   # ICON (Europe) only; else None
    risk = "HIGH" if code >= 95 or cape > 1500 else "MODERATE" if cape > 500 or storms_window else "LOW"
    cur.pop("interval", None)
    return {**cur, "temp_c": cur.get("temperature_2m"), "cloud": cur.get("cloud_cover"),
            "storm_hours_window": storms_window, "storm_hours_today": storms_window,
            "max_lightning_potential": max(lp) if lp else None,
            "qrn_risk": risk, "units": d.get("current_units", {}), "lat": lat, "lon": lon,
            "source": "Open-Meteo model nowcast (not a station observation)", "window": "-6 h … +18 h"}


class SpaceWeather:
    def __init__(self) -> None:
        self.state: dict[str, Any] = {}
        self.updated: dict[str, float] = {}
        self.errors: dict[str, str] = {}
        if STATE_FILE.exists():
            try:
                self.state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                self.updated = {k: float(v) for k, v in (self.state.get("_updated") or {}).items()}   # real fetch times
            except Exception:  # noqa: BLE001
                self.state = {}
        if config.demo:
            self._demo_rebase()

    def _demo_rebase(self) -> None:
        """Demo station: the bundled space weather is a frozen snapshot. Shift every timestamp in it so the
        snapshot reads as 'just fetched' (flare live, ionosondes fresh) without touching the network."""
        import re
        try:
            ref = datetime.fromisoformat(str(self.state.get("fetched_utc")).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - ref
        pat = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?$")

        def shift(v):
            if isinstance(v, dict):
                return {k: shift(x) for k, x in v.items()}
            if isinstance(v, list):
                return [shift(x) for x in v]
            if isinstance(v, str) and pat.match(v):
                try:
                    d = datetime.fromisoformat(v.replace("Z", "+00:00"))
                except ValueError:
                    return v
                naive = d.tzinfo is None
                d = (d.replace(tzinfo=timezone.utc) if naive else d) + delta
                out = d.strftime("%Y-%m-%d" + ("T" if "T" in v else " ") + "%H:%M:%S")
                return out + ("Z" if v.endswith("Z") else "" if naive else "+00:00")
            return v
        self.state = shift({k: v for k, v in self.state.items() if k != "_updated"})
        self.updated = {k: time.time() - 60 for k in self.updated}

    def save(self) -> None:
        self.state["_updated"] = self.updated
        if config.demo:
            return   # keep the bundled snapshot pristine
        STATE_FILE.write_text(json.dumps(self.state), encoding="utf-8")

    def age_s(self, name: str) -> float | None:
        t = self.updated.get(name)
        if config.demo and t is not None:
            return 60.0
        return None if t is None else time.time() - t

    def ionos(self, max_age_h: float = 3.0) -> list[dict]:
        """All ionosonde stations whose observation is at most `max_age_h` old *right now*."""
        now = datetime.now(timezone.utc)
        out = []
        for i in self.state.get("iono") or []:
            try:
                ot = datetime.fromisoformat(str(i.get("time")).replace("Z", "")).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            if i.get("fof2") and now - ot <= timedelta(hours=max_age_h):
                out.append(i)
        return out

    # --------------------------------------------------------------------------------------
    def refresh(self, which: str = "all") -> dict:
        if config.demo:
            return self.summary()
        jobs = {
            "kp": self._kp, "flux": self._flux, "xray": self._xray, "wind": self._wind,
            "alerts": self._alerts, "iono": self._iono, "cycle": self._cycle, "weather": self._weather,
            "aurora": self._aurora,
        }
        with httpx.Client(follow_redirects=True) as c:
            for name, fn in jobs.items():
                if which not in ("all", name):
                    continue
                try:
                    self.state[name] = fn(c)
                    self.updated[name] = time.time()
                    self.errors.pop(name, None)
                except Exception as e:  # noqa: BLE001
                    self.errors[name] = str(e)[:200]
        self.state["fetched_utc"] = datetime.now(timezone.utc).isoformat()
        self.save()
        return self.summary()

    # --------------------------------------------------------------------------------------
    def _kp(self, c) -> dict:
        obs = _rows(_get(c, SWPC + "products/noaa-planetary-k-index.json"))
        fc = _rows(_get(c, SWPC + "products/noaa-planetary-k-index-forecast.json"))
        series = [{"t": _pick(r, "time_tag"), "kp": _num(_pick(r, "Kp", "kp", "Kp_index", "estimated_kp")),
                   "a": _num(_pick(r, "a_running", "a"))} for r in obs]
        series = [s for s in series if s["kp"] is not None]
        forecast = [{"t": _pick(r, "time_tag"), "kp": _num(_pick(r, "kp", "Kp")),
                     "kind": _pick(r, "observed") or ""} for r in fc]
        cur = series[-1] if series else {"kp": None, "a": None, "t": None}
        # the observed file lags 3-6 h; the forecast file carries "estimated" bins up to now — use the newest past one
        now_tag = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        est = [f for f in forecast if f["kind"] == "estimated" and f["t"] and str(f["t"]).replace(" ", "T") <= now_tag]
        if est and (not cur.get("t") or str(est[-1]["t"]).replace(" ", "T") > str(cur["t"]).replace(" ", "T")):
            cur_kp, cur_t, cur_src = est[-1]["kp"], est[-1]["t"], "estimated"
        else:
            cur_kp, cur_t, cur_src = cur["kp"], cur.get("t"), "observed"
        forecast = [f for f in forecast if f["kp"] is not None and f["kind"] != "observed"]
        a_vals = [s["a"] for s in series[-8:] if s["a"] is not None]
        return {"current": cur_kp, "current_t": cur_t, "current_src": cur_src,
                "a_index": round(sum(a_vals) / len(a_vals), 1) if a_vals else None,
                "a_index_note": "24 h mean of the running a-index (not the official daily Ap)",
                "series": series[-24:], "forecast": forecast[:24]}

    def _flux(self, c) -> dict:
        rows = _get(c, SWPC + "json/f107_cm_flux.json")
        vals = [(r.get("time_tag"), _num(r.get("flux"))) for r in rows if _num(r.get("flux"))]
        vals.sort()
        cur = vals[-1][1] if vals else None
        try:
            hist = _rows(_get(c, SWPC + "products/10cm-flux-30-day.json"))
            series = [{"t": _pick(h, "time_tag"), "flux": _num(_pick(h, "flux"))} for h in hist]
        except Exception:  # noqa: BLE001
            series = [{"t": t, "flux": f} for t, f in vals[-30:]]
        sfi = cur or (series[-1]["flux"] if series else None)
        from .model import ssn_from_sfi
        ssn = ssn_from_sfi(sfi) if sfi else None   # ITU-R P.371 inverse
        return {"sfi": sfi, "sfi_t": vals[-1][0] if vals else None, "ssn_est": round(ssn, 0) if ssn is not None else None,
                "series": series[-30:]}

    def _xray(self, c) -> dict:
        rows = _get(c, SWPC + "json/goes/primary/xrays-1-day.json")
        long = [r for r in rows if r.get("energy") == "0.1-0.8nm" and _num(r.get("flux"))]
        series = [{"t": r["time_tag"], "flux": r["flux"]} for r in long[::5]]
        cur = long[-1]["flux"] if long else None
        peak = max((r["flux"] for r in long[-360:]), default=None)
        return {"flux": cur, "t": long[-1]["time_tag"] if long else None, "class": xray_class(cur), "peak6h": peak, "peak_class": xray_class(peak),
                "blackout": bool(cur and cur >= 1e-5), "series": series}

    def _wind(self, c) -> dict:
        plasma = _get(c, SWPC + "json/rtsw/rtsw_wind_1m.json")
        mag = _get(c, SWPC + "json/rtsw/rtsw_mag_1m.json")
        pa = [p for p in plasma if p.get("active") and _num(p.get("proton_speed"))] or \
             [p for p in plasma if _num(p.get("proton_speed"))]
        ma = [m for m in mag if m.get("active") and _num(m.get("bz_gsm")) is not None] or \
             [m for m in mag if _num(m.get("bz_gsm")) is not None]
        pa.sort(key=lambda r: r["time_tag"]); ma.sort(key=lambda r: r["time_tag"])
        p, m = (pa[-1] if pa else {}), (ma[-1] if ma else {})
        return {"speed": _num(p.get("proton_speed")), "density": _num(p.get("proton_density")),
                "bz": _num(m.get("bz_gsm")), "bt": _num(m.get("bt")),
                "series": [{"t": r["time_tag"], "v": r["proton_speed"]} for r in pa[-240::4]],
                "bz_series": [{"t": r["time_tag"], "bz": r["bz_gsm"]} for r in ma[-240::4]]}

    def _alerts(self, c) -> list[dict]:
        rows = _get(c, SWPC + "products/alerts.json")
        out = []
        for r in rows[:15]:
            msg = r.get("message", "")
            head = next((ln for ln in msg.splitlines() if ln.startswith(("ALERT", "WARNING", "WATCH", "SUMMARY", "EXTENDED"))), "")
            out.append({"t": r.get("issue_datetime"), "id": r.get("product_id"), "headline": head.strip(), "message": msg[:800]})
        return out

    def _iono(self, c) -> list[dict]:
        rows = _get(c, "https://prop.kc2g.com/api/stations.json")
        now = datetime.now(timezone.utc)
        out = []
        for r in rows:
            st = r.get("station") or {}
            try:
                t = datetime.fromisoformat(str(r.get("time")).replace("Z", "")).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            cs = r.get("cs")
            if now - t > timedelta(hours=3) or (cs is not None and cs != -1 and cs < 25):   # -1 = manually scaled
                continue
            lat, lon = _num(st.get("latitude")), _num(st.get("longitude"))
            if lat is None or lon is None:
                continue
            out.append({"code": st.get("code"), "name": st.get("name"), "lat": lat, "lon": (lon + 180) % 360 - 180,
                        "fof2": _num(r.get("fof2")), "mufd": _num(r.get("mufd")), "hmf2": _num(r.get("hmf2")),
                        "foe": _num(r.get("foe")), "time": r.get("time")})
        return out

    def _cycle(self, c) -> dict:
        obs = _get(c, SWPC + "json/solar-cycle/observed-solar-cycle-indices.json")
        pred = _get(c, SWPC + "products/solar-cycle-25-ssn-predicted-range.json")
        obs_s = [{"t": r["time-tag"], "ssn": r["ssn"], "smoothed": r.get("smoothed_ssn")} for r in obs if r["time-tag"] >= "2008-01"]
        pred_rows = _rows(pred)
        pred_s = []
        for r in pred_rows:
            hi = _num(_pick(r, "smoothed_ssn_max", "high_ssn", "high25"))
            lo = _num(_pick(r, "smoothed_ssn_min", "low_ssn", "low25"))
            mid = _num(_pick(r, "predicted_ssn", "smoothed_ssn"))
            if mid is None and hi is not None and lo is not None:
                mid = (hi + lo) / 2
            pred_s.append({"t": _pick(r, "time-tag", "time_tag"), "pred": mid, "high": hi, "low": lo})
        return {"observed": obs_s, "predicted": pred_s}

    def _weather(self, c) -> dict:
        h = config.data["home"]
        return weather_at(c, h["lat"], h["lon"])

    def _aurora(self, c) -> dict:
        d = _get(c, SWPC + "json/ovation_aurora_latest.json")
        pts = [[(lo + 180) % 360 - 180, la, p] for lo, la, p in d.get("coordinates", []) if p >= 8 and lo % 2 == 0 and la % 2 == 0]
        return {"time": d.get("Observation Time"), "points": pts}

    # --------------------------------------------------------------------------------------
    def summary(self) -> dict:
        s = self.state
        kp = (s.get("kp") or {}).get("current")
        flux = s.get("flux") or {}
        x = s.get("xray") or {}
        # staleness guards: an old flare must not be applied as "live"; very old indices fall back to quiet values
        x_age = self.age_s("xray")
        x_fresh = x_age is not None and x_age < 900
        kp_age, sfi_age = self.age_s("kp"), self.age_s("flux")
        stale = {k: (round(a) if a is not None else "never fetched")
                 for k, a in (("kp", kp_age), ("flux", sfi_age), ("xray", x_age), ("iono", self.age_s("iono")))
                 if a is None or a > (86400 if k != "xray" else 900)}
        return {
            "sfi": flux.get("sfi") if sfi_age is None or sfi_age < 7 * 86400 else None,   # SFI changes slowly
            "ssn": flux.get("ssn_est"), "kp": kp if kp_age is None or kp_age < 86400 else None,
            "kp_t": (s.get("kp") or {}).get("current_t"), "kp_src": (s.get("kp") or {}).get("current_src"),
            "a_index": (s.get("kp") or {}).get("a_index"),
            "xray_class": x.get("class"), "xray_flux": x.get("flux") if x_fresh else None, "xray_t": x.get("t"),
            "blackout": bool(x.get("blackout")) and x_fresh, "stale": stale,
            "wind_speed": (s.get("wind") or {}).get("speed"), "bz": (s.get("wind") or {}).get("bz"),
            "qrn_risk": (s.get("weather") or {}).get("qrn_risk"), "fetched_utc": s.get("fetched_utc"),
            "errors": self.errors,
        }

    def nearest_iono(self, lat: float, lon: float) -> dict | None:
        from ..geo import haversine_km
        st = [i for i in (self.state.get("iono") or []) if i.get("fof2")]
        if not st:
            return None
        best = min(st, key=lambda i: haversine_km(lat, lon, i["lat"], i["lon"]))
        return {**best, "distance_km": round(haversine_km(lat, lon, best["lat"], best["lon"]))}


space = SpaceWeather()
