"""Voice capture: cut an announcement (a time station's ID / time announcement, or the last seconds of any station) out
of the audio the hunt already keeps, save it to Recordings and have it transcribed.

The cut uses the engine's sample clock, so it lands on the announcement the guide's voice window saw. The processed
audio (what you heard) is saved; it lags the raw input by the rack's latency, which is added back. The app sets
`on_capture(info, prompt)` to register the recording and transcribe it in the background, then calls `heard()` with
the transcript: a station name in it (WWV / WWVH / CHU, Fort Collins, Kauai, Ottawa…) confirms the station."""
from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime, timezone

import numpy as np

SR16 = 16000


class VoiceCapture:
    def __init__(self, engine) -> None:
        self.engine = engine
        self.on_capture = None                  # app: fn(info: dict, prompt: str | None) -> None (background)
        self.last: dict | None = None
        self.history: deque = deque(maxlen=8)

    def save(self, t0: float, t1: float, kind: str = "manual", station: str | None = None, freq=None) -> dict | None:
        """Save sample-clock times t0..t1 (processed audio) as a FLAC in Recordings. Returns the info, or None."""
        from ..config import RECORDINGS
        import soundfile as sf
        from . import timestation as ts
        h = self.engine.hunter
        lat = self.engine.chain.latency() / self.engine.sr
        x, t_end = h.audio16(processed=True)
        if not len(x):
            x, t_end = h.audio16(processed=False)
            lat = 0.0
        if not len(x):
            return None
        t_first = t_end - len(x) / SR16
        a = int(max(0.0, (t0 + lat - t_first)) * SR16)
        b = int(min(len(x), (t1 + lat - t_first) * SR16))
        if b - a < SR16:                         # under 1 s: nothing worth keeping
            return None
        clip = np.clip(x[a:b], -1.0, 1.0)
        peak = float(np.max(np.abs(clip))) or 1.0
        clip = clip * min(4.0, 0.7 / peak)       # bring weak audio up for the transcriber and your ears
        started = datetime.fromtimestamp(t0, timezone.utc)
        if freq is None:
            freq = (h.radio_fn() or {}).get("freq_khz")
        name_st = ts.STATIONS[station]["name"] if station in ts.STATIONS else ""
        tag = f"{name_st}-{'ID' if kind == 'id' else 'VOICE'}" if name_st else "VOICE"
        fname = f"{started:%Y%m%d_%H%M%SZ}_{freq or 'unk'}kHz_{tag}.flac"
        path = RECORDINGS / fname
        sf.write(str(path), clip.astype(np.float32), SR16, format="FLAC", subtype="PCM_16")
        what = {"id": "station ID", "manual": "voice capture"}.get(kind, kind)
        info = {"path": str(path), "file": fname, "started": started.isoformat(), "duration_s": round((b - a) / SR16, 2),
                "source": "processed", "freq_khz": freq, "station": name_st,
                "notes": f"auto {what}" + (f" ({name_st}, {started:%H:%M} UTC)" if name_st else f" ({started:%H:%M} UTC)"),
                "kind": kind, "time_station": station}
        prompt = ts.STATIONS[station]["id_text"] if station in ts.STATIONS else None
        self.last = {"file": fname, "kind": kind, "station": name_st, "utc": f"{started:%H:%M:%S}", "status": "saved",
                     "text": None, "ts": time.time()}
        self.history.appendleft(self.last)
        self.engine.smart.event(f"VOICE CAPTURE: {what} saved ({info['duration_s']:.0f} s) → Recordings; transcribing")
        if self.on_capture is not None:
            threading.Thread(target=self._run_cb, args=(info, prompt, self.last), daemon=True).start()
        return info

    def _run_cb(self, info: dict, prompt: str | None, rec: dict) -> None:
        try:
            self.on_capture(info, prompt)
        except Exception as e:  # noqa: BLE001
            rec["status"] = f"error: {e}"[:120]

    def heard(self, rec_file: str, text: str) -> str | None:
        """Transcript back from the app: show it, and confirm the station if it names one."""
        from . import timestation as ts
        k = ts.matches_id(text)
        for r in self.history:
            if r["file"] == rec_file:
                r["text"] = (text or "")[:200]
                r["status"] = "transcribed"
                r["matched"] = ts.STATIONS[k]["name"] if k else None
        if k:
            lk = self.engine.hunter.timelock
            if k in lk.score:
                lk.confirm(k)
            self.engine.smart.event(f"ID HEARD: {ts.STATIONS[k]['name']} ({ts.STATIONS[k]['place']}) named in the "
                                    f"announcement: “{(text or '')[:80]}”")
        return k
