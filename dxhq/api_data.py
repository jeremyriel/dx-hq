"""Data API: stations, identification, logbook, missions (re-check + wishlist), propagation, map feeds."""
from __future__ import annotations

import csv
import io
import json
import re
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from sqlmodel import or_, select

from .config import CACHE, config
from .db import (AntennaProfile, CheckAttempt, LogEntry, QualitySample, Recording, Schedule, Wish, band_for,
                 session, utcnow)
from .geo import bearing_deg, haversine_km, maidenhead, solar_position
from .prop.model import BANDS_KHZ, band_board, layer_profile, predict, schedule_on_air
from .prop.space import space

router = APIRouter(prefix="/api")


# ============================================================================================ helpers
def home() -> tuple[float, float]:
    h = config.data["home"]
    return float(h["lat"]), float(h["lon"])


def r4(x) -> float | None:
    """Coordinates are kept to 4 decimals (about 11 m), which is what the LOG form's inputs accept."""
    if x is None or x == "":
        return None
    try:
        return round(float(x), 4)
    except (TypeError, ValueError):
        return None


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def conditions() -> dict:
    sm = space.summary()
    return {"sfi": sm.get("sfi") or 100.0, "kp": sm.get("kp") if sm.get("kp") is not None else 2.0,
            "xray": sm.get("xray_flux")}


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


_bias_cache: dict = {"t": 0, "v": {}}


def learned_bias() -> dict[str, float]:
    """Per-band correction (dB) learned from what you actually heard vs. what was predicted."""
    if time.time() - _bias_cache["t"] < 300:
        return _bias_cache["v"]
    adj: dict[str, float] = defaultdict(float)
    with session() as s:
        for e in s.exec(select(LogEntry)).all():
            if (e.id_status or "probable") not in ("verified", "probable"):
                continue              # an uncertain ID must not teach the model that a path was open
            p = json.loads(e.conditions_json or "{}").get("pred_score")
            if p is not None and p < 40:
                adj[e.band] += 2.0 * (40 - p) / 40
        logs = {e.id: e for e in s.exec(select(LogEntry)).all()}
        for a in s.exec(select(CheckAttempt)).all():
            e = logs.get(a.log_id)
            if not e or a.pred_score is None:
                continue
            if a.heard and a.pred_score < 40:
                adj[e.band] += 1.5
            elif not a.heard and a.pred_score > 60:
                adj[e.band] -= 1.5
    v = {k: max(-10.0, min(10.0, x)) for k, x in adj.items()}
    _bias_cache.update(t=time.time(), v=v)
    return v


def score_row(r, t: datetime | None = None, detail: bool = False) -> dict | None:
    if r.lat is None or r.lon is None:
        return None
    t = t or now_utc()
    c = conditions()
    hl, ho = home()
    iono = space.ionos()
    return predict(r.lat, r.lon, hl, ho, r.freq_khz, t, c["sfi"], c["kp"], c["xray"], r.power_kw, r.target,
                   iono=iono, now=now_utc(), bias_db=learned_bias().get(band_for(r.freq_khz), 0.0), detail=detail)


def sched_dict(r: Schedule, t: datetime | None = None, with_score: bool = True) -> dict:
    t = t or now_utc()
    d = r.model_dump()
    d["on_air"] = schedule_on_air(r.start_utc, r.end_utc, r.days, t)
    d["band"] = band_for(r.freq_khz)
    d["lat"], d["lon"] = r4(r.lat), r4(r.lon)
    if r.lat is not None:
        hl, ho = home()
        d["distance_km"] = round(haversine_km(hl, ho, r.lat, r.lon))
        d["bearing"] = round(bearing_deg(hl, ho, r.lat, r.lon))
    if with_score:
        p = score_row(r, t)
        d["score"] = p["score"] if p else None
        d["reasons"] = p["reasons"] if p else []
    return d


def active_antenna_id() -> int | None:
    with session() as s:
        a = s.exec(select(AntennaProfile).where(AntennaProfile.active == True)).first()  # noqa: E712
        return a.id if a else None


# ============================================================================================ codes & sources
@router.get("/codes")
def codes():
    p = CACHE / "eibi_codes.json"
    if not p.exists():
        return {}
    d = json.loads(p.read_text(encoding="utf-8"))
    return {k: d[k] for k in ("languages", "countries", "targets")}


@router.get("/sources")
def sources_status():
    from .data import sources
    return sources.status()


@router.post("/sources/{name}/refresh")
def sources_refresh(name: str):
    from .data import sources
    if name not in sources.SOURCES:
        raise HTTPException(404)
    if config.demo:
        raise HTTPException(409, "demo mode uses a bundled schedule snapshot")
    try:
        return sources.refresh(name, force=True)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


# ============================================================================================ schedule / lookup
OPEN_MIN = 10.0          # chance (score) from which a station counts as "possible" (weak but findable)
_win_memo: dict = {"v": {}, "pruned": 0.0}
FRESH_S, MAX_AGE_S = 1800, 3600          # refreshed in the background after 30 min; never used after 60 min


def _chance_at(r, t: datetime, key_t: int, max_age: float = MAX_AGE_S) -> float | None:
    """Path score for this transmitter at time t, memoised per (site, freq, power, beam, time key).
    Entries are reused for up to an hour (space weather moves slowly); the warm-up thread refreshes them sooner."""
    if r.lat is None or r.lon is None:
        return None
    v, now = _win_memo["v"], time.time()
    if now - _win_memo["pruned"] > 600:    # forget past hours / stale entries
        for kk in [kk for kk, (_, ts) in list(v.items()) if now - ts > MAX_AGE_S]:
            v.pop(kk, None)
        _win_memo["pruned"] = now
    k = (round(r.lat, 2), round(r.lon, 2), r.freq_khz, r.power_kw, r.target or "", key_t)
    hit = v.get(k)
    if hit is None or now - hit[1] > max_age:
        p = score_row(r, t)
        hit = (p["score"] if p else None, now)
        v[k] = hit
    return hit[0]


