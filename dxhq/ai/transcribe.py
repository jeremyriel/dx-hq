"""Speech-to-text + language ID for recordings (faster-whisper on CPU/CUDA, mlx-whisper on Apple Silicon)."""
from __future__ import annotations

import threading

from ..config import config

_model = None
_model_key = None
_lock = threading.Lock()


def _backend() -> tuple[str | None, str | None]:
    from ..hw import detect
    d = detect()
    want = config.get("ai", "whisper_device", "auto")
    if want == "cpu" and d["packages"]["faster_whisper"]:
        return "faster-whisper", "cpu"
    return d["whisper_backend"], d["whisper_device"]


def load_16k(path: str):
    """Decode WAV/FLAC with soundfile and resample to 16 kHz mono float32 (no ffmpeg/PyAV needed)."""
    import math

    import numpy as np
    import soundfile as sf
    from scipy import signal
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    x = x.mean(axis=1)
    if sr != 16000:
        g = math.gcd(int(sr), 16000)
        x = signal.resample_poly(x, 16000 // g, int(sr) // g)
    return np.ascontiguousarray(x, dtype=np.float32)


def transcribe(path: str, language: str | None = None, initial_prompt: str | None = None, vad: bool = True) -> dict:
    """`initial_prompt`: words expected in the audio (e.g. a time station's ID); priming Whisper with them helps a lot
    on weak shortwave voices. `vad=False` keeps quiet speech that Whisper's own voice filter would drop."""
    backend, device = _backend()
    size = config.get("ai", "whisper_model", "small")
    if backend is None:
        raise RuntimeError("No speech-to-text backend installed (see SYSTEM → AI diagnostics).")
    audio = load_16k(path)
    if backend == "mlx-whisper":
        import mlx_whisper
        repo = f"mlx-community/whisper-{size}-mlx"
        r = mlx_whisper.transcribe(audio, path_or_hf_repo=repo, language=language, initial_prompt=initial_prompt)
        segs = [{"start": round(s["start"], 1), "end": round(s["end"], 1), "text": s["text"].strip()} for s in r.get("segments", [])]
        return {"backend": backend, "device": device, "language": r.get("language"), "probability": None,
                "text": r.get("text", "").strip(), "segments": segs}
    global _model, _model_key
    from faster_whisper import WhisperModel
    key = (size, device)
    with _lock:
        if _model is None or _model_key != key:
            _model = WhisperModel(size, device=device, compute_type="float16" if device == "cuda" else "int8")
            _model_key = key
        segments, info = _model.transcribe(audio, language=language, vad_filter=vad, beam_size=5,
                                           initial_prompt=initial_prompt)
        segs = [{"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()} for s in segments]
    return {"backend": backend, "device": device, "language": info.language,
            "probability": round(info.language_probability, 3), "text": " ".join(s["text"] for s in segs),
            "segments": segs}
