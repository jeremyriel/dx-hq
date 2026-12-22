"""Audio engine: capture -> DSP chain -> PC speakers + browser stream + recorder + analysis."""
from __future__ import annotations

import os
import queue
import sys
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
    METERS_HZ = 5      # UI snapshot rate (web/js/receive.js METERS_HZ must match)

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
        self.dsp_cpu = 0.0               # same, counting only CPU time the audio thread itself used (rest = waiting)
        self.stage_ms: dict[str, float] = {}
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
        self.hunter.explore = bool(sm.get("hunt_explore", True))
        self.hunter.reacquire = bool(sm.get("reacquire", True))
        self.hunter.drift.enabled = bool(sm.get("drift", True))
        self.hunter.memory.enabled = bool(sm.get("memory", True))
        self.tuner.enabled = bool(sm.get("self_tune", True))
        self.chain.lookahead_on = bool(sm.get("lookahead", True))
        self.ear.enabled = bool(sm.get("ai_ear", False))
        from .smart import SmartRack
        self.smart = SmartRack(self.chain)
        from .guide import Guide
        self.guide = Guide(self)            # operator hints (I HEAR SPEECH) and BETTER / WORSE feedback
        from .voicecap import VoiceCapture
        self.voicecap = VoiceCapture(self)  # station-ID / announcement capture → Recordings + transcript
        self._guide_t = 0.0
        self._tape_t = self._tape_slow_t = 0.0
        self.has_clients = lambda: True    # app.py wires this to "a browser is connected"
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
        self._listen_q: deque = deque(maxlen=50)
        self._listen_ev = threading.Event()
        threading.Thread(target=self._listen_loop, daemon=True, name="listeners").start()
        self.levels = {"in_db": -120.0, "out_db": -120.0}
        self.calibrating: dict | None = None
        self.dec_sos = signal.butter(8, 7000, fs=self.sr, output="sos")
        self.dec_zi = np.zeros((self.dec_sos.shape[0], 2))
        from .voicing import Voicing
        self.voicing = Voicing(wait_cal=False)            # SPEECH PATTERN pitch tracker (16 kHz, one FFT per block)
        self.voicing_on = True
        self._vzi = np.zeros((self.dec_sos.shape[0], 2))
        self._vphase = 0
        self._vpat_n = 0
        self.vpat: dict = {}

    def _listen_loop(self) -> None:
        """Hands each analysis frame to the listeners (the coach) off the audio thread: the coach's rules,
        trend and knob detection are plain Python and share a lock with the web requests."""
        while True:
            self._listen_ev.wait()
            self._listen_ev.clear()
            while self._listen_q:
                m = self._listen_q.popleft()
                for fn in list(self.listeners):
                    try:
                        fn(m)
                    except Exception:  # noqa: BLE001
                        pass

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
    @staticmethod
    def _raise_thread_priority() -> None:
        """The audio thread runs above normal priority: on a busy PC (browser, chat apps, games) the OS then
        schedules it first, so a block never waits behind other programs.
        The whole server process also goes to ABOVE_NORMAL: the audio thread shares Python's interpreter lock with
        the hunter / web threads, and when one of those holds the lock and gets pre-empted by a browser or chat app
        at normal priority, the audio thread waits too (priority inversion). Above-normal (not HIGH / realtime)
        keeps the mouse, the browser and the OS responsive. The hunt worker process lowers itself to below-normal."""
        try:
            if sys.platform == "win32" and os.environ.get("DXHQ_PRIORITY", "1") != "0":
                import ctypes
                k = ctypes.windll.kernel32
                k.SetPriorityClass(k.GetCurrentProcess(), 0x8000)  # ABOVE_NORMAL_PRIORITY_CLASS
                k.SetThreadPriority(k.GetCurrentThread(), 2)      # THREAD_PRIORITY_HIGHEST (not time-critical)
        except Exception:  # noqa: BLE001
            pass

    def _work(self) -> None:
        self._raise_thread_priority()
        last_pub = 0.0
        stream_acc: list[np.ndarray] = []
        while self.running:
            try:
                x = self.in_q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                last_pub, stream_acc = self._work_block(x, last_pub, stream_acc)
            except Exception as e:  # noqa: BLE001 - one bad block must never kill the audio thread
                self._block_error(e)

    def _sample_clock(self, n: int) -> float:
        """Epoch time of this block's first sample: counted in samples (steady, no scheduler jitter), pulled gently
        toward the wall clock, re-anchored if it is off by > 250 ms (stream restart, dropped audio). The TIME FILTER
        and the time-station lock both use it, so their timing agrees to the sample."""
        now = time.time()
        start = now - n / self.sr
        clk = getattr(self, "_clk", None)
        if clk is None or abs(start - clk) > 0.25:
            clk = start
        else:
            clk += 0.002 * (start - clk)
        self._clk = clk + n / self.sr
        return clk

    def _block_error(self, e: Exception) -> None:
        """Drop the block, keep the audio running; report each distinct error once (console + event log)."""
        msg = f"{type(e).__name__}: {e}"
        self.dsp_errors = getattr(self, "dsp_errors", 0) + 1
        seen = self.__dict__.setdefault("_dsp_err_seen", set())
        if msg not in seen and len(seen) < 20:
            seen.add(msg)
            import traceback
            print(f"[DX-HQ] audio block dropped (audio keeps running): {msg}", flush=True)
            traceback.print_exc()
            try:
                self.smart.event(f"AUDIO: one block dropped after an error ({msg[:120]}); audio kept running")
            except Exception:  # noqa: BLE001
                pass

    def _work_block(self, x: np.ndarray, last_pub: float, stream_acc: list) -> tuple[float, list]:
        t_blk = time.perf_counter()
        c_blk = time.thread_time()
        st = self._stage
        # speech detector listens to the previous block after buzz / click / out-of-band cleaning (20 ms lag)
        pre = self.chain.pre_nr
        src = pre if pre is not None and len(pre) == len(x) else x
        p_sil = self.vad.feed(src) if self.vad.ok else None
        self._vad_watchdog(p_sil, x)
        p_gap, p = self._voicing(src, p_sil)
        self._speech_handoff()
        # pause suppression wants the detectors' raw view (Silero's smoothed value lingers ~300 ms after each word)
        raw_sil = self.vad.prob if self.vad.ok else None
        self.chain.gate_prob = max(raw_sil or 0.0, self.voicing.prob) if (raw_sil is not None or self.voicing_on) else None
        self.chain.vad_prob = self.guide.vad_for_chain(p_gap)
        self.chain.program_prob = self.guide.program_for_chain(self._program_prob(p))
        st("vad", t_blk)
        self.analyzer.vad_prob = self.out_analyzer.vad_prob = p
        self.out_analyzer.ref = self.analyzer.metrics
        t_blk0 = self._sample_clock(len(x))
        self.chain.t_next = t_blk0
        t = time.perf_counter()
        out, raw, proc = self.chain.process(x)
        t = st("chain", t)
        self.analyzer.push_out(out)
        self.out_analyzer.feed(out)
        t = st("out_analyzer", t)
        self.out_hist.append(out.astype(np.float32))     # last 10 s of what you hear (language ID on demand)
        self.tuner.push(x, p)
        t = st("tuner", t)
        self.ear.push(out, raw, p)
        t = st("ear", t)
        self.hunter.push(x, p, t_end=t_blk0 + len(x) / self.sr, out=out)
        t = st("hunter_push", t)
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

        t = st("out_stream_rec", t)
        m = self.analyzer.feed(raw, self.chain.input.clip_frac)
        t = st("analyzer", t)
        if m is not None:
            self.smart.update(m)
            if self.listeners:                # coach etc. run on their own thread, never on the audio deadline
                self._listen_q.append(m)
                self._listen_ev.set()
            now = time.monotonic()
            if now - self._tape_t > 0.095:    # rolling 60 s history for log captures (10 rows/s, slim)
                slow = now - self._tape_slow_t > 1.0      # floor + filter shape: once a second is plenty
                if slow:
                    self._tape_slow_t = now
                self.tape.push({"spectrum": self.analyzer.spectrum_for_ui(), "out_spectrum": self.analyzer.out_spectrum_for_ui(),
                                "metrics": m, "raw_mode": self.chain.raw_mode, "source": self.source,
                                "spec_fmax": self.analyzer.UI_FMAX,
                                **({"floor": self.analyzer.floor_for_ui(),
                                    "filter_db": [round(float(v), 1) for v in self.chain.response_db(self.analyzer.ui_freqs())]}
                                   if slow else {})})
            # the full UI snapshot (rack, guide, hunt, spectra, filter shape) goes out at METERS_HZ and only while
            # a browser is connected: building + JSON-encoding + drawing it 10x/s cost more than the audio itself
            if now - last_pub > 1.0 / self.METERS_HZ - 0.005 and self.has_clients():
                last_pub = now
                self.publish("meters", self.snapshot(m))
        t = st("smart_meters", t)
        now_g = time.monotonic()
        if now_g - self._guide_t > 1.0:
            self._guide_t = now_g
            try:
                self.guide.tick((self.hunter.radio_fn() or {}).get("freq_khz"))
            except Exception:  # noqa: BLE001
                pass
        st("guide", t)
        self._account_load(time.perf_counter() - t_blk, len(x), time.thread_time() - c_blk)
        return last_pub, stream_acc

    # ------------------------------------------------------------------ real-time load guard
    def _stage(self, name: str, t0: float) -> float:
        """Per-stage wall time of the audio block (ms, EMA) for /api/smart performance.stages_ms."""
        t = time.perf_counter()
        d = self.stage_ms
        d[name] = 0.98 * d.get(name, (t - t0) * 1000) + 0.02 * (t - t0) * 1000
        return t

    def _account_load(self, dt: float, n: int, cpu: float | None = None) -> None:
        """Fraction of each audio block's real-time budget spent processing it (1.0 = audio glitches).
        Background jobs (SELF-TUNE, hunt experiments, AI EAR, watchdog) check `busy` and skip their turn, and an
        AI denoiser that the CPU can't afford is switched off automatically."""
        load = dt / (n / self.sr)
        self.dsp_load = 0.98 * self.dsp_load + 0.02 * load
        if cpu is not None:     # CPU time this thread really used (coarse clock, but the EMA averages it out)
            self.dsp_cpu = 0.98 * self.dsp_cpu + 0.02 * cpu / (n / self.sr)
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
        """Audio is actually falling behind: blocks queue up, or processing really eats most of each block.
        Wall-clock load alone is not used at 60% any more: on a busy PC the OS (and other threads holding the GIL)
        stretch the measured time while the audio still keeps up, and background work then never got a turn."""
        return self.in_q.qsize() > 3 or self.dsp_load > 0.85 or self.dsp_cpu > 0.6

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

    def _voicing(self, src: np.ndarray, p_sil: float | None) -> tuple[float | None, float | None]:
        """SPEECH PATTERN: the pitch tracker hears voiced sound by its harmonics well below the SNR where the speech
        detector gives up. Returns (p_gap, p_speech):
          p_gap    = 'something harmonic is here' (speech OR music): noise reduction must not learn it as noise,
                     the leveler must not treat it as a pause;
          p_speech = speech for the meters / content type / SELF-TUNE / hunt: the tracker counts fully only when its
                     phrase pattern looks like talking (gliding pitch, syllable rhythm), not held notes."""
        if not self.voicing_on:
            return p_sil, p_sil
        f, self._vzi = signal.sosfilt(self.dec_sos, src, zi=self._vzi)
        dec = self.sr // 16000
        d = f[self._vphase::dec]
        self._vphase = (self._vphase - len(src)) % dec
        pv = self.voicing.feed16(d)
        self._vpat_n += 1
        if self._vpat_n >= 50:                          # phrase pattern once a second
            self._vpat_n = 0
            self.vpat = self.voicing.pattern(6.0)
        vp = self.vpat or {}
        sp, mu = float(vp.get("speech") or 0.0), float(vp.get("music") or 0.0)
        w = 1.0 if sp >= max(0.3, mu) else 0.6 if mu < 0.5 else 0.2
        if p_sil is None:
            return pv, pv * w
        p_speech = max(p_sil, pv * w)
        if mu >= 0.5 and mu > sp:        # a clear music pattern: Silero also fires on sung vocals, that isn't talk
            p_speech = min(p_speech, 0.3)
        return max(p_sil, pv), p_speech

    def _speech_handoff(self) -> None:
        """SPEECH PATTERN -> speech isolation. Noise reduction gets the tracked pitch for its HARMONIC COMB (how sure,
        and how much is music: the comb would strip it); the leveler suppresses the pauses only while a station is
        talking; every 10 s NR's per-frequency weighting follows where the voice stands above the pauses."""
        nr, ch, g = self.chain.nr, self.chain, self.guide
        vp = self.vpat or {}
        sp, mu = float(vp.get("speech") or 0.0), float(vp.get("music") or 0.0)
        hint = g.mode if g.hinted else None
        if not self.voicing_on or hint == "time":
            nr.f0, nr.vconf, ch.speech_mode, nr.shape_w = 0.0, 0.0, False, None
            return
        music = 1.0 if hint == "music" else mu
        talking = hint == "speech" or (sp >= 0.4 and sp >= mu)
        nr.f0 = self.voicing.f0
        nr.vconf = self.voicing.prob * (1.0 if talking else 0.5)
        nr.music = music
        ch.speech_mode = bool(talking and music < 0.5)
        self._shape_n = getattr(self, "_shape_n", 0) + 1
        if self._shape_n >= 500:                          # every ~10 s
            self._shape_n = 0
            ex = self.analyzer.speech_excess() if ch.speech_mode and not nr.params.get("focus_relief") else None
            if ex is None:
                nr.shape_w = None
            else:
                fa = np.arange(len(ex)) * self.analyzer.df
                e = np.interp(nr.freqs, fa, ex)
                # voice ≥ 10 dB over the pauses: NR 30 % lighter; ≤ 2 dB (only static there): 30 % harder
                w = np.interp(e, [2.0, 10.0], [1.3, 0.7])
                w[(nr.freqs < 150) | (nr.freqs > 5500)] = 1.0
                nr.shape_w = w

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
                                "neural_ms": round(self._neural_ms, 1), "neural_too_slow": getattr(self.chain.neural, "too_slow", False),
                                "blocks_ms": {k: round(v, 2) for k, v in sorted(self.chain.block_ms.items(), key=lambda kv: -kv[1])},
                                "stages_ms": {k: round(v, 2) for k, v in sorted(self.stage_ms.items(), key=lambda kv: -kv[1])},
                                "dsp_cpu_pct": round(self.dsp_cpu * 100, 1),
                                "dsp_errors": getattr(self, "dsp_errors", 0)},
                "vad_diag": {"ok": v.ok, "error": v.error, "windows": v.windows, "in_db": round(v.in_db, 1),
                             "last_prob": round(v.prob, 3), "smooth": round(v.smooth, 3), "recent_max": round(v.recent_max, 3),
                             "watchdog_checks": self.vad_checks, "watchdog_resets": self.vad_resets,
                             "input": "pre-NR cleaned signal"},
                "hunt": self.hunter.enabled, "hunt_apply": self.hunter.apply, "hunt_explore": self.hunter.explore,
                "drift": self.hunter.drift.enabled, "reacquire": self.hunter.reacquire,
                "memory": self.hunter.memory.enabled, "memory_state": self.hunter.memory.state(),
                "voicing": {"p": round(self.voicing.prob, 2), "f0": round(self.voicing.f0, 1) or None,
                            "kind": (self.analyzer.metrics or {}).get("kind"), **(self.vpat or {})},
                "hunter": self.hunter.state, "timelock": self.hunter.timelock.state,
                "drift_state": self.hunter.drift.state(), "reacquire_state": self.hunter.reacq_state(),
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
        if "hunt_explore" in kw:
            self.hunter.explore = bool(kw["hunt_explore"])
        if "drift" in kw:
            self.hunter.drift.enabled = bool(kw["drift"])
        if "memory" in kw:
            self.hunter.memory.enabled = bool(kw["memory"])
        if "reacquire" in kw:
            self.hunter.reacquire = bool(kw["reacquire"])
            if not self.hunter.reacquire and self.hunter.ride:
                self.hunter._ride_end("re-acquire switched off")
        config.update({"smart": {"self_tune": self.tuner.enabled, "lookahead": self.chain.lookahead_on,
                                 "learn": learner.enabled, "ai_ear": self.ear.enabled,
                                 "hunt": self.hunter.enabled, "hunt_apply": self.hunter.apply,
                                 "hunt_explore": self.hunter.explore, "drift": self.hunter.drift.enabled,
                                 "reacquire": self.hunter.reacquire, "memory": self.hunter.memory.enabled}})
        return self.smart_state()

    def snapshot(self, m: dict | None = None) -> dict:
        h = self.out_analyzer.metrics or {}
        return {
            "type": "meters",
            "heard": {k: h.get(k) for k in ("sqi", "snr_db", "mod_db", "hum_db", "impulse_rate", "kind", "speech_frac", "snr_src")},
            "vad": self.chain.vad_prob,
            "voicing": {"p": round(self.voicing.prob, 2), "f0": round(self.voicing.f0, 1) or None, **(self.vpat or {})},
            "smartear": {"self_tune": self.tuner.enabled, "lookahead": self.chain.lookahead_on, "ai_ear": self.ear.enabled,
                         "learn": self._learn_on(), "hunt": self.hunter.enabled, "hunt_apply": self.hunter.apply,
                         "hunt_explore": self.hunter.explore, "drift": self.hunter.drift.enabled,
                         "reacquire": self.hunter.reacquire,
                         "memory": self.hunter.memory.enabled, "memory_state": self.hunter.memory.state(),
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