def NOW_KEY(t: datetime) -> int:
    return -int(t.timestamp() // 1800)       # "now" is re-modelled every 30 min (with the memo)


def window_times(t: datetime, hours: float) -> list:
    step = 30 if hours <= 6 else 60
    t0 = t.replace(second=0, microsecond=0)
    nxt = t0 + timedelta(minutes=step - t0.minute % step)
    return [t] + [nxt + timedelta(minutes=step * i) for i in range(int(hours * 60 // step))]


def window_info(r, t: datetime, hours: float, times: list | None = None, onmemo: dict | None = None) -> dict:
    """When in the next `hours` this station is on air, its best chance then, and its first open window.

    Samples every 30 min (60 min beyond 6 h); the model is evaluated at up to 6 of the on-air samples."""
    step = 30 if hours <= 6 else 60
    times = times or window_times(t, hours)
    pat = (r.start_utc, r.end_utc, r.days)
    if onmemo is not None and pat in onmemo:
        on = onmemo[pat]
    else:
        on = [x for x in times if schedule_on_air(r.start_utc, r.end_utc, r.days, x)]
        if onmemo is not None:
            onmemo[pat] = on
    res = {"next_on_utc": on[0].isoformat() if on else None, "best": None, "best_utc": None,
           "open_from_utc": None, "open_to_utc": None, "on_hours": round(len(on) * step / 60, 1) if on else 0}
    if not on or r.lat is None:
        return res
    pick = on if len(on) <= 4 else [on[round(i * (len(on) - 1) / 3)] for i in range(4)]
    scores = {}
    age = FRESH_S if _in_warm() else MAX_AGE_S

    def eval_at(x):
        kt = NOW_KEY(t) if x is t else int(x.timestamp() // 3600)      # future: one model run per hour
        scores[x] = _chance_at(r, x, kt, age)
        return scores[x]

    for x in pick:
        eval_at(x)
    best_t = max(scores, key=lambda x: scores[x] if scores[x] is not None else -1)
    res["best"], res["best_utc"] = scores[best_t], best_t.isoformat()
    # first open stretch: consecutive on-air samples with chance >= OPEN_MIN. Untested samples borrow the
    # nearest tested value; where that would call one open, it is checked for real (up to 4 extra runs).
    extra = 0

    def chance(x):
        nonlocal extra
        if x in scores:
            return scores[x]
        ev = sorted(scores)
        guess = scores[min(ev, key=lambda e: abs((e - x).total_seconds()))]
        if (guess or 0) >= OPEN_MIN and extra < 4:
            extra += 1
            return eval_at(x)
        return guess

    start = end = None
    for x in on:
        ok = (chance(x) or 0) >= OPEN_MIN
        if ok and start is None:
            start = end = x
        elif ok and start is not None and (x - end) <= timedelta(minutes=step):
            end = x
        elif start is not None:
            break
    best_t = max(scores, key=lambda x: scores[x] if scores[x] is not None else -1)   # include the extra checks
    res["best"], res["best_utc"] = scores[best_t], best_t.isoformat()
    if start is not None:
        res["open_from_utc"] = start.isoformat()
        stop = end + timedelta(minutes=step if end is not t else 0)
        be = end.replace(hour=(r.end_utc // 100) % 24, minute=r.end_utc % 100, second=0, microsecond=0)
        if be <= end:
            be += timedelta(days=1)
        res["open_to_utc"] = min(stop, be).isoformat()     # never past the end of the broadcast
    return res


@router.get("/schedule")
def schedule(freq: float | None = None, tol: float = 2.0, q: str = "", onair: bool = False, band: str = "",
             source: str = "", limit: int = 300, within_h: float | None = None, min_chance: float = 0.0,
             sort: str = "", keep_off: bool = False):
    """Station search.  onair=true -> on air now.  within_h=N -> on air now or at any time in the next N hours
    (0 < N <= 24); each row then carries its best chance in that window ("possibility") and its first open window.
    keep_off=true also keeps rows that are not on air in the window (possibility = none).
    min_chance keeps only rows whose possibility reaches it.  sort = possibility | now | soonest | freq | distance."""
    t = now_utc()
    win = max(0.0, min(24.0, within_h)) if within_h is not None else None
    with session() as s:
        st = select(Schedule)
        if freq:
            st = st.where(Schedule.freq_khz >= freq - tol, Schedule.freq_khz <= freq + tol)
        if q:
            like = f"%{q}%"
            st = st.where(or_(Schedule.station.ilike(like), Schedule.country.ilike(like), Schedule.language.ilike(like),
                              Schedule.site.ilike(like)))
        if source:
            st = st.where(Schedule.source == source)
        wide = onair or band or win is not None or min_chance > 0 or sort
        rows = s.exec(st.order_by(Schedule.freq_khz, Schedule.start_utc).limit(20000 if wide else limit)).all()
    out = []
    seen = set()
    wtimes, onmemo = (window_times(t, win), {}) if win is not None else (None, None)
    if win is not None and threading.current_thread().name != "dxhq-window-warm":
        _note_window_use()
    from .data.merge import merge_rows
    merged = merge_rows([r for r in rows if not band or band_for(r.freq_khz) == band])
    for i, g in enumerate(merged):
        r = g.row
        _bg_pause(i)
        dup = (r.freq_khz, norm(r.station), r.start_utc, r.end_utc, r.days)
        if dup in seen:                    # the same broadcast listed twice (e.g. by two sources)
            continue
        seen.add(dup)
        now_on = schedule_on_air(r.start_utc, r.end_utc, r.days, t)
        if onair and not now_on:
            continue
        if win is not None:
            w = window_info(r, t, win, wtimes, onmemo)
            if w["next_on_utc"] is None and not keep_off:
                continue
            d = sched_dict(r, t, with_score=False)
            p = _chance_at(r, t, NOW_KEY(t))
            d["score"] = p
            d["reasons"] = []
            d.update(w)
            d["possibility"] = w["best"]
        else:
            d = sched_dict(r, t, with_score=False)
            d["score"] = _chance_at(r, t, NOW_KEY(t))
            d["reasons"] = []
            d["possibility"] = d["score"] if now_on else None
        if min_chance > 0 and (d["possibility"] or 0) < min_chance:
            continue
        d["sources"] = g.sources
        d["source"] = "+".join(g.sources)
        if len(g.names) > 1:
            d["also_known_as"] = [n for n in g.names if n != r.station][:3]
        out.append(d)
        if not wide and len(out) >= limit:
            break
    keyf = {
        "possibility": lambda d: (-(d["possibility"] if d["possibility"] is not None else -1), d["freq_khz"]),
        "now": lambda d: (-d["on_air"], -(d["score"] if d["score"] is not None else -1), d["freq_khz"]),
        "soonest": lambda d: (d.get("next_on_utc") or "9", -(d["possibility"] or 0)),
        "freq": lambda d: (d["freq_khz"], d["start_utc"]),
        "distance": lambda d: (d.get("distance_km") if d.get("distance_km") is not None else 1e9),
    }.get(sort)
    if keyf:
        out.sort(key=keyf)
    out = out[:limit]
    if limit > 1:                          # reasons only for what is shown (they need the full model run)
        for d in out:
            if d["lat"] is not None:
                p = score_row(_Row(d), datetime.fromisoformat(d["best_utc"]) if d.get("best_utc") else t)
                d["reasons"] = p["reasons"] if p else []
    return out


_warm = {"last_use": 0.0, "slot": None, "thread": None}


def _warm_loop():
    """Keep the 24 h chance memo filled while you use the window search (stops 2 h after the last search).
    Runs slowly (it pauses every few rows) so it never competes with the audio processing."""
    time.sleep(60)                         # let the search that started it finish first
    while time.time() - _warm["last_use"] < 7200:
        slot = int(time.time() // 1800)
        if _warm["slot"] != slot:
            try:
                schedule(within_h=24, sort="possibility", limit=1)
                _warm["slot"] = slot
            except Exception:  # noqa: BLE001
                pass
        time.sleep(30)
    _warm["thread"] = None


def _note_window_use():
    _warm["last_use"] = time.time()
    if _warm["thread"] is None:
        _warm["thread"] = threading.Thread(target=_warm_loop, name="dxhq-window-warm", daemon=True)
        _warm["thread"].start()


BUSY_CHECK = lambda: False              # app.py points this at the audio engine's load guard


def _in_warm() -> bool:
    return threading.current_thread().name == "dxhq-window-warm"


def _bg_pause(i: int):
    if i % 40 == 0 and _in_warm():
        time.sleep(0.03)
        for _ in range(10):                # the audio processing is struggling: wait (up to 5 s at a time)
            if not BUSY_CHECK():
                break
            time.sleep(0.5)


class _Row:
    """Minimal stand-in so score_row can run on a dict from sched_dict."""
    def __init__(self, d: dict):
        self.lat, self.lon, self.freq_khz = d["lat"], d["lon"], d["freq_khz"]
        self.power_kw, self.target = d.get("power_kw"), d.get("target") or ""


@router.post("/schedule")
def schedule_add(body: dict):
    with session() as s:
        r = Schedule(source="USER", freq_khz=float(body["freq_khz"]), start_utc=int(body.get("start_utc", 0)),
                     end_utc=int(body.get("end_utc", 2400)), days=body.get("days", ""), station=body.get("station", ""),
                     country=body.get("country", ""), language=body.get("language", ""), site=body.get("site", ""),
                     lat=body.get("lat"), lon=body.get("lon"), power_kw=body.get("power_kw"), remarks=body.get("remarks", ""))
        s.add(r); s.commit(); s.refresh(r)
        return r.model_dump()


@router.delete("/schedule/{sid}")
def schedule_delete(sid: int):
    with session() as s:
        r = s.get(Schedule, sid)
        if r and r.source == "USER":
            s.delete(r); s.commit()
    return {"ok": True}


def _path_verdict(p: dict | None, f_khz: float) -> dict:
    """Plain, deterministic verdict on whether the ionosphere (or ground wave) can carry this signal to you now.
    Uses the propagation model's own numbers: MUF vs frequency, D-layer absorption, predicted SNR (score)."""
    if not p:
        return {"state": "UNKNOWN", "text": "no transmitter coordinates", "mode": None}
    mode, sc = p.get("mode"), p.get("score") or 0
    muf, f = p.get("muf_mhz") or 0, f_khz / 1000
    absorb = p.get("absorption_db") or 0
    above_muf = f_khz > 1710 and muf and f > muf * 1.05
    if mode == "groundwave":
        txt = f"ground wave ({p.get('distance_km')} km: close enough without the ionosphere)"
    elif above_muf:
        txt = f"ionosphere closed for {f:.2f} MHz: above the path MUF {muf:.1f} MHz, the wave goes through to space"
    elif mode in ("skywave", "mixed"):
        txt = (f"ionosphere open: MUF {muf:.1f} MHz vs {f:.2f} MHz, {p.get('hops', '?')} hop(s) at {p.get('elevation')}°"
               + (f", D-layer absorption {absorb:.0f} dB" if absorb >= 1 else ""))
    else:
        txt = "no usable path: " + (p.get("reasons") or ["signal predicted below the noise"])[0]
    state = "OPEN" if sc >= 45 else "MARGINAL" if sc >= 15 else "CLOSED"
    if above_muf:
        state = "CLOSED" if sc < 15 else "MARGINAL"
    if state == "CLOSED" and not above_muf and mode in ("skywave", "groundwave", "mixed"):
        txt = txt.replace("ionosphere open:", "ionosphere reflects, but the signal arrives too weak (SNR "
                          f"{p.get('snr_db', 0):.0f} dB):")
    elif state == "MARGINAL" and not above_muf and mode in ("skywave", "mixed"):
        txt = txt.replace("ionosphere open:", "ionosphere open, signal weak:")
    return {"state": state, "text": txt, "mode": mode, "score": round(sc, 1), "muf_mhz": muf,
            "absorption_db": round(absorb, 1), "hops": p.get("hops"), "elevation": p.get("elevation"),
            "dark_fraction": p.get("dark_fraction"), "snr_db": p.get("snr_db")}


# Whisper ISO-639-1 codes -> the language names used in the EiBi / FCC schedules
ISO_LANG = {"en": "English", "es": "Spanish", "pt": "Portuguese", "fr": "French", "de": "German", "it": "Italian",
            "ru": "Russian", "uk": "Ukrainian", "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "ar": "Arabic",
            "fa": "Persian", "tr": "Turkish", "hi": "Hindi", "ur": "Urdu", "bn": "Bengali", "id": "Indonesian",
            "vi": "Vietnamese", "th": "Thai", "ro": "Romanian", "pl": "Polish", "nl": "Dutch", "el": "Greek",
            "he": "Hebrew", "sw": "Swahili", "am": "Amharic", "ha": "Hausa", "so": "Somali", "ps": "Pashto",
            "my": "Burmese", "km": "Khmer", "tl": "Tagalog", "hu": "Hungarian", "cs": "Czech", "sk": "Slovak",
            "sr": "Serbian", "hr": "Croatian", "bg": "Bulgarian", "sq": "Albanian", "hy": "Armenian", "ka": "Georgian",
            "az": "Azeri", "uz": "Uzbek", "kk": "Kazakh", "ta": "Tamil", "te": "Telugu", "ne": "Nepali", "si": "Sinhala",
            "ms": "Malay", "yo": "Yoruba", "fi": "Finnish", "sv": "Swedish", "no": "Norwegian", "da": "Danish"}


def _lang_name(language: str) -> str:
    l = (language or "").strip()
    return ISO_LANG.get(l.lower()[:2], l) if len(l) <= 3 else l


def _lang_match(heard: str, scheduled: str) -> bool | None:
    """True / False when both are known, None when the schedule doesn't say. Chinese covers Mandarin/Cantonese."""
    if not heard or not scheduled:
        return None
    h, s = heard.lower(), scheduled.lower()
    if h.startswith("chinese"):
        return any(w in s for w in ("chinese", "mandarin", "cantonese", "standard chinese", "hakka", "min"))
    return h[:5] in s or s[:5] in h


@router.get("/identify")
def identify(freq: float, language: str = "", t: str = "", lang_prob: float = 0.0):
    """Rank who you are probably hearing on `freq` right now.

    language: what you hear (ISO code like 'pt' from Whisper, or a name). A match boosts a candidate (×1.8);
    with a confident detection (lang_prob ≥ 0.6, or typed by you: lang_prob 0) a clear mismatch costs ×0.35."""
    when = datetime.fromisoformat(t).replace(tzinfo=timezone.utc) if t else now_utc()
    tol = 1.0 if freq <= 1710 else 3.0
    with session() as s:
        rows = s.exec(select(Schedule).where(Schedule.freq_khz >= freq - tol, Schedule.freq_khz <= freq + tol)).all()
    from .data.merge import merge_rows
    cands = []
    lang = _lang_name(language)
    confident = lang and (lang_prob == 0 or lang_prob >= 0.6)
    for g in merge_rows(rows):   # the same broadcast from several lists counts once
        r = g.row
        on = schedule_on_air(r.start_utc, r.end_utc, r.days, when)
        p = score_row(r, when, detail=True)
        prop = p["score"] if p else 25.0
        # two independent tests: is it transmitting, AND can its signal physically reach you right now?
        path = _path_verdict(p, r.freq_khz)
        gate = {"OPEN": 1.0, "MARGINAL": 0.6, "CLOSED": 0.12, "UNKNOWN": 0.5}[path["state"]]
        conf = prop * gate * (1.0 if on else 0.15) * (1.0 - min(0.6, abs(r.freq_khz - freq) / (tol * 2)))
        why = []
        if on:
            why.append("scheduled on air now")
        else:
            why.append(f"NOT scheduled now ({r.start_utc:04d}-{r.end_utc:04d} {r.days or 'daily'})")
        why.append(f"path {path['state']}: {path['text']}")
        lm = _lang_match(lang, r.language) if lang else None
        if lm is True:
            conf *= 1.8
            why.append(f"language matches what you hear ({r.language})")
        elif lm is False and confident:
            conf *= 0.35
            why.append(f"language mismatch: scheduled {r.language}, heard {lang}")
        if len(g.sources) > 1:   # independent schedules agree: more likely real and current
            conf *= min(1.25, 1 + 0.12 * (len(g.sources) - 1))
            why.append(f"listed by {len(g.sources)} schedules ({', '.join(g.sources)})")
        d = sched_dict(r, when, with_score=False)
        d.update(confidence=round(min(100.0, conf), 1), why=why, score=prop, path=path, lang_match=lm,
                 sources=g.sources, also_known_as=[n for n in g.names if n != r.station][:3])
        cands.append(d)
    cands.sort(key=lambda c: -c["confidence"])
    # collapse duplicates (same station+site)
    seen, out = set(), []
    for c in cands:
        k = (norm(c["station"]), c["site"])
        if k in seen:
            continue
        seen.add(k)
        out.append(c)
    return out[:15]


# ============================================================================================ logbook
def _log_dict(e: LogEntry, full: bool = True) -> dict:
    d = e.model_dump()
    d["settings"] = json.loads(e.settings_json or "{}")
    snap = json.loads(e.conditions_json or "{}")
    d.pop("settings_json"); d.pop("conditions_json")
    d["alternates"] = json.loads(d.pop("alternates_json", None) or "[]")
    d["id_status"] = d.get("id_status") or "probable"
    if full:
        d["conditions"] = snap
    else:  # compact view for lists
        sp = (snap.get("space") or {}).get("summary") or {k: snap.get(k) for k in ("sfi", "kp", "xray_class")}
        wh = snap.get("weather_home") or {}
        d["conditions"] = {"sfi": sp.get("sfi"), "kp": sp.get("kp"), "a_index": sp.get("a_index"),
                           "xray_class": sp.get("xray_class"), "bz": sp.get("bz"), "wind_speed": sp.get("wind_speed"),
                           "pred_score": snap.get("pred_score"), "temp_c": wh.get("temperature_2m"),
                           "weather_code": wh.get("weather_code"), "pressure": wh.get("pressure_msl"),
                           "qrn_risk": wh.get("qrn_risk"), "home_sun_elev": (snap.get("sun") or {}).get("home_elevation"),
                           "dark_fraction": (snap.get("prediction") or {}).get("dark_fraction"),
                           "muf": (snap.get("prediction") or {}).get("muf_mhz")}
        rc = snap.get("reception") or {}
        d["reception"] = {k: rc.get(k) for k in ("id", "sqi_avg", "sqi_min", "sqi_max", "content_main")} if rc else None
    return d


@router.get("/log/{lid}/snapshot")
def log_snapshot(lid: int):
    with session() as s:
        e = s.get(LogEntry, lid)
        if not e:
            raise HTTPException(404)
        return json.loads(e.conditions_json or "{}")


def _log_query(q: str) -> list:
    """Logbook search terms, all of which must match. A number is a frequency: "5000", "5000khz", "5000 kHz",
    "9.42 MHz" / "9.42mhz" (whole kHz match within ±0.5 kHz, decimals like 9420.5 within ±0.05). Words match station,
    country, language, notes, QTH / site or logger. "WWV 5000" = WWV logged on 5000 kHz."""
    import re
    toks = q.replace(",", " ").split()
    out, i = [], 0
    while i < len(toks):
        t = toks[i].lower()
        m = re.fullmatch(r"(\d+(?:\.\d+)?)(khz|mhz|k|m)?", t)
        if m:
            v = float(m.group(1))
            unit = m.group(2) or (toks[i + 1].lower() if i + 1 < len(toks) and toks[i + 1].lower() in ("khz", "mhz") else "")
            if unit and not m.group(2):
                i += 1                                   # "5000 kHz": the unit was its own word
            mhz = unit.startswith("m") or (not unit and "." in m.group(1) and v < 31)
            tol = 0.05 if ("." in m.group(1) and not mhz) else 0.5   # "9420.5" exact; "9.42 MHz" = 9420 ± 0.5
            if mhz:
                v *= 1000.0                              # (a bare "9.42" is MHz too: no SW/MW channel is < 31 kHz)
            out.append((LogEntry.freq_khz >= v - tol) & (LogEntry.freq_khz <= v + tol))
        else:
            like = f"%{toks[i]}%"
            cols = [getattr(LogEntry, c) for c in ("station", "country", "language", "notes", "qth", "site", "logger")
                    if hasattr(LogEntry, c)]
            out.append(or_(*[c.ilike(like) for c in cols]))
        i += 1
    return out


@router.get("/log")
def log_list(q: str = "", band: str = "", limit: int = 2000, logger: str = ""):
    with session() as s:
        st = select(LogEntry).order_by(LogEntry.ts_utc.desc())
        for cond in _log_query(q):
            st = st.where(cond)
        if logger:
            st = st.where(LogEntry.logger == logger)
        if band:
            st = st.where(LogEntry.band == band)
        rows = s.exec(st.limit(limit)).all()
        recs = defaultdict(list)
        for r in s.exec(select(Recording).where(Recording.log_id != None)).all():  # noqa: E711
            recs[r.log_id].append({"id": r.id, "file": r.path, "duration_s": r.duration_s, "transcript": r.transcript[:200]})
    out = []
    for e in rows:
        d = _log_dict(e, full=False)
        d["recordings"] = recs.get(e.id, [])
        out.append(d)
    return out


@router.post("/log")
def log_add(body: dict):
    from .app import coach, engine
    f = float(body["freq_khz"])
    ts = (datetime.fromisoformat(body["ts_utc"].replace("Z", "")).replace(tzinfo=timezone.utc)
          if body.get("ts_utc") else utcnow())
    lat, lon = body.get("lat"), body.get("lon")
    sched = None
    if body.get("schedule_id"):
        with session() as s:
            sched = s.get(Schedule, int(body["schedule_id"]))
        if sched and lat is None:
            lat, lon = sched.lat, sched.lon
    lat, lon = r4(lat), r4(lon)
    from .snapshot import capture
    from .audio.tape import CAPTURES, capture_exists
    # reception capture taken on RECEIVE (signal tape, SQI over the window, radio/DSP at that moment)
    rc = None
    if capture_exists(body.get("capture_id")):
        rc = json.loads((CAPTURES / f"{body['capture_id']}.json").read_text(encoding="utf-8"))
    hl, ho = home()
    dist = brg = None
    if lat is not None and lon is not None:
        dist = round(haversine_km(hl, ho, lat, lon), 1)
        brg = round(bearing_deg(hl, ho, lat, lon), 1)
    settings = {"radio": dict((rc or {}).get("radio") or coach.radio), **(body.get("settings") or {}),
                "dsp": {b["key"]: {"enabled": b["enabled"], "auto": b["auto"]} for b in engine.chain.status()},
                "antenna_id": active_antenna_id()}
    # comprehensive environment capture (weather, space weather, ionosphere, path, audio, radio, notes...)
    cond = capture(f, lat, lon, ts.replace(tzinfo=timezone.utc), notes=body.get("notes", ""),
                   extra={"station": body.get("station"), "country": body.get("country"), "language": body.get("language"),
                          "sinpo": body.get("sinpo"), "logger": body.get("logger"), "schedule": sched.model_dump() if sched else None,
                          "operator_settings": body.get("settings")},
                   power_kw=sched.power_kw if sched else None, target=sched.target if sched else "")
    cond["pred_score"] = (cond.get("prediction") or {}).get("score")
    if rc:
        cond["reception"] = rc
        base = cond.get("radio") or {}
        cond["radio"] = {**base, **{k: v for k, v in (rc.get("radio") or {}).items() if k in base}}   # values as they were while listening
    for r in (cond.get("radio"), settings["radio"]):
        if isinstance(r, dict) and not r.get("freq_khz"):
            r["freq_khz"] = f          # tuner box left blank on RECEIVE: the logged frequency is what was tuned
    sqi = body.get("sqi")
    if sqi is None:
        sqi = rc.get("sqi_avg") if rc else engine.analyzer.metrics.get("sqi")
    id_status = _id_status(body)
    alts = [a for a in (body.get("alternates") or []) if isinstance(a, dict) and a.get("station")][:6]
    with session() as s:
        clear = [x for x in s.exec(select(LogEntry)).all() if (x.id_status or "probable") in COUNTED]   # NULL = pre-existing = probable
        prev_station = any(norm(x.station) == norm(body.get("station", "")) for x in clear)
        prev_country = any(x.country == body.get("country", "") for x in clear)
        e = LogEntry(id_status=id_status, alternates_json=json.dumps(alts, default=str),
                     language_heard=str(body.get("language_heard") or "")[:80],ts_utc=ts, freq_khz=f, band=band_for(f), station=body.get("station", ""), country=body.get("country", ""),
                     language=body.get("language", ""), site=body.get("site", "") or (sched.site if sched else ""),
                     lat=lat, lon=lon, distance_km=dist, bearing=brg, sinpo=body.get("sinpo", ""),
                     sqi=float(sqi) if sqi is not None else None, notes=body.get("notes", ""),
                     settings_json=json.dumps(settings), conditions_json=json.dumps(cond, default=str),
                     antenna_id=active_antenna_id(), schedule_id=body.get("schedule_id"), verified=bool(body.get("verified")),
                     logger=str(body.get("logger") or "").strip()[:60])
        s.add(e); s.commit(); s.refresh(e)
        # achieve wishlist items for this station (only a clear ID counts)
        if id_status in COUNTED:
            for w in s.exec(select(Wish).where(Wish.achieved == False)).all():  # noqa: E712
                if norm(w.station) and norm(w.station) == norm(e.station):
                    w.achieved = True
                    s.add(w)
        s.commit()
        s.refresh(e)          # the commit above expires e; reload before serialising
        d = _log_dict(e)
    # recordings: the ones you ticked in the LOG form are attached explicitly (no guessing), then any other
    # unattached take on this frequency/time is matched; a take still running is tagged so it attaches on stop
    want = [int(x) for x in (body.get("recording_ids") or []) if str(x).isdigit()]
    if body.get("recording_id"):
        want.append(int(body["recording_id"]))
    explicit = []
    if want:
        with session() as s:
            for rid in dict.fromkeys(want):
                r = s.get(Recording, rid)
                if r and r.log_id in (None, d["id"]):
                    r.log_id = d["id"]; s.add(r); explicit.append(rid)
            s.commit()
    pending = None
    if body.get("attach_active", True) and engine.recorder.active:
        rf = engine.recorder.tags.get("freq_khz")
        if not rf or abs(float(rf) - f) <= 2:
            with engine.recorder.lock:
                engine.recorder.tags["log_id"] = d["id"]
            pending = {"file": engine.recorder.path.name if engine.recorder.path else "", "elapsed_s": round(engine.recorder.elapsed(), 1)}
    d["linked_recordings"] = explicit + [rid for rid, lid in link_recordings() if lid == d["id"] and rid not in explicit]
    d["recording_pending"] = pending
    _bias_cache["t"] = 0
    if id_status not in COUNTED:      # a tentative / unidentified catch is never announced as a new contact
        prev_station = prev_country = True
    d["new_station"] = bool(d["station"]) and not prev_station
    d["new_country"] = bool(d["country"]) and not prev_country
    return d


ID_STATUSES = ("verified", "probable", "tentative", "unidentified")
COUNTED = ("verified", "probable")      # only clear IDs count toward totals, new contacts, wishlist, learning


def _id_status(body: dict) -> str:
    s = str(body.get("id_status") or "").lower()
    if body.get("verified"):
        return "verified"
    return s if s in ID_STATUSES else ("unidentified" if not body.get("station") else "probable")


def detach_orphan_recordings() -> list[int]:
    """Recordings pointing at a log entry that no longer exists (deleted before this fix) are detached, so a new
    entry that reuses the id doesn't silently inherit them. Returns the detached recording ids."""
    out = []
    with session() as s:
        ids = {e.id for e in s.exec(select(LogEntry)).all()}
        for r in s.exec(select(Recording).where(Recording.log_id != None)).all():  # noqa: E711
            if r.log_id not in ids:
                r.log_id = None
                s.add(r)
                out.append(r.id)
        s.commit()
    return out


def link_recordings() -> list[tuple[int, int]]:
    """Attach unlinked recordings to the log entry they belong to (deterministic, idempotent).

    A recording belongs to the log entry on the same frequency (±2 kHz) whose UTC time is closest to the
    recording, provided it falls between 10 min before the recording started and 15 min after it ended
    (people usually log while or just after recording). Returns [(recording_id, log_id), ...] newly linked."""
    out = []
    with session() as s:
        recs = s.exec(select(Recording).where(Recording.log_id == None)).all()  # noqa: E711
        if not recs:
            return out
        logs = s.exec(select(LogEntry)).all()
        for r in recs:
            st = r.started if r.started.tzinfo else r.started.replace(tzinfo=timezone.utc)
            en = st + timedelta(seconds=r.duration_s or 0)
            best, best_d = None, None
            for e in logs:
                if r.freq_khz and abs(e.freq_khz - r.freq_khz) > 2:
                    continue
                t = e.ts_utc if e.ts_utc.tzinfo else e.ts_utc.replace(tzinfo=timezone.utc)
                if not (st - timedelta(minutes=10) <= t <= en + timedelta(minutes=15)):
                    continue
                d = 0.0 if st - timedelta(minutes=1) <= t <= en + timedelta(minutes=1) else \
                    min(abs((t - st).total_seconds()), abs((t - en).total_seconds()))
                if best_d is None or d < best_d:
                    best, best_d = e, d
            if best is not None:
                r.log_id = best.id
                s.add(r)
                out.append((r.id, best.id))
        s.commit()
    return out


@router.get("/log/{lid}/recordings")
def log_recordings(lid: int):
    """Recordings attached to a log entry, plus unlinked recordings made around its time (to attach by hand)."""
    with session() as s:
        e = s.get(LogEntry, lid)
        if not e:
            raise HTTPException(404)
        t = e.ts_utc if e.ts_utc.tzinfo else e.ts_utc.replace(tzinfo=timezone.utc)
        rows = s.exec(select(Recording)).all()
        attached = [r for r in rows if r.log_id == lid]
        nearby = []
        for r in rows:
            if r.log_id is not None:
                continue
            st = r.started if r.started.tzinfo else r.started.replace(tzinfo=timezone.utc)
            if abs((st - t).total_seconds()) < 6 * 3600:
                nearby.append(r)
    dump = lambda r: {**{k: v for k, v in r.model_dump().items() if k != "snapshot_json"},  # noqa: E731
                      "analysis": json.loads(r.snapshot_json or "{}").get("analysis")}
    return {"attached": [dump(r) for r in sorted(attached, key=lambda r: r.started)],
            "nearby": [dump(r) for r in sorted(nearby, key=lambda r: abs((r.started.replace(tzinfo=timezone.utc) if not r.started.tzinfo else r.started) - t))][:10]}


@router.put("/log/{lid}")
def log_update(lid: int, body: dict):
    with session() as s:
        e = s.get(LogEntry, lid)
        if not e:
            raise HTTPException(404)
        before = (e.lat, e.lon, e.freq_khz, e.ts_utc)
        if body.get("schedule_id"):              # picked a different candidate station: take its details
            sched = s.get(Schedule, int(body["schedule_id"]))
            if sched:
                e.schedule_id = sched.id
                for k in ("station", "country", "language", "site", "lat", "lon"):
                    if k not in body:
                        setattr(e, k, r4(getattr(sched, k)) if k in ("lat", "lon") else getattr(sched, k))
        for k in ("station", "country", "language", "site", "sinpo", "notes", "logger"):
            if k in body:
                setattr(e, k, str(body[k] or "")[:2000 if k == "notes" else 200])
        if "verified" in body:
            e.verified = bool(body["verified"])
        if "id_status" in body and str(body["id_status"]).lower() in ID_STATUSES:
            e.id_status = str(body["id_status"]).lower()
            e.verified = e.id_status == "verified"
        elif "verified" in body:
            e.id_status = "verified" if e.verified else ("probable" if e.id_status == "verified" else e.id_status)
        if "alternates" in body:
            e.alternates_json = json.dumps([a for a in (body["alternates"] or []) if isinstance(a, dict)][:6], default=str)
        if "language_heard" in body:
            e.language_heard = str(body["language_heard"] or "")[:80]
        for k in ("lat", "lon", "freq_khz", "sqi"):
            if k in body:
                v = None if body[k] in (None, "") else float(body[k])
                setattr(e, k, r4(v) if k in ("lat", "lon") else v)
        if body.get("ts_utc"):
            e.ts_utc = datetime.fromisoformat(str(body["ts_utc"]).replace("Z", "")).replace(tzinfo=timezone.utc)
        e.band = band_for(float(e.freq_khz))
        if e.lat is not None and e.lon is not None:
            hl, ho = home()
            e.distance_km = round(haversine_km(hl, ho, e.lat, e.lon), 1)
            e.bearing = round(bearing_deg(hl, ho, e.lat, e.lon), 1)
        else:
            e.distance_km = e.bearing = None
        cond = json.loads(e.conditions_json or "{}")
        if (e.lat, e.lon, e.freq_khz, e.ts_utc) != before:
            _recompute_prediction(e, cond)
        cond.setdefault("edits", []).append({"utc": utcnow().isoformat(), "fields": sorted(k for k in body if k != "id")})
        if "station" in body or "schedule_id" in body:
            ex = cond.setdefault("extra", {})
            ex.update(station=e.station, country=e.country, language=e.language)
        e.conditions_json = json.dumps(cond, default=str)
        s.add(e); s.commit(); s.refresh(e)
        return _log_dict(e)


def _recompute_prediction(e: LogEntry, cond: dict) -> None:
    """Re-run the propagation model for an edited entry, deterministically, with the space weather and
    ionosonde data *stored in its snapshot* (what the ionosphere was doing then), not today's."""
    if e.lat is None or e.lon is None:
        cond.pop("prediction", None)
        cond["pred_score"] = None
        return
    sm = (cond.get("space") or {}).get("summary") or {}
    hl = float((cond.get("home") or {}).get("lat", home()[0]))
    ho = float((cond.get("home") or {}).get("lon", home()[1]))
    near = ((cond.get("ionosphere") or {}).get("nearest_home") or [None])[0]
    sched = None
    if e.schedule_id:
        with session() as s2:
            sched = s2.get(Schedule, e.schedule_id)
    t = e.ts_utc if e.ts_utc.tzinfo else e.ts_utc.replace(tzinfo=timezone.utc)
    try:
        p = predict(e.lat, e.lon, hl, ho, e.freq_khz, t, sm.get("sfi") or 100,
                    sm.get("kp") if sm.get("kp") is not None else 2, sm.get("xray_flux"),
                    sched.power_kw if sched else None, sched.target if sched else "", iono=near, detail=True)
        p["recomputed_after_edit"] = True
        cond["prediction"] = p
        cond["pred_score"] = p.get("score")
        cond.setdefault("path", {}).update(tx_lat=e.lat, tx_lon=e.lon, distance_km=e.distance_km,
                                           bearing_from_home=e.bearing)
    except Exception as ex:  # noqa: BLE001
        cond["prediction"] = {"error": str(ex)[:160]}


@router.delete("/log/{lid}")
def log_delete(lid: int):
    with session() as s:
        e = s.get(LogEntry, lid)
        if e:
            rid = (json.loads(e.conditions_json or "{}").get("reception") or {}).get("id")
            # keep its recordings but detach them: SQLite reuses the id, and the next log must not inherit them
            for r in s.exec(select(Recording).where(Recording.log_id == lid)).all():
                r.log_id = None
                s.add(r)
            s.delete(e); s.commit()
            from .audio.tape import CAPTURES, capture_exists
            if capture_exists(rid):
                for ext in ("json", "npz"):
                    (CAPTURES / f"{rid}.{ext}").unlink(missing_ok=True)
    return {"ok": True}


@router.get("/log/export.csv")
def log_export():
    rows = log_list(limit=100000)
    buf = io.StringIO()
    cols = ["ts_utc", "logger", "id_status", "freq_khz", "band", "station", "country", "language", "language_heard", "site",
            "lat", "lon", "distance_km", "bearing", "sinpo", "sqi", "notes"]
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows:
        w.writerow([r.get(c, "") for c in cols])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=dxhq_log.csv"})


@router.get("/log/stats")
def log_stats():
    with session() as s:
        allrows = s.exec(select(LogEntry)).all()
    rows = [e for e in allrows if (e.id_status or "probable") in COUNTED]     # totals count clear IDs only
    by_band = defaultdict(int)
    for e in rows:
        by_band[e.band] += 1
    far = max(rows, key=lambda e: e.distance_km or 0, default=None)
    st = defaultdict(int)
    for e in allrows:
        st[e.id_status or "probable"] += 1
    return {"total": len(allrows), "counted": len(rows), "stations": len({norm(e.station) for e in rows if e.station}),
            "countries": len({e.country for e in rows if e.country}), "by_band": by_band, "by_status": st,
            "farthest": {"station": far.station, "km": far.distance_km} if far and far.distance_km else None}


# ============================================================================================ antennas & analytics
@router.get("/antennas")
def antennas():
    with session() as s:
        return [a.model_dump() for a in s.exec(select(AntennaProfile)).all()]


@router.post("/antennas")
def antenna_save(body: dict):
    with session() as s:
        a = s.get(AntennaProfile, body["id"]) if body.get("id") else AntennaProfile(name=body.get("name", "Antenna"))
        for k in ("name", "kind", "length_m", "wire_ft", "unun", "coax_ft", "choke", "ground", "notes", "active"):
            if k in body:
                setattr(a, k, body[k])
        if a.active:
            for o in s.exec(select(AntennaProfile)).all():
                if o.id != a.id and o.active:
                    o.active = False; s.add(o)
        s.add(a); s.commit(); s.refresh(a)
        return a.model_dump()


@router.delete("/antennas/{aid}")
def antenna_delete(aid: int):
    with session() as s:
        a = s.get(AntennaProfile, aid)
        if a:
            s.delete(a); s.commit()
    return {"ok": True}


@router.get("/analytics")
def analytics():
    """Which radio settings / antennas give the best SQI per band. Settings = the switch positions of the
    operator's own radio (bandwidth, AGC, DX/LOCAL, attenuator, ...), whatever it has."""
    from . import radio_templates as rt
    prof = config.radio
    switches = [(k, c.get("label", k)) for k, c in prof.get("controls", {}).items()
                if c.get("has") and rt.CONTROLS.get(k, {}).get("type") == "switch"]
    with session() as s:
        qs = s.exec(select(QualitySample)).all()
        ants = {a.id: a.name for a in s.exec(select(AntennaProfile)).all()}
    agg = defaultdict(list)
    ant = defaultdict(list)
    for q in qs:
        st = json.loads(q.settings_json or "{}")
        setting = " · ".join(f"{lab} {st[k]}" for k, lab in switches if st.get(k) not in (None, "")) or "—"
        agg[(q.band or "?", setting)].append(q.sqi)
        ant[(q.band or "?", ants.get(q.antenna_id, "none"))].append(q.sqi)
    rows = [{"band": k[0], "setting": k[1], "n": len(v), "avg_sqi": round(sum(v) / len(v), 1)}
            for k, v in agg.items() if len(v) >= 2]
    rows.sort(key=lambda r: (r["band"], -r["avg_sqi"]))
    return {"settings": rows, "antennas": [{"band": k[0], "antenna": k[1], "n": len(v), "avg_sqi": round(sum(v) / len(v), 1)}
                                           for k, v in ant.items()], "samples": len(qs)}


# ============================================================================================ missions
@router.get("/missions/recheck")
def missions_recheck():
    t0 = now_utc()
    with session() as s:
        logs = s.exec(select(LogEntry).order_by(LogEntry.ts_utc)).all()
        attempts = s.exec(select(CheckAttempt)).all()
    groups: dict[tuple, list] = defaultdict(list)
    for e in logs:
        groups[(norm(e.station) or f"#{e.id}", round(e.freq_khz))].append(e)
    att_by = defaultdict(list)
    for a in attempts:
        att_by[a.log_id].append(a)
    c = conditions()
    hl, ho = home()
    out = []
    for (_, fk), es in groups.items():
        last = es[-1]
        ids = [e.id for e in es]
        atts = sorted([a for i in ids for a in att_by[i]], key=lambda a: a.ts)
        # same UTC time window - next occurrence
        nxt = t0.replace(hour=last.ts_utc.hour, minute=last.ts_utc.minute, second=0, microsecond=0)
        if nxt < t0:
            nxt += timedelta(days=1)
        best = None
        if last.lat is not None:
            sched = None
            if last.schedule_id:
                with session() as s:
                    sched = s.get(Schedule, last.schedule_id)
            for h in range(0, 24):
                tt = (t0 + timedelta(hours=h)).replace(minute=0, second=0, microsecond=0)
                if sched and not schedule_on_air(sched.start_utc, sched.end_utc, sched.days, tt):
                    continue
                p = predict(last.lat, last.lon, hl, ho, last.freq_khz, tt, c["sfi"], c["kp"], None,
                            sched.power_kw if sched else None, sched.target if sched else "")
                if best is None or p["score"] > best["score"]:
                    best = {"t": tt.isoformat(), "score": p["score"], "reason": p["reasons"][0] if p["reasons"] else ""}
            now_p = predict(last.lat, last.lon, hl, ho, last.freq_khz, t0, c["sfi"], c["kp"], c["xray"])["score"]
        else:
            now_p = None
        out.append({
            "log_id": last.id, "station": last.station, "freq_khz": last.freq_khz, "country": last.country,
            "band": last.band, "times_logged": len(es), "first": es[0].ts_utc.isoformat(), "last": last.ts_utc.isoformat(),
            "same_time_next": nxt.isoformat(), "best_window": best, "score_now": now_p,
            "attempts": [{"ts": a.ts.isoformat(), "heard": a.heard, "notes": a.notes} for a in atts[-10:]],
            "hit_rate": round(sum(a.heard for a in atts) / len(atts) * 100) if atts else None,
            "distance_km": last.distance_km, "lat": last.lat, "lon": last.lon, "schedule_id": last.schedule_id,
            "id_status": last.id_status or "probable", "alternates": json.loads(last.alternates_json or "[]"),
        })
    out.sort(key=lambda r: -(r["score_now"] or 0))
    return out


_plan_cache: dict = {}


def station_plan(station: str, lat: float | None = None, lon: float | None = None, freq_khz: float | None = None,
                 schedule_id: int | None = None, hours: int = 24, step_min: int = 30) -> dict:
    """Deterministic working plan for one station over the next `hours` in `step_min` slots.

    Uses EVERY schedule row of that station (all frequencies / transmitter sites). For each slot it scores the
    rows that are on air with the propagation model (slot midpoint, today's SFI/Kp, live ionosondes fading out
    with time) and keeps the best frequency. Returns:
      slots    — per slot: best score, frequency, band, site, verdict state (or off air)
      windows  — contiguous slots where the station is on air and the path is OPEN/MARGINAL, best freq/band each
      best     — the single maximum-output slot (time, frequency, band, score, MUF)
      bands    — best score per band over the horizon (which band to work)"""
    skey = ("S", norm(station), hours, step_min)       # same station from any card -> one computation
    hit = _plan_cache.get(skey)
    if station and hit and time.time() - hit[0] < 600:
        return hit[1]
    key = (norm(station), round(lat or 0, 2), round(lon or 0, 2), freq_khz, schedule_id, hours, step_min)
    hit = _plan_cache.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    with session() as s:
        rows = [r for r in s.exec(select(Schedule).where(Schedule.lat != None)).all()  # noqa: E711
                if norm(r.station) == norm(station)] if station else []
        if schedule_id and not rows:
            r = s.get(Schedule, schedule_id)
            rows = [r] if r and r.lat is not None else []
    rows = [r for r in rows if r.freq_khz >= 520 and band_for(r.freq_khz) not in ("SW", "LW", "VHF")]
    # de-duplicate identical (frequency, site, time) rows
    seen, uniq = set(), []
    for r in rows:
        k = (r.freq_khz, round(r.lat, 2), round(r.lon, 2), r.start_utc, r.end_utc, r.days)
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    rows = uniq
    fallback = None
    if not rows and lat is not None and lon is not None and freq_khz:
        fallback = SimpleRow(freq_khz=float(freq_khz), lat=lat, lon=lon)   # no schedule known: assume always on air
    hl, ho = home()
    c = conditions()
    iono = space.ionos()
    t_now = now_utc()
    t0 = t_now.replace(minute=(t_now.minute // step_min) * step_min, second=0, microsecond=0)
    slots = []
    band_best: dict[str, dict] = {}
    for i in range(int(hours * 60 / step_min)):
        ts = t0 + timedelta(minutes=i * step_min)
        tm = ts + timedelta(minutes=step_min / 2)
        live = [r for r in rows if schedule_on_air(r.start_utc, r.end_utc, r.days, tm)] if rows else ([fallback] if fallback else [])
        best = None
        for r in live:
            p = predict(r.lat, r.lon, hl, ho, r.freq_khz, tm, c["sfi"], c["kp"], None,
                        getattr(r, "power_kw", None), getattr(r, "target", ""), iono=iono, now=t_now)
            if best is None or p["snr_db"] > best["snr_db"]:      # rank by SNR: scores saturate near 100 for strong paths
                best = {"score": p["score"], "snr_db": p["snr_db"], "freq_khz": r.freq_khz, "band": band_for(r.freq_khz), "muf": p["muf_mhz"],
                        "site": getattr(r, "site", ""), "schedule_id": getattr(r, "id", None), "lat": r.lat, "lon": r.lon,
                        "state": _path_verdict(p, r.freq_khz)["state"]}
            b = band_for(r.freq_khz)
            if b not in band_best or p["score"] > band_best[b]["score"]:
                band_best[b] = {"band": b, "score": round(p["score"], 1), "t": ts.isoformat(), "freq_khz": r.freq_khz}
        slots.append({"t": ts.isoformat(), **(best or {"score": None, "state": "OFF"})})
    # windows: contiguous on-air slots with an OPEN/MARGINAL path
    # (a new window starts when the path closes OR the best band changes, so each window says which band to work)
    wins, cur = [], None
    for s_ in slots:
        good = s_["state"] in ("OPEN", "MARGINAL")
        if good and cur is not None and s_["band"] != cur["band"]:
            wins.append(cur)
            cur = None
        if good:
            if cur is None:
                cur = {"start": s_["t"], "slots": [], "peak": s_, "band": s_["band"]}
            cur["slots"].append(s_)
            if s_["snr_db"] > cur["peak"]["snr_db"]:
                cur["peak"] = s_
        elif cur:
            wins.append(cur)
            cur = None
    if cur:
        wins.append(cur)
    # absorb single-slot band flickers into the neighbouring window
    merged = []
    for w in wins:
        contiguous = merged and merged[-1]["slots"][-1]["t"] == (
            datetime.fromisoformat(w["start"]) - timedelta(minutes=step_min)).isoformat()
        if contiguous and (len(w["slots"]) == 1 or w["band"] == merged[-1]["band"]):
            merged[-1]["slots"] += w["slots"]
            if w["peak"]["snr_db"] > merged[-1]["peak"]["snr_db"] and w["band"] == merged[-1]["band"]:
                merged[-1]["peak"] = w["peak"]
            continue
        merged.append(w)
    wins = merged
    windows = []
    for w in wins:
        last = datetime.fromisoformat(w["slots"][-1]["t"]) + timedelta(minutes=step_min)
        freqs = sorted({x["freq_khz"] for x in w["slots"]})
        windows.append({"start": w["start"], "end": last.isoformat(), "hours": round(len(w["slots"]) * step_min / 60, 1),
                        "peak_t": w["peak"]["t"], "peak_score": round(w["peak"]["score"], 1),
                        "freq_khz": w["peak"]["freq_khz"], "band": w["peak"]["band"], "freqs": freqs,
                        "quality": "OPEN" if sum(x["state"] == "OPEN" for x in w["slots"]) >= len(w["slots"]) / 2 else "MARGINAL"})
    on = [s_ for s_ in slots if s_.get("score") is not None]
    top = max(on, key=lambda s_: s_["snr_db"]) if on else None
    best_slot = ({"t": top["t"], "end": (datetime.fromisoformat(top["t"]) + timedelta(minutes=step_min)).isoformat(),
                  "score": round(top["score"], 1), "snr_db": round(top["snr_db"], 1), "freq_khz": top["freq_khz"], "band": top["band"], "muf": top["muf"],
                  "site": top["site"], "state": top["state"], "schedule_id": top["schedule_id"],
                  "lat": top["lat"], "lon": top["lon"]} if top else None)
    out = {"station": station, "step_min": step_min, "hours": hours, "slots": slots,
           "windows": sorted(windows, key=lambda w: w["start"]), "best": best_slot,
           "bands": sorted(band_best.values(), key=lambda b: -b["score"]),
           "n_schedules": len(rows), "assumed_always_on": bool(fallback),
           "assumes": f"SFI {c['sfi']:.0f} / Kp {c['kp']:.1f} held; live ionosondes fade out over ~3 h; slot midpoint scored"}
    _plan_cache[skey if station and rows else key] = (time.time(), out)
    if len(_plan_cache) > 300:
        for k in sorted(_plan_cache, key=lambda k: _plan_cache[k][0])[:100]:
            _plan_cache.pop(k, None)
    return out


class SimpleRow:
    def __init__(self, freq_khz: float, lat: float, lon: float) -> None:
        self.freq_khz, self.lat, self.lon = freq_khz, lat, lon
        self.site, self.id, self.power_kw, self.target = "", None, None, ""


@router.get("/missions/plan")
def missions_plan(station: str = "", lat: float | None = None, lon: float | None = None, freq: float | None = None,
                  schedule_id: int | None = None, hours: int = 24):
    return station_plan(station, lat, lon, freq, schedule_id, hours=max(6, min(48, hours)))


@router.post("/missions/attempt")
def missions_attempt(body: dict):
    from .app import engine
    from .snapshot import capture
    with session() as s:
        e = s.get(LogEntry, int(body["log_id"]))
        if not e:
            raise HTTPException(404)
        snap = capture(e.freq_khz, e.lat, e.lon, notes=body.get("notes", ""),
                       extra={"kind": "recheck", "heard": bool(body.get("heard")), "station": e.station, "log_id": e.id})
        pred = (snap.get("prediction") or {}).get("score")
        a = CheckAttempt(log_id=int(body["log_id"]), heard=bool(body.get("heard")), notes=body.get("notes", ""),
                         logger=str(body.get("logger") or "").strip()[:60],
                         sqi=engine.analyzer.metrics.get("sqi"), pred_score=pred, snapshot_json=json.dumps(snap))
        s.add(a); s.commit(); s.refresh(a)
        out = a.model_dump()
    out.pop("snapshot_json", None)
    _bias_cache["t"] = 0
    return out


@router.get("/dataset/export.jsonl")
def dataset_export():
    """Every log entry, re-check attempt and recording with its full environment snapshot (for ML/AI)."""
    def gen():
        with session() as s:
            for e in s.exec(select(LogEntry).order_by(LogEntry.ts_utc)).all():
                d = _log_dict(e)
                d["kind"] = "log"
                d["snapshot"] = d.pop("conditions")
                yield json.dumps(d, default=str) + "\n"
            for a in s.exec(select(CheckAttempt).order_by(CheckAttempt.ts)).all():
                d = a.model_dump()
                d["kind"] = "recheck"
                d["snapshot"] = json.loads(d.pop("snapshot_json") or "{}")
                yield json.dumps(d, default=str) + "\n"
            for r in s.exec(select(Recording).order_by(Recording.started)).all():
                d = r.model_dump()
                d["kind"] = "recording"
                d["snapshot"] = json.loads(d.pop("snapshot_json") or "{}")
                yield json.dumps(d, default=str) + "\n"
    return StreamingResponse(gen(), media_type="application/x-ndjson",
                             headers={"Content-Disposition": "attachment; filename=dxhq_dataset.jsonl"})


_wish_cache: dict = {"t": 0, "data": None}


def _candidate_rows() -> list[Schedule]:
    with session() as s:
        rows = s.exec(select(Schedule).where(Schedule.lat != None)).all()  # noqa: E711
    hl, ho = home()
    out = []
    for r in rows:
        if r.source == "FCC":
            if (r.power_kw or 0) < 5 or "Daytime" in r.remarks:
                continue
        if haversine_km(hl, ho, r.lat, r.lon) < 400:   # DX only
            continue
        if r.language.startswith(("Morse", "Empty", "HFDL", "Teletype", "Time Signal")) or r.freq_khz < 520:
            continue
        if "jamm" in r.station.lower():   # jamming transmitters aren't DX targets (211 EiBi entries)
            continue
        if band_for(r.freq_khz) in ("SW", "LW", "VHF"):   # broadcast bands only (skip coast/aero/utility)
            continue
        out.append(r)
    from .data.merge import merge_rows
    return [g.row for g in merge_rows(out)]   # one candidate per broadcast, whichever lists carry it


def _compute_wish(hours: int = 12) -> list[dict]:
    with session() as s:
        logged = {norm(e.station) for e in s.exec(select(LogEntry)).all()
                  if e.station and (e.id_status or "probable") in COUNTED}
    rows = [r for r in _candidate_rows() if norm(r.station) not in logged]
    c = conditions()
    hl, ho = home()
    iono = space.ionos()
    bias = learned_bias()
    t0 = now_utc().replace(minute=0, second=0, microsecond=0)
    best: dict[tuple, dict] = {}
    for h in range(0, hours + 1, 2):
        tt = t0 + timedelta(hours=h)
        for r in rows:
            if not schedule_on_air(r.start_utc, r.end_utc, r.days, tt):
                continue
            p = predict(r.lat, r.lon, hl, ho, r.freq_khz, tt, c["sfi"], c["kp"], c["xray"] if h == 0 else None,
                        r.power_kw, r.target, iono=iono if h <= 2 else None, bias_db=bias.get(band_for(r.freq_khz), 0))
            k = (norm(r.station), r.freq_khz)
            if k not in best or p["score"] > best[k]["score"]:
                best[k] = {"schedule_id": r.id, "station": r.station, "freq_khz": r.freq_khz, "country": r.country,
                           "language": r.language, "site": r.site, "lat": r.lat, "lon": r.lon, "source": r.source,
                           "band": band_for(r.freq_khz), "score": p["score"], "best_t": tt.isoformat(),
                           "reason": p["reasons"][0] if p["reasons"] else "", "distance_km": p["distance_km"],
                           "bearing": p["bearing"], "time": f"{r.start_utc:04d}-{r.end_utc:04d} {r.days}".strip()}
    out = sorted(best.values(), key=lambda x: -x["score"])
    return out


def wish_suggestions() -> list[dict]:
    if _wish_cache["data"] is None or time.time() - _wish_cache["t"] > 600:
        _wish_cache.update(data=_compute_wish(), t=time.time())
    return _wish_cache["data"]


def tonight_targets(n: int = 10) -> list[dict]:
    try:
        return [{k: w[k] for k in ("station", "freq_khz", "country", "best_t", "score", "reason")}
                for w in wish_suggestions()[:n]]
    except Exception:  # noqa: BLE001
        return []


@router.get("/missions/wishlist")
def missions_wishlist(limit: int = 80, refresh: bool = False):
    if refresh:
        _wish_cache["data"] = None
    with session() as s:
        mine = [w.model_dump() for w in s.exec(select(Wish).order_by(Wish.added.desc())).all()]
    hl, ho = home()
    c = conditions()
    for w in mine:
        if w["lat"] is not None and w["freq_khz"]:
            w["score_now"] = predict(w["lat"], w["lon"], hl, ho, w["freq_khz"], now_utc(), c["sfi"], c["kp"], c["xray"])["score"]
    sugg = wish_suggestions()
    # diversify: max 3 entries per country among top suggestions
    per = defaultdict(int)
    div = []
    for x in sugg:
        if per[x["country"]] >= 3:
            continue
        per[x["country"]] += 1
        div.append(x)
        if len(div) >= limit:
            break
    return {"mine": mine, "suggested": div, "tonight": div[:10], "computed": _wish_cache["t"]}


@router.post("/wish")
def wish_add(body: dict):
    with session() as s:
        lat, lon = body.get("lat"), body.get("lon")
        if body.get("schedule_id") and lat is None:
            r = s.get(Schedule, int(body["schedule_id"]))
            if r:
                lat, lon = r.lat, r.lon
                body.setdefault("station", r.station); body.setdefault("freq_khz", r.freq_khz); body.setdefault("country", r.country)
        w = Wish(station=body.get("station", "?"), freq_khz=body.get("freq_khz"), country=body.get("country", ""),
                 lat=lat, lon=lon, notes=body.get("notes", ""), schedule_id=body.get("schedule_id"))
        s.add(w); s.commit(); s.refresh(w)
        return w.model_dump()


@router.patch("/wish/{wid}")
def wish_patch(wid: int, body: dict):
    with session() as s:
        w = s.get(Wish, wid)
        if not w:
            raise HTTPException(404)
        for k in ("achieved", "notes"):
            if k in body:
                setattr(w, k, body[k])
        s.add(w); s.commit(); s.refresh(w)
        return w.model_dump()


@router.delete("/wish/{wid}")
def wish_delete(wid: int):
    with session() as s:
        w = s.get(Wish, wid)
        if w:
            s.delete(w); s.commit()
    return {"ok": True}


# ============================================================================================ space & propagation
@router.get("/space")
def space_full():
    return {"summary": space.summary(), **{k: v for k, v in space.state.items() if k != "aurora"}}


@router.get("/space/aurora")
def space_aurora():
    return space.state.get("aurora") or {"points": []}


@router.post("/space/refresh")
def space_refresh():
    return space.refresh()


_sun_img: dict = {}
# SDO channels offered on SKYWATCH (NASA SDO "latest" stills and 48-hour movies, public domain)
SUN_CHANNELS = {
    "0193": "AIA 193 Å: the corona (~1.2 million °C), coronal holes show dark",
    "0171": "AIA 171 Å: magnetic loops arching above active regions",
    "0304": "AIA 304 Å: the chromosphere, prominences and filaments",
    "0131": "AIA 131 Å: the hottest flare plasma (~10 million °C)",
    "HMIIC": "HMI visible light: the sunspots themselves",
}
SDO = "https://sdo.gsfc.nasa.gov/assets/img/latest/"
MOVIE_MAX_AGE = 3 * 3600          # SDO rebuilds its 48 h movies continuously; refresh ours every 3 h
_sun_movie: dict = {}             # ch -> fetching thread


def _sdo_fetch(url: str, dest, min_bytes: int) -> bool:
    import httpx
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with httpx.stream("GET", url, timeout=60, headers={"User-Agent": "DX-HQ/1.0"}, follow_redirects=True) as r:
            if r.status_code != 200:
                return False
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(65536):
                    f.write(chunk)
        if tmp.stat().st_size < min_bytes:
            tmp.unlink(missing_ok=True)
            return False
        tmp.replace(dest)
        return True
    except Exception:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        return False


@router.get("/space/sun.jpg")
def sun_image(ch: str = "0193"):
    from fastapi.responses import FileResponse
    if ch not in SUN_CHANNELS:
        raise HTTPException(404)
    p = CACHE / ("sun_latest.jpg" if ch == "0193" else f"sun_latest_{ch}.jpg")
    if config.demo:
        p = p if p.exists() else CACHE / "sun_latest.jpg"
    elif time.time() - _sun_img.get(ch, 0) > 1800 or not p.exists():
        if _sdo_fetch(f"{SDO}latest_512_{ch}.jpg", p, 1000) or p.exists():
            _sun_img[ch] = time.time()
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "max-age=600"})


@router.get("/space/sun.mp4")
def sun_movie(ch: str = "0193"):
    """The last 48 h of the Sun as a looping movie (SDO, 512 px, 2.5-9 MB). Fetched in the background and cached;
    while the first copy downloads this answers 503 and the page keeps showing the still image."""
    from fastapi.responses import FileResponse
    if ch not in SUN_CHANNELS:
        raise HTTPException(404)
    p = CACHE / f"sun_movie_{ch}.mp4"
    if config.demo:
        if not p.exists():
            raise HTTPException(404, "demo mode: still image only")
        return FileResponse(p, media_type="video/mp4")
    stale = not p.exists() or time.time() - p.stat().st_mtime > MOVIE_MAX_AGE
    th = _sun_movie.get(ch)
    if stale and not (th and th.is_alive()):
        th = threading.Thread(target=_sdo_fetch, args=(f"{SDO}mpeg/latest_512_{ch}.mp4", p, 100_000),
                              name=f"sdo-movie-{ch}", daemon=True)
        _sun_movie[ch] = th
        th.start()
    if not p.exists():
        raise HTTPException(503, "fetching the live solar movie, try again shortly")
    return FileResponse(p, media_type="video/mp4", headers={"Cache-Control": "max-age=900"})


@router.get("/space/sun/channels")
def sun_channels():
    return [{"ch": k, "desc": v, "movie_cached": (CACHE / f"sun_movie_{k}.mp4").exists()} for k, v in SUN_CHANNELS.items()]


@router.get("/sun")
def sun_info():
    from astral import Observer
    from astral.sun import sun
    hl, ho = home()
    t = now_utc()
    slat, slon = solar_position(t)
    out = {"subsolar": [slat, slon], "utc": t.isoformat(), "home": [hl, ho], "grid": maidenhead(hl, ho)}
    try:
        sd = sun(Observer(latitude=hl, longitude=ho), date=t.date(), tzinfo=timezone.utc)
        out.update({k: sd[k].isoformat() for k in ("dawn", "sunrise", "noon", "sunset", "dusk")})
    except Exception:  # noqa: BLE001
        pass
    from .geo import solar_zenith
    out["elevation"] = round(90 - solar_zenith(hl, ho, t), 1)
    return out


@router.get("/prop/board")
def prop_board():
    hl, ho = home()
    c = conditions()
    iono = space.ionos()
    t = now_utc()
    res = {"now": band_board(hl, ho, t, c["sfi"], c["kp"], c["xray"], iono)}
    for label, hrs in (("+3h", 3), ("+6h", 6), ("+12h", 12)):
        res[label] = band_board(hl, ho, t + timedelta(hours=hrs), c["sfi"], c["kp"])
    return res


@router.get("/prop/heatmap")
def prop_heatmap(hours: int = 24):
    hl, ho = home()
    c = conditions()
    t0 = now_utc().replace(minute=0, second=0, microsecond=0)
    cells = []
    for h in range(hours):
        b = band_board(hl, ho, t0 + timedelta(hours=h), c["sfi"], c["kp"])
        cells.append({"t": (t0 + timedelta(hours=h)).isoformat(), **{k: v["score"] for k, v in b.items()}})
    return {"bands": list(BANDS_KHZ), "rows": cells}


@router.get("/prop/path")
def prop_path(lat: float, lon: float, freq: float, t: str = "", sfi: float | None = None, kp: float | None = None,
              power_kw: float | None = None, target: str = ""):
    hl, ho = home()
    c = conditions()
    when = datetime.fromisoformat(t.replace("Z", "")).replace(tzinfo=timezone.utc) if t else now_utc()
    s_ = sfi if sfi is not None else c["sfi"]
    k_ = kp if kp is not None else c["kp"]
    p = predict(lat, lon, hl, ho, freq, when, s_, k_, c["xray"] if not t else None, power_kw, target,
                iono=space.ionos() if sfi is None else None, detail=True)
    p["tx"] = [lat, lon]
    p["rx"] = [hl, ho]
    p["t"] = when.isoformat()
    p["sfi"], p["kp"] = s_, k_
    p["layers_tx"] = layer_profile(lat, lon, when, s_)
    p["layers_rx"] = layer_profile(hl, ho, when, s_)
    p["layers_mid"] = layer_profile(*(p["reflect_points"][len(p["reflect_points"]) // 2]), when, s_)
    p["verdict"] = _path_verdict(p, freq)
    return p


@router.get("/prop/forecast")
def prop_forecast(lat: float, lon: float, freq: float, hours: int = 48, schedule_id: int | None = None,
                  step_min: int = 60, windows: bool = False):
    """Deterministic path forecast: the propagation model stepped through time with today's SFI/Kp held
    constant (no randomness). With windows=1 also returns the listening windows: contiguous periods when the
    station is scheduled on air AND the path is predicted OPEN (or MARGINAL)."""
    hl, ho = home()
    c = conditions()
    sched = None
    if schedule_id:
        with session() as s:
            sched = s.get(Schedule, schedule_id)
    step_min = max(10, min(120, int(step_min)))
    t0 = now_utc().replace(minute=(now_utc().minute // step_min) * step_min if step_min < 60 else 0, second=0, microsecond=0)
    iono = space.ionos()
    out = []
    for i in range(int(hours * 60 / step_min) + 1):
        tt = t0 + timedelta(minutes=i * step_min)
        p = predict(lat, lon, hl, ho, freq, tt, c["sfi"], c["kp"], None, sched.power_kw if sched else None,
                    sched.target if sched else "", iono=iono, now=t0)   # ionosonde weight decays with |t − obs| by itself
        on = schedule_on_air(sched.start_utc, sched.end_utc, sched.days, tt) if sched else True
        v = _path_verdict(p, freq)
        out.append({"t": tt.isoformat(), "score": p["score"], "on_air": on, "muf": p["muf_mhz"], "mode": p["mode"],
                    "state": v["state"], "absorption_db": p["absorption_db"]})
    if not windows:
        return out
    wins, cur = [], None
    for pt in out:
        good = pt["on_air"] and pt["state"] in ("OPEN", "MARGINAL")
        if good:
            if cur is None:
                cur = {"start": pt["t"], "end": pt["t"], "peak_t": pt["t"], "peak_score": pt["score"], "muf": pt["muf"],
                       "pts": 0, "open_pts": 0}
            cur["end"] = pt["t"]
            cur["pts"] += 1
            cur["open_pts"] += pt["state"] == "OPEN"
            if pt["score"] > cur["peak_score"]:
                cur.update(peak_t=pt["t"], peak_score=pt["score"], muf=pt["muf"])
        elif cur:
            wins.append(cur)
            cur = None
    if cur:
        wins.append(cur)
    for w in wins:
        w["end"] = (datetime.fromisoformat(w["end"]) + timedelta(minutes=step_min)).isoformat()   # end of the last step
        w["hours"] = round(w["pts"] * step_min / 60, 2)
        w["quality"] = "OPEN" if w["open_pts"] >= w["pts"] / 2 else "MARGINAL"
    wins.sort(key=lambda w: (-w["peak_score"], w["start"]))
    return {"points": out, "windows": wins[:6], "sfi": c["sfi"], "kp": c["kp"], "step_min": step_min,
            "assumes": "SFI and Kp held at current values; live ionosonde correction fades out over ~3 h",
            "schedule": {"start_utc": sched.start_utc, "end_utc": sched.end_utc, "days": sched.days} if sched else None}


@router.get("/prop/layers")
def prop_layers(t: str = ""):
    hl, ho = home()
    when = datetime.fromisoformat(t.replace("Z", "")).replace(tzinfo=timezone.utc) if t else now_utc()
    c = conditions()
    return {"t": when.isoformat(), **layer_profile(hl, ho, when, c["sfi"])}


# ============================================================================================ map feeds
@router.get("/map/logs")
def map_logs():
    with session() as s:
        rows = s.exec(select(LogEntry).where(LogEntry.lat != None).order_by(LogEntry.ts_utc)).all()  # noqa: E711
    return [{"id": e.id, "ts": e.ts_utc.isoformat(), "freq_khz": e.freq_khz, "band": e.band, "station": e.station,
             "country": e.country, "lat": e.lat, "lon": e.lon, "sinpo": e.sinpo, "distance_km": e.distance_km,
             "bearing": e.bearing, "sqi": e.sqi, "site": e.site, "logger": e.logger, "notes": (e.notes or "")[:240],
             "verified": e.verified, "language": e.language, "schedule_id": e.schedule_id,
             "id_status": e.id_status or "probable", "alternates": json.loads(e.alternates_json or "[]")} for e in rows]


_onair_cache: dict = {"t": 0, "data": []}


@router.get("/map/onair")
def map_onair(limit: int = 250):
    if time.time() - _onair_cache["t"] < 120:
        return _onair_cache["data"][:limit]
    t = now_utc()
    rows = [r for r in _candidate_rows() if schedule_on_air(r.start_utc, r.end_utc, r.days, t)]
    c = conditions()
    hl, ho = home()
    iono = space.ionos()
    best: dict = {}
    for r in rows:
        p = predict(r.lat, r.lon, hl, ho, r.freq_khz, t, c["sfi"], c["kp"], c["xray"], r.power_kw, r.target, iono=iono)
        k = (round(r.lat, 1), round(r.lon, 1))
        item = {"id": r.id, "station": r.station, "freq_khz": r.freq_khz, "country": r.country, "site": r.site,
                "lat": r.lat, "lon": r.lon, "score": p["score"], "band": band_for(r.freq_khz), "language": r.language}
        if k not in best or p["score"] > best[k]["score"]:
            best[k] = item
    data = sorted(best.values(), key=lambda x: -x["score"])
    _onair_cache.update(t=time.time(), data=data)
    return data[:limit]


def warm_caches() -> None:
    threading.Thread(target=lambda: (wish_suggestions(), map_onair()), daemon=True).start()
