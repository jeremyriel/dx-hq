"""Persistent settings stored in data/config.toml.

The data folder defaults to <project>/data. Set the DXHQ_DATA environment variable (or start with
`run.py --data DIR` / `--demo`) to use another folder, e.g. the synthetic demo station.
"""
from __future__ import annotations

import copy
import os
import threading
import tomllib
from pathlib import Path
from typing import Any

import tomli_w

from . import radio_templates as rt

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("DXHQ_DATA") or (ROOT / "data")).expanduser().resolve()
CACHE = DATA / "cache"
RECORDINGS = DATA / "recordings"
WEB = ROOT / "web"
for _d in (DATA, CACHE, RECORDINGS):
    _d.mkdir(parents=True, exist_ok=True)

CONFIG_FILE = DATA / "config.toml"

DEFAULTS: dict[str, Any] = {
    "home": {"lat": 39.8283, "lon": -98.5795, "label": "Set your location in SYSTEM", "set": False},
    "audio": {
        "input_device": None,
        "output_device": None,
        "samplerate": 48000,
        "input_gain_db": 0.0,
        "output_enabled": False,   # speakers off until the user turns MONITOR on
        "gain_match": True,
        "record_format": "flac",
    },
    "ai": {
        "ollama_host": "http://localhost:11434",
        "ollama_model": "llama3.2:3b",
        "whisper_model": "small",
        "whisper_device": "auto",
    },
    "ui": {"tooltips": True, "boot_sequence": True, "units": "km", "theme": ""},
    "operator": {"name": "", "callsign": "", "default_logger": ""},
    # the operator's receiver: model, kind and which controls it has / the coach may suggest (radio_templates.py)
    "radio": rt.apply_template("custom"),
    "antenna": {"type": "", "description": "", "length_m": 0.0, "notes": ""},
    # SMART EAR: closed-loop tuning, lookahead, learned presets, optional Whisper intelligibility check
    "smart": {"self_tune": True, "lookahead": True, "learn": True, "ai_ear": False, "hunt": True, "hunt_apply": True,
              "hunt_explore": True, "time_mode": "strict", "time_capture_ids": True, "drift": True, "reacquire": True, "memory": True},
    "setup": {"done": False, "version": 1, "ai_tier": ""},
    "demo": False,   # True only in the synthetic demo data folder: no network refreshes, DEMO badge
}
DEFAULTS["audio"]["mains_hz"] = "auto"


def _migrate(loaded: dict) -> None:
    """Older configs (before the radio profile) were written for one fixed radio: keep that operator's coach
    exactly as it was (RF GAIN / BASS / TREBLE only, fixed line out) and skip the first-run setup."""
    radio = loaded.get("radio") or {}
    if "controls" not in radio:
        model = radio.get("model", "")
        if model:
            prof = rt.apply_template("portable_rf_tone", model)
            for k, c in prof["controls"].items():
                c["coach"] = k in ("rf_gain", "bass", "treble")
            loaded["radio"] = prof
            loaded.setdefault("antenna", {"type": "wire", "description": "Random wire with 9:1 unun", "length_m": 0.0, "notes": ""})
    if "setup" not in loaded and (loaded.get("home") or {}).get("set"):
        loaded["setup"] = {"done": True, "version": 1, "ai_tier": ""}


class Config:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.data = copy.deepcopy(DEFAULTS)
        if CONFIG_FILE.exists():
            try:
                loaded = tomllib.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                _migrate(loaded)
                self._merge(self.data, loaded)
            except Exception:  # noqa: BLE001 - corrupt config -> defaults
                pass
        self.data["radio"] = rt.normalize(self.data["radio"])

    @property
    def radio(self) -> dict:
        return self.data["radio"]

    @property
    def demo(self) -> bool:
        return bool(self.data.get("demo"))

    @staticmethod
    def _merge(base: dict, new: dict) -> None:
        for k, v in new.items():
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                Config._merge(base[k], v)
            else:
                base[k] = v

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.data.get(section, {}).get(key, default)

    def update(self, patch: dict) -> dict:
        with self._lock:
            if isinstance(patch.get("radio"), dict) and patch["radio"].get("apply_template"):
                r = patch["radio"]
                patch = {**patch, "radio": rt.apply_template(r["apply_template"], r.get("model", self.data["radio"].get("model", "")))}
                self.data["radio"] = patch["radio"]
            self._merge(self.data, patch)
            self.data["radio"] = rt.normalize(self.data["radio"])
            self.save()
            return self.data

    def save(self) -> None:
        def clean(d):  # TOML has no null
            return {k: clean(v) if isinstance(v, dict) else v for k, v in d.items() if v is not None}
        CONFIG_FILE.write_text(tomli_w.dumps(clean(self.data)), encoding="utf-8")


config = Config()
