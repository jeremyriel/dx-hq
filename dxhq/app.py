"""DX-HQ FastAPI application: WebSocket hub, audio control, coach, AI, system."""
from __future__ import annotations

import asyncio
import json
import shutil
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .advisor.coach import Coach, experiment_stats
from .audio.engine import AudioEngine, list_devices
from .config import CACHE, DATA, RECORDINGS, WEB, config
from .db import QualitySample, RadioPreset, Recording, band_for, init_db, select, session
from .prop.space import space


# ============================================================================================ hub
class Hub:
    def __init__(self) -> None:
        self.clients: dict[WebSocket, dict] = {}
        self.loop: asyncio.AbstractEventLoop | None = None

    def publish(self, channel: str, payload) -> None:
        """Thread-safe publish from audio/worker threads."""
        if self.loop is None or not self.clients:
            return
        self.loop.call_soon_threadsafe(self._dispatch, channel, payload)

    def _dispatch(self, channel: str, payload) -> None:
        for ws, st in list(self.clients.items()):
            if channel == "audio" and not st.get("listen"):
                continue
            q: asyncio.Queue = st["q"]
            if q.qsize() > (40 if channel == "audio" else 10):
                continue   # slow client: drop
            q.put_nowait((channel, payload))

    def listeners(self) -> int:
        return sum(1 for st in self.clients.values() if st.get("listen"))


hub = Hub()
coach = Coach()
engine = AudioEngine(hub.publish)
engine.listeners.append(coach.feed)
engine.has_clients = lambda: bool(hub.clients)
engine.hunter.memory.path = DATA / "station_memory.json"     # STATION MEMORY persists only in the app (not in tests)
engine.hunter.memory._load()

PRESETS = {
    "Clean MW night": {"tones": {"auto": True}, "highpass": {"enabled": True, "auto": True}, "hum": {"auto": True}, "blanker": {"auto": True},
                       "het": {"auto": True}, "bandpass": {"enabled": True, "auto": True}, "nr": {"enabled": True, "auto": True},
                       "agc": {"enabled": True, "auto": True}, "eq": {"enabled": False}},
    "Weak SW DX": {"highpass": {"enabled": True}, "het": {"enabled": True, "auto": True}, "bandpass": {"enabled": True, "auto": True},
                   "nr": {"enabled": True, "auto": True}, "lms": {"enabled": True}, "agc": {"enabled": True, "auto": True},
                   "comp": {"enabled": True}, "eq": {"enabled": True}},
    "Music broadcast": {"highpass": {"enabled": True, "params": {"cutoff": 80.0}}, "bandpass": {"enabled": True, "params": {"low": 80.0, "high": 4800.0}},
                        "nr": {"enabled": True, "params": {"strength": 0.7}}, "agc": {"enabled": False}, "comp": {"enabled": True}},
    "Raw + meters only": {},
    "Full AUTO": {k: {"auto": True} for k in ("tones", "highpass", "hum", "blanker", "het", "bandpass", "nr", "neural", "fadeeq",
                                              "lms", "agc", "comp", "eq")},
    "Smart SW (recommended)": {"tones": {"auto": True}, "highpass": {"enabled": True, "auto": True}, "hum": {"auto": True},
                               "blanker": {"auto": True}, "het": {"auto": True}, "bandpass": {"enabled": True, "auto": True},
                               "nr": {"enabled": True, "auto": True}, "neural": {"auto": True}, "fadeeq": {"auto": True},
                               "agc": {"enabled": True, "auto": True}},
}


# ============================================================================================ background
def _quality_logger(stop: threading.Event) -> None:
    """Store a QualitySample every 10 s while audio runs (feeds settings analytics)."""
    while not stop.wait(10):
        m = engine.analyzer.metrics
        try:   # learned knob advice for the current band / time of day
            from .advisor.learn import learner
            coach.learned = learner.knob_advice(coach.radio, learner.context(coach.radio, m or {}))
        except Exception:  # noqa: BLE001
            pass
        if not engine.running or not m or m.get("kind") == "silence":
            continue
        r = coach.radio
        f = float(r.get("freq_khz") or 0)
        try:
            from .api_data import active_antenna_id
            with session() as s:
                s.add(QualitySample(freq_khz=f or None, band=band_for(f) if f else "", sqi=m["sqi"], snr_db=m["snr_db"],
                                    noise_db=m["noise_db"], settings_json=json.dumps(r), antenna_id=active_antenna_id()))
                s.commit()
        except Exception:  # noqa: BLE001
            pass


async def _coach_pusher() -> None:
    while True:   # tips change over tens of seconds; every 2 s keeps knob prompts / A/B prompts prompt enough
        await asyncio.sleep(2.0)
        if hub.clients:
            hub._dispatch("coach", {"type": "coach", **coach.state()})


