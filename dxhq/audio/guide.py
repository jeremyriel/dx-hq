"""YOU GUIDE: the operator steers SMART EAR.

1. I HEAR SPEECH / I HEAR MUSIC (hint, 5 min, renewable; cleared on frequency change)
   The speech detector often reads ~0 on weak, hissy speech that a human still recognises as talking. When you
   vouch for speech:
   - noise reduction stops treating the whole signal as "gaps" (it would otherwise learn the voice as noise and
     remove it) and falls back to slow minimum-statistics noise tracking;
   - the leveler keeps riding (it holds its gain in "gaps");
   - the rack is focused on the voice band (high-pass 250 Hz, band-pass 300–3000 Hz, voice EQ on, NR moderate),
     with AUTO paused on those modules so it doesn't undo the focus;
   - the SIGNAL HUNT runs its voice-isolation experiments even when the presence test or the schedule say
     nothing is there, skips the music recipes, and scores them on syllabic speech modulation (not just the
     speech detector, which is exactly what can't hear it);
   - the moment is stored as a labelled sample for the learning model.

   I HEAR MUSIC works the same way for music: the full program band (80-5000 Hz), gentle noise reduction
   that won't learn sustained notes as noise, voice EQ / neural speech denoiser / LMS line enhancer off, crash
   repair and the whistle notch made less eager (drum hits and held notes are content), a slower leveler
   release (no pumping), SELF-TUNE scoring the whole band without narrowing it, and music-only hunt recipes.
   ⏱ TIME STATION is the third program type (WWV / WWVH / CHU / BPM / RWM: seconds ticks, steady 440 / 500 /
   600 Hz tones, a voice announcement every minute). It switches itself on when you tune a standard time
   frequency (2.5 / 3.33 / 5 / 7.85 / 10 / 14.67 / 15 / 20 / 25 MHz) and lasts until you change frequency:
   - the station's tones are protected: hum, tone-clean and whistle notches never land on 440 / 500 / 600 / 1000 /
     1200 Hz (600 Hz is also the 10th harmonic of 60 Hz hum, so the hum filter would otherwise remove it);
   - noise reduction stays gentle (steady tones are exactly what NR learns as "noise"), the speech denoiser and
     voice EQ are off;
   - the hunt finds ticks / tones far below the noise (1 s folding, 2 Hz tone lines) and scores tick / tone
     recipes on them, so it can optimise a station the speech detector can't hear at all;
   - VOICE WINDOW: from second 44 to 59 of every UTC minute (WWVH speaks at :45, WWV at :52.5, CHU in the last
     seconds) a narrow tick / tone band-pass is opened to 300-2800 Hz so the announcement is intelligible, then
     put back.
   The three hints are exclusive: pressing one ends the other.

   ✦ TRY NEW: puts a recipe you haven't heard yet on the live rack (then random variations once every recipe
   has been heard). BETTER keeps it and refines around it, WORSE undoes it and bans it.

2. BETTER / WORSE
   Every automatic change to the live rack (SELF-TUNE, SIGNAL HUNT, AUTO modules, the speech focus) is
   journalled with the rack state before it. WORSE undoes the most recent automatic change (press again to go
   further back), locks the parameters it touched against SELF-TUNE for 10 minutes, bans that hunt recipe on
   this frequency, records a negative sample, and immediately has SELF-TUNE / the hunt try something else.

3. HOLD (toggle): freeze the rack where it is. SELF-TUNE, hunt experiments and AUTO modules make no changes
   until you release it (they keep measuring, so suggestions still show).
   BETTER records a positive sample for the latest change and bookmarks the current rack as "good".
   Experiments themselves are silent (they run on copies); only applied changes are audible, so those are
   what the buttons judge. Your own clicks in the rack are never undone by WORSE.
"""
from __future__ import annotations

import copy
import threading
import time
from collections import deque

# only the settings that experiments / AUTO actually move (self-tracking ones like input gain or hum f0 are excluded)
WATCH = {"highpass": ("cutoff",), "bandpass": ("low", "high"), "nr": ("strength", "max_atten_db", "comb_db"),
         "neural": ("mix",), "lms": ("mu", "mix"), "agc": ("release_ms", "gap_db"), "fadeeq": ("depth_db",),
         "blanker": ("threshold",), "eq": ("presence_db", "treble_db"), "comp": ("threshold_db", "ratio")}
NOT_FLAGS = ("input", "limiter")          # always-on / self-levelling blocks: their on/off isn't a "change"

SPEECH_FOCUS = {"highpass": {"enabled": True, "params": {"cutoff": 250.0}},
                "bandpass": {"enabled": True, "params": {"low": 300.0, "high": 3000.0}},
                "nr": {"enabled": True, "params": {"strength": 1.3, "max_atten_db": 16.0}},
                "eq": {"enabled": True},
                "hum": {"enabled": True}}
