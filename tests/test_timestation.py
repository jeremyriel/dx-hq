"""Time-station model and lock on synthetic WWV / WWVH / CHU (formats per NIST / NRC)."""
import math
import time

import numpy as np

from dxhq.audio import timestation as ts

SR = 16000


def station_audio(key: str, t_start: float, secs: float, delay_s: float = 0.037, snr_db: float = 0.0,
                  seed: int = 0, level: float = 0.3) -> np.ndarray:
    """What the radio's AM audio would carry: ticks with their 40 ms guard silence, minute marks, scheduled tones.
    `t_start` is station UTC of the first sample *before* the propagation delay."""
    st = ts.STATIONS[key]
    n = int(secs * SR)
    t = t_start - delay_s + np.arange(n) / SR          # station time of each received sample
    s_in = np.mod(t, 60.0)
    sec = np.floor(s_in).astype(int)
    frac = s_in - sec
    minute = np.array([time.gmtime(math.floor(x)).tm_min for x in t[:: SR]])
    minute = np.repeat(minute, SR)[:n] if len(minute) * SR >= n else np.resize(minute, n)
    y = np.zeros(n)
    # tone per schedule, seconds 1-45, silenced 10 ms before / 25 ms after each tick
    for i0 in range(0, n, SR):
        i1 = min(n, i0 + SR)
        m = int(minute[i0])
        f = ts.tone_at(key, m, 1)
        if f:
            seg = slice(i0, i1)
            on = (s_in[seg] >= st["tone_s"][0]) & (s_in[seg] < st["tone_s"][1])
            guard = (frac[seg] > 0.990) | (frac[seg] < 0.030)
            y[seg] += np.where(on & ~guard, 0.5 * np.sin(2 * np.pi * f * t[seg]), 0.0)
    # ticks and minute mark
    tick_len = np.array([ts.tick_ms(key, int(x)) / 1000.0 for x in sec])
    mark = sec == 0
    length = np.where(mark, st["mark_ms"] / 1000.0, tick_len)
    on = (frac < length) & np.array([ts.ticks_here(key, int(x)) or x == 0 for x in sec])
    y += np.where(on, np.sin(2 * np.pi * st["tick_hz"] * t), 0.0)
    y *= level / (np.sqrt(np.mean(y ** 2)) + 1e-12)
    noise = np.random.default_rng(seed).normal(0, 1, n)
    noise *= level / np.sqrt(np.mean(noise ** 2)) * 10 ** (-snr_db / 20)
    return (y + noise).astype(np.float32)


T0 = 1797742800.0 + 13 * 60 + 5.0            # a WWV 600 Hz / WWVH 500 Hz minute (13), 5 s in


def run_lock(audio, t_end, freq=10000, steps=1):
    lk = ts.TimeLock()
    st = None
    for _ in range(steps):
        st = lk.update(audio, t_end, freq)
    return lk, st


def test_schedule_tables_match_nist_counts():
    assert sum(1 for f in ts.WWV_TONES.values() if f == 500) == 20
    assert sum(1 for f in ts.WWV_TONES.values() if f == 600) == 22
    assert sum(1 for f in ts.WWVH_TONES.values() if f == 500) == 26
    assert sum(1 for f in ts.WWVH_TONES.values() if f == 600) == 20
    for m in (0, 29, 30, 59):
        assert m not in ts.WWV_TONES and m not in ts.WWVH_TONES
    assert ts.tone_at("wwv", 2, hour=0) is None and ts.tone_at("wwv", 2, hour=5) == 440


def test_segments_follow_the_broadcast_format():
    base = 1797742800.0                         # 00 s of an hour
    assert ts.segment("wwv", base + 0.3)["kind"] == "hour_mark"
    assert ts.segment("wwv", base + 4 * 60 + 10)["tone"] == 500
    assert ts.segment("wwv", base + 4 * 60 + 53)["kind"] == "voice"
    assert ts.segment("wwvh", base + 4 * 60 + 46)["kind"] == "voice"
    assert ts.segment("wwv", base + 30 * 60 + 20)["kind"] == "id"
    assert ts.segment("wwvh", base + 59 * 60 + 20)["kind"] == "id"
    assert ts.segment("chu", base + 5 * 60 + 33)["kind"] == "fsk"
    assert ts.segment("chu", base + 5 * 60 + 55)["kind"] == "id"
    assert ts.stations_on(5000) == ["wwv", "wwvh"] and ts.stations_on(7850) == ["chu"] and ts.stations_on(9580) == []


