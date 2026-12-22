"""Hunt experiments in a separate worker process.

The hunter judges candidate racks by running the whole DSP chain over 10-60 s of recorded audio. That is real work
(0.3-0.7 s of CPU per second of audio) and, run on a thread, it holds Python's GIL: the live audio thread then waits
for the GIL every block, its measured load climbs, and the hunt postpones itself ("audio thread busy") - a loop of
its own making. A worker process has its own interpreter and GIL, runs on another core at below-normal priority, and
the live audio never waits for it.

`run_chain()` returns None whenever the worker can't be used (no pickling, worker died, timeout): the caller then
runs the chain in-process exactly as before, so the hunt never depends on the worker.
"""
from __future__ import annotations

import os
import sys
import threading
import time

import numpy as np

_pool = None
_lock = threading.Lock()
_failures = 0
MAX_FAILURES = 3          # after this many worker failures stay in-process for the session
TIMEOUT_S = 180.0
enabled = os.environ.get("DXHQ_OFFLOAD", "1") != "0"


def _watch_parent() -> None:
    """Exit with the app: if DX-HQ is killed hard (task manager, crash) the worker must not linger."""
    import multiprocessing as mp
    parent = mp.parent_process()
    if parent is None:
        return
    parent.join()           # waits on the parent's process handle
    os._exit(0)


def _init_worker() -> None:
    """Worker start: below-normal priority so the live audio (and the UI) always win the CPU."""
    threading.Thread(target=_watch_parent, daemon=True, name="parent-watch").start()
    try:
        if sys.platform == "win32":
            import ctypes
            BELOW_NORMAL = 0x00004000
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), BELOW_NORMAL)
        else:
            os.nice(5)
    except Exception:  # noqa: BLE001
        pass


def _work(chain, x: np.ndarray, block: int, vads=None, speech=None) -> tuple[np.ndarray, int, float]:
    t0 = time.perf_counter()
    outs = []
    for j, i in enumerate(range(0, len(x), block)):
        if vads is not None:
            chain.vad_prob = vads[j]
        if speech is not None and j < len(speech):
            chain.nr.f0, chain.nr.vconf = speech[j]
        outs.append(chain.process(x[i:i + block])[2])
    return np.concatenate(outs), chain.latency(), time.perf_counter() - t0


def _get_pool():
    global _pool
    with _lock:
        if _pool is None:
            import multiprocessing as mp
            from concurrent.futures import ProcessPoolExecutor
            _pool = ProcessPoolExecutor(max_workers=1, mp_context=mp.get_context("spawn"), initializer=_init_worker)
        return _pool


def _drop_pool() -> None:
    global _pool
    with _lock:
        p, _pool = _pool, None
    if p is not None:
        try:
            p.shutdown(wait=False, cancel_futures=True)
        except Exception:  # noqa: BLE001
            pass


def usable(chain) -> bool:
    nr = chain.blocks.get("neural") if hasattr(chain, "blocks") else None
    # the AI denoiser's ONNX session can't cross to another process: those racks are judged in-process
    return enabled and _failures < MAX_FAILURES and not (nr is not None and nr.enabled)


def run_chain(chain, items: list[np.ndarray], vads: list | None = None,
              speech: list | None = None) -> tuple[np.ndarray, int] | None:
    """Process `items` (consecutive audio blocks) through `chain` (a private copy) in the worker process.
    `vads` optionally sets chain.vad_prob before each block (SELF-TUNE replays the live speech detector);
    `speech` = (pitch, confidence) per block for noise reduction's HARMONIC COMB (the live pitch track).
    Same block size as live, so the result is identical to running it here. None = do it in-process."""
    global _failures
    if not items or not usable(chain):
        return None
    block = len(items[0])
    if any(len(b) != block for b in items[:-1]):
        return None
    try:
        fut = _get_pool().submit(_work, chain, np.concatenate(items), block, vads, speech)
        y, lat, _ = fut.result(timeout=TIMEOUT_S)
        return y, lat
    except Exception as e:  # noqa: BLE001 - worker trouble never breaks the hunt
        _failures += 1
        print(f"[DX-HQ] hunt worker process unavailable ({type(e).__name__}: {e}); judging in-process", flush=True)
        _drop_pool()
        return None


def shutdown() -> None:
    _drop_pool()
