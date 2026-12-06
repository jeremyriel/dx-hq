"""YOU GUIDE: the operator steers SMART EAR.

1. I HEAR SPEECH (hint, 5 min, renewable; cleared on frequency change)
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
WATCH = {"highpass": ("cutoff",), "bandpass": ("low", "high"), "nr": ("strength", "max_atten_db"),
         "neural": ("mix",), "lms": ("mu", "mix"), "agc": ("release_ms",), "fadeeq": ("depth_db",),
         "blanker": ("threshold",), "eq": ("presence_db", "treble_db"), "comp": ("threshold_db", "ratio")}
NOT_FLAGS = ("input", "limiter")          # always-on / self-levelling blocks: their on/off isn't a "change"

SPEECH_FOCUS = {"highpass": {"enabled": True, "params": {"cutoff": 250.0}},
                "bandpass": {"enabled": True, "params": {"low": 300.0, "high": 3000.0}},
                "nr": {"enabled": True, "params": {"strength": 1.3, "max_atten_db": 16.0}},
                "eq": {"enabled": True},
                "hum": {"enabled": True}}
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

    # ------------------------------------------------------------------ speech hint
    @property
    def speech(self) -> bool:
        return time.monotonic() < self.hint_until

    def set_speech(self, on: bool, freq=None) -> dict:
        eng = self.engine
        if on:
            fresh = not self.speech
            self.hint_until = time.monotonic() + HINT_SECONDS
            self.hint_freq = freq
            self.hint_count += 1
            if fresh:
                self.tag("YOU: speech focus")
                ch = eng.chain
                for k, cfg in SPEECH_FOCUS.items():
                    b = ch.blocks.get(k)
                    if b is None:
                        continue
                    if k not in self.held:
                        self.held[k] = eng.hunter.held.get(k, b.auto)    # the hunt may already hold it
                    b.auto = False
                    b.enabled = bool(cfg.get("enabled", True))
                    if "params" in cfg:
                        b.set_params(**cfg["params"])
                self.check()
                h = eng.hunter
                h.interval, h.next_run, h.recipe_i, h.best = h.BASE_INTERVAL, 0.0, 0, None
                eng.smart.event("YOU: speech heard. Focusing the rack on the voice band (AUTO paused on those modules), "
                                "noise reduction no longer learns the voice as noise, and the hunt starts voice-isolation "
                                f"experiments now. Lasts {HINT_SECONDS / 60:.0f} min; press again to extend.")
            self._learn("hint.speech", 1.0, 1.0)
        else:
            self.clear_speech("you cleared it")
        return self.state()

    def clear_speech(self, why: str) -> None:
        if not self.held and not self.speech:
            return
        self.hint_until = 0.0
        ch = self.engine.chain
        hh = self.engine.hunter.held
        for k, auto in self.held.items():
            b = ch.blocks.get(k)
            if b is not None and k not in hh:          # a hunt recipe still holds it: the hunt restores it later
                b.auto = auto
        self.held = {}
        self.manual()
        self.engine.smart.event(f"YOU: speech hint ended ({why}); modules back to AUTO")

    def tick(self, freq) -> None:
        """Called ~1/s from the engine."""
        if self.held and (not self.speech or (self.hint_freq and freq and freq != self.hint_freq)):
            self.clear_speech("time up" if not self.speech else "frequency changed")
        mono = time.monotonic()
        for k, (auto, until) in list(self.auto_holds.items()):
            if mono > until:
                b = self.engine.chain.blocks.get(k)
                if b is not None and k not in self.held and k not in self.engine.hunter.held and not b.auto:
                    b.auto = auto
                del self.auto_holds[k]
        self.check()

    def vad_for_chain(self, p):
        """What the NR / leveler see. With the hint, never 'pure gap': NR keeps to slow min-stats tracking."""
        if p is None or not self.speech:
            return p
        return max(p, 0.3)

    def program_for_chain(self, p):
        if p is None or not self.speech:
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
        if any(j["source"].startswith("YOU: speech focus") for j in undone_entries) and self.held:
            hh = eng.hunter.held             # the voice-band focus didn't help: drop it, keep protecting speech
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
            if j["source"].startswith("HUNT"):
                self.banned_recipes.add(j["source"].split(":", 1)[-1].strip())
                eng.hunter.best = None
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
                eng.hunter.next_run = 0.0      # refine around that recipe next
        else:
            self._learn("feedback.better_no_change", 0.0, 1.0)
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
        return {"speech": self.speech, "speech_left_s": max(0, round(self.hint_until - mono)),
                "hold": self.hold, "paused_s": 0,
                "pushing": {k: ("up" if d > 0 else "down") for k, (d, u) in self.directions.items() if u > mono},
                "avoiding": [f"{k} {'up' if d > 0 else 'down'}" for (k, d), u in self.avoid.items() if u > mono],
                "reference_age_s": round(now - self.good["ts"]) if self.good else None,
                "auto_held": {k: round(u - mono) for k, (_, u) in self.auto_holds.items()},
                "banned_recipes": sorted(self.banned_recipes),
                "last_change": {"source": last["source"], "changes": last["changes"], "ago_s": round(now - last["ts"])} if last else None,
                "journal": [{"source": j["source"], "changes": j["changes"], "ago_s": round(now - j["ts"])} for j in list(self.journal)[:6]],
                "feedback": list(self.feedback)[:5]}
