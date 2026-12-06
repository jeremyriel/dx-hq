"""Audio recorder writing WAV/FLAC + JSON sidecar tags."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import soundfile as sf

from ..config import RECORDINGS


class Recorder:
    def __init__(self, sr: int) -> None:
        self.sr = sr
        self.lock = threading.Lock()
        self.file: sf.SoundFile | None = None
        self.path: Path | None = None
        self.tags: dict = {}
        self.frames = 0
        self.started: datetime | None = None
        self.source = "processed"   # or "raw"

    @property
    def active(self) -> bool:
        return self.file is not None

    def start(self, tags: dict, fmt: str = "flac", source: str = "processed") -> Path:
        with self.lock:
            if self.file:
                self._close()
            self.started = datetime.now(timezone.utc)
            freq = tags.get("freq_khz") or "unk"
            safe = "".join(c for c in str(tags.get("station", "")) if c.isalnum() or c in "-_")[:30]
            name = f"{self.started:%Y%m%d_%H%M%SZ}_{freq}kHz{('_' + safe) if safe else ''}.{fmt}"
            self.path = RECORDINGS / name
            self.file = sf.SoundFile(self.path, "w", samplerate=self.sr, channels=1,
                                     format=fmt.upper(), subtype="PCM_16")
            self.tags = dict(tags)
            self.frames = 0
            self.source = source
            return self.path

    def write(self, x: np.ndarray) -> None:
        with self.lock:
            if self.file:
                self.file.write(x.astype(np.float32))
                self.frames += len(x)

    def stop(self) -> dict | None:
        with self.lock:
            if not self.file:
                return None
            return self._close()

    def _close(self) -> dict:
        assert self.file and self.path and self.started
        self.file.close()
        info = {"path": str(self.path), "file": self.path.name, "started": self.started.isoformat(),
                "duration_s": round(self.frames / self.sr, 2), "source": self.source, **self.tags}
        self.path.with_suffix(".json").write_text(json.dumps(info, indent=2), encoding="utf-8")
        self.file = None
        return info

    def elapsed(self) -> float:
        return self.frames / self.sr if self.file else 0.0