def _scheduler():
    from apscheduler.schedulers.background import BackgroundScheduler

    from .data import sources
    sch = BackgroundScheduler(daemon=True)
    if config.demo:   # synthetic demo station: frozen space weather + bundled schedule, no network refreshes
        sch.start()
        return sch
    sch.add_job(lambda: (space.refresh(), hub.publish("space", {"type": "space", **space.summary()})),
                "interval", minutes=15, id="space")
    sch.add_job(lambda: [sources.refresh(n) for n in ("EiBi", "HFCC", "Aoki")], "interval", days=7, id="eibi")
    sch.add_job(lambda: [sources.refresh(n) for n in ("FCC",)], "interval", days=30, id="fcc")
    sch.start()
    # initial loads in background (don't block startup)

    def initial():
        try:
            if not space.state.get("fetched_utc") or time.time() - space.updated.get("kp", 0) > 900:
                space.refresh()
                hub.publish("space", {"type": "space", **space.summary()})
        except Exception:  # noqa: BLE001
            pass
        sources.ensure_loaded()
    threading.Thread(target=initial, daemon=True).start()
    return sch


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    try:   # detach recordings of deleted entries, then attach any recordings made before auto-linking existed
        from .api_data import detach_orphan_recordings, link_recordings
        detach_orphan_recordings()
        link_recordings()
    except Exception:  # noqa: BLE001
        pass
    hub.loop = asyncio.get_running_loop()
    stop = threading.Event()
    threading.Thread(target=_quality_logger, args=(stop,), daemon=True).start()
    task = asyncio.create_task(_coach_pusher())
    sch = _scheduler()
    # start in simulator mode unless a device was configured previously
    engine.start("device" if config.get("audio", "input_device") is not None else "sim")
    if engine.error and engine.source == "device":
        engine.start("sim")
    yield
    stop.set()
    task.cancel()
    sch.shutdown(wait=False)
    engine.stop()


app = FastAPI(title="DX-HQ", version=__version__, lifespan=lifespan)
from . import api_data as _api_data  # noqa: E402
from .api_data import router as data_router  # noqa: E402

_api_data.BUSY_CHECK = lambda: bool(getattr(engine, "busy", False))   # background station ranking yields to audio
app.include_router(data_router)
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.middleware("http")
async def no_stale_assets(request, call_next):
    """Browsers must revalidate app files (cheap 304s via ETag) so updates show up without Ctrl+F5."""
    response = await call_next(request)
    if request.url.path.startswith("/static/") and not request.url.path.startswith(("/static/vendor/", "/static/geo/")):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/")
def index():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


# ============================================================================================ websocket
@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    st = {"q": asyncio.Queue(), "listen": False}
    hub.clients[ws] = st

    async def sender():
        while True:
            ch, payload = await st["q"].get()
            if ch == "audio":
                await ws.send_bytes(payload)
            else:
                await ws.send_text(json.dumps(payload, default=str))

    task = asyncio.create_task(sender())
    try:
        await ws.send_text(json.dumps({"type": "hello", "space": space.summary(), "version": __version__}, default=str))
        while True:
            msg = json.loads(await ws.receive_text())
            if "listen" in msg:
                st["listen"] = bool(msg["listen"])
                engine.stream_clients = hub.listeners()
    except (WebSocketDisconnect, RuntimeError, json.JSONDecodeError):
        pass
    finally:
        task.cancel()
        hub.clients.pop(ws, None)
        engine.stream_clients = hub.listeners()


# ============================================================================================ config
@app.get("/api/ping")
def ping():
    """Used by run.py to detect a running instance and to know when startup has finished."""
    return {"app": "DX-HQ", "version": __version__, "demo": config.demo}


@app.get("/api/config")
def get_config():
    return config.data


@app.post("/api/config")
def set_config(patch: dict):
    data = config.update(patch)
    if "radio" in patch:
        coach.sync_profile()
    if "home" in patch and not config.demo:
        threading.Thread(target=lambda: space.refresh("weather"), daemon=True).start()
    return data


@app.post("/api/demo/launch")
def demo_launch():
    """Start the synthetic demo station (run.py --demo) in its own process + window. Never touches this data."""
    import subprocess
    import sys
    from .config import ROOT
    if config.demo:
        return {"ok": True, "message": "This already is the demo station."}
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if sys.platform == "win32" else 0
    subprocess.Popen([sys.executable, str(ROOT / "run.py"), "--demo"], cwd=ROOT, creationflags=flags)
    return {"ok": True, "message": "Starting the demo station in a new window (the first start builds it, ~20 s)…"}


@app.get("/api/radio/templates")
def radio_templates():
    """Generic radio templates + the control catalog + antenna types for SYSTEM / setup."""
    from . import radio_templates as rt
    return {"templates": {k: {"title": t["title"], "desc": t["desc"], "kind": t["kind"]} for k, t in rt.TEMPLATES.items()},
            "controls": rt.CONTROLS, "kinds": rt.KINDS, "antenna_types": rt.ANTENNA_TYPES}


@app.get("/api/geocode")
def geocode(q: str):
    r = httpx.get("https://nominatim.openstreetmap.org/search", params={"q": q, "format": "json", "limit": 6},
                  headers={"User-Agent": "DX-HQ/1.0 (personal radio logger)"}, timeout=15)
    return [{"name": x["display_name"], "lat": float(x["lat"]), "lon": float(x["lon"])} for x in r.json()]


