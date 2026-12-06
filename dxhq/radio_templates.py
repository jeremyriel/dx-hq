"""Radio profile: which controls the operator's receiver has, and which ones the COACH may suggest.

DX-HQ is radio-agnostic. Each operator describes their receiver in SYSTEM → RADIO & CONTROLS (or in the
first-run setup): a model name, the kind of radio, whether audio comes from a fixed-level line out, and a
list of controls. Every control has:
    has    the radio has this control (it is shown on RECEIVE and saved with each log)
    coach  the COACH / learner may suggest turning it (only meaningful when `has`)
    label  what the control is called on this radio
    knobs: min / max (the scale printed on the radio, e.g. 0-10); switches: choices
Templates are generic categories (not exact models) so no specification is ever misstated; every field
stays editable after a template is applied.
"""
from __future__ import annotations

import copy

# control catalog: key -> definition (has/coach default False; templates switch them on)
CONTROLS: dict[str, dict] = {
    "rf_gain":   {"type": "knob", "label": "RF GAIN", "min": 0, "max": 10,
                  "help": "Front-end gain. Lower it when static crashes or a strong nearby station overload the receiver."},
    "volume":    {"type": "knob", "label": "VOLUME", "min": 0, "max": 10,
                  "help": "Only matters when audio comes from the headphone jack (not a fixed line out)."},
    "bass":      {"type": "knob", "label": "BASS", "min": 0, "max": 10, "help": "Low-frequency tone. Turn down for hum and rumble."},
    "treble":    {"type": "knob", "label": "TREBLE", "min": 0, "max": 10, "help": "High-frequency tone. Turn down for hiss."},
    "tone":      {"type": "knob", "label": "TONE", "min": 0, "max": 10,
                  "help": "Single tone control (0 = darkest / bass, max = brightest / treble)."},
    "bandwidth": {"type": "switch", "label": "BANDWIDTH", "choices": ["wide", "narrow"],
                  "help": "IF filter width. Narrow cuts splatter from neighbouring stations; wide sounds fuller."},
    "agc":       {"type": "switch", "label": "AGC", "choices": ["fast", "slow", "off"],
                  "help": "Automatic gain control speed. Slow often rides fading better on shortwave."},
    "attenuator": {"type": "switch", "label": "ATTENUATOR", "choices": ["off", "on"],
                   "help": "Cuts the antenna signal by a fixed amount; fixes overload from very strong signals."},
    "preamp":    {"type": "switch", "label": "PREAMP", "choices": ["off", "on"],
                  "help": "Extra front-end gain for weak signals on a quiet band."},
    "dx_local":  {"type": "switch", "label": "DX / LOCAL", "choices": ["dx", "local"],
                  "help": "LOCAL lowers sensitivity to stop strong-signal overload; DX is full sensitivity."},
    "antenna_select": {"type": "switch", "label": "ANTENNA", "choices": ["external", "whip", "ferrite"],
                       "help": "Which antenna feeds the receiver."},
    "ferrite_rotate": {"type": "action", "label": "ROTATE RADIO (MW)",
                       "help": "Portables use an internal ferrite bar on MW/AM: rotating the radio nulls noise and interference."},
}
KNOBS = tuple(k for k, d in CONTROLS.items() if d["type"] == "knob")

KINDS = ["portable", "tabletop", "communications", "sdr", "other"]
ANTENNA_TYPES = {
    "telescopic": "Telescopic whip",
    "wire": "Random / end-fed wire",
    "longwire": "Long wire (20 m+)",
    "loop_passive": "Passive loop",
    "loop_active": "Active (amplified) loop",
    "ferrite": "Internal ferrite bar only",
    "dipole": "Dipole",
    "vertical": "Vertical",
    "sdr": "SDR antenna",
    "other": "Other",
}


def _ctl(has: tuple = (), coach: tuple = (), **over) -> dict:
    out = {}
    for k, d in CONTROLS.items():
        c = {"has": k in has, "coach": k in coach, "label": d["label"]}
        if d["type"] == "knob":
            c.update(min=d["min"], max=d["max"])
        elif d["type"] == "switch":
            c.update(choices=list(d["choices"]))
        c.update(over.get(k, {}))
        out[k] = c
    return out


