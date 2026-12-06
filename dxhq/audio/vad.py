"""Streaming voice-activity detection with the Silero VAD v6 ONNX model that ships inside faster-whisper.

Runs locally on the CPU (~0.2 ms per 32 ms window). The probability tells the rest of the rack whether a
person is talking/singing *right now*: noise reduction learns the noise only in the gaps, the leveler never
turns gaps (pure hiss) up, metrics measure SNR as speech-vs-gap, and the tuner scores candidates the same way.
Falls back to None (callers then use energy-based heuristics) if onnxruntime or the model is missing.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy import signal


def _model_path() -> Path | None:
    try:
        import faster_whisper
        p = Path(faster_whisper.__file__).parent / "assets"
        cands = sorted(p.glob("silero_vad*.onnx"))
        return cands[-1] if cands else None
    except Exception:  # noqa: BLE001
        return None


class StreamingVAD:
    WIN, CTX = 512, 64       # 32 ms windows @16 kHz (+64-sample context, as Silero v5/v6 expect)

    def __init__(self, sr: int = 48000) -> None:
        self.sr = sr
        self.sess = None
        self.error = ""
        self.prob = 0.0          # latest raw probability
        self.smooth = 0.0        # attack-fast / release-slow version (hangover ~300 ms)
        self.windows = 0         # diagnostics: 32 ms windows evaluated, input level, max prob in the last ~10 s
        self.in_db = -120.0
        self.recent_max = 0.0
        self.dec = sr // 16000
        self.sos = signal.butter(6, 7000, fs=sr, output="sos")
        self.zi = np.zeros((self.sos.shape[0], 2))
        self.phase = 0
        self.buf = np.zeros(0, np.float32)
        self.ctx = np.zeros(self.CTX, np.float32)
        self.h = np.zeros((1, 1, 128), np.float32)
        self.c = np.zeros((1, 1, 128), np.float32)
        p = _model_path()
        if p is None:
            self.error = "Silero VAD model not found (faster-whisper not installed)"
            return
        try:
            import onnxruntime as ort
            o = ort.SessionOptions()
            o.intra_op_num_threads = 1
            o.inter_op_num_threads = 1
            o.log_severity_level = 4
            self.sess = ort.InferenceSession(str(p), sess_options=o, providers=["CPUExecutionProvider"])
            self.names = [i.name for i in self.sess.get_inputs()]
        except Exception as e:  # noqa: BLE001
            self.error = f"VAD unavailable: {str(e)[:100]}"
            self.sess = None

    @property
    def ok(self) -> bool:
        return self.sess is not None

    def reset(self) -> None:
        """Clear streaming state (for offline evaluation of independent clips)."""
        self.zi = np.zeros((self.sos.shape[0], 2))
        self.phase = 0
        self.buf = np.zeros(0, np.float32)
        self.ctx = np.zeros(self.CTX, np.float32)
        self.h = np.zeros((1, 1, 128), np.float32)
        self.c = np.zeros((1, 1, 128), np.float32)
        self.prob = self.smooth = 0.0

    def probs(self, x: np.ndarray) -> np.ndarray:
        """Raw per-window (32 ms) speech probabilities for a whole 48 kHz clip."""
        if self.sess is None:
            return np.zeros(0)
        f, _ = signal.sosfilt(self.sos, x, zi=np.zeros((self.sos.shape[0], 2)))
        return self.probs16(f[::self.dec].astype(np.float32))

    def probs16(self, d: np.ndarray) -> np.ndarray:
        """Raw per-window speech probabilities for a 16 kHz clip."""
        self.reset()
        out = []
        if self.sess is None:
            return np.zeros(0)
        d = np.asarray(d, np.float32)
        for i in range(0, len(d) - self.WIN + 1, self.WIN):
            w = d[i:i + self.WIN]
            inp = np.concatenate([self.ctx, w])[None, :]
            self.ctx = w[-self.CTX:]
            feeds = {self.names[0]: inp, "h": self.h, "c": self.c} if "h" in self.names else {self.names[0]: inp}
            o = self.sess.run(None, feeds)
            out.append(float(np.asarray(o[0]).ravel()[0]))
            if len(o) >= 3:
                self.h, self.c = o[1], o[2]
        return np.array(out)

    def feed(self, x: np.ndarray) -> float | None:
        """Feed 48 kHz audio; returns the smoothed speech probability (or None if no model)."""
        if self.sess is None:
            return None
        f, self.zi = signal.sosfilt(self.sos, x, zi=self.zi)
        d = f[self.phase::self.dec].astype(np.float32)
        self.phase = (self.phase - len(x)) % self.dec
        # normalise level: line-in level varies a lot and the model expects roughly speech-level audio
        self.buf = np.concatenate([self.buf, d])
        while len(self.buf) >= self.WIN:
            w, self.buf = self.buf[: self.WIN], self.buf[self.WIN:]
            inp = np.concatenate([self.ctx, w])[None, :]
            self.ctx = w[-self.CTX:]
            try:
                feeds = {self.names[0]: inp, "h": self.h, "c": self.c} if "h" in self.names else {self.names[0]: inp}
                out = self.sess.run(None, feeds)
                self.prob = float(np.asarray(out[0]).ravel()[0])
                if len(out) >= 3:
                    self.h, self.c = out[1], out[2]
            except Exception as e:  # noqa: BLE001
                self.error = f"VAD error: {str(e)[:100]}"
                self.sess = None
                return None
            a = 0.5 if self.prob > self.smooth else 0.1          # fast attack, ~300 ms release
            self.smooth = (1 - a) * self.smooth + a * self.prob
            if not np.isfinite(self.smooth) or not np.all(np.isfinite(self.h)):   # never let a bad sample poison the state
                self.reset()
            self.windows += 1
            self.in_db = 0.95 * self.in_db + 0.05 * float(20 * np.log10(np.sqrt(np.mean(w * w)) + 1e-9))
            self.recent_max = max(self.prob, self.recent_max * 0.997)
        return self.smooth