def test_lock_finds_wwv_phase_within_2_ms_under_noise():
    secs = 30.0
    a = station_audio("wwv", T0, secs, delay_s=0.037, snr_db=-6)
    lk, st = run_lock(a, T0 + secs, steps=3)
    assert st["locked"] and st["station"] == "wwv", st
    assert abs(st["phase_ms"] - 37) <= 2, st


def test_lock_tells_wwvh_from_wwv():
    secs = 30.0
    a = station_audio("wwvh", T0, secs, delay_s=0.012, snr_db=-6, seed=3)
    lk, st = run_lock(a, T0 + secs, steps=3)
    assert st["station"] == "wwvh", st
    assert abs(st["phase_ms"] - 12) <= 2


def test_chu_long_pulses():
    secs = 30.0
    t0 = 1797742800.0 + 7 * 60 + 2.0
    a = station_audio("chu", t0, secs, delay_s=0.021, snr_db=-6, seed=5)
    lk, st = run_lock(a, t0 + secs, freq=7850, steps=2)
    assert st["station"] == "chu" and st["locked"]
    assert abs(st["phase_ms"] - 21) <= 3


def test_second_numbering_comes_from_the_signal_not_the_pc_clock():
    """PC clock 3.7 s fast: the fold says 700 ms; the minute mark and the missing 29 / 59 ticks say +3 s."""
    secs = 60.0
    t_station0 = 1797742800.0 + 21 * 60 + 40.0     # covers the minute mark at :22:00 and second 59 / 29
    a = station_audio("wwv", t_station0, secs, delay_s=0.0, snr_db=0, seed=7)
    pc_end = t_station0 + secs + 3.7
    lk = ts.TimeLock()
    for _ in range(4):
        st = lk.update(a, pc_end, 10000)
    assert abs(st["phase_ms"] - 700) <= 2, st
    assert st["clock_s"] == 3 and st["clock_conf"] >= 0.5, st
    seg = ts.segment("wwv", lk.station_time(pc_end))
    assert seg["minute"] == 22 and abs(seg["second"] - 40.0) < 0.05


def test_noise_alone_does_not_lock():
    a = (np.random.default_rng(11).normal(0, 0.3, int(30 * SR))).astype(np.float32)
    lk, st = run_lock(a, T0 + 30, steps=3)
    assert not st["locked"]


def test_transcript_id_matching():
    assert ts.matches_id("This is radio station WWV Fort Collins Colorado") == "wwv"
    assert ts.matches_id("radio station W W V H Kauai Hawaii") == "wwvh"
    assert ts.matches_id("CHU Canada heure normale de l'Est") == "chu"
    assert ts.matches_id("and now the news") is None


# ------------------------------------------------------------------------------------- TIME FILTER (DSP block)
def _run_filter(tf, x, t0, sr=48000, blk=960):
    out = []
    for i in range(0, len(x) - blk + 1, blk):
        out.append(tf.process(x[i:i + blk], t0 + i / sr))
    return np.concatenate(out)


def _locked_filter(mode="strict", offset=0.0):
    from dxhq.audio.dsp import TimeFilter
    tf = TimeFilter(48000)
    tf.enabled = True
    tf.params["mode"] = mode
    tf.set_lock("wwv", offset, True)
    return tf


def test_time_filter_strict_lifts_the_tone_20_db_above_the_hiss():
    sr = 48000
    t0 = 1797742800.0 + 4 * 60 + 10.0          # WWV minute 4: 500 Hz tone, seconds 1-45
    n = 6 * sr
    t = t0 + np.arange(n) / sr
    tone = 0.1 * np.sin(2 * np.pi * 500 * t)
    noise = np.random.default_rng(1).normal(0, 0.1, n)
    yt = _run_filter(_locked_filter(), tone, t0)[sr:]       # skip the filters' settling
    yn = _run_filter(_locked_filter(), noise, t0)[sr:]
    gain_db = 10 * np.log10(np.mean(yt ** 2) / np.mean(yn ** 2)) - 10 * np.log10(np.mean(tone ** 2) / np.mean(noise ** 2))
    assert gain_db >= 20, gain_db


def test_time_filter_is_silent_between_ticks_and_passes_the_voice():
    sr = 48000
    t0 = 1797742800.0 + 9 * 60 + 10.0          # WWV minute 9: no tone, ticks only
    noise = np.random.default_rng(2).normal(0, 0.1, 4 * sr)
    y = _run_filter(_locked_filter(), noise, t0)
    frac = np.mod(t0 + np.arange(len(y)) / sr, 1.0)
    between = (frac > 0.1) & (frac < 0.9)
    assert 10 * np.log10((np.mean(y[between] ** 2) + 1e-20) / np.mean(noise[between] ** 2)) <= -30
    tv = 1797742800.0 + 4 * 60 + 53.2          # WWV voice slot
    yv = _run_filter(_locked_filter(), noise, tv)
    fv = np.mod(tv + np.arange(len(yv)) / sr, 1.0)
    away = (fv > 0.05) & (fv < 0.95)
    assert np.allclose(yv[away], noise[: len(yv)][away])                     # voice passes untouched…
    assert np.max(np.abs(yv[(fv > 0.0005) & (fv < 0.004)])) == 0.0            # …except a hole at each tick


