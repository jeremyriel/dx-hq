"""Simplified, explainable HF/MF propagation model for planning and teaching.

Not VOACAP - but it captures what matters for a portable receiver:
  * F2 critical frequency from SFI + solar zenith, corrected by the nearest live ionosonde
  * MUF from hop geometry (secant law on a curved Earth)
  * D-layer absorption (ITU-R P.533-style empirical form) - kills MW and low SW in daylight
  * MW groundwave + night-time skywave
  * Geomagnetic (Kp) penalty on high-latitude paths, X-ray flare absorption on sunlit paths
  * Transmitter power, beam direction toward its target area, and residential noise (ITU-R P.372)
Every result includes human-readable reasons (used by the tooltips' "why now" lines).
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from ..geo import R_EARTH, bearing_deg, haversine_km, intermediate, solar_zenith

F_H = 1.2   # gyrofrequency (MHz) used in absorption formula
MODEL_VERSION = "2026.12.1"
LZ_DB = 9.5          # ITU-R P.533 excess system loss for skywave
ABSORB_CAP_DB = 60.0  # the CCIR absorption formula is meaningless beyond this (and below ~2 MHz by day)


def ssn_from_sfi(sfi: float) -> float:
    """Sunspot number from F10.7: inverse of F = 63.7 + 0.728 R + 0.00089 R² (ITU-R P.371)."""
    a, b = 0.00089, 0.728
    return max(0.0, (-b + math.sqrt(b * b + 4 * a * max(0.0, sfi - 63.7))) / (2 * a))

# rough centroids for EiBi target-area codes
TARGETS = {
    "NAm": (45, -98), "ENA": (40, -78), "WNA": (42, -118), "CNA": (42, -95), "Am": (20, -80), "CAm": (14, -87),
    "Car": (19, -72), "SAm": (-12, -58), "Eu": (50, 12), "WEu": (48, 2), "EEu": (52, 30), "CEu": (50, 15),
    "NEu": (60, 15), "SEu": (42, 15), "ME": (28, 45), "NAf": (28, 10), "WAf": (10, -5), "EAf": (0, 37),
    "CAf": (2, 20), "SAf": (-27, 25), "Af": (5, 20), "As": (35, 95), "CAs": (42, 65), "EAs": (35, 115),
    "FE": (38, 125), "SEA": (10, 105), "SAs": (22, 78), "Sib": (60, 100), "Oc": (-20, 150), "Pac": (0, -160),
    "Aus": (-25, 134), "CIS": (55, 50), "Cau": (42, 44), "AUS": (-25, 134), "NZL": (-41, 174), "Glo": None,
}

BANDS_KHZ = {"MW": 1000, "120m": 2400, "90m": 3300, "75m": 3950, "60m": 4900, "49m": 6050, "41m": 7350,
             "31m": 9650, "25m": 11800, "22m": 13700, "19m": 15400, "16m": 17700, "13m": 21600, "11m": 25800}


# ------------------------------------------------------------------------------------------------
def fof2_model(lat: float, lon: float, t: datetime, sfi: float) -> float:
    chi = solar_zenith(lat, lon, t)
    x = math.cos(math.radians(chi))
    peak = 3.0 + 0.055 * sfi
    night = 2.0 + 0.012 * sfi
    # seasonal (winter) anomaly as a smooth annual term: mid-latitude daytime F2 is ~15% denser in local
    # winter and ~15% weaker in summer; fades toward the equator. (No calendar-month steps.)
    doy = t.timetuple().tm_yday
    wf = 1.0 + 0.15 * math.cos(2 * math.pi * (doy - 355) / 365.25) * math.copysign(1.0, lat) * min(1.0, abs(lat) / 40)
    day_at = lambda c: peak * max(c, 0.05) ** 0.25 * wf  # noqa: E731
    if x >= 0.05:
        return max(day_at(x), night)
    # twilight / evening decay: F2 recombines gradually for a few hours after sunset
    edge = day_at(0.05)
    frac = min(1.0, (0.05 - x) / 0.35)
    return max(night, edge + (night - edge) * frac)


def geomag_lat(lat: float, lon: float) -> float:
    """Dipole geomagnetic latitude (pole ~80.7N, 72.7W)."""
    pl, plon = math.radians(80.7), math.radians(-72.7)
    la, lo = math.radians(lat), math.radians(lon)
    s = math.sin(la) * math.sin(pl) + math.cos(la) * math.cos(pl) * math.cos(lo - plon)
    return math.degrees(math.asin(max(-1, min(1, s))))


def noise_dbw(f_mhz: float, bw_hz: float = 5000) -> float:
    """Man-made noise, ITU-R P.372 *residential* curve (Fam = 72.5 − 27.7 log f)."""
    fa = 72.5 - 27.7 * math.log10(max(f_mhz, 0.3))
    return fa - 204 + 10 * math.log10(bw_hz)


def hop_geometry(d_km: float, h_km: float, min_elev: float = 3.0) -> tuple[int, float, float, float]:
    """Return (hops, elevation_deg, sec_phi, slant_km_total) choosing hops so elevation >= min_elev."""
    n = max(1, math.ceil(d_km / 4000))
    while True:
        L = d_km / n
        theta = L / (2 * R_EARTH)
        beta = math.atan2(math.cos(theta) - R_EARTH / (R_EARTH + h_km), math.sin(theta))
        if math.degrees(beta) >= min_elev or n > 12:
            break
        n += 1
    sin_phi = R_EARTH * math.cos(beta) / (R_EARTH + h_km)
    sec_phi = 1 / math.sqrt(max(1e-6, 1 - sin_phi**2))
    # slant length of one hop (two legs)
    leg = math.sqrt(R_EARTH**2 + (R_EARTH + h_km) ** 2 - 2 * R_EARTH * (R_EARTH + h_km) * math.cos(theta))
    return n, math.degrees(beta), sec_phi, 2 * leg * n


def d_absorption_db(chi_deg: float, f_mhz: float, ssn: float, sec_i: float, xray_flux: float | None = None) -> float:
    if chi_deg >= 102:
        return 0.0
    i = (1 + 0.0037 * ssn) * max(0.0, math.cos(math.radians(0.881 * chi_deg))) ** 1.3
    if xray_flux and xray_flux > 1e-6:          # flare-enhanced D layer (SID / SWF)
        i *= 1 + 1.5 * max(0.0, math.log10(xray_flux / 1e-6)) * max(0.0, math.cos(math.radians(min(chi_deg, 90))))
    return 677.2 * min(sec_i, 3.5) * i / ((f_mhz + F_H) ** 1.98 + 10.2)


def schedule_on_air(start: int, end: int, days: str, t: datetime) -> bool:
    hm = t.hour * 100 + t.minute
    if end == 2400 and start == 0:
        in_time = True
    elif start <= end:
        in_time = start <= hm < end
    else:  # crosses midnight
        in_time = hm >= start or hm < end
    return in_time and day_matches(days, t if not (start > end and hm < end) else t - timedelta(days=1))


_DAYS = {"Mo": 1, "Tu": 2, "We": 3, "Th": 4, "Fr": 5, "Sa": 6, "Su": 7}


def day_matches(days: str, t: datetime) -> bool:
    d = (days or "").strip()
    if not d or d.lower().startswith(("irr", "alt", "tent")):
        return True
    wd = t.isoweekday()
    allowed: set[int] = set()
    for part in d.replace(" ", "").split(","):
        if "-" in part:
            a, b = part.split("-", 1)
            a, b = _DAYS.get(a[:2], int(a) if a.isdigit() else 0), _DAYS.get(b[:2], int(b) if b.isdigit() else 0)
            if a and b:
                x = a
                while True:
                    allowed.add(x)
                    if x == b:
                        break
                    x = x % 7 + 1
        elif part[:2] in _DAYS:
            allowed.add(_DAYS[part[:2]])
        elif part.isdigit():
            allowed.update(int(c) for c in part if c in "1234567")
        else:
            return True   # unknown notation (e.g. specific dates) -> don't exclude
    return wd in allowed if allowed else True


def target_point(target: str, tx_lat: float, tx_lon: float) -> tuple[float, float] | None:
    code = (target or "").split()[0] if target else ""
    if code.startswith("AZ") and code[2:].isdigit():   # HFCC antenna azimuth: a point 3000 km along the beam
        from ..geo import destination
        return destination(tx_lat, tx_lon, float(code[2:]) % 360, 3000.0)
    if code in TARGETS:
        return TARGETS[code]
    for k, v in TARGETS.items():   # prefix match (e.g. "NAmE")
        if v and code.startswith(k):
            return v
    return None


_OBS_CACHE: dict = {}
_RATIO_CACHE: dict = {}


def _obs_time(st: dict) -> datetime | None:
    s = st.get("time")
    if s in _OBS_CACHE:
        return _OBS_CACHE[s]
    try:
        v = datetime.fromisoformat(str(s).replace("Z", "")).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        v = None
    if len(_OBS_CACHE) > 4000:
        _OBS_CACHE.clear()
    _OBS_CACHE[s] = v
    return v


def _station_ratio(st: dict, ot: datetime, sfi: float) -> float:
    """measured / modelled foF2 at the ionosonde itself (constant per observation, so cached)."""
    k = (st["lat"], st["lon"], st.get("time"), st["fof2"], sfi)
    v = _RATIO_CACHE.get(k)
    if v is None:
        v = max(0.5, min(1.8, st["fof2"] / max(0.5, fof2_model(st["lat"], st["lon"], ot, sfi))))
        if len(_RATIO_CACHE) > 4000:
            _RATIO_CACHE.clear()
        _RATIO_CACHE[k] = v
    return v


def iono_correction(lat: float, lon: float, t: datetime, ionos: list[dict], sfi: float, field: str = "fof2") -> dict | None:
    """Blend live ionosonde measurements near (lat, lon) into a correction.

    field="fof2": returns the weighted mean ratio measured/model, with each station's model value evaluated
                  at the station's own location and observation time.
    field="hmf2": returns the weighted mean measured hmF2 (km).
    Weight per station = exp(−distance/1500 km) · exp(−|t − observation time| / 60 min); stations farther than
    3000 km or more than 3 h from t are ignored. Returns {"value", "w"} where w ∈ [0, 1) is the total confidence."""
    num = den = 0.0
    for st in ionos:
        if not st or st.get(field) in (None, 0):
            continue
        ot = _obs_time(st)
        if ot is None:
            continue
        dt_min = abs((t - ot).total_seconds()) / 60
        if dt_min > 180:                   # checked first: it's cheap, and rules out every station for later hours
            continue
        if abs(lat - st["lat"]) > 27.5:    # > ~3000 km apart in latitude alone
            continue
        dkm = haversine_km(lat, lon, st["lat"], st["lon"])
        if dkm > 3000:
            continue
        w = math.exp(-dkm / 1500) * math.exp(-dt_min / 60)
        if field == "fof2":
            v = _station_ratio(st, ot, sfi)
        else:
            v = float(st[field])
        num += w * v
        den += w
    if den <= 0:
        return None
    return {"value": num / den, "w": 1 - math.exp(-den)}


# ------------------------------------------------------------------------------------------------
def predict(tx_lat: float, tx_lon: float, rx_lat: float, rx_lon: float, f_khz: float, t: datetime,
            sfi: float = 100, kp: float = 2, xray_flux: float | None = None, power_kw: float | None = None,
            target: str = "", iono: dict | None = None, now: datetime | None = None, bias_db: float = 0.0,
            detail: bool = False) -> dict:
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    # `now` = the time the space-weather inputs describe. Callers should pass it explicitly so a prediction
    # is reproducible; it defaults to the prediction time itself (never silently to the wall clock).
    now = now or t
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    f = f_khz / 1000
    d = max(1.0, haversine_km(tx_lat, tx_lon, rx_lat, rx_lon))
    ssn = ssn_from_sfi(sfi)
    is_mw = f < 1.8
    reasons: list[str] = []
    live_x = xray_flux if abs((t - now).total_seconds()) < 1800 else None   # a flare only matters within ~30 min
    ionos = [iono] if isinstance(iono, dict) else list(iono or [])

    if power_kw is None:
        power_kw = 50.0 if is_mw else 100.0
    gain = 1.0 if is_mw else 12.0          # MW mast vs SW curtain
    beam_db = 0.0
    if not is_mw and target:
        tp = target_point(target, tx_lat, tx_lon)
        if tp:
            b_t = bearing_deg(tx_lat, tx_lon, *tp)
            b_r = bearing_deg(tx_lat, tx_lon, rx_lat, rx_lon)
            diff = abs((b_t - b_r + 180) % 360 - 180)
            beam_db = 0.0 if diff < 25 else -6.0 if diff < 60 else -12.0 if diff < 110 else -17.0
            if beam_db < 0:
                reasons.append(f"antenna beamed {diff:.0f}° away from you ({beam_db:.0f} dB)")
            else:
                reasons.append("you are inside the antenna beam")
    eirp = 10 * math.log10(power_kw * 1000) + gain + beam_db
    n_dbw = noise_dbw(f)

    modes = []

    # ---------- groundwave (mainly MW / low SW) ----------
    if f < 6:
        ag = d * 0.06 * f ** 0.8 + (0 if d < 50 else 3)
        fs = 32.45 + 20 * math.log10(f) + 20 * math.log10(d)
        gw_eirp = 10 * math.log10(power_kw * 1000) + (1.0 if is_mw else 0.0)   # SW curtains put ~0 dBi along the ground
        pr = gw_eirp - fs - ag
        modes.append(("groundwave", pr, {}))

    # ---------- skywave ----------
    mid = intermediate(tx_lat, tx_lon, rx_lat, rx_lon, 0.5)
    if is_mw:
        h, h_src = 110.0, "E layer"
    else:
        # F2 virtual height: ~280 km by day, ~340 km at night; replaced by measured hmF2 near the path if fresh
        cz = max(0.0, math.cos(math.radians(min(95.0, solar_zenith(mid[0], mid[1], t)))))
        h, h_src = 340.0 - 60.0 * cz, "model"
        hc = iono_correction(mid[0], mid[1], t, ionos, sfi, field="hmf2")
        if hc:
            h = (1 - hc["w"]) * h + hc["w"] * max(200.0, min(450.0, hc["value"]))
            h_src = "ionosonde"
    hops, elev, sec_phi, slant = hop_geometry(d, h, 3.0 if not is_mw else 1.0)
    L = d / hops
    reflect_pts = [intermediate(tx_lat, tx_lon, rx_lat, rx_lon, (2 * i + 1) / (2 * hops)) for i in range(hops)]
    pen_pts = []
    for i in range(hops):
        for frac in (0.12, 0.88):
            pen_pts.append(intermediate(tx_lat, tx_lon, rx_lat, rx_lon, (i + frac) / hops))
    chis = [solar_zenith(la, lo, t) for la, lo in pen_pts]
    sec_d = 1 / max(0.25, math.cos(math.asin(min(0.99, R_EARTH * math.cos(math.radians(elev)) / (R_EARTH + 90)))))
    # P.533 style: average the control points of a hop, multiply by the number of hops (not the sum of both ends)
    absorb_raw = hops * sum(d_absorption_db(c, f, ssn, sec_d, live_x) for c in chis) / len(chis)
    absorb = min(ABSORB_CAP_DB, absorb_raw)
    dark_frac = sum(1 for c in chis if c >= 96) / len(chis)

    # foF2 at each reflection point, corrected by ionosondes near THAT point (distance + age weighted)
    fof2s, corrs = [], []
    for la, lo in reflect_pts:
        c = iono_correction(la, lo, t, ionos, sfi, field="fof2")
        k = (1 + c["w"] * (c["value"] - 1)) if c else 1.0
        corrs.append(k)
        fof2s.append(fof2_model(la, lo, t, sfi) * k)
    corr = sum(corrs) / len(corrs)
    min_fof2 = min(fof2s)
    muf = min_fof2 * sec_phi           # secant law on a curved Earth at the path's own layer height
    if is_mw:
        # E-region / night skywave: reflection always possible at MW; D-layer absorption decides
        muf_loss = 0.0
        refl_loss = 10.0 + 2.0 * (hops - 1)
        doy = t.timetuple().tm_yday
        summerness = math.cos(2 * math.pi * (doy - 172) / 365.25) * math.copysign(1.0, rx_lat)
        if summerness > 0.5:
            refl_loss += 4 * summerness
            reasons.append("summer: shorter nights and more thunderstorm static")
    else:
        # probability the day-to-day MUF exceeds f (σ ≈ 12% of the median MUF) -> smooth loss, no cliffs
        sig = 0.12 * muf
        p_open = 0.5 * (1 - math.erf((f - muf) / (sig * math.sqrt(2))))
        muf_loss = min(60.0, -10 * math.log10(max(p_open, 1e-6)))
        refl_loss = LZ_DB + 2.0 * (hops - 1)     # excess system loss + ground reflections between hops
    fs_sky = 32.45 + 20 * math.log10(f) + 20 * math.log10(slant)

    # geomagnetic / auroral penalty: only where the signal actually travels through the ionosphere
    path_pts = reflect_pts + pen_pts
    mlats = [abs(geomag_lat(la, lo)) for la, lo in path_pts]
    mlat = max(mlats)
    kp_loss = 0.0
    oval = 67 - 2.5 * kp
    poleward = sum(1 for m in mlats if m > oval - 5) / len(mlats)
    if poleward > 0:
        kp_loss = max(0.0, (kp - 2) * 3.5) * (1 + max(0.0, mlat - oval) / 10) * poleward
        if kp_loss > 3:
            reasons.append(f"path reaches {mlat:.0f}° magnetic latitude; Kp {kp:.0f} adds {kp_loss:.0f} dB auroral absorption")
    pr_sky = eirp - fs_sky - absorb - muf_loss - refl_loss - kp_loss
    modes.append(("skywave", pr_sky, {"hops": hops, "elev": elev, "muf": muf, "absorb": absorb}))

    best_mode, best_pr, _ = max(modes, key=lambda m: m[1])
    # combine powers (both modes add)
    tot = 10 * math.log10(sum(10 ** (m[1] / 10) for m in modes))
    snr = tot - n_dbw + bias_db
    # score = likelihood of a listenable AM signal: logistic on SNR margin in 5 kHz
    # (SNR 15 dB ≈ 19, 25 dB = 50, 35 dB ≈ 81, 45 dB ≈ 95) — no saturation pile-up at 85-95
    score = 100.0 / (1.0 + math.exp(-(snr - 25.0) / 7.0))

    # ---------- reasons ----------
    if is_mw:
        if absorb > 30:
            reasons.insert(0, f"daylight on the path: D-layer absorbs ~{absorb:.0f} dB of skywave")
        elif dark_frac >= 0.99:
            reasons.insert(0, "whole path is in darkness — MW skywave open")
        else:
            reasons.insert(0, f"path partly dark ({dark_frac*100:.0f}%) — skywave building/fading at dusk/dawn")
        if best_mode == "groundwave" and d < 400:
            reasons.append(f"within groundwave range ({d:.0f} km)")
    else:
        if f > muf * 1.05:
            reasons.insert(0, f"{f:.1f} MHz is above the path MUF ({muf:.1f} MHz) — signal skips through the ionosphere")
        elif f < muf * 0.5 and absorb > 15:
            reasons.insert(0, f"well below MUF ({muf:.1f} MHz) and sunlit: {absorb:.0f} dB D-layer absorption")
        else:
            reasons.insert(0, f"MUF {muf:.1f} MHz supports {f:.1f} MHz; absorption {absorb:.0f} dB over {hops} hop(s)")
    if live_x and live_x >= 1e-5 and dark_frac < 1:
        reasons.append("solar flare in progress: sunlit HF paths fading out (SWF)")

    out = {
        "score": round(score, 1), "snr_db": round(snr, 1), "mode": best_mode if score > 5 else "closed",
        "distance_km": round(d), "bearing": round(bearing_deg(rx_lat, rx_lon, tx_lat, tx_lon), 1),
        "hops": hops, "elevation": round(elev, 1), "muf_mhz": round(muf, 2), "fof2": round(min_fof2, 2),
        "absorption_db": round(absorb, 1), "dark_fraction": round(dark_frac, 2), "kp_loss": round(kp_loss, 1),
        "reasons": reasons[:4], "iono_correction": round(corr, 3), "layer_height_km": round(h),
        "muf_loss_db": round(muf_loss, 1) if not is_mw else 0.0,
        # every input, so a stored prediction can be reproduced exactly later
        "inputs": {"model": MODEL_VERSION, "t": t.isoformat(), "data_time": now.isoformat(), "f_khz": f_khz,
                   "tx": [tx_lat, tx_lon], "rx": [rx_lat, rx_lon], "sfi": sfi, "ssn": round(ssn, 1), "kp": kp,
                   "xray_flux": live_x, "power_kw": power_kw, "target": target, "bias_db": bias_db,
                   "height_source": h_src, "ionosondes": [i.get("code") for i in ionos if i]},
    }
    if detail:
        out["reflect_points"] = [[round(a, 3), round(b, 3)] for a, b in reflect_pts]
        out["fof2_points"] = [round(x, 2) for x in fof2s]
        # corrected foF2 sampled along the whole path (the Lab draws exactly this)
        out["fof2_profile"] = [round(fof2_model(*intermediate(tx_lat, tx_lon, rx_lat, rx_lon, i / 20), t, sfi) * corr, 2)
                               for i in range(21)]
        out["zenith_points"] = [round(c, 1) for c in chis]
        out["hop_length_km"] = round(L)
        out["groundwave_db"] = round(modes[0][1] - n_dbw, 1) if len(modes) > 1 else None
    return out


def band_board(rx_lat: float, rx_lon: float, t: datetime, sfi: float, kp: float, xray: float | None = None,
               iono: dict | None = None) -> dict:
    """GREEN/AMBER/RED status per band averaged over sample paths in 8 directions at 2 ranges."""
    res = {}
    for band, fk in BANDS_KHZ.items():
        scores = []
        dists = (800, 2000) if band == "MW" else (2500, 7000)
        for brg in range(0, 360, 45):
            for dk in dists:
                lat, lon = _dest(rx_lat, rx_lon, brg, dk)
                scores.append(predict(lat, lon, rx_lat, rx_lon, fk, t, sfi, kp, xray, iono=iono)["score"])
        scores.sort()
        s = sum(scores[-6:]) / 6            # best directions matter most
        res[band] = {"score": round(s), "status": "GREEN" if s >= 50 else "AMBER" if s >= 25 else "RED"}
    return res


def _dest(lat: float, lon: float, brg: float, d_km: float) -> tuple[float, float]:
    p1, l1, b, dr = math.radians(lat), math.radians(lon), math.radians(brg), d_km / R_EARTH
    p2 = math.asin(math.sin(p1) * math.cos(dr) + math.cos(p1) * math.sin(dr) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(dr) * math.cos(p1), math.cos(dr) - math.sin(p1) * math.sin(p2))
    return math.degrees(p2), (math.degrees(l2) + 540) % 360 - 180


def layer_profile(lat: float, lon: float, t: datetime, sfi: float) -> dict:
    """Layer heights/densities (relative) for the animated ionosphere column."""
    chi = solar_zenith(lat, lon, t)
    cosx = max(0.0, math.cos(math.radians(min(chi, 95))))
    return {
        "zenith": round(chi, 1),
        "D": {"h": 75, "density": round(cosx ** 1.3, 3)},
        "E": {"h": 110, "density": round(0.15 + 0.85 * cosx ** 0.5, 3), "foE": round(0.9 * ((180 + 1.44 * ssn_from_sfi(sfi)) * cosx) ** 0.25 if cosx > 0 else 0.5, 2)},
        "F1": {"h": 190, "density": round(cosx ** 0.6, 3)},
        "F2": {"h": round(250 + 80 * (1 - cosx), 0), "density": round(fof2_model(lat, lon, t, sfi) / 12, 3),
               "foF2": round(fof2_model(lat, lon, t, sfi), 2)},
    }
