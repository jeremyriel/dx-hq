"""Audio engine: capture -> DSP chain -> PC speakers + browser stream + recorder + analysis."""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
from typing import Callable

import numpy as np
from scipy import signal

from ..config import config
from .analysis import Analyzer
from .dsp import Chain
from .recorder import Recorder
from .sim import FileSource, SimSource

try:
    import sounddevice as sd
except Exception:  # noqa: BLE001 - PortAudio missing
    sd = None


def list_devices() -> dict:
    if sd is None:
        return {"inputs": [], "outputs": [], "error": "sounddevice/PortAudio not available"}
    apis = sd.query_hostapis()
    ins, outs = [], []
    for i, d in enumerate(sd.query_devices()):
        label = f"{d['name']}  [{apis[d['hostapi']]['name']}]"
        if d["max_input_channels"] > 0:
            ins.append({"id": i, "name": label, "default": i == sd.default.device[0]})
        if d["max_output_channels"] > 0:
            outs.append({"id": i, "name": label, "default": i == sd.default.device[1]})
    return {"inputs": ins, "outputs": outs}


class AudioEngine:
    BLOCK = 960        # 20 ms @ 48 kHz

    def __init__(self, publish: Callable[[str, object], None]) -> None:
        self.sr = int(config.get("audio", "samplerate", 48000))
        self.publish = publish
        self.chain = Chain(self.sr, config.get("audio", "input_gain_db", 0.0))
        self.chain.gain_match = bool(config.get("audio", "gain_match", True))
        self.analyzer = Analyzer(self.sr)                              # RADIO: what arrives from the radio
        self.out_analyzer = Analyzer(self.sr, lines=False, heard=True)  # HEARD: what comes out of the rack
        from .vad import StreamingVAD
        self.vad = StreamingVAD(self.sr)
        self.vad_hist: deque[float] = deque(maxlen=500)                 # 10 s of block VAD
        self._wd_ring: deque = deque(maxlen=200)                        # 4 s of cleaned audio (watchdog)
        self._wd_vad: deque = deque(maxlen=1500)                        # 30 s of live VAD
        self._wd_n = 0
        self._wd_checker = None
        self.vad_checks = self.vad_resets = 0
        self.out_hist: deque = deque(maxlen=500)          # 10 s of processed output
        self.dsp_load = 0.0              # EMA of processing time / real-time budget per block
        self.dsp_load_peak = 0.0
        self.dsp_backlog = 0
        self._neural_ms = 0.0
        import sys
        sys.setswitchinterval(0.001)     # let the audio thread grab the GIL quickly from background Python work
        from .tuner import Tuner
        self.tuner = Tuner(self)
        from ..ai.ear import AiEar
        self.ear = AiEar(self)
        from .hunter import Hunter
        self.hunter = Hunter(self)
        sm = config.data.get("smart", {})
        self.hunter.enabled = bool(sm.get("hunt", True))
        self.hunter.apply = bool(sm.get("hunt_apply", True))
        self.tuner.enabled = bool(sm.get("self_tune", True))
        self.chain.lookahead_on = bool(sm.get("lookahead", True))
        self.ear.enabled = bool(sm.get("ai_ear", False))
        from .smart import SmartRack
        self.smart = SmartRack(self.chain)
        from .guide import Guide
        self.guide = Guide(self)            # operator hints (I HEAR SPEECH) and BETTER / WORSE feedback
        self._guide_t = 0.0
        self.recorder = Recorder(self.sr)
        from .tape import SignalTape
        self.tape = SignalTape()
        self.sim = SimSource(self.sr)
        self.file_src: FileSource | None = None
        self.source = "sim"                 # "device" | "sim" | "file"
        self.in_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=50)
        self.out_buf: deque[np.ndarray] = deque()
        self.out_lock = threading.Lock()
        self.running = False
        self.in_stream = None
        self.out_stream = None
        self.gen_thread: threading.Thread | None = None
        self.worker: threading.Thread | None = None
        self.stream_clients = 0             # browser listeners
        self.output_enabled = bool(config.get("audio", "output_enabled", False))
        self.monitor_volume = 1.0
        self.sim_audible = False
        self.error = ""
        self.listeners: list[Callable[[dict], None]] = []   # metric consumers (coach, logger)
        self.levels = {"in_db": -120.0, "out_db": -120.0}
        self.calibrating: dict | None = None
        self.dec_sos = signal.butter(8, 7000, fs=self.sr, output="sos")
        self.dec_zi = np.zeros((self.dec_sos.shape[0], 2))

    # ------------------------------------------------------------------ lifecycle
    def start(self, source: str | None = None, path: str | None = None) -> None:
        self.stop()
        self.error = ""
        if source:
            self.source = source
        if self.source == "file" and path:
            self.file_src = FileSource(path, self.sr)
        self.running = True
        self.worker = threading.Thread(target=self._work, daemon=True, name="dsp")
        self.worker.start()
        self.smart.tuner_active = self.tuner.enabled
        self.tuner.start()
        self.hunter.start()
        if self.ear.enabled:
            self.ear.start()
        try:
            if self.source == "device":
                if sd is None:
                    raise RuntimeError("sounddevice not available")
                dev = config.get("audio", "input_device")
                self.in_stream = sd.InputStream(device=dev, channels=1, samplerate=self.sr,
                                                blocksize=self.BLOCK, dtype="float32", callback=self._in_cb)
                self.in_stream.start()
            else:
                self.gen_thread = threading.Thread(target=self._generate, daemon=True, name="gen")
                self.gen_thread.start()
            self._open_output()
        except Exception as e:  # noqa: BLE001
            self.error = f"Audio start failed: {e}"
            self.running = False

    def _open_output(self) -> None:
        if self.out_stream is not None:
            try:
                self.out_stream.stop(); self.out_stream.close()
            except Exception:  # noqa: BLE001
                pass
            self.out_stream = None
        if sd is None or not self.output_enabled:
            return
        if self.source == "sim" and not self.sim_audible:
            return   # never play the test simulator aloud unless explicitly requested this session
        dev = config.get("audio", "output_device")
        try:
            self.out_stream = sd.OutputStream(device=dev, channels=1, samplerate=self.sr,
                                              blocksize=self.BLOCK, dtype="float32", callback=self._out_cb)
            self.out_stream.start()
        except Exception as e:  # noqa: BLE001
            self.error = f"Output device failed: {e}"
            self.out_stream = None

    def set_output_enabled(self, on: bool) -> None:
        self.output_enabled = on
        self.sim_audible = on   # an explicit MONITOR click also allows hearing the simulator
        with self.out_lock:
            self.out_buf.clear()
        self._open_output()

    def stop(self) -> None:
        self.running = False
        for s in (self.in_stream, self.out_stream):
            if s is not None:
                try:
                    s.stop(); s.close()
                except Exception:  # noqa: BLE001
                    pass
        self.in_stream = self.out_stream = None
        if self.worker and self.worker.is_alive():
            self.worker.join(timeout=1)
        if self.gen_thread and self.gen_thread.is_alive():
            self.gen_thread.join(timeout=1)

    # ------------------------------------------------------------------ callbacks
    def _in_cb(self, indata, frames, t, status) -> None:  # noqa: ARG002
        try:
            self.in_q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def _out_cb(self, outdata, frames, t, status) -> None:  # noqa: ARG002
        with self.out_lock:
            if len(self.out_buf) > 8:          # drift guard: drop backlog
                while len(self.out_buf) > 2:
                    self.out_buf.popleft()
            blk = self.out_buf.popleft() if self.out_buf else None
        if blk is None or len(blk) != frames:
            outdata[:, 0] = 0
        else:
            outdata[:, 0] = blk

    def _generate(self) -> None:
        nxt = time.perf_counter()
        dt = self.BLOCK / self.sr
        while self.running:
            src = self.file_src if self.source == "file" and self.file_src else self.sim
            try:
                self.in_q.put(src.read(self.BLOCK), timeout=0.5)
            except queue.Full:
                pass
            nxt += dt
            delay = nxt - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            else:
                nxt = time.perf_counter()

    # ------------------------------------------------------------------ worker
    def _work(self) -> None:
        last_pub = 0.0
        stream_acc: list[np.ndarray] = []
        while self.running:
            try:
                x = self.in_q.get(timeout=0.5)
            except queue.Empty:
                continue
            t_blk = time.perf_counter()
            # speech detector listens to the previous block after buzz / click / out-of-band cleaning (20 ms lag)
            pre = self.chain.pre_nr
            p = self.vad.feed(pre if pre is not None and len(pre) == len(x) else x) if self.vad.ok else None
            self._vad_watchdog(p, x)
            self.chain.vad_prob = self.guide.vad_for_chain(p)
            self.chain.program_prob = self.guide.program_for_chain(self._program_prob(p))
            self.analyzer.vad_prob = self.out_analyzer.vad_prob = p
            self.out_analyzer.ref = self.analyzer.metrics
            out, raw, proc = self.chain.process(x)
            self.analyzer.push_out(out)
            self.out_analyzer.feed(out)
            self.out_hist.append(out.astype(np.float32))     # last 10 s of what you hear (language ID on demand)
            self.tuner.push(x, p)
            self.ear.push(out, raw, p)
            self.hunter.push(x, p)
            out32 = (out * self.monitor_volume).astype(np.float32)
            if self.out_stream is not None:
                with self.out_lock:
                    self.out_buf.append(out32)
            if self.recorder.active:
                self.recorder.write(raw if self.recorder.source == "raw" else proc)
            if self.calibrating is not None:
                self.calibrating["blocks"].append(float(np.sqrt(np.mean(raw**2)) + 1e-9))
            self.levels["in_db"] = float(20 * np.log10(np.max(np.abs(raw)) + 1e-9))
            self.levels["out_db"] = float(20 * np.log10(np.max(np.abs(out)) + 1e-9))

            if self.stream_clients > 0:
                stream_acc.append(out32)
                if len(stream_acc) >= 5:          # ~100 ms packets
                    blk = np.concatenate(stream_acc)
                    stream_acc = []
                    # stateful anti-alias + decimate 48k -> 16k (no packet-edge clicks)
                    f, self.dec_zi = signal.sosfilt(self.dec_sos, blk, zi=self.dec_zi)
                    y = f[::3]
                    self.publish("audio", (np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())

            m = self.analyzer.feed(raw, self.chain.input.clip_frac)
            if m is not None:
                self.smart.update(m)
                for fn in self.listeners:
                    try:
                        fn(m)
                    except Exception:  # noqa: BLE001
                        pass
                now = time.monotonic()
                if now - last_pub > 0.095:
                    last_pub = now
                    snap = self.snapshot(m)
                    self.tape.push(snap)          # rolling 60 s history for log captures
                    self.publish("meters", snap)
            now_g = time.monotonic()
            if now_g - self._guide_t > 1.0:
                self._guide_t = now_g
                try:
                    self.guide.tick((self.hunter.radio_fn() or {}).get("freq_khz"))
                except Exception:  # noqa: BLE001
                    pass
            self._account_load(time.perf_counter() - t_blk, len(x))

    # ------------------------------------------------------------------ real-time load guard
    def _account_load(self, dt: float, n: int) -> None:
        """Fraction of each audio block's real-time budget spent processing it (1.0 = audio glitches).
        Background jobs (SELF-TUNE, hunt experiments, AI EAR, watchdog) check `busy` and skip their turn, and an
        AI denoiser that the CPU can't afford is switched off automatically."""
        load = dt / (n / self.sr)
        self.dsp_load = 0.98 * self.dsp_load + 0.02 * load
        self.dsp_load_peak = max(load, self.dsp_load_peak * 0.999)
        if self.in_q.qsize() > 5:
            self.dsp_backlog += 1
        nr = self.chain.neural
        if nr.enabled and nr.ready:
            self._neural_ms = 0.98 * self._neural_ms + 0.02 * nr.last_ms
            if self.dsp_load > 0.75 and self._neural_ms > 0.25 * n / self.sr * 1000:
                nr.enabled = False
                nr.too_slow = True
                self.smart.event(f"NEURAL NR switched off: it needs {self._neural_ms:.1f} ms of every "
                                 f"{n / self.sr * 1000:.0f} ms audio block on this CPU and the audio was starting to glitch "
                                 f"(load {self.dsp_load * 100:.0f}%). AUTO won't re-enable it; switch it on by hand to retry.")

    @property
    def busy(self) -> bool:
        return self.dsp_load > 0.6 or self.in_q.qsize() > 3

    def _vad_watchdog(self, p: float | None, x: np.ndarray) -> None:
        """Every ~10 s: if the live speech detector has read ~0 for 30 s while program audio is present, check the
        last 4 s independently (fresh detector state on the cleaned audio). If that finds speech, the live
        detector is stuck: replace it and say so in the event feed."""
        self._wd_ring.append(self.chain.pre_nr if self.chain.pre_nr is not None and len(self.chain.pre_nr) == len(x) else x)
        self._wd_vad.append(0.0 if p is None else p)
        self._wd_n += 1
        if self._wd_n % 500 or len(self._wd_vad) < self._wd_vad.maxlen or p is None:
            return
        m = self.analyzer.metrics or {}
        if max(self._wd_vad) > 0.05 or m.get("dropout") or m.get("kind") not in ("noisy", "music", "speech") or self.busy:
            return
        from .vad import StreamingVAD
        if self._wd_checker is None:
            self._wd_checker = StreamingVAD(self.sr)
        probs = self._wd_checker.probs(np.concatenate(list(self._wd_ring)[-200:]))
        self.vad_checks += 1
        if len(probs) and float(np.mean(probs > 0.5)) > 0.25:
            self.vad = StreamingVAD(self.sr)
            self.vad_resets += 1
            self.smart.event(f"SPEECH DETECTOR was stuck at 0 while an independent check heard speech "
                             f"({np.mean(probs > 0.5) * 100:.0f}% of the last 4 s): restarted it (#{self.vad_resets})")

    def _program_prob(self, p: float | None) -> float | None:
        """Speech probability for the leveler / fade EQ. On music stations the VAD never fires, so when the
        analyzer sees steady program (music / noisy program) and no speech for 10 s, treat it as 'program'."""
        if p is None:
            return None
        self.vad_hist.append(p)
        m = self.analyzer.metrics or {}
        if len(self.vad_hist) > 250 and np.mean(np.array(self.vad_hist) > 0.5) < 0.05 \
                and m.get("kind") in ("music", "noisy") and not m.get("dropout"):
            return max(p, 0.7)
        return p

    @staticmethod
    def _learn_on() -> bool:
        from ..advisor.learn import learner
        return learner.enabled

    def smart_state(self) -> dict:
        from ..advisor.learn import learner
        h = self.out_analyzer.metrics or {}
        v = self.vad
        return {"guide": self.guide.state(),
                "performance": {"dsp_load_pct": round(self.dsp_load * 100, 1), "dsp_peak_pct": round(self.dsp_load_peak * 100),
                                "backlog_events": self.dsp_backlog, "busy": self.busy,
                                "neural_ms": round(self._neural_ms, 1), "neural_too_slow": getattr(self.chain.neural, "too_slow", False)},
                "vad_diag": {"ok": v.ok, "error": v.error, "windows": v.windows, "in_db": round(v.in_db, 1),
                             "last_prob": round(v.prob, 3), "smooth": round(v.smooth, 3), "recent_max": round(v.recent_max, 3),
                             "watchdog_checks": self.vad_checks, "watchdog_resets": self.vad_resets,
                             "input": "pre-NR cleaned signal"},
                "hunt": self.hunter.enabled, "hunt_apply": self.hunter.apply, "hunter": self.hunter.state,
                "hunt_history": list(self.hunter.history)[:5],
                "self_tune": self.tuner.enabled, "lookahead": self.chain.lookahead_on,
                "lookahead_ms": self.chain.lookahead_ms, "learn": learner.enabled, "ai_ear": self.ear.enabled,
                "vad_ok": self.vad.ok, "vad_error": self.vad.error,
                "tuner": self.tuner.last, "ear": self.ear.last, "ear_status": self.ear.status,
                "neural_ready": self.chain.neural.ready, "latency_ms": round(self.chain.latency() / self.sr * 1000),
                "heard": {k: h.get(k) for k in ("sqi", "snr_db", "mod_db", "hum_db", "impulse_rate", "kind", "speech_frac")}}

    def set_smart(self, **kw) -> dict:
        from ..advisor.learn import learner
        if "self_tune" in kw:
            self.tuner.enabled = bool(kw["self_tune"])
            self.smart.tuner_active = self.tuner.enabled
        if "lookahead" in kw:
            self.chain.lookahead_on = bool(kw["lookahead"])
        if "learn" in kw:
            learner.enabled = bool(kw["learn"])
        if "ai_ear" in kw:
            self.ear.enabled = bool(kw["ai_ear"])
            if self.ear.enabled:
                self.ear.start()
        if "hunt" in kw:
            self.hunter.enabled = bool(kw["hunt"])
            if not self.hunter.enabled:
                self.hunter.release_hold("hunt switched off")
        if "hunt_apply" in kw:
            self.hunter.apply = bool(kw["hunt_apply"])
        config.update({"smart": {"self_tune": self.tuner.enabled, "lookahead": self.chain.lookahead_on,
                                 "learn": learner.enabled, "ai_ear": self.ear.enabled,
                                 "hunt": self.hunter.enabled, "hunt_apply": self.hunter.apply}})
        return self.smart_state()

    def snapshot(self, m: dict | None = None) -> dict:
        h = self.out_analyzer.metrics or {}
        return {
            "type": "meters",
            "heard": {k: h.get(k) for k in ("sqi", "snr_db", "mod_db", "hum_db", "impulse_rate", "kind", "speech_frac", "snr_src")},
            "vad": self.chain.vad_prob,
            "smartear": {"self_tune": self.tuner.enabled, "lookahead": self.chain.lookahead_on, "ai_ear": self.ear.enabled,
                         "learn": self._learn_on(), "hunt": self.hunter.enabled, "hunt_apply": self.hunter.apply,
                         "dsp_load_pct": round(self.dsp_load * 100), "busy": self.busy,
                         "guide": self.guide.state(),
                         "hunter": self.hunter.state,
                         "tuner": self.tuner.last, "ear": self.ear.last, "ear_status": self.ear.status,
                         "latency_ms": round(self.chain._lat / self.sr * 1000), "vad_ok": self.vad.ok},
            "metrics": m or self.analyzer.metrics,
            "spectrum": self.analyzer.spectrum_for_ui(),          # what the radio sends (input)
            "out_spectrum": self.analyzer.out_spectrum_for_ui(),  # what you hear (after the rack / RAW)
            "floor": self.analyzer.floor_for_ui(),                # per-frequency noise floor
            "filter_db": [round(float(v), 1) for v in self.chain.response_db(self.analyzer.ui_freqs())],
            "spec_fmax": self.analyzer.UI_FMAX,
            "rack": self.chain.status(),
            "smart": self.smart.state(),
            "raw_mode": self.chain.raw_mode,
            "gain_match": self.chain.gain_match,
            "levels": self.levels,
            "recording": {"active": self.recorder.active, "elapsed": round(self.recorder.elapsed(), 1),
                          "file": self.recorder.path.name if self.recorder.path and self.recorder.active else None},
            "source": self.source,
            "running": self.running,
            "error": self.error,
            "nr_learn": self.chain.nr.learn_req,
        }

    # ------------------------------------------------------------------ calibration
    def calibrate(self, seconds: float = 3.0) -> dict:
        self.calibrating = {"blocks": []}
        time.sleep(seconds)
        vals = np.array(self.calibrating["blocks"] or [1e-9])
        self.calibrating = None
        rms_db = float(20 * np.log10(np.median(vals)))
        peak_db = float(20 * np.log10(np.max(vals)))
        return {"median_rms_db": round(rms_db, 1), "max_rms_db": round(peak_db, 1),
                "advice": ("Level too hot — lower radio volume or input gain" if peak_db > -6 else
                           "Level too low — raise radio volume (aim for -20 dBFS speech)" if rms_db < -45 else
                           "Level looks good")}
