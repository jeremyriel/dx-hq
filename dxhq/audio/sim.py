"""Synthetic 'radio' source for testing and training: speech-like AM audio plus selectable impairments."""
from __future__ import annotations

import math

import numpy as np
from scipy import signal


class SimSource:
    def __init__(self, sr: int) -> None:
        self.sr = sr
        self.n = 0
        self.rng = np.random.default_rng(1)
        self.params = {"program": "speech", "level_db": -14.0, "hiss_db": -38.0, "hum_db": -90.0,
                       "het_hz": 0.0, "het_db": -30.0, "impulses": 0.0, "fade_db": 0.0}
        # formant filters (vowel-ish)
        self.formants = [signal.butter(2, [f * 0.85, f * 1.15], "bandpass", fs=sr, output="sos")
                         for f in (650, 1100, 2400)]
        self.fz = [np.zeros((s.shape[0], 2)) for s in self.formants]
        self.lp = signal.butter(4, 3500, fs=sr, output="sos")
        self.lpz = np.zeros((self.lp.shape[0], 2))
        self.pitch = 130.0
        self.phase = 0.0
        self.syll = 0.0

    def set_params(self, **kw) -> None:
        for k, v in kw.items():
            if k in self.params:
                self.params[k] = type(self.params[k])(v)

    def read(self, frames: int) -> np.ndarray:
        sr, p = self.sr, self.params
        t = (self.n + np.arange(frames)) / sr
        self.n += frames
        if p["program"] == "music":
            scale = np.array([0, 2, 4, 5, 7, 9, 11, 12])
            idx = (np.floor(t * 2) % 8).astype(int)
            notes = 220 * 2 ** ((scale[idx][:, None] + np.array([0, 4, 7])[None, :]) / 12)
            prog = np.sum(np.sin(2 * np.pi * notes * t[:, None]), axis=1) * 0.3
            prog *= 0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * t) ** 2
        else:
            # glottal pulse train with drifting pitch, shaped by formants and a syllable envelope
            pitch = self.pitch * (1 + 0.15 * np.sin(2 * np.pi * 0.7 * t))
            ph = self.phase + np.cumsum(pitch / sr)
            self.phase = float(ph[-1] % 1.0)
            src = (np.diff(np.floor(np.concatenate([[ph[0] - pitch[0] / sr], ph]))) > 0).astype(float)
            src += 0.05 * self.rng.standard_normal(frames)
            prog = np.zeros(frames)
            for i, sos in enumerate(self.formants):
                y, self.fz[i] = signal.sosfilt(sos, src, zi=self.fz[i])
                prog += y * (1.0, 0.6, 0.3)[i]
            syl = np.clip(np.sin(2 * np.pi * 3.7 * t + 0.6 * np.sin(2 * np.pi * 0.31 * t)), 0, None) ** 0.7
            pause = (np.sin(2 * np.pi * 0.17 * t) > -0.75).astype(float)
            prog *= syl * pause * 6
        prog, self.lpz = signal.sosfilt(self.lp, prog, zi=self.lpz)
        prog *= 10 ** (p["level_db"] / 20) / 0.3
        if p["fade_db"] > 0:
            fade = 10 ** ((-p["fade_db"] * (0.5 + 0.5 * np.sin(2 * np.pi * 0.15 * t + np.sin(2 * np.pi * 0.05 * t)))) / 20)
            prog *= fade
        out = prog + 10 ** (p["hiss_db"] / 20) * self.rng.standard_normal(frames)
        if p["hum_db"] > -90:
            out += 10 ** (p["hum_db"] / 20) * (np.sin(2 * np.pi * 60 * t) + 0.5 * np.sin(2 * np.pi * 120 * t) + 0.3 * np.sin(2 * np.pi * 180 * t))
        if p["het_hz"] > 0:
            out += 10 ** (p["het_db"] / 20) * np.sin(2 * np.pi * p["het_hz"] * t)
        if p["impulses"] > 0:
            k = self.rng.poisson(p["impulses"] * frames / sr)
            for pos in self.rng.integers(0, frames, k):
                L = min(40, frames - pos)
                out[pos:pos + L] += self.rng.choice([-1, 1]) * 0.7 * np.exp(-np.arange(L) / 8)
        return np.clip(out, -1, 1).astype(np.float32)


class FileSource:
    """Plays a WAV/FLAC file in a loop as if it were the radio."""

    def __init__(self, path: str, sr: int) -> None:
        import soundfile as sf
        data, fsr = sf.read(path, dtype="float32", always_2d=True)
        x = data.mean(axis=1)
        if fsr != sr:
            g = math.gcd(int(fsr), sr)
            x = signal.resample_poly(x, sr // g, int(fsr) // g).astype(np.float32)
        self.x = x if len(x) else np.zeros(sr, dtype=np.float32)
        self.pos = 0

    def read(self, frames: int) -> np.ndarray:
        out = np.empty(frames, dtype=np.float32)
        i = 0
        while i < frames:
            take = min(frames - i, len(self.x) - self.pos)
            out[i:i + take] = self.x[self.pos:self.pos + take]
            i += take
            self.pos = (self.pos + take) % len(self.x)
        return out