TEMPLATES: dict[str, dict] = {
    "portable_rf_tone": {
        "title": "Portable with RF gain + bass/treble",
        "desc": "Higher-end portable: RF gain, separate bass and treble, bandwidth and DX/LOCAL switches, "
                "external antenna jack, ferrite bar for MW (e.g. Eton Elite Field / Executive class).",
        "kind": "portable", "line_out": True, "has_ssb": False,
        "controls": _ctl(has=("rf_gain", "volume", "bass", "treble", "bandwidth", "dx_local", "antenna_select", "ferrite_rotate"),
                         coach=("rf_gain", "bass", "treble", "bandwidth", "dx_local", "ferrite_rotate")),
    },
    "portable_basic": {
        "title": "Basic portable (volume + tone)",
        "desc": "Simple pocket or travel radio: volume, one tone switch or knob, telescopic whip, ferrite bar for MW.",
        "kind": "portable", "line_out": False, "has_ssb": False,
        "controls": _ctl(has=("volume", "tone", "ferrite_rotate"), coach=("volume", "tone", "ferrite_rotate")),
    },
    "portable_dsp": {
        "title": "DSP portable (bandwidth + AGC, maybe SSB)",
        "desc": "Modern DSP portable: selectable bandwidths, AGC, DX/LOCAL or attenuator, tone, often SSB "
                "(e.g. Tecsun / XHDATA / Sangean DSP class).",
        "kind": "portable", "line_out": False, "has_ssb": True,
        "controls": _ctl(has=("volume", "tone", "bandwidth", "agc", "dx_local", "antenna_select", "ferrite_rotate"),
                         coach=("volume", "tone", "bandwidth", "agc", "dx_local", "ferrite_rotate"),
                         bandwidth={"choices": ["6 kHz", "4 kHz", "3 kHz", "2 kHz"]}),
    },
    "communications": {
        "title": "Communications receiver",
        "desc": "Tabletop / HF transceiver in receive: RF gain, AGC, bandwidth filters, attenuator, preamp, external antenna.",
        "kind": "communications", "line_out": True, "has_ssb": True,
        "controls": _ctl(has=("rf_gain", "volume", "tone", "bandwidth", "agc", "attenuator", "preamp"),
                         coach=("rf_gain", "tone", "bandwidth", "agc", "attenuator", "preamp"),
                         bandwidth={"choices": ["6 kHz", "4 kHz", "2.4 kHz"]}),
    },
    "sdr": {
        "title": "SDR via virtual audio cable",
        "desc": "Software-defined radio (RTL-SDR, SDRplay, Airspy, a KiwiSDR in the browser...) with its audio routed "
                "to DX-HQ through a virtual audio cable. Filters and AGC live in the SDR software.",
        "kind": "sdr", "line_out": True, "has_ssb": True,
        "controls": _ctl(has=("rf_gain", "bandwidth", "agc"), coach=("rf_gain", "bandwidth", "agc"),
                         bandwidth={"choices": ["10 kHz", "8 kHz", "6 kHz", "4 kHz", "3 kHz"]}, rf_gain={"label": "RF GAIN (SDR)"}),
    },
    "custom": {
        "title": "Custom",
        "desc": "Start from nothing and tick the controls your radio has.",
        "kind": "other", "line_out": False, "has_ssb": False,
        "controls": _ctl(has=("volume",), coach=()),
    },
}


def apply_template(name: str, model: str = "") -> dict:
    """Return a full `radio` config section built from a template."""
    t = TEMPLATES.get(name) or TEMPLATES["custom"]
    return {"model": model, "template": name if name in TEMPLATES else "custom", "kind": t["kind"],
            "line_out": t["line_out"], "has_ssb": t["has_ssb"], "notes": "", "controls": copy.deepcopy(t["controls"])}


def normalize(radio: dict) -> dict:
    """Fill in any missing controls / fields so the rest of the app can rely on them."""
    base = apply_template(radio.get("template") or "custom")
    out = {**base, **{k: v for k, v in radio.items() if k != "controls"}}
    ctl = copy.deepcopy(base["controls"])
    for k, v in (radio.get("controls") or {}).items():
        if k in ctl and isinstance(v, dict):
            ctl[k].update(v)
    for c in ctl.values():
        if not c.get("has"):
            c["coach"] = False
    out["controls"] = ctl
    return out


def coach_knobs(radio: dict) -> dict[str, dict]:
    """Continuous knobs the coach / learner may suggest: key -> control (with label, min, max)."""
    ctl = (radio or {}).get("controls") or {}
    return {k: ctl[k] for k in KNOBS if ctl.get(k, {}).get("has") and ctl[k].get("coach")
            and not (k == "volume" and radio.get("line_out"))}


def can(radio: dict, key: str) -> bool:
    """True when the coach may suggest `key`."""
    c = ((radio or {}).get("controls") or {}).get(key) or {}
    if key == "volume" and radio.get("line_out"):
        return False
    return bool(c.get("has") and c.get("coach"))


def label(radio: dict, key: str) -> str:
    c = ((radio or {}).get("controls") or {}).get(key) or {}
    return c.get("label") or CONTROLS.get(key, {}).get("label", key.upper())


def describe(radio: dict, antenna: dict | None = None) -> str:
    """One-line description for prompts and reports, e.g. 'Tecsun PL-880 (portable, SSB) with a 15 m end-fed wire'."""
    r = radio or {}
    model = r.get("model") or TEMPLATES.get(r.get("template") or "", {}).get("title") or "a shortwave receiver"
    bits = [r.get("kind") or "receiver"]
    if r.get("has_ssb"):
        bits.append("SSB")
    else:
        bits.append("no SSB")
    s = f"{model} ({', '.join(bits)})"
    a = antenna or {}
    if a.get("type") or a.get("description"):
        at = a.get("description") or ANTENNA_TYPES.get(a.get("type", ""), a.get("type", ""))
        if a.get("length_m"):
            at += f", {a['length_m']:g} m"
        s += f" with {at}"
    return s