# ============================================================================================ audio
@app.get("/api/audio/devices")
def audio_devices():
    return {**list_devices(), "selected_input": config.get("audio", "input_device"),
            "selected_output": config.get("audio", "output_device"), "source": engine.source}


@app.post("/api/audio/start")
def audio_start(body: dict):
    src = body.get("source", "device")
    patch = {}
    if "input_device" in body:
        patch["input_device"] = body["input_device"]
    if "output_device" in body:
        patch["output_device"] = body["output_device"]
    if patch:
        config.update({"audio": patch})
    path = body.get("path")
    engine.start(src, path)
    return {"ok": not engine.error, "error": engine.error, "source": engine.source}


@app.post("/api/audio/stop")
def audio_stop():
    engine.stop()
    return {"ok": True}


@app.post("/api/audio/raw")
def audio_raw(body: dict):
    engine.chain.raw_mode = bool(body.get("on", not engine.chain.raw_mode))
    # learning signal: staying on RAW for a while means the processing wasn't wanted here
    now = time.monotonic()
    if engine.chain.raw_mode:
        _raw_since["t"] = now
    elif _raw_since.get("t") and now - _raw_since["t"] > 8:
        from .advisor.learn import learner
        learner.record("raw_pref", "chain.processing", 0.0, -1.0, learner.context(coach.radio, engine.analyzer.metrics or {}))
        _raw_since["t"] = None
    return {"raw_mode": engine.chain.raw_mode}


_raw_since: dict = {"t": None}


@app.post("/api/audio/gainmatch")
def audio_gainmatch(body: dict):
    engine.chain.gain_match = bool(body.get("on", True))
    config.update({"audio": {"gain_match": engine.chain.gain_match}})
    return {"gain_match": engine.chain.gain_match}


@app.post("/api/audio/output")
def audio_output(body: dict):
    if "volume" in body:
        engine.monitor_volume = max(0.0, min(2.0, float(body["volume"])))
    if "on" in body:
        config.update({"audio": {"output_enabled": bool(body["on"])}})
        engine.set_output_enabled(bool(body["on"]))
    return {"on": engine.output_enabled, "volume": engine.monitor_volume}


@app.post("/api/audio/block/{key}")
def audio_block(key: str, body: dict):
    blk = engine.chain.input if key == "input" else engine.chain.blocks.get(key)
    if blk is None:
        raise HTTPException(404, "no such block")
    engine.guide.check()                 # journal any pending automatic change first; yours is never undone by WORSE
    if "enabled" in body and key != "input":
        blk.enabled = bool(body["enabled"])
        if key == "neural" and blk.enabled:
            blk.too_slow = False      # manual retry: the load guard will measure it again
        engine.smart.event(f"{blk.name} {'ON' if blk.enabled else 'OFF'} (manual)")
    if "auto" in body:
        blk.auto = bool(body["auto"])
        engine.smart.event(f"{blk.name} AUTO {'enabled' if blk.auto else 'disabled'}")
    if "params" in body:
        blk.set_params(**body["params"])
        if key == "input":
            config.update({"audio": {"input_gain_db": blk.params["gain_db"]}})
    engine.guide.manual()
    return blk.status()


@app.post("/api/audio/accept/{key}")
def audio_accept(key: str):
    """Click on a SUGGESTED badge: enable + auto-tune once."""
    blk = engine.chain.blocks.get(key)
    if blk is None:
        if key == "input":
            engine.chain.input.auto = True
            return engine.chain.input.status()
        raise HTTPException(404)
    blk.enabled = True
    m = engine.analyzer.metrics
    if m:
        engine.smart.last_tune.pop(key, None)
        engine.smart._tune(key, m, time.monotonic())
    engine.smart.event(f"{blk.name} engaged from suggestion")
    engine.guide.manual()
    return blk.status()


@app.post("/api/audio/nr/learn")
def nr_learn():
    engine.chain.nr.learn()
    engine.smart.event("SPECTRAL-NR learned noise profile")
    return {"ok": True}


@app.get("/api/audio/presets")
def audio_presets():
    return list(PRESETS)


@app.post("/api/audio/preset")
def audio_preset(body: dict):
    p = PRESETS.get(body.get("name"))
    if p is None:
        raise HTTPException(404)
    for k, b in engine.chain.blocks.items():
        cfg = p.get(k, {})
        b.enabled = bool(cfg.get("enabled", False))
        b.auto = bool(cfg.get("auto", False))
        if "params" in cfg:
            b.set_params(**cfg["params"])
    engine.smart.event(f"PRESET loaded: {body.get('name')}")
    engine.chain.blocks["limiter"].enabled = True
    return engine.chain.status()


@app.post("/api/audio/sim")
def audio_sim(body: dict):
    engine.sim.set_params(**body)
    return engine.sim.params


@app.get("/api/audio/sim")
def audio_sim_get():
    return engine.sim.params


@app.post("/api/audio/calibrate")
def audio_calibrate():
    return engine.calibrate(3.0)


