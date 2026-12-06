"""Build the DX-HQ demo station: a complete, synthetic data folder centred on UIC, Chicago, IL.

    python tools/make_demo.py [--out data-demo] [--force] [--seed 42] [--logs 160] [--src-cache data/cache]

Everything personal is made up: the operators (op-avery, op-sam), the radio ("Demo Portable SW-1"), the
antennas, every log entry, recording, transcript, mission attempt and learning sample. Station names,
frequencies and transmitter sites are real public broadcasters so the map and propagation look right.
Space weather is a frozen synthetic snapshot (the app shifts its timestamps to "now" in demo mode), and the
weather is synthetic. Nothing is ever played through the speakers; recordings are synthesized to files.

The station schedule (EiBi + FCC) is imported from an existing DX-HQ cache when one is available
(--src-cache, default ./data/cache), otherwise downloaded the same way a normal first start does.
Log snapshots are produced by the app's own code (dxhq.api_data.log_add), so they match real entries.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

HOME = {"lat": 41.8708, "lon": -87.6505, "label": "UIC · Chicago, IL", "set": True}
OPERATORS = [("op-avery", 0.68), ("op-sam", 0.32)]

# ------------------------------------------------------------------------------------------- stations
# name, freq kHz, country, language, site, lat, lon, (start_utc, end_utc) or None = any time, weight, schedule search words
SW = [
    ("WWV", 5000, "United States of America", "English", "Fort Collins, CO", 40.68, -105.04, None, 6, ["WWV"]),
    ("WWV", 10000, "United States of America", "English", "Fort Collins, CO", 40.68, -105.04, None, 6, ["WWV"]),
    ("WWV", 15000, "United States of America", "English", "Fort Collins, CO", 40.68, -105.04, (13, 23), 4, ["WWV"]),
    ("CHU", 7850, "Canada", "English/French", "Ottawa, ON", 45.29, -75.75, None, 5, ["CHU"]),
    ("CHU", 3330, "Canada", "English/French", "Ottawa, ON", 45.29, -75.75, (0, 11), 3, ["CHU"]),
    ("WWCR", 4840, "United States of America", "English", "Nashville, TN", 36.21, -86.89, (1, 12), 6, ["WWCR"]),
    ("WWCR", 7490, "United States of America", "English", "Nashville, TN", 36.21, -86.89, (12, 24), 4, ["WWCR"]),
    ("WRMI", 5850, "United States of America", "English", "Okeechobee, FL", 27.46, -80.93, (0, 12), 6, ["WRMI"]),
    ("WRMI", 9955, "United States of America", "Spanish", "Okeechobee, FL", 27.46, -80.93, (0, 24), 5, ["WRMI"]),
    ("WBCQ", 5130, "United States of America", "English", "Monticello, ME", 46.33, -67.83, (0, 6), 3, ["WBCQ"]),
    ("Radio Havana Cuba", 6000, "Cuba", "Spanish", "Bauta", 22.95, -82.55, (0, 6), 5, ["Havana", "RHC"]),
    ("Radio Havana Cuba", 6165, "Cuba", "English", "Bauta", 22.95, -82.55, (1, 5), 3, ["Havana", "RHC"]),
    ("Radio Marti", 7335, "United States of America", "Spanish", "Greenville, NC", 35.47, -77.21, (0, 6), 3, ["Marti"]),
    ("Radio Nacional da Amazonia", 6180, "Brazil", "Portuguese", "Brasilia", -15.62, -47.65, (0, 3), 4, ["Amazonia", "Nacional"]),
    ("Radio Romania International", 9610, "Romania", "English", "Tiganesti", 44.75, 26.10, (1, 2), 4, ["Romania"]),
    ("Radio Exterior de Espana", 9690, "Spain", "Spanish", "Noblejas", 39.95, -3.43, (0, 5), 3, ["Exterior", "REE"]),
    ("BBC World Service", 5875, "United Kingdom", "English", "Woofferton", 52.31, -2.72, (4, 7), 2, ["BBC"]),
    ("China Radio International", 9570, "China", "English", "Cerrik (relay)", 41.03, 20.00, (1, 4), 3, ["China Radio", "CRI"]),
    ("NHK World Radio Japan", 9750, "Japan", "Japanese", "Yamata", 36.17, 139.82, (9, 15), 2, ["NHK", "Japan"]),
    ("KBS World Radio", 9580, "South Korea", "Korean", "Kimjae", 35.75, 126.88, (11, 14), 2, ["KBS"]),
    ("RNZ Pacific", 9700, "New Zealand", "English", "Rangitaiki", -38.84, 176.42, (7, 12), 2, ["RNZ", "New Zealand"]),
    ("All India Radio", 11560, "India", "English", "Bengaluru", 13.23, 77.50, (18, 22), 1, ["India", "AIR"]),
    ("Voice of Turkey", 9505, "Turkey", "English", "Emirler", 39.48, 32.83, (2, 3), 2, ["Turkey", "TRT"]),
    ("Reach Beyond Australia", 11945, "Australia", "Hindi", "Kununurra", -15.80, 128.68, (13, 15), 1, ["Reach Beyond"]),
    ("Voice of America", 6080, "United States of America", "English", "Greenville, NC", 35.58, -77.36, (3, 6), 3, ["VOA", "Voice of America"]),
    ("Radio Taiwan International", 5800, "Taiwan", "Mandarin", "via WRMI Okeechobee", 27.46, -80.93, (2, 3), 3, ["Taiwan", "RTI"]),
]
MW = [
    ("WGN", 720, "Chicago, IL", 42.02, -87.98, None, 5), ("WBBM", 780, "Itasca, IL", 41.99, -88.03, None, 5),
    ("WLS", 890, "Tinley Park, IL", 41.56, -87.79, None, 5), ("WSCR", 670, "Bloomingdale, IL", 41.94, -88.05, None, 4),
    ("WMVP", 1000, "Downers Grove, IL", 41.73, -87.97, None, 3), ("WJR", 760, "Detroit, MI", 42.17, -83.22, (0, 11), 4),
    ("KMOX", 1120, "St. Louis, MO", 38.72, -90.05, (0, 11), 5), ("WLW", 700, "Cincinnati, OH", 39.35, -84.32, (0, 11), 5),
    ("WSM", 650, "Nashville, TN", 35.99, -86.79, (0, 11), 5), ("WHO", 1040, "Des Moines, IA", 41.65, -93.35, (0, 11), 4),
    ("WCCO", 830, "Minneapolis, MN", 45.18, -93.35, (0, 11), 4), ("KDKA", 1020, "Pittsburgh, PA", 40.56, -79.95, (0, 11), 3),
    ("WBAP", 820, "Fort Worth, TX", 32.60, -97.17, (1, 11), 3), ("WWL", 870, "New Orleans, LA", 29.84, -90.13, (1, 11), 3),
    ("WABC", 770, "New York, NY", 40.88, -74.07, (1, 11), 2), ("KOA", 850, "Denver, CO", 39.51, -104.77, (2, 11), 2),
    ("KFI", 640, "Los Angeles, CA", 33.88, -118.01, (4, 12), 1), ("CFZM", 740, "Toronto, ON", 43.57, -79.81, (0, 11), 3),
    ("WOWO", 1190, "Fort Wayne, IN", 41.00, -85.40, (0, 11), 2),
]
WISHES = [
    ("KNLS Anchor Point", 9655, "United States of America", 59.75, -151.73, "Alaska on 9655 kHz, around 0800 UTC on a quiet night"),
    ("Trans World Radio Bonaire", 800, "Bonaire", 12.10, -68.25, "Caribbean MW DX: try 800 kHz after local midnight"),
    ("Radio Rebelde", 5025, "Cuba", 23.10, -82.30, "Tropical band, evenings"),
    ("CKZN St. John's", 6160, "Canada", 47.57, -52.81, "Low power, needs a quiet band"),
    ("Voice of Korea", 11710, "North Korea", 39.04, 125.75, "Morning long-path attempt"),
    ("Radio Kuwait", 15540, "Kuwait", 29.33, 47.68, "Afternoon, high bands open"),
    ("WINB Red Lion", 9265, "United States of America", 39.90, -76.58, "Daytime 31 m"),
    ("Radio New Zealand National", 1593, "New Zealand", -39.48, 176.85, "The ultimate MW trophy from the Midwest"),
]
NOTES_GOOD = ["Booming in, clear ID at the top of the hour.", "Solid signal, music fading in and out.", "Clear station ID, easy copy.",
              "Strong with slow fades; filters helped a lot.", "Excellent: like a local.", "Good copy through some splatter."]
NOTES_WEAK = ["Weak but readable in the peaks.", "Under heavy QRN, partial ID only.", "Deep fades every ~10 s, ID heard once.",
              "Barely above the noise; NR made it listenable.", "Fighting a co-channel station.", "Heard the interval signal, then gone."]
TRANSCRIPTS = {
    "English": ["This is the time station, the next tone marks the beginning of the minute.",
                "You are listening to the news in English. Here are the headlines for this hour.",
                "Thank you for joining us. We return after this short musical interlude.",
                "Reception reports are always welcome; write to us at the address on our website."],
    "Spanish": ["Esta es la emisora internacional. Les damos la bienvenida a nuestra programacion en espanol.",
                "Son las cero horas, tiempo universal coordinado. Escuchen nuestro boletin de noticias."],
    "Portuguese": ["Voce esta ouvindo a Radio Nacional. Agora, as noticias da Amazonia."],
    "Japanese": ["Kochira wa NHK warudo rajio nippon desu."], "Korean": ["KBS world radio, annyeonghaseyo."],
    "Mandarin": ["Huanying shouting Taiwan guoji guangbo diantai."], "Hindi": ["Namaskar, aap sun rahe hain."],
    "English/French": ["CHU Canada, Coordinated Universal Time, zero four hours, zero minutes exactly."],
}


# ------------------------------------------------------------------------------------------- space weather
IONOSONDES = [("BC840", "Boulder", 40.0, -105.3), ("WP937", "Wallops Is", 37.9, -75.5), ("MHJ45", "Millstone Hill", 42.6, -71.5),
              ("EG931", "Eglin AFB", 30.5, -86.5), ("AU930", "Austin", 30.4, -97.7), ("IF843", "Idaho NL", 43.8, -112.7),
              ("PA836", "Pt Arguello", 34.8, -120.5), ("AL945", "Alpena", 45.1, -83.6), ("OT14K", "Ottawa", 45.4, -75.6),
              ("RP536", "Ramey", 18.5, -67.1), ("JI91J", "Jicamarca", -12.0, -76.8), ("CAJ2M", "Cachoeira Paulista", -22.7, -45.0),
              ("RL052", "Chilton", 51.5, -0.6), ("DB049", "Dourbes", 50.1, 4.6), ("JR055", "Juliusruh", 54.6, 13.4),
              ("PQ052", "Pruhonice", 50.0, 14.6), ("RO041", "Rome", 41.9, 12.5), ("EB040", "Ebro", 40.8, 0.5),
              ("TR169", "Tromso", 69.6, 19.2), ("HE13N", "Hermanus", -34.4, 19.2), ("LM42B", "Learmonth", -21.8, 114.1),
              ("CB53N", "Canberra", -35.3, 149.0), ("TO536", "Kokubunji", 35.7, 139.5)]


def _fof2(lat, lon, t):
    lst = (t.hour + t.minute / 60 + lon / 15) % 24
    day = max(0.0, math.cos((lst - 14) / 24 * 2 * math.pi))
    return round(3.0 + 7.5 * day * (1 - abs(lat) / 120), 2)


def space_state(now: datetime, rng: random.Random) -> dict:
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")   # noqa: E731
    kp_series = [{"t": (now - timedelta(hours=3 * (23 - i))).strftime("%Y-%m-%d %H:%M:%S"),
                  "kp": round(max(0.33, 2.3 + 1.2 * math.sin(i / 3.5) + rng.uniform(-.9, .9)), 2), "a": 12} for i in range(24)]
    fc = [{"t": (now + timedelta(hours=3 * i)).strftime("%Y-%m-%d %H:%M:%S"), "kp": round(2.0 + 1.3 * math.sin(i / 3), 2),
           "kind": "estimated" if i == 0 else "predicted"} for i in range(24)]
    flux_series = [{"t": (now - timedelta(days=29 - i)).strftime("%Y-%m-%dT20:00:00"), "flux": round(150 + 16 * math.sin(i / 4.5) + rng.uniform(-6, 6), 1)} for i in range(30)]
    xs = []
    for i in range(288):   # 24 h, 5-min steps, an M1.4 flare 2 h ago
        tt = now - timedelta(minutes=5 * (287 - i))
        base = 2.2e-6 * (1 + 0.3 * math.sin(i / 20))
        dt = (tt - (now - timedelta(hours=2))).total_seconds() / 60
        flare = 1.18e-5 * math.exp(-max(0, dt) / 25) if dt >= -6 else 0
        if -6 <= dt < 0:
            flare = 1.18e-5 * (1 + dt / 6)
        xs.append({"t": iso(tt), "flux": base + flare})
    wind_s = [{"t": iso(now - timedelta(minutes=4 * (59 - i))), "v": round(505 + 25 * math.sin(i / 9) + rng.uniform(-14, 14), 1)} for i in range(60)]
    bz_s = [{"t": iso(now - timedelta(minutes=4 * (59 - i))), "bz": round(-3.5 + 2.5 * math.sin(i / 6) + rng.uniform(-1.5, 1.5), 2)} for i in range(60)]
    obs, pred = [], []
    for y in range(2008, now.year + 1):
        for m in range(1, 13):
            x = (y - 2008) + (m - 1) / 12
            if y == now.year and m > now.month:
                break
            ssn = max(2, 115 * math.sin(math.pi * ((x - 0.9) % 11) / 11) ** 2 * (1.0 if x < 11.9 else 1.35))
            obs.append({"t": f"{y}-{m:02d}", "ssn": round(ssn + rng.uniform(-12, 12), 1), "smoothed": round(ssn, 1)})
    for k in range(1, 61):
        d = now + timedelta(days=30 * k)
        x = (d.year - 2008) + (d.month - 1) / 12
        mid = max(5, 155 * math.sin(math.pi * ((x - 11.9) % 11) / 11) ** 2) if x > 12 else 100
        pred.append({"t": f"{d.year}-{d.month:02d}", "pred": round(mid, 1), "high": round(mid * 1.25, 1), "low": round(mid * 0.75, 1)})
    aur = [[lo, la, round(max(0, 40 - 6 * abs(la - (64 + 4 * math.cos(math.radians(lo + 90))))), 1)]
           for lo in range(-180, 180, 4) for la in range(52, 80, 2)]
    aur = [p for p in aur if p[2] >= 8]
    weather = synth_weather(HOME["lat"], HOME["lon"], now)
    return {
        "kp": {"current": 3.0, "current_t": kp_series[-1]["t"], "current_src": "estimated", "a_index": 12.0,
               "a_index_note": "24 h mean of the running a-index (not the official daily Ap)", "series": kp_series, "forecast": fc},
        "flux": {"sfi": 165.0, "sfi_t": now.strftime("%Y-%m-%dT20:00:00"), "ssn_est": 132.0, "series": flux_series},
        "xray": {"flux": xs[-1]["flux"], "t": xs[-1]["t"], "class": _xclass(xs[-1]["flux"]), "peak6h": max(x["flux"] for x in xs[-72:]),
                 "peak_class": _xclass(max(x["flux"] for x in xs[-72:])), "blackout": xs[-1]["flux"] >= 1e-5, "series": xs[::5]},
        "wind": {"speed": wind_s[-1]["v"], "density": 6.2, "bz": bz_s[-1]["bz"], "bt": 7.4, "series": wind_s, "bz_series": bz_s},
        "alerts": [
            {"t": iso(now - timedelta(hours=2)), "id": "XM1A", "headline": "ALERT: X-ray Flux exceeded M1",
             "message": "DEMO DATA. X-ray flux exceeded the M1 level. NOAA Scale R1 - Minor: weak degradation of HF radio on the sunlit side."},
            {"t": iso(now - timedelta(hours=7)), "id": "K04W", "headline": "WARNING: Geomagnetic K-index of 4 expected",
             "message": "DEMO DATA. A K-index of 4 is expected within the warning period."},
            {"t": iso(now - timedelta(hours=20)), "id": "SUMX01", "headline": "SUMMARY: 10cm Radio Burst",
             "message": "DEMO DATA. A 10 cm radio burst was observed."}],
        "iono": [{"code": c, "name": n, "lat": la, "lon": lo, "fof2": round(_fof2(la, lo, now) + rng.uniform(0, 1.4), 2), "mufd": round(_fof2(la, lo, now) * rng.uniform(3.0, 3.6), 1),
                  "hmf2": round(250 + 60 * rng.random(), 0), "foe": 1.2, "time": iso(now - timedelta(minutes=rng.randint(4, 40)))}
                 for c, n, la, lo in IONOSONDES],
        "cycle": {"observed": obs, "predicted": pred},
        "weather": weather,
        "aurora": {"time": iso(now), "points": aur},
        "fetched_utc": now.isoformat(),
        "_updated": {k: now.timestamp() for k in ("kp", "flux", "xray", "wind", "alerts", "iono", "cycle", "weather", "aurora")},
    }


def _xclass(f):
    for letter, base in (("X", 1e-4), ("M", 1e-5), ("C", 1e-6), ("B", 1e-7)):
        if f >= base:
            return f"{letter}{f / base:.1f}"
    return f"A{f / 1e-8:.1f}"


def synth_weather(lat, lon, t):
    r = random.Random(int(lat * 100) * 7 + int(lon * 100))
    temp = round(28 - abs(lat) * 0.55 + (6 if t.month in (6, 7, 8) else -6 if t.month in (12, 1, 2) else 0) * (1 if lat > 0 else -1) + r.uniform(-3, 3), 1)
    cape = round(max(0, r.gauss(150 if abs(lat) < 30 else 30, 120)), 0)
    return {"time": t.strftime("%Y-%m-%dT%H:%M"), "temperature_2m": temp, "relative_humidity_2m": r.randint(45, 90),
            "dew_point_2m": round(temp - r.uniform(2, 8), 1), "apparent_temperature": round(temp - 2, 1), "pressure_msl": round(r.uniform(1004, 1024), 1),
            "surface_pressure": round(r.uniform(985, 1015), 1), "wind_speed_10m": round(r.uniform(4, 25), 1), "wind_direction_10m": r.randint(0, 359),
            "wind_gusts_10m": round(r.uniform(15, 40), 1), "precipitation": 0.0, "rain": 0.0, "showers": 0.0, "snowfall": 0.0,
            "cloud_cover": r.randint(0, 100), "weather_code": r.choice([0, 1, 2, 3, 3, 61]), "cape": cape, "lifted_index": round(r.uniform(-1, 8), 1),
            "visibility": 16000.0, "is_day": 1 if 6 <= (t.hour + lon / 15) % 24 <= 18 else 0, "temp_c": temp, "cloud": 40,
            "storm_hours_window": 0, "storm_hours_today": 0, "max_lightning_potential": None,
            "qrn_risk": "HIGH" if cape > 1500 else "MODERATE" if cape > 500 else "LOW", "units": {"temperature_2m": "°C"},
            "lat": lat, "lon": lon, "source": "DEMO DATA (synthetic weather)", "window": "-6 h … +18 h"}


# ------------------------------------------------------------------------------------------- audio synth
def synth_recording(path: Path, seconds: float, snr_db: float, fade_db: float, music: bool, seed: int) -> None:
    import soundfile as sf

    from dxhq.audio.sim import SimSource
    sr = 48000
    src = SimSource(sr)
    src.rng = np.random.default_rng(seed)
    src.set_params(program="music" if music else "speech", level_db=-16.0, hiss_db=-16.0 - snr_db, hum_db=-70.0 if seed % 3 else -48.0,
                   impulses=1.0 if seed % 4 == 0 else 0.0, fade_db=fade_db)
    blocks = [src.read(960) for _ in range(int(seconds * sr / 960))]
    x = np.concatenate(blocks).astype(np.float32)
    sf.write(str(path), np.clip(x, -1, 1), sr, format="FLAC")


def synth_capture(cid: str, captures: Path, radio: dict, sqi: float, snr: float, music: bool, rng: np.random.Generator, ts: datetime) -> dict:
    """A 30 s reception capture in the same format as dxhq.audio.tape (spectrum tapes + summary)."""
    n, bins, fmax = 300, 512, 6000.0
    f = np.linspace(0, fmax, bins)
    t = np.linspace(-30, 0, n, dtype=np.float32)
    floor = -98 + 6 * np.exp(-f / 2500) + rng.normal(0, 0.6, bins)
    prog_shape = np.where((f > 150) & (f < 3400), 1.0, 0.0) * np.exp(-((f - 900) / 1600) ** 2)
    raw = np.empty((n, bins), np.float32)
    clean = np.empty((n, bins), np.float32)
    fade = 4 * np.sin(np.arange(n) / 37.0) + 2 * np.sin(np.arange(n) / 9.0)
    for i in range(n):
        syll = (0.55 + 0.45 * abs(math.sin(i / 2.3))) if not music else 0.85
        level = snr + fade[i] - 2
        r = floor + rng.normal(0, 2.5, bins) + np.maximum(0, level + 30) * prog_shape * syll
        r[(np.abs(f - 60) < 6) | (np.abs(f - 120) < 6)] += 14
        raw[i] = r
        c = r.copy()
        c[f > 3600] -= 18
        c[(f < 150)] -= 20
        c -= np.where(prog_shape < 0.2, 9, 1)
        clean[i] = c
    sq = np.clip(sqi + 8 * np.sin(np.arange(n) / 23) + rng.normal(0, 3, n), 0, 100).astype(np.float32)
    kinds = np.array(["music" if music else "speech"] * n)
    kinds[::7] = "noisy"
    np.savez_compressed(captures / f"{cid}.npz", t=t, raw=raw.astype(np.float16), clean=clean.astype(np.float16),
                        floor=floor.astype(np.float32), filter_db=np.where((f > 150) & (f < 3600), 0, -20).astype(np.float32),
                        sqi=sq, snr=np.full(n, snr, np.float32), fade=np.abs(fade).astype(np.float32), noise=np.full(n, -60, np.float32), kind=kinds)
    from dxhq.audio.tape import _sinpo
    avg = {"sqi": float(sq[-100:].mean()), "snr_db": snr, "noise_db": -60.0, "flatness": 0.25, "hum_db": 8.0,
           "impulse_rate": 1.0, "fade_db": float(np.abs(fade).mean()), "clip": 0.0, "het_count": 0}
    summary = {"id": cid, "captured_utc": ts.isoformat(), "seconds": 30.0, "frames": n, "source": "device", "raw_mode_frames": 0.0,
               "sqi_now": round(float(sq[-1]), 1), "sqi_avg": round(float(sq.mean()), 1), "sqi_min": round(float(sq.min()), 1),
               "sqi_max": round(float(sq.max()), 1), "metrics_avg_10s": {k: round(v, 1) for k, v in avg.items()},
               "content": {"music" if music else "speech": 0.86, "noisy": 0.14}, "content_main": "music" if music else "speech",
               "program_bw_hz": [150.0, 3400.0], "whistles_hz": [], "mains_hz": 60, "sinpo_suggested": _sinpo(avg),
               "spec_fmax": fmax, "bins": bins, "radio": radio, "dsp": {}, "context": {}}
    (captures / f"{cid}.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


# ------------------------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(ROOT / "data-demo"))
    ap.add_argument("--force", action="store_true", help="rebuild even if the folder exists")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--logs", type=int, default=160)
    ap.add_argument("--src-cache", default=str(ROOT / "data" / "cache"))
    a = ap.parse_args()
    out = Path(a.out).resolve()
    if out.exists():
        if not a.force and (out / "dxhq.db").exists():
            sys.exit(f"{out} already exists (use --force to rebuild)")
        shutil.rmtree(out)
    for d in ("cache", "recordings", "captures", "models"):
        (out / d).mkdir(parents=True, exist_ok=True)
    rng = random.Random(a.seed)
    nrng = np.random.default_rng(a.seed)
    now = datetime.now(timezone.utc).replace(microsecond=0)

    # ---- config + frozen space weather, written before dxhq is imported
    import tomli_w

    from dxhq import radio_templates as rt
    radio = rt.apply_template("portable_rf_tone", "Demo Portable SW-1")
    for k, c in radio["controls"].items():
        c["coach"] = k in ("rf_gain", "bass", "treble", "bandwidth", "dx_local", "ferrite_rotate")
    cfg = {"home": HOME, "operator": {"name": "Avery", "callsign": "", "default_logger": "op-avery"},
           "radio": radio, "antenna": {"type": "wire", "description": "15 m end-fed wire off the roof deck, 9:1 unun", "length_m": 15.0, "notes": "RG-6 to the shack, choke at the radio end"},
           "audio": {"output_enabled": False, "samplerate": 48000, "input_gain_db": 0.0, "gain_match": True, "record_format": "flac"},
           "ai": {"whisper_model": "small", "ollama_model": "llama3.2:3b", "whisper_device": "auto", "ollama_host": "http://localhost:11434"},
           "ui": {"tooltips": True, "boot_sequence": False, "units": "km", "theme": "classic"},
           "setup": {"done": True, "version": 1, "ai_tier": "standard"}, "demo": True}
    (out / "config.toml").write_text(tomli_w.dumps(cfg), encoding="utf-8")
    (out / "cache" / "space_state.json").write_text(json.dumps(space_state(now, rng)), encoding="utf-8")
    # a public-domain NASA SDO still for SKYWATCH, if the source cache has one
    src = Path(a.src_cache)
    if (src / "sun_latest.jpg").exists():
        shutil.copy2(src / "sun_latest.jpg", out / "cache" / "sun_latest.jpg")
    os.environ["DXHQ_DATA"] = str(out)

    from sqlmodel import select

    import dxhq.snapshot as snapmod
    from dxhq.db import (AntennaProfile, CheckAttempt, Experiment, LogEntry, QualitySample, RadioPreset, Recording, Schedule,
                         TuneSample, Wish, band_for, init_db, session)
    snapmod._fresh_home_weather = lambda: synth_weather(HOME["lat"], HOME["lon"], now)
    snapmod.weather_at = lambda _c, la, lo: synth_weather(la, lo, now)
    init_db()

    # ---- station schedule (public EiBi + FCC data)
    from dxhq.data import eibi, fcc_am, sources
    from dxhq.db import set_meta
    sked = sorted(src.glob("sked-*.csv"))
    if sked and (src / "eibi_README.TXT").exists() and (src / "fcc_am.txt").exists():
        for p in (sked[-1], src / "eibi_README.TXT", src / "fcc_am.txt"):
            shutil.copy2(p, out / "cache" / p.name)
        e_rows = eibi.parse_files(out / "cache" / sked[-1].name, out / "cache" / "eibi_README.TXT")
        f_rows = fcc_am.parse((out / "cache" / "fcc_am.txt").read_text(encoding="latin-1"))
        with session() as s:
            s.add_all([Schedule(**r) for r in e_rows] + [Schedule(**r) for r in f_rows])
            s.commit()
        for name, rows in (("EiBi", e_rows), ("FCC", f_rows)):
            set_meta(f"source:{name}", json.dumps({"count": len(rows), "updated": now.isoformat(), "note": "demo snapshot"}))
        print(f"schedule: {len(e_rows)} EiBi + {len(f_rows)} FCC rows (from {src})")
    else:
        print("schedule: downloading EiBi + FCC (no local cache found) ...")
        for n in ("EiBi", "FCC"):
            try:
                sources.refresh(n)
            except Exception as e:  # noqa: BLE001
                print(f"  {n} failed: {e}")
    # HFCC + Aoki/NDXC lists from the source cache when present (offline; otherwise the app imports them on first run)
    from dxhq.data import aoki, hfcc
    hz = sorted(src.glob("hfcc_*allx2.zip"))
    if hz:
        shutil.copy2(hz[-1], out / "cache" / hz[-1].name)
        h_rows, _m = hfcc.parse_zip(hz[-1].read_bytes(), hfcc._country_names())
        with session() as s:
            s.add_all([Schedule(**r) for r in h_rows])
            s.commit()
        set_meta("source:HFCC", json.dumps({"count": len(h_rows), "updated": now.isoformat(), "note": "demo snapshot"}))
        print(f"schedule: {len(h_rows)} HFCC rows")
    if (src / "aoki_full.html").exists():
        shutil.copy2(src / "aoki_full.html", out / "cache" / "aoki_full.html")
        a_rows = aoki.parse_html((src / "aoki_full.html").read_text(encoding="utf-8-sig"))
        with session() as s:
            others = s.exec(select(Schedule).where(Schedule.source.in_(("EiBi", "HFCC")))).all()
        aoki.fill_from_other_lists(a_rows, others)
        with session() as s:
            s.add_all([Schedule(**r) for r in a_rows])
            s.commit()
        set_meta("source:Aoki", json.dumps({"count": len(a_rows), "updated": now.isoformat(), "note": "demo snapshot"}))
        print(f"schedule: {len(a_rows)} Aoki rows")
    with session() as s:
        sched_rows = s.exec(select(Schedule)).all()

    def find_sched(freq, words, site_lat=None):
        best = None
        for r in sched_rows:
            if abs(r.freq_khz - freq) > 0.6:
                continue
            nm = (r.station or "").lower()
            if any(w.lower() in nm for w in words):
                if r.lat is not None and site_lat is not None and abs(r.lat - site_lat) > 8:
                    continue
                best = r
                break
        return best

    # ---- antennas + presets
    with session() as s:
        ants = [AntennaProfile(name="Roof-deck end-fed wire", kind="wire", length_m=15.0, unun="9:1", coax_ft=40, choke=True,
                               ground="8 m counterpoise", notes="runs north-south above the deck", active=True),
                AntennaProfile(name="Active loop (balcony)", kind="loop_active", length_m=1.0, notes="rotatable, 1 m diameter"),
                AntennaProfile(name="Telescopic whip", kind="telescopic", notes="for travel and comparisons")]
        s.add_all(ants)
        for name, st in (("MW night DX", {"bandwidth": "narrow", "dx_local": "dx", "rf_gain": 10, "bass": 3, "treble": 4}),
                         ("Crowded 49 m evening", {"bandwidth": "narrow", "dx_local": "dx", "rf_gain": 7, "bass": 4, "treble": 3}),
                         ("Strong local / music", {"bandwidth": "wide", "dx_local": "local", "rf_gain": 6, "bass": 6, "treble": 6})):
            s.add(RadioPreset(name=name, settings_json=json.dumps(st)))
        s.commit()
        ant_ids = [x.id for x in s.exec(select(AntennaProfile)).all()]

    # ---- logs through the app's own code path (full conditions snapshot, prediction, distance, bearing...)
    from dxhq import api_data
    from dxhq.app import coach, engine
    engine.chain.raw_mode = False

    pool = []
    for st in SW:
        pool.append(("SW",) + st)
    for call, freq, site, la, lo, win, w in MW:
        pool.append(("MW", call, freq, "United States of America" if not call.startswith("C") else "Canada", "English", site, la, lo, win, w, [call]))
    weights = [p[9] for p in pool]
    made = []
    for i in range(a.logs):
        kind, name, freq, country, lang, site, la, lo, win, _w, words = rng.choices(pool, weights=weights)[0]
        sch = find_sched(freq, words, la)
        day = now - timedelta(days=rng.uniform(0.3, 90))
        if win:
            h0, h1 = win
            hour = rng.uniform(h0, h1 if h1 > h0 else h1 + 24) % 24
        else:
            hour = rng.uniform(0, 24)
        ts = day.replace(hour=int(hour), minute=rng.randrange(0, 60, 5), second=0)
        if ts > now - timedelta(minutes=30):
            ts -= timedelta(days=1)
        lat, lon = (sch.lat, sch.lon) if sch and sch.lat is not None else (la, lo)
        local = kind == "MW" and win is None
        snr = rng.uniform(22, 40) if local else rng.uniform(3, 30)
        sqi = max(5.0, min(96.0, snr * 2.4 + rng.uniform(-8, 8)))
        music = rng.random() < 0.3
        logger = rng.choices([o for o, _ in OPERATORS], weights=[w for _, w in OPERATORS])[0]
        s_ = max(1, min(5, round(snr / 8)))
        sinpo = f"{s_}{rng.choice([5, 4, 4, 3]) if not local else 5}{max(1, min(5, s_ + rng.choice([-1, 0, 0])))}{rng.choice([5, 4, 3, 3, 2])}{max(1, min(5, round(sqi / 20)))}"
        r = rng.random()
        status = "verified" if (local or r < 0.3) else "probable" if r < 0.78 else "tentative" if r < 0.95 else "unidentified"
        alts = []
        if status == "tentative":
            other = rng.choice([p for p in pool if p[0] == kind and p[1] != name])
            alts = [{"station": other[1], "confidence": rng.randint(20, 45), "language": other[4], "country": other[3]}]
        coach.radio.update({"freq_khz": freq, "band": band_for(freq), "bandwidth": rng.choice(["wide", "narrow"]),
                            "dx_local": "local" if local and rng.random() < 0.4 else "dx", "rf_gain": rng.choice([10, 10, 9, 8, 7, 6]),
                            "bass": rng.choice([3, 4, 5, 5, 6]), "treble": rng.choice([3, 4, 5, 5, 6]), "antenna_select": "external", "heading": None})
        engine.analyzer.metrics = {"sqi": round(sqi, 1), "snr_db": round(snr, 1), "noise_db": -60.0, "flatness": 0.2 + (30 - snr) / 100,
                                   "hum_db": 6.0, "mains": 60, "impulse_rate": 1.2, "fade_db": round(rng.uniform(0.5, 6), 1),
                                   "kind": "music" if music else "speech", "vad": 0.8 if not music else 0.2, "rms_db": -24.0}
        cap_id = None
        if rng.random() < 0.45:
            cap_id = ts.strftime("%Y%m%dT%H%M%S") + f"_{i:03d}"
            synth_capture(cap_id, out / "captures", dict(coach.radio), sqi, snr, music, nrng, ts)
        body = {"ts_utc": ts.isoformat(), "freq_khz": freq, "station": name if status != "unidentified" else "",
                "country": country, "language": lang, "site": (sch.site if sch else site), "lat": lat, "lon": lon,
                "sinpo": sinpo, "sqi": round(sqi, 1), "logger": logger, "schedule_id": sch.id if sch else None,
                "notes": rng.choice(NOTES_GOOD if snr > 18 else NOTES_WEAK), "id_status": status, "alternates": alts,
                "language_heard": f"{lang.split('/')[0][:2].lower()} (Whisper {rng.randint(70, 98)}%)" if rng.random() < 0.35 else "",
                "capture_id": cap_id, "verified": status == "verified"}
        with session() as s:
            act = s.exec(select(AntennaProfile).where(AntennaProfile.active == True)).first()  # noqa: E712
            want = rng.choices(ant_ids, weights=[8, 3, 1])[0]
            if act.id != want:
                for x in s.exec(select(AntennaProfile)).all():
                    x.active = x.id == want
                    s.add(x)
                s.commit()
        d = api_data.log_add(body)
        made.append((d["id"], ts, freq, name, lang, snr, music, logger))
        if (i + 1) % 20 == 0:
            print(f"logs: {i + 1}/{a.logs}")
    with session() as s:   # leave the wire active
        for x in s.exec(select(AntennaProfile)).all():
            x.active = x.id == ant_ids[0]
            s.add(x)
        s.commit()

    # ---- recordings (synthesized files, never played) with transcripts
    rec_dir = out / "recordings"
    picks = rng.sample(made, min(26, len(made)))
    with session() as s:
        for j, (lid, ts, freq, name, lang, snr, music, _lg) in enumerate(picks):
            fn = f"{ts.strftime('%Y%m%d_%H%M%S')}_{int(freq)}kHz.flac"
            secs = 12.0
            synth_recording(rec_dir / fn, secs, snr, rng.uniform(0, 9), music, a.seed + j)
            text = "" if music else rng.choice(TRANSCRIPTS.get(lang, TRANSCRIPTS["English"]))
            code = {"English": "en", "Spanish": "es", "Portuguese": "pt", "Japanese": "ja", "Korean": "ko", "Mandarin": "zh",
                    "Hindi": "hi", "English/French": "en"}.get(lang, "en")
            s.add(Recording(path=fn, started=ts, duration_s=secs, freq_khz=freq, station=name, log_id=lid, transcript=text,
                            language=code if text else "", notes="demo recording (synthetic audio)"))
            if text:
                (rec_dir / fn).with_suffix(".transcript.json").write_text(json.dumps({
                    "backend": "demo", "device": "cpu", "language": code, "probability": round(rng.uniform(.7, .98), 2), "text": text,
                    "segments": [{"start": 0.4, "end": 9.8, "text": text}]}, indent=1), encoding="utf-8")
        s.commit()

        # ---- missions: wishlist + re-check attempts
        for nm, fq, ctry, la, lo, note in WISHES:
            sch = find_sched(fq, nm.split()[:1], la)
            s.add(Wish(station=nm, freq_khz=fq, country=ctry, lat=la, lon=lo, notes=note, schedule_id=sch.id if sch else None,
                       added=now - timedelta(days=rng.randint(3, 60))))
        for lid, ts, freq, name, *_ in rng.sample(made, min(40, len(made))):
            for k in range(rng.randint(1, 3)):
                t2 = ts + timedelta(days=rng.randint(1, 20))
                if t2 > now:
                    continue
                s.add(CheckAttempt(log_id=lid, logger=rng.choice(["op-avery", "op-sam"]), ts=t2, heard=rng.random() < 0.62,
                                   sqi=round(rng.uniform(10, 70), 1), pred_score=round(rng.uniform(15, 90), 1), notes="re-check (demo)"))

        # ---- settings analytics, learning samples, A/B experiments
        bands = ["MW", "60m", "49m", "41m", "31m", "25m", "19m"]
        for k in range(900):
            b = rng.choice(bands)
            f = {"MW": rng.choice([720, 780, 1120, 700, 650]), "60m": 4840, "49m": rng.choice([5850, 6000, 6180]), "41m": 7490,
                 "31m": rng.choice([9610, 9690, 9955]), "25m": 11945, "19m": 15000}[b]
            bw, dl = rng.choice(["wide", "narrow"]), rng.choice(["dx", "dx", "local"])
            base = {"MW": 55, "60m": 40, "49m": 45, "41m": 38, "31m": 42, "25m": 30, "19m": 28}[b]
            sq = base + (6 if bw == "narrow" and b != "MW" else 0) - (10 if dl == "local" and b != "MW" else 0) + rng.gauss(0, 9)
            aid = rng.choices(ant_ids, weights=[6, 3, 1])[0]
            sq += {ant_ids[0]: 6, ant_ids[1]: 3, ant_ids[2]: -12}[aid]
            s.add(QualitySample(ts=now - timedelta(minutes=10 * k), freq_khz=f, band=b, sqi=round(max(0, min(100, sq)), 1),
                                snr_db=round(sq / 2.4, 1), noise_db=-60, antenna_id=aid,
                                settings_json=json.dumps({"bandwidth": bw, "dx_local": dl, "rf_gain": rng.choice([10, 8, 6]), "bass": 5, "treble": 4})))
        for k in range(260):
            b = rng.choice(bands)
            sh = rng.uniform(0, 24)
            src_ = rng.choice(["tuner", "tuner", "tuner", "knob", "ab", "raw_pref"])
            if src_ == "tuner":
                prm, val = rng.choice([("nr.strength", rng.uniform(0.7, 1.4)), ("bandpass.high", rng.choice([3000, 3400, 3800])),
                                       ("agc.release_ms", rng.choice([300, 500, 800]))])
            else:
                prm, val = rng.choice(["knob.treble", "knob.rf_gain", "knob.bass"]), rng.choice([-1, 1])
            s.add(TuneSample(ts=now - timedelta(hours=rng.uniform(1, 2000)), source=src_, band=b, solar_hour=round(sh, 2),
                             hour_utc=round((sh + 5.8) % 24, 2), sfi=165, kp=2.7, snr_db=round(rng.uniform(3, 30), 1),
                             param=prm, value=round(val, 2), delta=round(rng.gauss(1.5 if "treble" in prm and val < 0 else 0.3, 2.5), 2),
                             rf_gain=10, bass=5, treble=5))
        for k in range(28):
            b = rng.choice(bands)
            ctl, chg = rng.choice([("TREBLE", "down 2 steps"), ("RF GAIN", "down 3 steps"), ("BASS", "down 1 step"), ("RF GAIN", "back to max")])
            bsq = rng.uniform(20, 50)
            gain = rng.gauss(4 if ctl == "TREBLE" else 1, 4)
            s.add(Experiment(ts=now - timedelta(days=rng.uniform(1, 80)), freq_khz=None, band=b, control=ctl, change=chg,
                             baseline_sqi=round(bsq, 1), after_sqi=round(bsq + gain, 1), kept=gain > 2))
        s.commit()
        n_logs = len(s.exec(select(LogEntry)).all())
    print(f"done: {out}\n  {n_logs} logs, {len(picks)} recordings, {len(WISHES)} wishes  ->  python run.py --demo")


if __name__ == "__main__":
    main()
