"""AI SETUP: look at this machine, recommend a tier, and download the local models the operator approves.

Nothing downloads on its own: the page lists every item with its source and size, and a job starts only when
the operator presses START for it. Everything runs locally afterwards.

Tiers (what fits comfortably next to the audio engine):
    lite      < 12 GB RAM and no usable GPU      Whisper base   · Ollama llama3.2:1b (optional)
    standard  >= 12 GB RAM                       Whisper small  · Ollama llama3.2:3b
    power     NVIDIA >= 6 GB VRAM, or Apple Silicon with >= 16 GB
                                                 Whisper large-v3-turbo · Ollama llama3.1:8b
Always offered: the bundled Silero speech detector (no download), the GTCRN neural noise reducer (0.5 MB) and
Whisper tiny for AI EAR (optional).
"""
from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from ..config import DATA, config

GB = 1024 ** 3

# approximate download sizes (MB) used until the real size is read from the model host
WHISPER_MB = {"tiny": 75, "base": 145, "small": 484, "medium": 1530, "large-v3": 3090, "large-v3-turbo": 1620}
OLLAMA_MB = {"llama3.2:1b": 1300, "llama3.2:3b": 2000, "llama3.1:8b": 4900}
TIERS = {
    "lite": {"title": "LITE", "whisper": "base", "ollama": "llama3.2:1b",
             "why": "Modest RAM and no GPU: small, fast models that leave room for the audio engine."},
    "standard": {"title": "STANDARD", "whisper": "small", "ollama": "llama3.2:3b",
                 "why": "Plenty of RAM: a good balance of transcription accuracy and speed on the CPU."},
    "power": {"title": "POWER", "whisper": "large-v3-turbo", "ollama": "llama3.1:8b",
              "why": "A capable GPU / Apple Silicon: the most accurate transcription and a smarter assistant."},
}


# --------------------------------------------------------------------------------------------- machine
def ram_bytes() -> int | None:
    try:
        if sys.platform == "win32":
            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.ullTotalPhys)
        if sys.platform == "darwin":
            return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5).stdout.strip())
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except Exception:  # noqa: BLE001
        return None
    return None


def cpu_name() -> str:
    try:
        if sys.platform == "win32":
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        if sys.platform == "darwin":
            return subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=5).stdout.strip()
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:  # noqa: BLE001
        pass
    return platform.processor() or platform.machine()


def _vram_gb(hw: dict) -> float:
    v = str(hw.get("vram") or "")
    try:
        n = float(v.split()[0])
        return n / 1024 if "MiB" in v or n > 256 else n
    except (ValueError, IndexError):
        return 0.0


def machine() -> dict:
    from ..hw import detect
    hw = detect()
    ram = ram_bytes()
    disk = shutil.disk_usage(DATA)
    hw.update(ram_gb=round(ram / GB, 1) if ram else None, disk_free_gb=round(disk.free / GB, 1), cpu=cpu_name(),
              vram_gb=round(_vram_gb(hw), 1))
    return hw


def pick_tier(m: dict) -> str:
    ram = m.get("ram_gb") or 8
    if (m.get("cuda_devices") and (m.get("vram_gb") or 0) >= 6) or (m.get("apple_silicon") and ram >= 16):
        return "power"
    if ram >= 12:
        return "standard"
    return "lite"


# --------------------------------------------------------------------------------------------- items
def _hf_cache() -> Path:
    try:
        from huggingface_hub import constants
        return Path(constants.HF_HUB_CACHE)
    except Exception:  # noqa: BLE001
        return Path.home() / ".cache" / "huggingface" / "hub"


def whisper_repo(size: str, apple: bool | None = None) -> str:
    if apple is None:
        apple = sys.platform == "darwin" and platform.machine() == "arm64"
    if apple:
        return f"mlx-community/whisper-{size}-mlx"
    try:
        from faster_whisper.utils import _MODELS
        return _MODELS.get(size, f"Systran/faster-whisper-{size}")
    except Exception:  # noqa: BLE001
        return f"Systran/faster-whisper-{size}"


def _repo_dir(repo: str) -> Path:
    return _hf_cache() / ("models--" + repo.replace("/", "--"))


def _dir_bytes(p: Path) -> int:
    if not p.exists():
        return 0
    n = 0
    for root, _d, files in os.walk(p):
        for f in files:
            fp = Path(root) / f
            if not fp.is_symlink():
                try:
                    n += fp.stat().st_size
                except OSError:
                    pass
    return n


def whisper_present(size: str) -> bool:
    d = _repo_dir(whisper_repo(size)) / "snapshots"
    if not d.exists():
        return False
    for snap in d.iterdir():
        if any((snap / f).exists() for f in ("model.bin", "weights.npz", "weights.safetensors", "model.safetensors")):
            return True
    return False


_size_cache: dict[str, int] = {}


def hf_size(repo: str) -> int | None:
    """Real download size from the Hugging Face API (metadata only), cached."""
    if repo in _size_cache:
        return _size_cache[repo]
    try:
        r = httpx.get(f"https://huggingface.co/api/models/{repo}", params={"blobs": "true"}, timeout=10)
        r.raise_for_status()
        sib = r.json().get("siblings") or []
        want = (".bin", ".json", ".npz", ".safetensors", ".txt")
        n = sum(int(s.get("size") or 0) for s in sib if str(s.get("rfilename", "")).endswith(want)
                and not str(s.get("rfilename", "")).startswith(("pytorch_", "flax_", "tf_")))
        if n:
            _size_cache[repo] = n
            return n
    except Exception:  # noqa: BLE001
        pass
    return None