@app.post("/api/audio/upload")
async def audio_upload(file: UploadFile = File(...)):
    dst = CACHE / ("upload_" + Path(file.filename or "audio.wav").name)
    with dst.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    engine.start("file", str(dst))
    return {"ok": not engine.error, "error": engine.error, "file": dst.name}


# ============================================================================================ reception capture
def _prune_captures(max_age_s: float = 48 * 3600) -> None:
    """Delete captures that were never attached to a log entry and are older than 2 days."""
    from .audio.tape import CAPTURES
    from .db import LogEntry
    old = [p for p in CAPTURES.glob("*.json") if time.time() - p.stat().st_mtime > max_age_s]
    if not old:
        return
    with session() as s:
        used = "\n".join(c or "" for c in s.exec(select(LogEntry.conditions_json)).all())
    for p in old:
        if f'"{p.stem}"' not in used:
            p.unlink(missing_ok=True)
            p.with_suffix(".npz").unlink(missing_ok=True)


@app.post("/api/capture")
def capture_signal(body: dict | None = None):
    """Freeze the last ~30 s of the signal tape (raw + cleaned waterfall, SQI stats, SINPO suggestion, settings)."""
    body = body or {}
    dsp = {b["key"]: {"enabled": b["enabled"], "auto": b["auto"], "params": b["params"]} for b in engine.chain.status()}
    ctx = {k: body.get(k) for k in ("freq_khz", "station", "country", "schedule_id") if body.get(k) is not None}
    _prune_captures()
    try:
        return engine.tape.capture(float(body.get("seconds") or 30), radio=dict(coach.radio), dsp=dsp, context=ctx)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@app.get("/api/capture/{cid}")
def capture_get(cid: str):
    from .audio.tape import load_capture
    try:
        return load_capture(cid)
    except (FileNotFoundError, OSError) as e:
        raise HTTPException(404, "capture not found") from e


# ============================================================================================ recorder
def _register_recording(info: dict) -> dict:
    """Store a finished recording; attach it to its log entry (explicit log_id first, else time + frequency)."""
    with session() as s:
        from datetime import datetime as _dt
        rec = Recording(path=info["file"], duration_s=info["duration_s"], started=_dt.fromisoformat(info["started"]),
                        freq_khz=info.get("freq_khz") or None, station=info.get("station") or "", notes=info.get("notes") or "",
                        log_id=info.get("log_id"), processed=info["source"] == "processed",
                        snapshot_json=json.dumps(info.get("snapshot") or {}))
        s.add(rec)
        s.commit()
        s.refresh(rec)
        out = rec.model_dump(exclude={"snapshot_json"})
    from .api_data import link_recordings
    links = dict(link_recordings())
    out["log_id"] = links.get(out["id"], out.get("log_id"))
    return out


@app.post("/api/record/start")
def record_start(body: dict):
    from .snapshot import capture
    prev = None
    if engine.recorder.active:          # starting a new take: save the running one properly first (it used to be dropped)
        info = engine.recorder.stop()
        prev = _register_recording(info) if info else None
    tags = {k: body.get(k) for k in ("freq_khz", "station", "notes", "log_id")}
    f = float(body["freq_khz"]) if body.get("freq_khz") else None
    # start recording immediately; the snapshot (which fetches transmitter weather) is attached right after
    path = engine.recorder.start(tags, config.get("audio", "record_format", "flac"), body.get("source", "processed"))
    snap = capture(f, body.get("lat"), body.get("lon"), notes=body.get("notes", ""),
                   extra={"kind": "recording", "station": body.get("station")})
    with engine.recorder.lock:
        if engine.recorder.path == path:
            engine.recorder.tags["snapshot"] = snap
    return {"ok": True, "file": path.name, "saved_previous": prev}


@app.post("/api/record/stop")
def record_stop():
    info = engine.recorder.stop()
    if not info:
        return {"ok": False}
    out = _register_recording(info)
    return {"ok": True, "recording": out, "linked_log": out.get("log_id")}


PENDING_MIN = 20.0


@app.get("/api/recordings/pending")
def recordings_pending(freq: float = 0.0, minutes: float = PENDING_MIN):
    """Recordings that LOG IT would attach right now: unattached takes from the last `minutes` on this frequency
    (±2 kHz, or with no frequency set), plus the take still running (it attaches when you stop it)."""
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    since = _dt.now(_tz.utc) - _td(minutes=minutes)
    with session() as s:
        rows = s.exec(select(Recording).where(Recording.log_id == None)).all()  # noqa: E711
    out = []
    for r in rows:
        st = r.started if r.started.tzinfo else r.started.replace(tzinfo=_tz.utc)
        if st + _td(seconds=r.duration_s or 0) < since:
            continue
        if freq and r.freq_khz and abs(r.freq_khz - freq) > 2:
            continue
        snap = json.loads(r.snapshot_json or "{}")
        out.append({"id": r.id, "file": r.path, "started": st.isoformat(), "duration_s": r.duration_s,
                    "freq_khz": r.freq_khz, "ago_min": round((_dt.now(_tz.utc) - st).total_seconds() / 60, 1),
                    "analysis": snap.get("analysis")})
    out.sort(key=lambda r: r["started"])
    rec = engine.recorder
    active = None
    if rec.active:
        rf = rec.tags.get("freq_khz")
        active = {"file": rec.path.name if rec.path else "", "elapsed_s": round(rec.elapsed(), 1), "freq_khz": rf,
                  "matches": not freq or not rf or abs(float(rf) - freq) <= 2, "log_id": rec.tags.get("log_id")}
    return {"recent": out, "active": active, "minutes": minutes}