def test_time_filter_opens_without_a_lock():
    from dxhq.audio.dsp import TimeFilter
    tf = TimeFilter(48000)
    tf.enabled = True
    x = np.random.default_rng(3).normal(0, 0.1, 960)
    assert np.array_equal(tf.process(x, 1797742800.0 + 610.0), x)            # never locked
    tf.set_lock("wwv", 0.0, True)
    tf.set_lock("wwv", 0.0, False)
    tf.t_lock -= 11.0                                                        # lost > 10 s ago
    assert np.array_equal(tf.process(x, 1797742800.0 + 610.0), x)


def test_time_filter_cuts_the_tone_around_each_tick_like_the_station():
    """WWV silences its tone from 10 ms before to 25 ms after every tick: the gap that makes the tick a 'tock'.
    The narrow tone filter rings through it, so the TIME FILTER must cut it again."""
    sr = 48000
    t0 = 1797742800.0 + 4 * 60 + 10.0          # WWV minute 4: 500 Hz tone
    n = 5 * sr
    tone = 0.1 * np.sin(2 * np.pi * 500 * (t0 + np.arange(n) / sr))
    y = _run_filter(_locked_filter(), tone, t0)[sr:]
    frac = np.mod(t0 + sr / sr + np.arange(len(y)) / sr, 1.0)
    pos = np.where(frac > 0.98, frac - 1.0, frac)
    gap = (pos > -0.007) & (pos < 0.027)
    tone_on = (pos > 0.1) & (pos < 0.9)
    depth = 10 * np.log10((np.mean(y[gap] ** 2) + 1e-20) / np.mean(y[tone_on] ** 2))
    assert depth <= -20, depth


def _time_chain():
    from dxhq.audio.dsp import Chain
    ch = Chain(48000)
    for k, b in ch.blocks.items():
        b.enabled, b.auto = False, False
    ch.blocks["timef"].enabled = True
    ch.blocks["timef"].set_lock("wwv", 0.0, True)
    ch.raw_mode, ch.mix, ch.gain_match = False, 0.0, False
    ch.input.auto = False
    ch.vad_prob = 0.1
    return ch


def _run_chain(ch, x, t0, blk=960):
    ch.t_next = t0
    return np.concatenate([ch.process(x[i:i + blk])[2] for i in range(0, len(x), blk)])


def test_announcement_gets_real_noise_reduction_after_strict_silence():
    """Before: NR sat after the TIME FILTER, learned 'noise' from its silence between ticks (≈ 0) and then did
    nothing to the hiss when the voice window opened. Now it learns from the audio before the filter."""
    sr = 48000
    t0 = 1797742800.0 + 4 * 60 + 40.0          # tone to 45 s, ticks only, then the voice slot (52.5 s)
    x = np.random.default_rng(5).normal(0, 0.05, 20 * sr)
    ch = _time_chain()
    ch.blocks["nr"].enabled = True
    y = _run_chain(ch, x, t0)
    lat = ch.latency()
    ts_ = t0 + (np.arange(len(y)) - lat) / sr
    sec = np.mod(ts_, 60)
    frac = np.mod(ts_, 1.0)
    voice = (sec > 54) & (sec < 58) & (frac > 0.05) & (frac < 0.95)
    xin = x[np.clip(np.arange(len(y)) - lat, 0, len(x) - 1)]
    atten = 10 * np.log10(np.mean(y[voice] ** 2) / np.mean(xin[voice] ** 2))
    assert atten <= -8, atten


def test_noise_reduction_leaves_the_clean_tone_alone_while_the_filter_gates():
    sr = 48000
    t0 = 1797742800.0 + 4 * 60 + 5.0
    n = 8 * sr
    rng = np.random.default_rng(6)
    x = 0.1 * np.sin(2 * np.pi * 500 * (t0 + np.arange(n) / sr)) + rng.normal(0, 0.05, n)
    a = _time_chain()
    a.blocks["nr"].enabled = True
    b = _time_chain()
    ya, yb = _run_chain(a, x, t0)[2 * sr:], _run_chain(b, x, t0)[2 * sr:]
    assert abs(10 * np.log10(np.mean(ya ** 2) / np.mean(yb ** 2))) < 0.5
