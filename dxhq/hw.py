"""Hardware / AI capability detection: NVIDIA CUDA, Apple Silicon (MLX), CPU; Ollama reachability."""
from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys

import httpx

from .config import config


def _has(mod: str) -> bool:
    return importlib.util.find_spec(mod) is not None


def detect() -> dict:
    info: dict = {
        "os": f"{platform.system()} {platform.release()}", "machine": platform.machine(),
        "python": sys.version.split()[0], "cpu_count": os.cpu_count(),
        "apple_silicon": sys.platform == "darwin" and platform.machine() == "arm64",
        "nvidia_smi": bool(shutil.which("nvidia-smi")), "gpu": None, "driver": None, "cuda_devices": 0,
        "packages": {m: _has(m) for m in ("faster_whisper", "ctranslate2", "mlx", "mlx_whisper", "sounddevice")},
    }
    if info["nvidia_smi"]:
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
                                 capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
            if out:
                name, drv, mem = [x.strip() for x in out[0].split(",")]
                info.update(gpu=name, driver=drv, vram=mem)
        except Exception:  # noqa: BLE001
            pass
    if info["packages"]["ctranslate2"]:
        try:
            import ctranslate2
            info["cuda_devices"] = ctranslate2.get_cuda_device_count()
        except Exception:  # noqa: BLE001
            pass
    # choose whisper backend
    if info["apple_silicon"] and info["packages"]["mlx_whisper"]:
        backend, device = "mlx-whisper", "metal"
    elif info["packages"]["faster_whisper"] and info["cuda_devices"] > 0:
        backend, device = "faster-whisper", "cuda"
    elif info["packages"]["faster_whisper"]:
        backend, device = "faster-whisper", "cpu"
    else:
        backend, device = None, None
    info["whisper_backend"], info["whisper_device"] = backend, device
    # recommendations
    rec = []
    if info["apple_silicon"] and not info["packages"]["mlx_whisper"]:
        rec.append({"msg": "Apple Silicon detected — install MLX Whisper for fast transcription.", "action": "install_mlx"})
    if info["nvidia_smi"] and info["cuda_devices"] == 0:
        rec.append({"msg": "NVIDIA GPU found but CUDA libraries are not usable by Whisper — install the CUDA extras.",
                    "action": "install_cuda"})
    if not info["nvidia_smi"] and platform.system() in ("Windows", "Linux") and not info["apple_silicon"]:
        rec.append({"msg": "No NVIDIA driver detected (running on CPU). If this PC has an NVIDIA card, install the "
                           "driver from nvidia.com/drivers, reboot, then restart DX-HQ.",
                    "action": "link", "url": "https://www.nvidia.com/Download/index.aspx"})
    if not backend:
        rec.append({"msg": "Speech-to-text not installed.", "action": "install_whisper"})
    info["recommendations"] = rec
    info["ollama"] = ollama_status()
    return info


def ollama_status() -> dict:
    host = config.get("ai", "ollama_host")
    try:
        r = httpx.get(host.rstrip("/") + "/api/tags", timeout=3)
        models = [m["name"] for m in r.json().get("models", [])]
        return {"ok": True, "host": host, "models": models, "model": config.get("ai", "ollama_model")}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "host": host, "error": str(e)[:120], "models": [],
                "install_url": "https://ollama.com/download"}


INSTALLS = {
    "install_whisper": ["faster-whisper>=1.0"],
    "install_cuda": ["-r", "requirements-cuda.txt"],
    "install_mlx": ["-r", "requirements-mlx.txt"],
}


def pip_install(action: str) -> dict:
    from .config import DATA, ROOT
    if action not in INSTALLS:
        return {"ok": False, "error": "unknown action"}
    if action == "install_cuda":
        (DATA / ".want_cuda").write_text("1")   # launcher keeps it installed
    proc = subprocess.run([sys.executable, "-m", "pip", "install", *INSTALLS[action]], cwd=ROOT,
                          capture_output=True, text=True, timeout=1800)
    return {"ok": proc.returncode == 0, "log": (proc.stdout + proc.stderr)[-3000:],
            "note": "Restart DX-HQ to use the new packages."}