ANALYZING: dict[int, str] = {}


@app.post("/api/recordings/{rid}/analyze")
def recording_analyze(rid: int):
    """Run the signal meters over a saved recording (background); poll GET for the result."""
    with session() as s:
        r = s.get(Recording, rid)
        if not r:
            raise HTTPException(404)
        path = str(RECORDINGS / r.path)
    if ANALYZING.get(rid) == "running":
        return {"status": "running"}

    def job():
        ANALYZING[rid] = "running"
        try:
            from .audio.recanalyze import analyze_file
            res = analyze_file(path)
            with session() as s2:
                r2 = s2.get(Recording, rid)
                snap = json.loads(r2.snapshot_json or "{}")
                snap["analysis"] = {**res, "source": "processed (what you heard)" if r2.processed else "raw radio audio"}
                r2.snapshot_json = json.dumps(snap)
                s2.add(r2); s2.commit()
            ANALYZING[rid] = "done"
        except Exception as e:  # noqa: BLE001
            ANALYZING[rid] = f"error: {str(e)[:160]}"

    threading.Thread(target=job, daemon=True, name=f"rec-analyze-{rid}").start()
    return {"status": "running"}


@app.get("/api/recordings/{rid}/analyze")
def recording_analysis(rid: int):
    with session() as s:
        r = s.get(Recording, rid)
        if not r:
            raise HTTPException(404)
        a = json.loads(r.snapshot_json or "{}").get("analysis")
    st = ANALYZING.get(rid, "done" if a else "none")
    return {"status": st, "analysis": a}


@app.get("/api/recordings")
def recordings():
    with session() as s:
        return [{**r.model_dump(exclude={"snapshot_json"}), "analysis": json.loads(r.snapshot_json or "{}").get("analysis")}
                for r in s.exec(select(Recording).order_by(Recording.started.desc())).all()]


@app.get("/api/recordings/{rid}/audio")
def recording_audio(rid: int):
    with session() as s:
        r = s.get(Recording, rid)
        if not r:
            raise HTTPException(404)
        return FileResponse(RECORDINGS / r.path)


@app.patch("/api/recordings/{rid}")
def recording_patch(rid: int, body: dict):
    with session() as s:
        r = s.get(Recording, rid)
        if not r:
            raise HTTPException(404)
        for k in ("station", "notes", "log_id", "freq_khz"):
            if k in body:
                setattr(r, k, body[k])
        s.add(r); s.commit(); s.refresh(r)
        return r.model_dump()


@app.delete("/api/recordings/{rid}")
def recording_delete(rid: int):
    with session() as s:
        r = s.get(Recording, rid)
        if not r:
            raise HTTPException(404)
        for p in (RECORDINGS / r.path, (RECORDINGS / r.path).with_suffix(".json")):
            p.unlink(missing_ok=True)
        s.delete(r); s.commit()
    return {"ok": True}


TRANSCRIBING: dict[int, str] = {}


