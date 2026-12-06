"""Signal analysis from a saved recording is deterministic and sensible."""
import numpy as np
import soundfile as sf


def test_analyze_file_speechlike_vs_noise(tmp_path):
    from dxhq.audio.recanalyze import analyze_file
    sr = 48000
    t = np.arange(int(sr * 14)) / sr
    rng = np.random.default_rng(1)
    # syllable-modulated voice-band tones + light hiss
    env = (0.5 + 0.5 * np.sign(np.sin(2 * np.pi * 4 * t))) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.3 * t))
    voice = sum(np.sin(2 * np.pi * f * t + i) / (i + 1) for i, f in enumerate((220, 440, 660, 880, 1320)))
    good = 0.25 * env * voice / 3 + 0.01 * rng.standard_normal(len(t))
    noise = 0.1 * rng.standard_normal(len(t))
    sf.write(tmp_path / "good.flac", good.astype(np.float32), sr)
    sf.write(tmp_path / "noise.flac", noise.astype(np.float32), sr)
    a = analyze_file(str(tmp_path / "good.flac"))
    b = analyze_file(str(tmp_path / "noise.flac"))
    assert a["seconds"] == 14.0 and a["best_10s"] is not None
    assert a["snr_db"] > b["snr_db"]
    assert a["sqi_avg"] > b["sqi_avg"]
    assert a == analyze_file(str(tmp_path / "good.flac"))     # deterministic