# Music on AM is a wider, steadier program than a voice: keep the bass and the top end, treat sustained notes
# and drum hits as content (not hiss, whistles or clicks), and switch off the voice-only processing.
MUSIC_FOCUS = {"highpass": {"enabled": True, "params": {"cutoff": 80.0}},
               "bandpass": {"enabled": True, "params": {"low": 80.0, "high": 5000.0}},
               "nr": {"enabled": True, "params": {"strength": 0.8, "max_atten_db": 10.0}},
               "blanker": {"enabled": True, "params": {"threshold": 11.0}},
               "agc": {"enabled": True, "params": {"release_ms": 1500.0}},
               "eq": {"enabled": False},
               "lms": {"enabled": False},
               "neural": {"enabled": False},
               "hum": {"enabled": True}}
TIME_FOCUS = {"highpass": {"enabled": True, "params": {"cutoff": 200.0}},
              "bandpass": {"enabled": True, "params": {"low": 300.0, "high": 2600.0}},
              "nr": {"enabled": True, "params": {"strength": 0.7, "max_atten_db": 8.0}},
              "blanker": {"enabled": True, "params": {"threshold": 10.0}},
              "agc": {"enabled": True, "params": {"release_ms": 1500.0}},
              "eq": {"enabled": False},
              "neural": {"enabled": False},
              "hum": {"enabled": True},
              "tones": {"enabled": True}}
# FAINT SIGNAL: type unknown, so no band is assumed: crash repair on, NR moderate; the hunt finds the bands
FAINT_FOCUS = {"blanker": {"enabled": True},
               "nr": {"enabled": True, "params": {"strength": 1.0, "max_atten_db": 12.0}},
               "neural": {"enabled": False}}
FOCUS = {"speech": SPEECH_FOCUS, "music": MUSIC_FOCUS, "time": TIME_FOCUS, "faint": FAINT_FOCUS}
FAINT_SECONDS = 600.0
VOICE_WINDOW = (44, 60)          # fallback without a lock: UTC seconds with the WWV / WWVH voice announcements
TIME_MODES = ("strict", "emphasis", "focus")   # TIME FILTER: tones + ticks only / the rest −20 dB / filter off
TIME_FILTER_NR = {"strength": 0.4, "max_atten_db": 6.0}   # the TIME FILTER does the cleaning: NR only polishes
SPEECH_HOLD_S = 1.5              # the voice window stays open while the speech detector still hears talking
VOICE_BAND = (300.0, 2800.0)
HINT_SECONDS = 300.0
LOCK_SECONDS = 600.0
PAUSE_SECONDS = 120.0


def rack_state(chain) -> dict:
    st = {}
    for k, b in chain.blocks.items():
        if k in NOT_FLAGS:
            continue
        st[k] = {"enabled": bool(b.enabled), "auto": bool(getattr(b, "auto", False)),
                 "params": {p: copy.deepcopy(b.params.get(p)) for p in WATCH.get(k, ()) if p in b.params}}
    return st


def diff(a: dict, b: dict) -> list[str]:
    out = []
    for k in b:
        if k not in a:
            continue
        if a[k]["enabled"] != b[k]["enabled"]:
            out.append(f"{k} {'ON' if b[k]['enabled'] else 'OFF'}")
        for p, v in b[k]["params"].items():
            v0 = a[k]["params"].get(p)
            if isinstance(v, (int, float)) and isinstance(v0, (int, float)):
                if abs(v - v0) > 1e-6 * max(1.0, abs(v0)):
                    out.append(f"{k}.{p} {v0:g}→{v:g}")
            elif v != v0:
                out.append(f"{k}.{p} changed")
    return out