@app.post("/api/recordings/{rid}/transcribe")
def recording_transcribe(rid: int):
    with session() as s:
        r = s.get(Recording, rid)
        if not r:
            raise HTTPException(404)
        path = str(RECORDINGS / r.path)

    def job():
        TRANSCRIBING[rid] = "running"
        try:
            from .ai.transcribe import transcribe
            res = transcribe(path)
            with session() as s2:
                rr = s2.get(Recording, rid)
                rr.transcript = res["text"]
                rr.language = f"{res['language']}" + (f" ({res['probability']*100:.0f}%)" if res.get("probability") else "")
                s2.add(rr); s2.commit()
            (RECORDINGS / Path(path).name).with_suffix(".transcript.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
            TRANSCRIBING[rid] = "done"
        except Exception as e:  # noqa: BLE001
            TRANSCRIBING[rid] = f"error: {e}"
        hub.publish("transcript", {"type": "transcript", "id": rid, "status": TRANSCRIBING[rid]})
    threading.Thread(target=job, daemon=True).start()
    return {"ok": True, "status": "running"}


@app.get("/api/recordings/{rid}/transcribe")
def recording_transcribe_status(rid: int):
    return {"status": TRANSCRIBING.get(rid, "idle")}


# ============================================================================================ coach
@app.get("/api/coach")
def coach_state():
    return coach.state()


@app.post("/api/radio")
def radio_update(body: dict):
    with coach.lock:
        old_f = float(coach.radio.get("freq_khz") or 0)
        for k, v in body.items():
            if k in coach.radio:
                coach.radio[k] = v
        f = float(coach.radio.get("freq_khz") or 0)
        coach.radio["band"] = band_for(f) if f else ""
    # new station: start the adaptive filters from what worked before in this situation (LEARN). A frequency you
    # have listened to before has its own remembered rack (STATION MEMORY, applied by the hunter): that wins.
    if f and (abs(f - old_f) >= 3) and not (engine.hunter.memory.enabled and engine.hunter.memory.lookup(f)):
        from .advisor.learn import learner
        threading.Thread(target=lambda: learner.apply_start(engine.chain, learner.context(coach.radio, engine.analyzer.metrics or {}),
                                                             engine.smart.event), daemon=True).start()
    return coach.radio


# ============================================================================================ SMART EAR
def _learning_hooks() -> None:
    from .advisor.learn import TUNED_PARAMS, learner
    learner.enabled = bool(config.data.get("smart", {}).get("learn", True))

    def ctx():
        return learner.context(coach.radio, engine.analyzer.metrics or {})

    def on_tune(res):
        if res.get("error"):
            return
        sc = res["scores"]
        base = res["from"]
        if res["applied"]:
            learner.record("tuner", f"{res['block']}.{res['param']}", res["to"], res["gain"], ctx())
        else:   # the current value beat its neighbours: that's evidence for it too
            others = [s for v, s in sc.items() if abs(v - round(base, 2)) > 1e-6]
            margin = (sc.get(round(base, 2), 0) - max(others)) if others else 0
            if margin > 0:
                learner.record("tuner", f"{res['block']}.{res['param']}", base, min(margin, 3.0), ctx())

    def on_ear(r):
        c = ctx()
        learner.record("ai_ear", "chain.processing", 1.0, r["delta"] * 10, c)
        if r["delta"] > 0.05:      # processing helps: the current settings are good evidence
            for p in TUNED_PARAMS:
                blk, prm = p.split(".")
                b = engine.chain.blocks.get(blk)
                if b is not None and b.enabled:
                    learner.record("ai_ear", p, float(b.params[prm]), r["delta"] * 10, c)

    def on_knob(knob, d, delta, source="knob"):
        learner.record(source, f"knob.{knob}", d, delta, ctx())

    def on_hunt(rec):
        pres = rec.get("presence") or {}
        if pres.get("mod_db") is not None:
            learner.record("hunt", "hunt.presence", pres["mod_db"], 1.0 if rec["found"] else 0.0, ctx())
        kc = rec.get("knob_change")
        if kc:   # a real experiment at the radio: which knob change moved the station-modulation statistic
            learner.record("hunt", "hunt.knob:" + kc["change"], kc["mod_after"], kc["delta"], ctx())

    def hunt_targets(f):
        from .api_data import identify
        try:
            return identify(f)
        except Exception:  # noqa: BLE001
            return []

    engine.tuner.on_result = on_tune
    engine.ear.on_result = on_ear
    engine.hunter.on_result = on_hunt
    engine.hunter.radio_fn = lambda: dict(coach.radio)
    engine.hunter.targets_fn = hunt_targets
    coach.on_knob = on_knob

    def on_voice_capture(info: dict, prompt: str | None) -> None:
        """A captured announcement: store it as a recording, transcribe it (primed with the station's ID wording),
        tell the voice capture what was said (a station name confirms the station)."""
        rec = _register_recording(info)
        hub.publish("smart", {"type": "voice_capture", "file": info["file"], "id": rec.get("id")})
        rid = rec["id"]
        TRANSCRIBING[rid] = "running"
        try:
            from .ai.transcribe import transcribe
            res = transcribe(info["path"], initial_prompt=prompt, vad=False)
            with session() as s2:
                rr = s2.get(Recording, rid)
                rr.transcript = res["text"]
                rr.language = f"{res['language']}" + (f" ({res['probability']*100:.0f}%)" if res.get("probability") else "")
                s2.add(rr); s2.commit()
            TRANSCRIBING[rid] = "done"
            k = engine.voicecap.heard(info["file"], res["text"])
            hub.publish("smart", {"type": "voice_capture", "file": info["file"], "id": rid, "text": res["text"][:200],
                                  "station": k})
        except Exception as e:  # noqa: BLE001 - no transcriber installed etc.: the recording is still saved
            TRANSCRIBING[rid] = f"error: {e}"
            for r in engine.voicecap.history:
                if r["file"] == info["file"]:
                    r["status"] = f"saved (no transcript: {str(e)[:60]})"

    engine.voicecap.on_capture = on_voice_capture


_learning_hooks()


@app.get("/api/smart")
def smart_get():
    from .advisor.learn import learner
    return {**engine.smart_state(), "learner": learner.summary(), "tuner_history": list(engine.tuner.history)[:15]}


@app.post("/api/smart")
def smart_set(body: dict):
    st = engine.set_smart(**{k: body[k] for k in ("self_tune", "lookahead", "learn", "ai_ear", "hunt", "hunt_apply", "hunt_explore",
                                                    "drift", "reacquire", "memory")
                             if k in body})
    engine.smart.event("SMART EAR: " + ", ".join(f"{k.replace('_', ' ').upper()} {'ON' if v else 'OFF'}" for k, v in body.items()))
    return st


@app.post("/api/smart/guide")
def smart_guide(body: dict):
    """YOU GUIDE. {speech: true|false} = I HEAR SPEECH hint, {music: true|false} = I HEAR MUSIC hint,
    {faint: true|false} = FAINT SIGNAL (something is there, type unclear), {time: true|false} = TIME STATION (the four
    are exclusive); {time_mode: 'strict'|'emphasis'|'focus'} = TIME FILTER mode; {capture_voice: true} = record the
    (next) announcement; {try_new: true} = put a setting not heard yet on the live rack; {stabilize: true} = the
    station shifted, re-optimise without blaming the last change; {hold: bool}; {feedback: 'better'|'worse'} judges
    the latest automatic change (WORSE undoes it)."""
    g = engine.guide
    freq = (coach.radio or {}).get("freq_khz")
    if "faint" in body:
        return g.set_faint(bool(body["faint"]), freq)
    if "time_mode" in body:
        try:
            return g.set_time_mode(str(body["time_mode"]))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    if body.get("capture_voice"):
        return g.capture_voice(freq)
    if body.get("stabilize"):
        return g.stabilize()
    if "speech" in body:
        return g.set_speech(bool(body["speech"]), (coach.radio or {}).get("freq_khz"))
    if "music" in body:
        return g.set_music(bool(body["music"]), (coach.radio or {}).get("freq_khz"))
    if "time" in body:
        return g.set_time(bool(body["time"]), (coach.radio or {}).get("freq_khz"))
    if body.get("try_new"):
        return g.try_new()
    if "hold" in body:
        return g.set_hold(bool(body["hold"]))
    fb = str(body.get("feedback") or "").lower()
    if fb == "worse":
        return g.worse()
    if fb == "better":
        return g.better()
    raise HTTPException(400, "send {speech|music|faint|time: bool}, {time_mode: str}, {capture_voice: true}, "
                             "{try_new: true}, {stabilize: true}, {hold: bool} or {feedback: 'better'|'worse'}")


@app.get("/api/smart/learned")
def smart_learned():
    from .advisor.learn import learner
    c = learner.context(coach.radio, engine.analyzer.metrics or {})
    night = c["solar_hour"] < 6 or c["solar_hour"] >= 18
    return {"context": c, "params": learner.predict_params(c), "knobs": learner.knob_stats(c["band"], night) if c["band"] else []}


@app.post("/api/coach/knob")
def coach_knob(body: dict):
    return coach.knob_answer(int(body.get("id", 0)), bool(body.get("yes")))


@app.post("/api/ai/language")
def ai_language():
    """Which language is being broadcast right now? Whisper language-ID on the last ~8 s of processed audio."""
    import numpy as _np
    blocks = list(engine.out_hist)[-400:]
    if len(blocks) < 150:
        raise HTTPException(409, "not enough audio yet (need ~3 s)")
    x = _np.concatenate(blocks).astype(_np.float64)
    try:
        r = engine.ear.detect_language(x, engine.sr)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"language detection unavailable: {str(e)[:160]}") from e
    from .api_data import _lang_name
    return {**r, "name": _lang_name(r["lang"]), "seconds": round(len(x) / engine.sr, 1)}


