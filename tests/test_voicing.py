"""SPEECH PATTERN (dxhq/audio/voicing.py): a voice is found by its gliding harmonic pitch; static, crackle, whistles
and steady notes are not taken for one."""
import numpy as np
import pytest
from scipy import signal

SR = 16000


def voice(secs=12.0, f0=120.0, seed=0):
    """Synthetic talker: glottal pulses with gliding intonation, vowel formants per syllable (~4 / s), phrase pauses."""
    r = np.random.default_rng(seed)
    n = int(secs * SR)
    gate, vid, i, left = np.zeros(n), np.zeros(n, int), 0, 2.5
    while i < n:
        j = min(n, i + int(r.uniform(0.12, 0.3) * SR))
        gate[i:j] = np.sin(np.linspace(0, np.pi, j - i)) ** 0.5
        vid[i:j] = r.integers(0, 5)
        gap = r.uniform(0.04, 0.12)
        left -= (j - i) / SR + gap
        if left <= 0:
            gap, left = gap + r.uniform(0.3, 0.8), r.uniform(1.5, 3.5)
        i = j + int(gap * SR)
    slow = signal.sosfilt(signal.butter(2, 3, fs=SR, output="sos"), r.normal(0, 1, n))
    f = f0 * 2 ** (0.25 * slow / (np.std(slow) + 1e-9))
    pulses = (np.diff(np.floor(np.cumsum(f / SR)), prepend=0) > 0).astype(float)
    src = np.diff(signal.lfilter([1.0], [1, -0.97], pulses), prepend=0)
    forms = [(730, 1090, 2440), (270, 2290, 3010), (300, 870, 2240), (530, 1840, 2480), (570, 840, 2410)]
    banks = [sum(signal.sosfilt(signal.butter(2, [fc - bw, fc + bw], "bandpass", fs=SR, output="sos"), src)
                 for fc, bw in zip(fm, (80, 100, 120))) for fm in forms]
    sel = np.zeros((5, n))
    sel[vid, np.arange(n)] = 1.0
    sel = signal.sosfiltfilt(signal.butter(2, 40, fs=SR, output="sos"), sel, axis=1)
    y = sum(sel[k] * banks[k] for k in range(5)) * gate
    return y / np.sqrt(np.mean(y[gate > 0.2] ** 2))


def hiss(n, seed=1, crackle=0.0):
    r = np.random.default_rng(seed)
    w = signal.sosfilt(signal.butter(4, [100, 5000], "bandpass", fs=SR, output="sos"), r.normal(0, 1, n))
    w /= np.std(w)
    return w + (r.random(n) < crackle) * r.normal(0, 8, n)


def run(x):
    from dxhq.audio.voicing import analyse16
    vc, _ = analyse16(x)
    return vc, vc.pattern(6.0), float(np.mean([v for *_, v in vc.hist]))


@pytest.mark.parametrize("f0", [115.0, 210.0])
def test_voice_in_static_is_found_with_its_pitch(f0):
    y = voice(12, f0, seed=int(f0))
    vc, p, _ = run(10 ** (10 / 20) * y + hiss(len(y)))
    assert p["speech"] > 0.5 and p["music"] < 0.3
    assert abs(p["f0"] / f0 - 1) < 0.15            # intonation glides ±25 %: the median sits near the talker's pitch
    assert 1.5 < p["syl_rate"] < 7


@pytest.mark.parametrize("crackle", [0.0, 0.0005, 0.002])
def test_static_and_crackle_are_not_a_voice(crackle):
    """Two clicks inside one frame make a perfect harmonic comb; the click checks keep crackle from faking voicing."""
    _, p, voiced = run(hiss(SR * 12, seed=3, crackle=crackle))
    assert voiced < 0.05 and p["speech"] < 0.2


def test_whistle_is_not_a_voice():
    n = SR * 12
    x = hiss(n, seed=4) + 0.7 * np.sin(2 * np.pi * 1000 * np.arange(n) / SR)
    _, p, _ = run(x)
    assert p["speech"] < 0.2


def test_steady_notes_read_as_music_not_speech():
    t = np.arange(SR * 8) / SR
    notes = np.repeat([196.0, 220.0, 247.0, 262.0], len(t) // 4 + 1)[: len(t)]       # held 2 s each
    ph = 2 * np.pi * np.cumsum(notes) / SR
    x = sum(np.sin(k * ph) / k for k in range(1, 12))
    _, p, _ = run(x / np.std(x) + 0.5 * hiss(len(t), seed=5))
    assert p["music"] > p["speech"] and p["speech"] < 0.3


def test_scoring_penalises_a_rack_that_eats_the_voice():
    """Harmonic contrast is measured at the RAW input's pitch track: a rack that buries the harmonics loses, one
    that cleans the noise between them wins."""
    from dxhq.audio.hunter import _harm
    from dxhq.audio.voicing import analyse16, harmonic_contrast, recent_track
    y = voice(10, 150.0, seed=7)
    x = y + 10 ** (-3 / 20) * hiss(len(y), seed=8)          # voice 3 dB over the static
    vc, _ = analyse16(x)
    trk = recent_track(vc, len(x) / SR)
    raw = harmonic_contrast(x, SR, trk)
    eaten = harmonic_contrast(signal.sosfilt(signal.butter(6, 250, fs=SR, output="sos"), x)
                              + 0.5 * hiss(len(x), seed=9), SR, trk)
    cleaner = harmonic_contrast(y + 10 ** (-12 / 20) * hiss(len(y), seed=8), SR, trk)
    assert raw is not None and eaten is not None and cleaner is not None
    assert cleaner > raw + 1.5 and eaten < raw - 1
    assert _harm({"harm": eaten}, {"harm": raw}, 4.0) < 0 < _harm({"harm": cleaner}, {"harm": raw}, 4.0)


def test_music_with_chords_and_a_melody_in_static_is_not_speech():
    """Music in static fragments into short voiced bits ~3 / s that once looked like syllables (user's WTWW 5920 music
    recording read as speech). Held fine structure and a pitch span wider than one talker say music."""
    r = np.random.default_rng(11)
    n = SR * 14
    t = np.arange(n) / SR
    roots = 2 ** (r.integers(0, 8, 28) / 12) * 130.0                 # a new chord every 0.5 s
    mel = 2 ** (r.integers(0, 12, 56) / 12) * 330.0                  # a melody note every 0.25 s
    f_root = np.repeat(roots, n // 28 + 1)[:n]
    f_mel = np.repeat(mel, n // 56 + 1)[:n]
    x = np.zeros(n)
    for f, ratio, amp in ((f_root, 1.0, 1.0), (f_root, 1.26, 0.8), (f_root, 1.5, 0.8), (f_mel, 1.0, 1.2)):
        ph = 2 * np.pi * np.cumsum(f * ratio) / SR
        x += amp * sum(np.sin(k * ph) / k for k in range(1, 8))
    x /= np.std(x)
    _, p, _ = run(x + hiss(n, seed=12))                              # music 0 dB over the static
    assert p["music"] > p["speech"] and p["speech"] < 0.4
