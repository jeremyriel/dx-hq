"""Optional neural speech enhancer model (GTCRN): status, consented download, ONNX session loading.

GTCRN — "a speech enhancement model requiring ultralow computational resources" (Rong et al., ICASSP 2024),
MIT licence, https://github.com/Xiaobin-Rong/gtcrn. We use the streaming ONNX export from the author's repo.
The file is only fetched when the user presses DOWNLOAD in SYSTEM → AI MODELS.
"""
from __future__ import annotations

import threading

from ..config import DATA

MODELS = DATA / "models"
MODEL = {
    "name": "GTCRN (streaming, simplified ONNX)",
    "file": "gtcrn_simple.onnx",
    "url": "https://raw.githubusercontent.com/Xiaobin-Rong/gtcrn/main/stream/onnx_models/gtcrn_simple.onnx",
    "size": 535190,
    "license": "MIT",
    "source": "github.com/Xiaobin-Rong/gtcrn",
    "inputs": ["mix", "conv_cache", "tra_cache", "inter_cache"],
}
_state = {"downloading": False, "error": ""}
_lock = threading.Lock()


def path():
    return MODELS / MODEL["file"]


def status() -> dict:
    p = path()
    return {**{k: MODEL[k] for k in ("name", "file", "url", "size", "license", "source")},
            "present": p.exists(), "bytes": p.stat().st_size if p.exists() else 0,
            "downloading": _state["downloading"], "error": _state["error"]}


def load_session():
    """Returns (session or None, error text)."""
    p = path()
    if not p.exists():
        return None, ""
    try:
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads = 1
        o.inter_op_num_threads = 1
        o.log_severity_level = 4
        s = ort.InferenceSession(str(p), sess_options=o, providers=["CPUExecutionProvider"])
        names = [i.name for i in s.get_inputs()]
        if names[: len(MODEL["inputs"])] != MODEL["inputs"]:
            return None, f"unexpected model inputs {names}"
        return s, ""
    except Exception as e:  # noqa: BLE001
        return None, f"model failed to load: {str(e)[:120]}"


def download() -> dict:
    """Fetch the model (user-initiated). Verifies size and that ONNX Runtime can load it."""
    with _lock:
        if _state["downloading"]:
            return status()
        _state.update(downloading=True, error="")
    tmp = path().with_suffix(".part")
    try:
        import httpx
        MODELS.mkdir(parents=True, exist_ok=True)
        with httpx.stream("GET", MODEL["url"], timeout=60, follow_redirects=True,
                          headers={"User-Agent": "DX-HQ (local radio app)"}) as r:
            r.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
                    if f.tell() > MODEL["size"] * 4:
                        raise ValueError("download larger than expected; aborted")
        if tmp.stat().st_size != MODEL["size"]:
            raise ValueError(f"unexpected size {tmp.stat().st_size} (expected {MODEL['size']})")
        tmp.replace(path())
        s, err = load_session()
        if s is None:
            path().unlink(missing_ok=True)
            raise ValueError(err or "model did not load")
    except Exception as e:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        _state["error"] = str(e)[:200]
    finally:
        _state["downloading"] = False
    return status()


def remove() -> dict:
    path().unlink(missing_ok=True)
    return status()