@app.get("/api/ai/setup")
def ai_setup_plan(tier: str = "", sizes: bool = True):
    """Machine scan, recommended AI tier and the downloadable items (source + size). Nothing is downloaded here."""
    from .ai import setup as aisetup
    return aisetup.plan(tier or None, sizes and not config.demo)


@app.post("/api/ai/setup/download")
def ai_setup_download(body: dict):
    """Start ONE download the operator approved (button press in SYSTEM → AI SETUP or the setup wizard)."""
    from .ai import setup as aisetup
    if config.demo:
        raise HTTPException(409, "demo mode: AI downloads are disabled")
    item = str(body.get("item", ""))
    if not item.split(":")[0] in ("whisper", "neural", "ollama"):
        raise HTTPException(400, "unknown item")
    return aisetup.start(item, int(body.get("bytes") or 0))


@app.get("/api/ai/setup/jobs")
def ai_setup_jobs():
    from .ai import setup as aisetup
    return aisetup.jobs_state()


@app.post("/api/ai/setup/tier")
def ai_setup_tier(body: dict):
    from .ai import setup as aisetup
    return aisetup.apply_tier(str(body.get("tier", "")))


@app.get("/api/ai/models")
def ai_models():
    from .audio import neural
    return {"neural": {**neural.status(), "loaded": engine.chain.neural.ready, "load_error": engine.chain.neural.load_error},
            "vad": {"ok": engine.vad.ok, "error": engine.vad.error, "name": "Silero VAD v6 (bundled with faster-whisper)"},
            "ear": {"enabled": engine.ear.enabled, "status": engine.ear.status, "last": engine.ear.last}}