class Guide:
    def __init__(self, engine) -> None:
        self.engine = engine
        self.hint_until = 0.0
        self.mode: str | None = None         # "speech" | "music" | "time": what the program is
        self.time_auto = False               # TIME STATION came on by itself (tuned to a time frequency)
        self.time_declined: float | None = None   # you switched TIME STATION off on this frequency: don't re-engage
        self.voice_auto = True               # open the band for the announcement every minute
        self.voice_saved: dict | None = None # band-pass before the voice window opened it
        self.voice_on = False                # voice window open (schedule, or speech still running)
        self.voice_t_open = 0.0
        self.voice_kind = ""
        self.speech_t = -1e9                 # last block the speech detector said "speech" (> 0.5)
        self.capture_next = False            # 🎙 CAPTURE pressed: save the next / current announcement
        from ..config import config as _cfg
        self.time_mode = _cfg.get("smart", "time_mode", "strict") if _cfg.get("smart", "time_mode", "strict") in TIME_MODES else "strict"
        self.capture_ids = bool(_cfg.get("smart", "time_capture_ids", True))
        self.hint_freq = None
        self.hint_count = 0
        self.held: dict = {}                 # block -> auto flag before the speech focus
        self.journal: deque = deque(maxlen=40)   # automatic changes: {ts, source, changes, before, after}
        self.undone: deque = deque(maxlen=20)
        self.locks: dict[str, float] = {}    # (legacy, unused: feedback no longer freezes settings)
        self.directions: dict[str, tuple[int, float]] = {}   # "nr.strength" -> (+1/-1 you liked, until)
        self.avoid: dict[tuple[str, int], float] = {}         # ("nr.strength", +1) -> avoid until
        self.banned_recipes: set[str] = set()
        self.pause_until = 0.0               # (legacy; WORSE no longer pauses)
        self.hold = False                    # HOLD: no automatic changes at all
        self.good: dict | None = None        # {"state", "ts"}: the sound you last approved with BETTER
        self.feedback: deque = deque(maxlen=20)
        self._last = None
        self._source = "AUTO"                # who made the next change (set by tuner / hunter / guide)
        self._source_t = 0.0
        self._lock = threading.Lock()
        self.auto_holds: dict[str, tuple[bool, float]] = {}   # block -> (auto before, held until): AUTO must not redo an undone change

    # ------------------------------------------------------------------ change journal
    def tag(self, source: str) -> None:
        """Called right before a component changes the live rack, so the journal can say who did it."""
        self.check()
        self._source, self._source_t = source, time.monotonic()

    def manual(self) -> None:
        """The operator changed the rack by hand: re-baseline without journalling (WORSE never undoes you)."""
        self._last = rack_state(self.engine.chain)

    def check(self) -> None:
        with self._lock:
            cur = rack_state(self.engine.chain)
            if self._last is None:
                self._last = cur
                return
            ch = diff(self._last, cur)
            if ch:
                src = self._source if time.monotonic() - self._source_t < 5 else "AUTO module"
                top = self.journal[0] if self.journal else None
                if src == "AUTO module" and top and top["source"] == src and time.time() - top["ts"] < 30:
                    # AUTO nudges in quick succession are one change (and a flap back and forth is none)
                    self.journal.popleft()
                    merged = diff(top["before"], cur)
                    if merged:
                        self.journal.appendleft({"ts": time.time(), "source": src, "changes": merged,
                                                 "before": top["before"], "after": cur})
                else:
                    self.journal.appendleft({"ts": time.time(), "source": src, "changes": ch, "before": self._last, "after": cur})
                self._source = "AUTO"
            self._last = cur

    # ------------------------------------------------------------------ program hint: speech or music
    @property
    def hinted(self) -> bool:
        return time.monotonic() < self.hint_until

    @property
    def speech(self) -> bool:
        return self.hinted and self.mode == "speech"

    @property
    def music(self) -> bool:
        return self.hinted and self.mode == "music"

    @property
    def time_station(self) -> bool:
        return self.hinted and self.mode == "time"

    def set_time(self, on: bool, freq=None, auto: bool = False) -> dict:
        if not on and self.mode == "time":
            self.time_declined = freq
        if on:
            self.time_declined = None
        st = self.set_hint("time", on, freq)
        if on:
            self.time_auto = auto
        return st

    def set_speech(self, on: bool, freq=None) -> dict:
        return self.set_hint("speech", on, freq)

    def set_music(self, on: bool, freq=None) -> dict:
        return self.set_hint("music", on, freq)

    def set_faint(self, on: bool, freq=None) -> dict:
        return self.set_hint("faint", on, freq)

    @property
    def faint(self) -> bool:
        return self.hinted and self.mode == "faint"

    def set_hint(self, mode: str, on: bool, freq=None) -> dict:
        eng = self.engine
        if not on:
            if self.mode == mode:
                self.clear_hint("you cleared it")
            return self.state()
        if self.hinted and self.mode != mode:
            self.clear_hint(f"you switched to {mode}")      # the other focus comes off first
        fresh = not self.hinted
        self.mode = mode
        self.time_auto = False
        self.hint_until = float("inf") if mode == "time" else time.monotonic() + (FAINT_SECONDS if mode == "faint" else HINT_SECONDS)
        self.hint_freq = freq
        self.hint_count += 1
        eng.smart.program_hint = mode
        if fresh:
            self.tag(f"YOU: {mode} focus")
            ch = eng.chain
            if mode == "time":
                from .hunter import TIME_TONES
                ch.set_protect(TIME_TONES)
            for k, cfg in FOCUS[mode].items():
                b = ch.blocks.get(k)
                if b is None:
                    continue
                if k not in self.held:
                    self.held[k] = eng.hunter.held.get(k, b.auto)    # the hunt may already hold it
                b.auto = False
                b.enabled = bool(cfg.get("enabled", True))
                if "params" in cfg:
                    b.set_params(**cfg["params"])
            if mode == "time":
                self._apply_time_mode()
            self.check()
            h = eng.hunter
            h.interval, h.next_run, h.recipe_i, h.best = h.BASE_INTERVAL, 0.0, 0, None
            if mode == "time":
                eng.smart.event("TIME STATION: ticks, tones and a voice every minute. Tones at 440 / 500 / 600 / 1000 / "
                                "1200 Hz are protected from the hum / tone / whistle notches, noise reduction is gentle, "
                                f"TIME FILTER {self.time_mode.upper()} once the seconds are locked (tones + ticks only), the "
                                "band opens for each voice announcement (and stays open while the voice runs), station "
                                "IDs are recorded and transcribed. Lasts until you change frequency.")
            elif mode == "faint":
                eng.smart.event("YOU: something faint is there (voice or music, unclear). The hunt listens longer (45 s), "
                                "finds which bands carry station-like rhythm, keeps those and pushes the noise down "
                                "elsewhere (lighter NR inside, stronger outside), scoring both as speech and as music. "
                                f"Lasts {FAINT_SECONDS / 60:.0f} min; ▲ / ▼ refine what it picks.")
            elif mode == "music":
                eng.smart.event("YOU: music heard. Opening the rack to the full program band (80–5000 Hz), gentle noise "
                                "reduction that won't learn sustained notes as noise, voice EQ / speech denoiser / line "
                                "enhancer off, whistle notches and crash repair less eager (held notes and drums are not "
                                f"faults). The hunt tries music recipes now. Lasts {HINT_SECONDS / 60:.0f} min; press again to extend.")
            else:
                eng.smart.event("YOU: speech heard. Focusing the rack on the voice band (AUTO paused on those modules), "
                                "noise reduction no longer learns the voice as noise, and the hunt starts voice-isolation "
                                f"experiments now. Lasts {HINT_SECONDS / 60:.0f} min; press again to extend.")
        self._learn(f"hint.{mode}", 1.0, 1.0)
        return self.state()

    def clear_hint(self, why: str) -> None:
        if not self.held and not self.hinted:
            self.engine.smart.program_hint = None
            return
        mode = self.mode or "program"
        self.hint_until = 0.0
        self.engine.smart.program_hint = None
        ch = self.engine.chain
        self._voice_end(force=True)
        tf = ch.blocks.get("timef")
        if tf is not None and tf.enabled:
            tf.enabled = False
        if ch.protect:
            ch.set_protect([])
        hh = self.engine.hunter.held
        for k, auto in self.held.items():
            b = ch.blocks.get(k)
            if b is not None and k not in hh:          # a hunt recipe still holds it: the hunt restores it later
                b.auto = auto
        self.held = {}
        self.manual()
        self.time_auto = False
        self.engine.smart.event(f"{'TIME STATION' if mode == 'time' else 'YOU: ' + mode} hint ended ({why}); modules back to AUTO")

    clear_speech = clear_hint          # older name

    def tick(self, freq) -> None:
        """Called ~1/s from the engine."""
        ended = not self.hinted or (self.hint_freq and freq and freq != self.hint_freq)
        if (self.held or self.engine.smart.program_hint) and ended:
            self.clear_hint("time up" if not self.hinted else "frequency changed")
        if self.time_declined is not None and freq != self.time_declined:
            self.time_declined = None
        from .hunter import is_time_freq
        if freq and is_time_freq(freq) and not self.hinted and self.time_declined is None:
            self.set_time(True, freq, auto=True)
        self._voice_tick(freq)
        mono = time.monotonic()
        for k, (auto, until) in list(self.auto_holds.items()):
            if mono > until:
                b = self.engine.chain.blocks.get(k)
                if b is not None and k not in self.held and k not in self.engine.hunter.held and not b.auto:
                    b.auto = auto
                del self.auto_holds[k]
        self.check()

    # ------------------------------------------------------------------ time stations: filter mode
    def _apply_time_mode(self) -> None:
        ch = self.engine.chain
        tf = ch.blocks.get("timef")
        if tf is None:
            return
        if "timef" not in self.held:
            self.held["timef"] = tf.auto
        tf.auto = False
        nr = ch.blocks["nr"]
        if self.time_mode == "focus":
            tf.enabled = False
            nr.set_params(**TIME_FOCUS["nr"]["params"])
        else:
            tf.enabled = True
            tf.params["mode"] = self.time_mode
            nr.set_params(**TIME_FILTER_NR)

    def set_time_mode(self, mode: str) -> dict:
        """STRICT: only the station's tones + ticks · EMPHASIS: those, plus the rest 20 dB down · FOCUS: no TIME FILTER
        (the gentle time-focus rack only)."""
        if mode not in TIME_MODES:
            raise ValueError(f"time mode must be one of {TIME_MODES}")
        self.time_mode = mode
        try:
            from ..config import config
            config.update({"smart": {"time_mode": mode}})
        except Exception:  # noqa: BLE001
            pass
        if self.time_station:
            self.check()
            self._apply_time_mode()
            self.manual()            # your choice, not an experiment: WORSE never undoes it
        self.engine.smart.event({"strict": "TIME FILTER STRICT: only the station's tones and ticks pass (voice windows "
                                           "still open for the announcements)",
                                 "emphasis": "TIME FILTER EMPHASIS: tones and ticks lifted, everything else 20 dB down",
                                 "focus": "TIME FILTER off: the gentle time-station focus only"}[mode])
        return self.state()

    # ------------------------------------------------------------------ time stations: voice window + capture
    def _voice_due(self, freq, now: float) -> tuple[str, str | None]:
        """('voice' | 'id' | '', station) for this moment: the locked station's schedule, else (no lock yet) any time
        station on this frequency by the PC clock."""
        from .timestation import segment, stations_on
        lk = self.engine.hunter.timelock
        if lk.station and (lk.locked or time.monotonic() - lk.t_locked < 30):
            k = segment(lk.station, lk.station_time(now))["kind"]
            return (k if k in ("voice", "id") else ""), lk.station
        for st in stations_on(freq) or ["wwv"]:
            k = segment(st, now)["kind"]
            if k in ("voice", "id"):
                return k, st
        return "", None

    def _voice_tick(self, freq) -> None:
        if not (self.time_station and self.voice_auto) or self.hold:
            if self.voice_on or self.voice_saved:
                self._voice_end(force=True)
            return
        now, mono = time.time(), time.monotonic()
        kind, station = self._voice_due(freq, now)
        talking = mono - self.speech_t < SPEECH_HOLD_S
        # announcements open on schedule; an ID minute opens when the voice starts; any window stays open while
        # the voice is still running (the schedule's seconds are approximate)
        on = kind == "voice" or (kind == "id" and talking) or (self.voice_on and talking)
        if on and not self.voice_on:
            self.voice_on, self.voice_t_open, self.voice_kind = True, now, kind or "voice"
            self.voice_station = station
            tf = self.engine.chain.blocks.get("timef")
            if tf is not None:
                tf.params["voice_hold"] = True
            self._voice_open()
        elif on:
            self._voice_open()          # idempotent: re-widens if a recipe narrowed the band mid-announcement
        elif self.voice_on:
            self._voice_end(freq=freq)

    def _voice_end(self, force: bool = False, freq=None) -> None:
        was, t_open, kind = self.voice_on, self.voice_t_open, self.voice_kind
        self.voice_on = False
        tf = self.engine.chain.blocks.get("timef")
        if tf is not None:
            tf.params["voice_hold"] = False
        self._voice_close(force=force)
        if not was or force:
            return
        now = time.time()
        want = self.capture_next or (kind == "id" and self.capture_ids)
        if want and now - t_open >= 2.0:
            cap = getattr(self.engine, "voicecap", None)
            if cap is not None:
                cap.save(t_open - 1.0, now + 0.3, kind="manual" if self.capture_next else "id",
                         station=getattr(self, "voice_station", None), freq=freq)
            self.capture_next = False

    def capture_voice(self, freq=None) -> dict:
        """🎙 CAPTURE VOICE: on a time station, record the announcement now running (or the next one); on any other
        station, save the last 15 s right away. Saved to Recordings and transcribed."""
        cap = getattr(self.engine, "voicecap", None)
        if cap is None:
            return {**self.state(), "capture": "unavailable"}
        if self.time_station:
            self.capture_next = True
            msg = "recording the announcement now running" if self.voice_on else "will record the next announcement"
            self.engine.smart.event(f"YOU: CAPTURE VOICE: {msg}; it goes to Recordings with a transcript")
            return {**self.state(), "capture": "now" if self.voice_on else "next"}
        now = time.time()
        r = cap.save(now - 15.0, now, kind="manual", station=None, freq=freq)
        return {**self.state(), "capture": "saved" if r else "no audio yet"}

    def _voice_open(self) -> None:
        if self.voice_saved is not None:
            return
        bp = self.engine.chain.blocks.get("bandpass")
        if bp is None or not bp.enabled:
            return
        lo, hi = float(bp.params["low"]), float(bp.params["high"])
        if lo <= VOICE_BAND[0] + 50 and hi >= VOICE_BAND[1] - 400:
            return                                   # already wide enough for the voice
        self.check()
        self.voice_saved = {"low": lo, "high": hi}
        bp.set_params(low=min(lo, VOICE_BAND[0]), high=max(hi, VOICE_BAND[1]))
        self.manual()                                # a scheduled opening, not an experiment: WORSE never undoes it
        self.engine.smart.event(f"TIME STATION: voice window, band-pass {lo:.0f}-{hi:.0f} → "
                                f"{bp.params['low']:.0f}-{bp.params['high']:.0f} Hz for the announcement")

    def _voice_close(self, force: bool = False) -> None:
        if self.voice_saved is None:
            return
        bp = self.engine.chain.blocks.get("bandpass")
        saved, self.voice_saved = self.voice_saved, None
        if bp is None:
            return
        wide = (min(saved["low"], VOICE_BAND[0]), max(saved["high"], VOICE_BAND[1]))
        if abs(bp.params["low"] - wide[0]) < 1 and abs(bp.params["high"] - wide[1]) < 1:   # nobody changed it meanwhile
            self.check()
            bp.set_params(**saved)
            self.manual()
            if not force:
                self.engine.smart.event(f"TIME STATION: voice window closed, band-pass back to {saved['low']:.0f}-{saved['high']:.0f} Hz")

    def try_new(self) -> dict:
        """✦ TRY NEW: put a setting you haven't heard yet on the live rack."""
        eng = self.engine
        self.check()
        r = eng.hunter.try_new(reason="you")
        eng.tuner.kick()
        return {**self.state(), "tried": r["name"] if r else None}

    def stabilize(self) -> dict:
        """⚓ STABILIZE: 'the station is shifting, it wasn't your change.' The last change is not blamed (no undo, no
        ban, no negative learning); small re-tunes run now, scored for voice (tones + ticks on a time station, music
        with the music hint), compared against how it sounds now; the winner becomes the new reference."""
        eng = self.engine
        if self.hold:
            return {**self.state(), "stabilize": "hold", "message": "HOLD is on: release it first"}
        self.check()
        if self.journal:
            self.journal[0]["station_shift"] = True
        goal = {"time": "time", "music": "music", "faint": "faint"}.get(self.mode if self.hinted else None, "speech")
        r = eng.hunter.stabilize(goal)
        if r.get("started"):
            what = {"time": "TONES + TICKS", "music": "MUSIC", "faint": "THE FAINT SIGNAL"}.get(goal, "VOICE")
            eng.smart.event(f"YOU: STABILIZE. The station shifted, not the rack: nothing undone or blamed; small re-tunes "
                            f"for {what} now, then a new reference")
        return {**self.state(), "stabilize": goal if r.get("started") else None, "message": r.get("why")}

    def vad_for_chain(self, p):
        """What the NR / leveler see. With the hint, never 'pure gap': NR keeps to slow min-stats tracking."""
        if p is not None and p > 0.5:
            self.speech_t = time.monotonic()        # the voice window follows the voice (time stations)
        if p is None or not self.hinted:
            return p
        return max(p, 0.3)

    def program_for_chain(self, p):
        if p is None or not self.hinted:
            return p
        return max(p, 0.7)

    # ------------------------------------------------------------------ feedback
    @property
    def paused(self) -> bool:
        """Experiments must not change the rack: only while you HOLD it."""
        return self.hold

    def set_hold(self, on: bool) -> dict:
        self.check()
        self.hold = bool(on)
        self.engine.smart.frozen = self.hold
        self.engine.smart.event("YOU: HOLD. Rack frozen as it is; SELF-TUNE, hunt experiments and AUTO modules "
                                "won't change anything until you release it" if self.hold
                                else "YOU: HOLD released. SELF-TUNE, hunt and AUTO modules resume")
        if not self.hold:
            self._kick()
        return self.state()

    def _kick(self) -> None:
        """Have SELF-TUNE and the hunt try something new right away."""
        eng = self.engine
        h = eng.hunter
        h.interval, h.next_run = h.BASE_INTERVAL, 0.0
        if h.best is not None and h.best.get("name") in self.banned_recipes:
            h.best = None
        eng.tuner.kick()

    # ------------------------------------------------------------------ steering by direction
    # BETTER = "that move was the right direction": SELF-TUNE keeps stepping that way on those settings (and the
    # hunt keeps refining that recipe). WORSE = "go back to what was working and try another way": the rack returns
    # to the sound you last approved with BETTER (or, if none, to before the last change) and that direction is
    # avoided for a while, so the next experiment goes somewhere else. Nothing pauses.
    def prefer(self, param: str) -> int:
        d, until = self.directions.get(param, (0, 0.0))
        return d if time.monotonic() < until else 0

    def avoided(self, param: str, d: int) -> bool:
        return time.monotonic() < self.avoid.get((param, d), 0.0)

    def locked(self, param: str) -> bool:      # kept for callers: nothing is frozen by feedback any more
        return False

    @staticmethod
    def _moves(before: dict, after: dict) -> list[tuple[str, int, float, float]]:
        out = []
        for k, st in after.items():
            for prm, v in st["params"].items():
                v0 = before.get(k, {}).get("params", {}).get(prm)
                if isinstance(v, (int, float)) and isinstance(v0, (int, float)) and abs(v - v0) > 1e-9 * max(1.0, abs(v0)):
                    out.append((f"{k}.{prm}", 1 if v > v0 else -1, float(v0), float(v)))
        return out

    def worse(self) -> dict:
        eng = self.engine
        self.check()
        now, mono = time.time(), time.monotonic()
        cur = rack_state(eng.chain)
        undone_entries = []
        g = self.good
        if g and now - g["ts"] < 900 and diff(cur, g["state"]):
            # back to the sound you last said was better
            target, source = g["state"], "back to your last BETTER"
            moves = self._moves(g["state"], cur)
            changes = diff(cur, g["state"])
            undone_entries = [j for j in self.journal if j["ts"] > g["ts"]]
            for j in undone_entries:
                self.journal.remove(j)
        else:
            e = next((j for j in self.journal if now - j["ts"] < 600), None)
            if e is None:
                self.feedback.appendleft({"ts": now, "verdict": "worse", "undid": None})
                self._learn("feedback.worse_no_change", 0.0, -1.0)
                self._kick()
                from .hunter import knob_tries
                eng.smart.event("YOU: worse. No automatic change in the last 10 min to undo (probably the band itself: "
                                f"fading or noise). Trying new settings now; on the radio, also try {knob_tries()[0]}.")
                return {"undone": None, "message": "nothing recent to undo; trying new settings now", **self.state()}
            self.journal.remove(e)
            undone_entries = [e]
            target, source = e["before"], e["source"]
            moves = self._moves(e["before"], e["after"])
            changes = [c for c in e["changes"]]
        self._restore(target, cur)
        ch = eng.chain
        if any(j["source"].startswith(("YOU: speech focus", "YOU: music focus", "YOU: time focus")) for j in undone_entries) and self.held:
            hh = eng.hunter.held             # the focus preset didn't help: drop it, keep protecting the program
            for k, auto in self.held.items():
                b = ch.blocks.get(k)
                if b is not None and k not in hh:
                    b.auto = auto
            self.held = {}
        for j in undone_entries:
            if j["source"] == "AUTO module":   # stop AUTO simply re-doing what you rejected
                for c in j["changes"]:
                    k = c.split(".")[0].split(" ")[0]
                    b = ch.blocks.get(k)
                    if b is not None and k not in self.auto_holds and k not in self.held and k not in eng.hunter.held:
                        self.auto_holds[k] = (b.auto, mono + LOCK_SECONDS)
                        b.auto = False
            if j["source"].startswith("MEMORY"):     # the remembered rack doesn't suit today: forget it
                if eng.hunter.memory.forget(eng.hunter.freq):
                    eng.smart.event(f"MEMORY: forgot the settings remembered for {eng.hunter.freq:g} kHz "
                                    "(this visit's good settings will be remembered instead)")
                eng.hunter.release_hold("you said the remembered settings were worse")
            if j["source"].startswith("HUNT"):
                self.banned_recipes.add(j["source"].split(":", 1)[-1].strip())
                eng.hunter.best = None
                eng.hunter.keep_until = 0.0
                eng.hunter.last_explore = 0.0          # static: the next EXPLORE comes right away
                eng.hunter.release_hold("you said it got worse")
        for prm, d, _, v in moves:            # that way is wrong for now: try the other way / another setting
            self.avoid[(prm, d)] = mono + LOCK_SECONDS
            if self.prefer(prm) == d:
                self.directions.pop(prm, None)
            self._learn(prm, v, -2.0)
        self.undone.extend(undone_entries)
        self.feedback.appendleft({"ts": now, "verdict": "worse", "undid": changes, "source": source})
        arrows = ", ".join(f"{p} {'↑' if d > 0 else '↓'}" for p, d, _, _ in moves)
        msg = f"{source}: {', '.join(changes[:6])}"
        if not self.hold:
            self._kick()
        eng.smart.event(f"YOU: worse → {msg}." + (f" Avoiding {arrows} for now;" if arrows else "")
                        + " trying a different direction next.")
        return {**self.state(), "undone": changes, "source": source, "message": msg, "avoiding_text": arrows}

    def better(self) -> dict:
        eng = self.engine
        self.check()
        now, mono = time.time(), time.monotonic()
        prev_good = self.good
        e = next((j for j in self.journal if now - j["ts"] < 600 and (not prev_good or j["ts"] > prev_good["ts"])), None)
        self.good = {"state": rack_state(eng.chain), "ts": now}
        moves = []
        if e:
            moves = self._moves(e["before"], e["after"])
            for prm, d, _, v in moves:         # keep going that way
                self.directions[prm] = (d, mono + LOCK_SECONDS)
                self.avoid.pop((prm, d), None)
                if prm not in eng.tuner.focus:
                    eng.tuner.focus.append(prm)
                self._learn(prm, v, 2.0)
            if e["source"].startswith("HUNT"):
                h = eng.hunter
                h.next_run = 0.0               # refine around that recipe next
                h.keep_until = mono + h.KEEP_SECONDS     # and stop exploring away from it for a while
                if h.current:
                    h.best = {"vad": 0.0, "mod": 0.0, "flat": 1.0, "tick": None, "tone": None,
                              **(h.best if h.best and h.best.get("name") == h.current["name"] else {}),
                              **h.current, "score": max((h.best or {}).get("score", 0.0), 1.0)}
                    h.recipe_i = 10 ** 6       # skip the first sweep: refine this one
        else:
            self._learn("feedback.better_no_change", 0.0, 1.0)
        try:
            eng.hunter.set_anchor("your BETTER")
        except Exception:  # noqa: BLE001
            pass
        if not self.hold:
            self._kick()
        arrows = ", ".join(f"{p} {'↑' if d > 0 else '↓'}" for p, d, _, _ in moves)
        self.feedback.appendleft({"ts": now, "verdict": "better", "credited": e["changes"] if e else None, "pushing": arrows})
        eng.smart.event("YOU: better" + (f" → {e['source']}: {', '.join(e['changes'][:4])}. Kept as your reference sound"
                                         + (f"; pushing further: {arrows}" if arrows else "; refining around it")
                                         if e else ": current sound saved as your reference; experiments keep looking"))
        return {**self.state(), "credited": e["changes"] if e else None, "pushing_text": arrows}

    def _restore(self, before: dict, after: dict) -> None:
        ch = self.engine.chain
        for k, st in before.items():
            b = ch.blocks.get(k)
            if b is None or k not in after:
                continue
            if after[k]["enabled"] != st["enabled"]:
                b.enabled = st["enabled"]
            changed = {p: v for p, v in st["params"].items() if after[k]["params"].get(p) != v}
            if changed:
                b.set_params(**changed)
        self.manual()

    # ------------------------------------------------------------------ learning
    def _learn(self, param: str, value: float, delta: float) -> None:
        try:
            from ..advisor.learn import learner
            eng = self.engine
            ctx = learner.context(eng.hunter.radio_fn() or {}, eng.analyzer.metrics or {})
            learner.record("operator", param, value, delta, ctx)
        except Exception:  # noqa: BLE001
            pass

    def _learn_changes(self, e: dict, delta: float) -> None:
        for k, st in e["after"].items():
            for p, v in st["params"].items():
                if isinstance(v, (int, float)) and e["before"].get(k, {}).get("params", {}).get(p) != v:
                    self._learn(f"{k}.{p}", float(v), delta)

    # ------------------------------------------------------------------ status
    def state(self) -> dict:
        now, mono = time.time(), time.monotonic()
        last = self.journal[0] if self.journal else None
        left = max(0, round(self.hint_until - mono)) if self.hinted and self.hint_until != float("inf") else 0
        return {"speech": self.speech, "music": self.music, "hint": self.mode if self.hinted else None,
                "time": self.time_station, "time_auto": self.time_auto and self.time_station,
                "voice_window": self.voice_on, "protect": self.engine.chain.protect,
                "time_mode": self.time_mode, "capture_pending": self.capture_next, "capture_ids": self.capture_ids,
                "timelock": self.engine.hunter.timelock.state if self.time_station else None,
                "last_capture": getattr(getattr(self.engine, "voicecap", None), "last", None),
                "speech_left_s": left if self.speech else 0, "music_left_s": left if self.music else 0,
                "faint": self.faint, "faint_left_s": left if self.faint else 0,
                "faint_bands": (self.engine.hunter.faint or {}) if self.faint else None,
                "stabilize": self.engine.hunter.stab_state(), "reacquire": self.engine.hunter.reacq_state(),
                "drift": self.engine.hunter.drift.state(),
                "hold": self.hold, "paused_s": 0,
                "pushing": {k: ("up" if d > 0 else "down") for k, (d, u) in self.directions.items() if u > mono},
                "avoiding": [f"{k} {'up' if d > 0 else 'down'}" for (k, d), u in self.avoid.items() if u > mono],
                "reference_age_s": round(now - self.good["ts"]) if self.good else None,
                "auto_held": {k: round(u - mono) for k, (_, u) in self.auto_holds.items()},
                "banned_recipes": sorted(self.banned_recipes),
                "last_change": {"source": last["source"], "changes": last["changes"], "ago_s": round(now - last["ts"])} if last else None,
                "journal": [{"source": j["source"], "changes": j["changes"], "ago_s": round(now - j["ts"]),
                             "station_shift": bool(j.get("station_shift"))} for j in list(self.journal)[:6]],
                "feedback": list(self.feedback)[:5]}
