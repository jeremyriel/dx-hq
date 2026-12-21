"""AI EAR (optional, off by default): asks a small local Whisper model whether the words are understandable.

Every ~25 s while someone is talking it transcribes the last 8 s twice with faster-whisper `tiny` (int8, CPU):
once the processed audio you hear, once the raw radio audio. Whisper's average log-probability is a decent
"how sure am I of these words" score, so (processed − raw) tells whether the rack is genuinely helping
intelligibility rather than just looking cleaner. The result feeds the LEARN model and shows a live caption.
The first use downloads the Whisper tiny model (~75 MB) through faster-whisper, like the transcriber does.
"""
from __future__ import annotations

import threading
import time
from collections import deque

import numpy as np
from scipy import signal


class AiEar:
    PERIOD = 60.0       # Whisper on CPU costs seconds per check: keep it occasional
    SECONDS = 8.0

    def __init__(self, engine) -> None:
        self.engine = engine
        self.enabled = False
        n = int(self.SECONDS * engine.sr / engine.BLOCK) + 2
        self.out_ring: deque = deque(maxlen=n)
        self.raw_ring: deque = deque(maxlen=n)
        self.vad_ring: deque = deque(maxlen=n)
        self.model = None
        self._lock = threading.Lock()      # the Whisper model is shared by the AI EAR loop and language detection
        self.last_lang: dict | None = None
        self._vad = None
        self.speech_share = None
        self.last: dict | None = None
        self.status = "off"
        self.on_result = None
        self.stop_ev = threading.Event()
        self.thread: threading.Thread | None = None

    def push(self, out: np.ndarray, raw: np.ndarray, vad: float | None) -> None:
        if not self.enabled:
            return
        self.out_ring.append(out.astype(np.float32))
        self.raw_ring.append(raw.astype(np.float32))
        self.vad_ring.append(-1.0 if vad is None else vad)

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_ev.clear()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="dxhq-ai-ear")
        self.thread.start()

    def _load(self):
        if self.model is None:
            self.status = "loading Whisper tiny (first use downloads ~75 MB)…"
            from faster_whisper import WhisperModel
            self.model = WhisperModel("tiny", device="cpu", compute_type="int8", cpu_threads=1)
        return self.model

    def detect_language(self, x: np.ndarray, sr: int) -> dict:
        """Language of the audio only (Whisper language-ID pass, no decoding): ~1-3 s on CPU with 'tiny'."""
        y = signal.resample_poly(x, 1, sr // 16000).astype(np.float32)
        y = y / (float(np.max(np.abs(y))) + 1e-9) * 0.5
        with self._lock:
            _, info = self._load().transcribe(y, beam_size=1, vad_filter=False, without_timestamps=True)
        top = sorted((info.all_language_probs or [])[:5], key=lambda kv: -kv[1]) if getattr(info, "all_language_probs", None) else []
        self.last_lang = {"ts": time.time(), "lang": info.language, "prob": round(float(info.language_probability), 3),
                          "top": [[k, round(float(p), 3)] for k, p in top]}
        return self.last_lang

    def _score(self, x: np.ndarray, sr: int) -> dict:
        y = signal.resample_poly(x, 1, sr // 16000).astype(np.float32)
        pk = float(np.max(np.abs(y)) + 1e-9)
        y = y / pk * 0.5
        with self._lock:
            segs, info = self._load().transcribe(y, beam_size=1, vad_filter=False, without_timestamps=True,
                                                 condition_on_previous_text=False)
            segs = list(segs)
        if not segs:
            return {"text": "", "logprob": -3.0, "no_speech": 1.0, "lang": info.language, "reliable": False}
        lp = float(np.average([s.avg_logprob for s in segs], weights=[max(1, len(s.text)) for s in segs]))
        ns = float(np.mean([s.no_speech_prob for s in segs]))
        # Whisper hallucinates on noise: repetitive text (high compression ratio) or likely-silence segments
        good = [s for s in segs if s.compression_ratio <= 2.4 and s.no_speech_prob < 0.6]
        text = " ".join(s.text.strip() for s in good)[:200]
        reliable = bool(good) and lp > -1.0
        return {"text": text, "logprob": round(lp, 3), "no_speech": round(ns, 2), "lang": info.language,
                "reliable": reliable, "dropped": len(segs) - len(good)}

    def judge(self, x: np.ndarray, sr: int) -> dict | None:
        """The SIGNAL HUNT asks: how sure is Whisper of words in this processed clip? Used to compare a hunt
        recipe with the current rack when there's a hint of a station. Needs AI EAR switched on."""
        if not self.enabled:
            return None
        try:
            r = self._score(np.asarray(x, dtype=np.float32), sr)
        except Exception as e:  # noqa: BLE001
            self.status = f"error: {str(e)[:120]}"
            return None
        self.judged = getattr(self, "judged", 0) + 1
        self.status = f"judged {self.judged} hunt recipe(s); waiting for speech for the live check"
        return r

    def _loop(self) -> None:
        while not self.stop_ev.wait(self.PERIOD):
            if not self.enabled:
                self.status = "off"
                continue
            if getattr(self.engine, "busy", False):
                self.status = "paused: audio thread busy"
                continue
            if len(self.out_ring) < self.out_ring.maxlen - 2:
                self.status = "collecting audio…"
                continue
            # check for speech ourselves on the exact audio we'd transcribe (fresh detector state), so a stuck or
            # mis-fed live detector can't keep the AI EAR idle
            try:
                if self._vad is None:
                    from ..audio.vad import StreamingVAD
                    self._vad = StreamingVAD(self.engine.sr)
                probs = self._vad.probs(np.concatenate(self.out_ring).astype(np.float64))
                share = float(np.mean(probs > 0.5)) if len(probs) else float(np.mean(np.array(self.vad_ring) > 0.5))
            except Exception:  # noqa: BLE001
                share = float(np.mean(np.array(self.vad_ring) > 0.5))
            self.speech_share = round(share, 2)
            if share < 0.25:
                self.status = f"waiting for speech (last 8 s: {share * 100:.0f}% speech)"
                continue
            try:
                sr = self.engine.sr
                t0 = time.time()
                out = self._score(np.concatenate(self.out_ring), sr)
                self.checks = getattr(self, "checks", 0) + 1
                # the processed-vs-raw comparison doubles the cost: do it every 3rd check, reuse the last raw score otherwise
                if self.checks % 3 == 1 or getattr(self, "_raw_last", None) is None:
                    self._raw_last = self._score(np.concatenate(self.raw_ring), sr)
                raw = self._raw_last
                d = out["logprob"] - raw["logprob"]
                self.last = {"ts": time.time(), "text": out["text"] or "(no reliable words)", "reliable": out["reliable"],
                             "speech_share": self.speech_share, "lang": out["lang"], "lp_out": out["logprob"],
                             "lp_raw": raw["logprob"], "delta": round(d, 3), "secs": round(time.time() - t0, 1),
                             "verdict": "processing helps" if d > 0.05 else "processing hurts" if d < -0.05 else "about the same"}
                self.status = f"ok ({self.last['secs']} s per check)"
                if self.on_result:
                    self.on_result(self.last)
            except Exception as e:  # noqa: BLE001
                self.status = f"error: {str(e)[:120]}"