@app.post("/api/ai/models/neural/download")
def ai_model_download():
    """Only called when the user presses DOWNLOAD (after the confirm dialog showing source, file and size)."""
    from .audio import neural
    st = neural.download()
    if st["present"]:
        engine.chain.neural._last_try = -1e9
        engine.chain.neural.load()
        engine.smart.event("NEURAL NR model downloaded and loaded")
    return {**st, "loaded": engine.chain.neural.ready}


@app.delete("/api/ai/models/neural")
def ai_model_remove():
    from .audio import neural
    engine.chain.neural.enabled = False
    engine.chain.neural.sess = None
    return neural.remove()


@app.get("/api/audio/input_advice")
def input_advice():
    """Measured input level/headroom and, for the selected device, the WASAPI variant of the same hardware."""
    devs = list_devices()
    sel = config.get("audio", "input_device")
    cur = next((d for d in devs.get("inputs", []) if d["id"] == sel), None)
    alt = None
    if cur:
        base = cur["name"].split("  [")[0]
        alt = next((d for d in devs["inputs"] if d["name"].startswith(base) and "WASAPI" in d["name"] and d["id"] != sel), None)
    pk = list(engine.chain.input.peaks)
    import numpy as _np
    loud = [p for p in pk if p > 10 ** (-70 / 20)]
    p99 = float(_np.percentile(loud, 99)) if loud else 0.0
    return {"current": cur, "wasapi": alt, "gain_db": engine.chain.input.params["gain_db"], "auto": engine.chain.input.auto,
            "raw_peak_dbfs": round(20 * _np.log10(p99 + 1e-9), 1) if loud else None,
            "knee_frac": round(engine.chain.input.knee_frac, 4), "source": engine.source}


@app.post("/api/coach/dismiss/{tip}")
def coach_dismiss(tip: str):
    coach.dismiss(tip)
    return {"ok": True}


@app.post("/api/coach/experiment/{action}")
def coach_experiment(action: str, body: dict | None = None):
    body = body or {}
    if action == "start":
        from . import radio_templates as rt
        first = next(iter(rt.coach_knobs(config.radio).values()), {}).get("label", "TONE")
        return coach.start_experiment(body.get("control", first), body.get("change", "turn it up 2 steps"))
    if action == "done":
        return coach.exp_changed()
    coach.cancel_experiment()
    return coach.state()


@app.post("/api/coach/sweep/{action}")
def coach_sweep(action: str, body: dict | None = None):
    if action == "start":
        return coach.start_sweep(int((body or {}).get("step", 30)))
    if action == "measure":
        return coach.sweep_measure()
    coach.cancel_sweep()
    return coach.state()


@app.get("/api/coach/stats")
def coach_stats():
    return experiment_stats()


# ============================================================================================ radio presets
@app.get("/api/presets")
def presets():
    with session() as s:
        return [p.model_dump() for p in s.exec(select(RadioPreset)).all()]


@app.post("/api/presets")
def preset_add(body: dict):
    with session() as s:
        p = RadioPreset(name=body.get("name", "Preset"), settings_json=json.dumps(body.get("settings") or coach.radio))
        s.add(p); s.commit(); s.refresh(p)
        return p.model_dump()


@app.delete("/api/presets/{pid}")
def preset_delete(pid: int):
    with session() as s:
        p = s.get(RadioPreset, pid)
        if p:
            s.delete(p); s.commit()
    return {"ok": True}


# ============================================================================================ system / AI
@app.get("/api/hw")
def hw_info():
    from .hw import detect
    return detect()


@app.post("/api/hw/install")
def hw_install(body: dict):
    from .hw import pip_install
    return pip_install(body.get("action", ""))


@app.get("/api/ai/status")
def ai_status():
    from .hw import ollama_status
    return ollama_status()


def _ai_context() -> dict:
    from .api_data import tonight_targets
    from .prop.model import band_board
    from datetime import datetime, timezone
    h = config.data["home"]
    sm = space.summary()
    board = band_board(h["lat"], h["lon"], datetime.now(timezone.utc), sm.get("sfi") or 100, sm.get("kp") if sm.get("kp") is not None else 2,
                       sm.get("xray_flux"), space.ionos())
    return {"utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%MZ"), "space": {k: v for k, v in sm.items() if k != "errors"},
            "bands": {k: v["status"] for k, v in board.items()}, "radio": coach.radio,
            "audio": {k: engine.analyzer.metrics.get(k) for k in ("sqi", "snr_db", "flatness", "hum_db", "impulse_rate", "fade_db", "kind")},
            "targets": tonight_targets(8)}


@app.post("/api/ai/briefing")
def ai_briefing():
    from .ai.llm import briefing
    try:
        return {"text": briefing(_ai_context())}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Ollama not reachable: {e}") from e


@app.post("/api/ai/explain")
def ai_explain(body: dict):
    from .ai.llm import explain
    try:
        ctx = _ai_context()
        ctx["ui_context"] = body.get("context")
        return {"text": explain(body.get("topic", ""), ctx)}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Ollama not reachable: {e}") from e


@app.post("/api/ai/interpret")
def ai_interpret():
    from .ai.llm import interpret_signal
    try:
        return {"text": interpret_signal(_ai_context())}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Ollama not reachable: {e}") from e
