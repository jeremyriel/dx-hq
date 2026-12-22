"""STATION MEMORY: each frequency you listen to remembers the filter rack that worked there, and when you type that
frequency again the rack starts from it; the hunt, SELF-TUNE and AUTO then keep optimising from that point.

What is remembered (priority): the sound you approved with ▲ BETTER on that visit; otherwise the rack at the visit's
best moment (heard quality, or the tick lock on time stations, measured only once a rack has been left unchanged
for 10 s so a rack never gets credit for the one before it); otherwise the last rack. A visit shorter than 30 s, or
spent in RAW, isn't saved. Saved every minute while you stay and again when you leave.

The restore is a journalled change ("MEMORY: ..."), so ▼ WORSE undoes it, and also forgets that frequency's memory.
It waits ~3 s after the retune so the guide has first cleared the old station's hint and (on a time frequency)
switched TIME STATION on; the TIME FILTER block itself stays the guide's. HOLD blocks it like any automatic change.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

MIN_DWELL = 30.0        # s on a frequency before the visit is worth remembering
SETTLE = 10.0           # a rack must be unchanged this long before its quality counts
SAVE_EVERY = 60.0
APPLY_DELAY = 3.0       # let the guide finish the frequency change first
SKIP_BLOCKS = ("timef",)
MAX_ENTRIES = 400
MATCH_KHZ = 0.5         # typed frequency within this of a remembered one counts as the same station


def fkey(f) -> str:
    return f"{float(f):.1f}"


class StationMemory:
    def __init__(self, hunter, path: Path | None = None) -> None:
        self.h = hunter
        self.path = path
        self.enabled = True
        self.lock = threading.Lock()
        self.db: dict[str, dict] = {}
        self.visit: dict | None = None
        self.pending: tuple[float, float] | None = None
        self.last: dict | None = None       # the last restore, for the UI
        self._load()

    # ------------------------------------------------------------------ storage
    def _load(self) -> None:
        if self.path and self.path.exists():
            try:
                self.db = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - a damaged file only costs the memory, never the audio
                self.db = {}

    def _save(self) -> None:
        if not self.path:
            return
        if len(self.db) > MAX_ENTRIES:
            for k in sorted(self.db, key=lambda k: self.db[k].get("ts", 0))[: len(self.db) - MAX_ENTRIES]:
                del self.db[k]
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.db, indent=1, default=str), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:  # noqa: BLE001
            pass

    def lookup(self, f) -> dict | None:
        if not f:
            return None
        with self.lock:
            e = self.db.get(fkey(f))
            if e:
                return e
            near = min(((abs(float(k) - float(f)), v) for k, v in self.db.items()), default=None, key=lambda t: t[0])
            return near[1] if near and near[0] <= MATCH_KHZ else None

    def forget(self, f) -> bool:
        with self.lock:
            k = next((k for k in self.db if abs(float(k) - float(f)) <= MATCH_KHZ), None) if f else None
            if k is None:
                return False
            del self.db[k]
            self._save()
        if self.visit:
            self.visit.update(best=None, best_q=None, cur=None, good_ts0=time.time())   # don't re-save what you rejected
        return True

    # ------------------------------------------------------------------ visit lifecycle (hunter thread)
    def arrive(self, f, now: float) -> None:
        self.visit = {"f": f, "t0": now, "best": None, "best_q": None, "sig": None, "sig_t": now, "q": None,
                      "cur": None, "saved_t": now, "good_ts0": time.time(), "counted": False}
        self.pending = (f, now + APPLY_DELAY) if self.enabled and f and self.lookup(f) else None
        self.last = None

    def tick(self, f, now: float, q: float | None) -> None:
        v = self.visit
        if v is None or v["f"] != f:
            return
        eng = self.h.engine
        g = getattr(eng, "guide", None)
        if self.pending and now >= self.pending[1]:
            settled = g is None or not g.hinted or g.hint_freq in (None, f)
            if settled or now > self.pending[1] + 10:
                self.pending = None
                self._restore(f)
        m = eng.analyzer.metrics or {}
        if eng.chain.raw_mode or m.get("dropout"):
            return
        from .guide import rack_state
        rack = rack_state(eng.chain)
        sig = json.dumps(rack, sort_keys=True, default=str)
        v["cur"] = rack
        if sig != v["sig"]:
            v["sig"], v["sig_t"], v["q"] = sig, now, None
        elif q is not None:
            v["q"] = q if v["q"] is None else 0.7 * v["q"] + 0.3 * q
            if now - v["sig_t"] >= SETTLE and (v["best_q"] is None or v["q"] > v["best_q"]):
                v["best_q"], v["best"] = v["q"], rack
        if self.enabled and now - v["saved_t"] >= SAVE_EVERY:
            self.leave(now)

    def leave(self, now: float) -> None:
        """Save the visit (called every minute while you stay, and on the way out)."""
        v = self.visit
        if not v or not self.enabled or not v["f"] or now - v["t0"] < MIN_DWELL:
            return
        v["saved_t"] = now
        g = getattr(self.h.engine, "guide", None)
        good = g.good if g is not None and g.good and g.good["ts"] >= v["good_ts0"] else None
        if good:
            rack, src, q = good["state"], "your BETTER", v["best_q"] if v["best_q"] is not None else v["q"]
        elif v["best"]:
            rack, src, q = v["best"], "best moment of the visit", v["best_q"]
        elif v["cur"]:
            rack, src, q = v["cur"], "last settings", v["q"]
        else:
            return
        k = fkey(v["f"])
        with self.lock:
            prev = self.db.get(k) or {}
            if not v["counted"]:
                v["base_min"] = float(prev.get("minutes", 0))
            self.db[k] = {"freq_khz": float(v["f"]), "rack": rack, "source": src,
                          "q": None if q is None else round(float(q), 1),
                          "mode": g.mode if g is not None and g.hinted else prev.get("mode"),
                          "ts": time.time(), "utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%MZ"),
                          "visits": int(prev.get("visits", 0)) + (0 if v["counted"] else 1),
                          "minutes": round(v["base_min"] + (now - v["t0"]) / 60.0, 1)}
            v["counted"] = True
            self._save()

    # ------------------------------------------------------------------ restore
    def _restore(self, f) -> None:
        eng = self.h.engine
        g = getattr(eng, "guide", None)
        e = self.lookup(f)
        if not e or not self.enabled:
            return
        if g is not None and getattr(g, "paused", False):
            eng.smart.event(f"MEMORY: settings remembered for {f:g} kHz, not applied (HOLD is on)")
            return
        from .guide import rack_state
        ch = eng.chain
        cur = rack_state(ch)
        recipe: dict = {}
        for k, st in (e.get("rack") or {}).items():
            if k in SKIP_BLOCKS or k not in ch.blocks or k not in cur:
                continue
            if k == "neural" and not ch.neural.ready:
                continue
            c = cur[k]
            params = {p: val for p, val in (st.get("params") or {}).items()
                      if val is not None and not isinstance(val, (list, dict)) and c["params"].get(p) != val}
            if c["enabled"] != bool(st.get("enabled")) or params:
                recipe[k] = {"enabled": bool(st.get("enabled")), **({"params": params} if params else {})}
        when = e.get("utc", "?")
        q = f", quality {e['q']:g}" if isinstance(e.get("q"), (int, float)) else ""
        self.last = {"freq_khz": f, "utc": when, "source": e.get("source"), "q": e.get("q"),
                     "changes": len(recipe), "ts": time.time()}
        if not recipe:
            eng.smart.event(f"MEMORY: {f:g} kHz is already on the settings remembered from {when}")
            return
        eng.smart.event(f"MEMORY: {f:g} kHz starts from the rack remembered on {when} ({e.get('source')}{q}); "
                        "the hunt and SELF-TUNE keep optimising from here · ▼ WORSE undoes it and forgets it")
        self.h._apply({"name": f"remembered {when}", "recipe": recipe}, note=e.get("source") or "", source="MEMORY")

    def state(self) -> dict | None:
        if not self.enabled:
            return None
        v = self.visit
        e = self.lookup(v["f"]) if v and v["f"] else None
        last = self.last if self.last and time.time() - self.last["ts"] < 900 else None
        return {"restored": last, "pending": bool(self.pending),
                "known": {"utc": e.get("utc"), "source": e.get("source"), "visits": e.get("visits")} if e else None,
                "stations": len(self.db)}