def ollama_models() -> dict:
    host = config.get("ai", "ollama_host").rstrip("/")
    try:
        r = httpx.get(host + "/api/tags", timeout=3)
        return {"ok": True, "host": host, "models": [m["name"] for m in r.json().get("models", [])]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "host": host, "models": [], "error": str(e)[:120]}


def plan(tier: str | None = None, sizes: bool = True) -> dict:
    """Machine scan + recommended tier + every item with source, size and status."""
    m = machine()
    rec = pick_tier(m)
    tier = tier if tier in TIERS else rec
    t = TIERS[tier]
    om = ollama_models()
    from ..audio.neural import status as nn_status
    nn = nn_status()
    items = []
    for size, role, optional in ((t["whisper"], "Speech-to-text for recordings + language ID", False),
                                 ("tiny", "AI EAR: live intelligibility check (optional)", True)):
        if any(i["id"] == f"whisper:{size}" for i in items):
            continue
        repo = whisper_repo(size)
        real = hf_size(repo) if sizes else None
        items.append({"id": f"whisper:{size}", "name": f"Whisper {size}" + (" (MLX)" if "mlx" in repo else ""), "role": role,
                      "source": f"huggingface.co/{repo}", "bytes": real or WHISPER_MB.get(size, 500) * 1024 * 1024,
                      "size_exact": bool(real), "present": whisper_present(size), "optional": optional})
    items.append({"id": "neural", "name": "GTCRN neural noise reducer", "role": "AI denoiser in the filter rack",
                  "source": nn.get("source", "github.com"), "bytes": nn.get("size", 535_000), "size_exact": True,
                  "present": bool(nn.get("present")), "optional": False, "license": nn.get("license")})
    want = t["ollama"]
    have = any(x == want or x.split(":")[0] == want.split(":")[0] and x.endswith(want.split(":")[1]) for x in om["models"])
    items.append({"id": f"ollama:{want}", "name": f"Ollama {want}", "role": "Plain-English briefings and explanations (optional)",
                  "source": "ollama.com/library", "bytes": OLLAMA_MB.get(want, 2000) * 1024 * 1024, "size_exact": False,
                  "present": have, "optional": True, "needs_ollama": not om["ok"]})
    return {"machine": m, "recommended": rec, "tier": tier, "tiers": TIERS, "items": items, "ollama": om,
            "speech_detector": "Silero VAD (bundled with faster-whisper, no download)",
            "jobs": jobs_state()}


# --------------------------------------------------------------------------------------------- jobs
_jobs: dict[str, dict] = {}
_lock = threading.Lock()


def jobs_state() -> dict:
    with _lock:
        out = {}
        for k, j in _jobs.items():
            j2 = {kk: v for kk, v in j.items() if kk != "thread"}
            if j.get("dir") and j["state"] == "running":
                j2["done_bytes"] = _dir_bytes(Path(j["dir"]))
            out[k] = j2
        return out


def _run(item: str, job: dict) -> None:
    try:
        kind, _, arg = item.partition(":")
        if kind == "whisper":
            repo = whisper_repo(arg)
            job["dir"] = str(_repo_dir(repo))
            if "mlx" in repo:
                from huggingface_hub import snapshot_download
                snapshot_download(repo)
            else:
                from faster_whisper.utils import download_model
                download_model(arg)
        elif kind == "neural":
            from ..audio.neural import download
            r = download()
            if not r.get("present"):
                raise RuntimeError(r.get("error") or "download failed")
        elif kind == "ollama":
            host = config.get("ai", "ollama_host").rstrip("/")
            with httpx.stream("POST", host + "/api/pull", json={"model": arg, "stream": True}, timeout=None) as r:
                r.raise_for_status()
                import json as _json
                for line in r.iter_lines():
                    if not line:
                        continue
                    d = _json.loads(line)
                    if d.get("error"):
                        raise RuntimeError(d["error"])
                    if d.get("total"):
                        job["total_bytes"], job["done_bytes_ollama"] = d["total"], d.get("completed", 0)
                    job["status"] = d.get("status", "")
        else:
            raise RuntimeError("unknown item")
        job.update(state="done", t1=time.time())
    except Exception as e:  # noqa: BLE001
        job.update(state="error", error=str(e)[:300], t1=time.time())


def start(item: str, total_bytes: int | None = None) -> dict:
    with _lock:
        j = _jobs.get(item)
        if j and j["state"] == "running":
            return {k: v for k, v in j.items() if k != "thread"}
        job = {"item": item, "state": "running", "t0": time.time(), "total_bytes": total_bytes or 0, "status": "starting"}
        th = threading.Thread(target=_run, args=(item, job), name=f"ai-setup-{item}", daemon=True)
        job["thread"] = th
        _jobs[item] = job
    th.start()
    return {k: v for k, v in job.items() if k != "thread"}


def apply_tier(tier: str) -> dict:
    """Write the tier's model choices into the AI settings."""
    t = TIERS.get(tier)
    if not t:
        return config.data["ai"]
    config.update({"ai": {"whisper_model": t["whisper"], "ollama_model": t["ollama"]}, "setup": {"ai_tier": tier}})
    return config.data["ai"]
