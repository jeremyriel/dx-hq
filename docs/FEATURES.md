# DX-HQ features in depth

Every page, panel and automatic behaviour, with screenshots from the demo station (UIC, Chicago; synthetic data).

**Pages:** [RECEIVE](#1-receive) · [LOG](#2-log) · [MAP](#3-map) · [SKYWATCH](#4-skywatch) ·
[PROPAGATION LAB](#5-propagation-lab) · [DATABASE](#6-database) · [MISSIONS](#7-missions) ·
[RADIO & ANTENNA](#8-radio--antenna) · [SYSTEM](#9-system)
**Under the hood:** [filter rack](#the-smart-filter-rack) · [coach & learning](#coach-and-learning) ·
[identification](#identification) · [propagation model](#propagation-model) · [snapshots](#what-a-log-entry-remembers) ·
[themes](#themes) · [help system](#built-in-help)

---

## 1. RECEIVE

<p align="center"><img src="img/hero-receive.gif" width="100%" alt="RECEIVE live"></p>

**Left column, top to bottom:**

| Panel | What it shows |
|---|---|
| **AUDIO CONSOLE** | ▶ PROCESSED / ■ RAW switch (space bar). Source line and IN/OUT level meters. **Spectrum**: radio in (cyan), cleaned out (green), removed (red fill), noise floor (amber), the filter shape (white), whistle and hum markers, labelled pitch zones. **RAW waterfall** and **CLEANED waterfall**: colour = loudness, newest at the top, with the content strip (speech, music, noisy, noise) and the detected program bandwidth. Hover for a readout at any pitch: level in and out, noise floor, what the filters do there, and whether it's safe to cut. |
| **IDENTIFY & CAPTURE** | The tuned frequency, ⌖ IDENTIFY, 🗣 LANGUAGE, ● REC, ✎ LOG IT. Candidate chips with confidence, and the ✓ SELECTED station |
| **SMART FILTER RACK** | 15 modules, each with ON / AUTO, a SUGGESTED badge, an activity LED and live text ("60.00 Hz · 5 lines", "removing 13.6 dB hiss"). The header has SELF-TUNE, LOOKAHEAD 200 ms, LEARN, AI EAR, SIGNAL HUNT and HUNT APPLIES, plus the latency and CPU readout. Presets, ALL AUTO / ALL OFF, LEARN NOISE, GAIN-MATCH |
| **DSP EVENT FEED** | Every automatic change with its reason |

**Right column:**

| Panel | What it shows |
|---|---|
| **SIGNAL QUALITY** | HEARD QUALITY gauge (0–100), trend (▲ improving / — steady — / ▼ worsening) and a 60 s sparkline. Metrics: SNR, noise, flatness (hiss), hum, clicks/s, fade depth, content, program bandwidth, whistles |
| **SMART EAR** | RADIO SQI → HEARD SQI (is the rack helping?), the speech detector bar, fade cycle length and ⚠ FADE INCOMING. The YOU GUIDE buttons (🗣 I HEAR SPEECH, ♪ I HEAR MUSIC, ▲ BETTER, ▼ WORSE, ⏸ HOLD), the last SELF-TUNE test, SIGNAL HUNT status and the AI EAR verdict |
| **YOUR RADIO — CONTROLS** | Built from SYSTEM → RADIO & CONTROLS: knobs as sliders on your radio's own scale, switches as segmented buttons, heading and ↻ ROTATE SWEEP for MW ferrite radios. Dimmed controls are saved with logs but never suggested. "Did you just turn …?" prompts appear here |
| **COACH** | Up to four steady tips (judged over 45 s, shown only when they hold up, kept at least a minute), alerts on big SQI swings, AI READ, the A/B TEST and the rotate sweep with a polar plot |

<p align="center"><img src="img/receive-howto.png" width="80%" alt="HOW TO READ the displays"></p>

## 2. LOG

<p align="center"><img src="img/log.png" width="100%" alt="LOG"></p>

- **NEW LOG ENTRY**:
  - frequency, UTC time, station (with a dropdown of stations you've logged before; ones on this frequency
    first), country, language, site and coordinates;
  - SINPO, which DX-HQ suggests from the measurements;
  - **ID status**: *verified*, *probable*, *tentative* or *unidentified*, with the alternatives kept;
  - language heard, notes, *logged by*;
  - recordings to attach.
- **SIGNAL CAPTURE** card: the 30-second capture taken with LOG IT. It shows SQI avg/now/range, SNR, fading,
  content shares, the measured SINPO, your radio's controls, the filter state and both spectrum tapes.
  📸 CAPTURE NOW takes a fresh one.
- **Logbook**: sortable and filterable, with compact conditions per row (score predicted at the time, SFI, Kp,
  daylight, bearing, distance) and 📸 / 🎙 badges. Totals count only verified and probable entries.
  - **Stats**: entries, stations, countries, by band, farthest.
  - **Export**: CSV, and DATASET .JSONL with every snapshot field, for spreadsheets, ML or your own scripts.
- **Log detail**: the full snapshot of that moment, in readable sections, plus the capture and recordings. Edit or
  delete (a second click confirms).
- **Recordings**: FLAC files with a JSON snapshot. **TRANSCRIBE** runs local Whisper (text, segments, detected
  language and probability). **ANALYZE** gives a quality breakdown of the take.

<p align="center"><img src="img/log-detail.png" width="49%"> <img src="img/log-recordings.png" width="49%"></p>

## 3. MAP

<p align="center"><img src="img/hero-map.gif" width="100%" alt="MAP animated"></p>

- **Views:**
  - **PLOT**: a flat equirectangular map with semantic zoom (icons stay the same size).
  - **GLOBE**: orthographic; drag to rotate.
  - **RADAR**: an azimuthal-equidistant scope centred on home with a rotating sweep.
- **Marks:**
  - ✕ logged stations: MW red, SW cyan → magenta by frequency, brightness from SINPO O;
  - □ on-air transmitters;
  - ◇ wishlist;
  - △ ionosondes labelled with foF2;
  - squares for cities, by rank and zoom.
- **Layers:**
  - day/night shading, greyline and the subsolar point;
  - range rings every 1,000 km;
  - NOAA OVATION aurora oval;
  - country, US state and province borders.
- **Interaction:**
  - click a mark for its log history (every time you heard it, matched by name or a transmitter within 5 km), with
    *send to LAB*;
  - the replay slider steps through your log over time;
  - SHIFT+click sets home.

<p align="center"><img src="img/map-globe.png" width="49%"> <img src="img/map-radar.png" width="49%"></p>

## 4. SKYWATCH

<p align="center"><img src="img/skywatch.png" width="100%" alt="SKYWATCH"></p>

Every feed is an instrument with a **LEARN** flip-card explaining what it means for listening:
- **the live Sun**: NASA SDO's last 48 hours as a looping movie, with five channels (193 Å corona, 171 Å loops,
  304 Å prominences, 131 Å flares, visible-light sunspots), scanline styling and a halo that reacts to flares;
- **X-ray flux** and flare class: radio blackouts on the sunlit side;
- **solar flux (SFI)** and sunspot number: how high the usable frequencies go;
- **Kp / A index** with the forecast: geomagnetic storms;
- **solar wind** speed, density and Bz;
- **ionosondes**: measured foF2 and MUF;
- **local weather** and thunderstorm (QRN) risk;
- the **band board**: which broadcast bands are open now;
- the **solar cycle** chart;
- **NOAA alerts**;
- an **AI briefing** for tonight (Ollama).

## 5. PROPAGATION LAB

<p align="center"><img src="img/lab.png" width="100%" alt="PROPAGATION LAB"></p>

- **Ray-trace cross-section** of the selected path:
  - curved Earth, day/night sky, D, E and F2 layers;
  - a fan of rays (cyan returns, red escapes), the skip zone, the main path's hops and travelling packets.
- **Sliders**: frequency, time (−12 to +36 h), SFI*, Kp* (* = manual what-if override). **24H ▶** animates a full
  day.
- **24-hour band heatmap** for your location, and a **48-hour forecast** for the selected path.
- **Ionosphere column** at home and at the transmitter.
- **Connections globe**.
- **Lessons** with SHOW ME presets: skip zone, greyline, MUF, D-layer absorption, storms.
- Paths arrive from MAP, LOG, DATABASE and MISSIONS (⟿ buttons).

## 6. DATABASE

<p align="center"><img src="img/database.png" width="100%" alt="DATABASE"></p>

- **Sources** (several independent lists, refreshed automatically):
  - **EiBi**: worldwide shortwave (and some MW/LW) schedules by Eike Bierwirth, updated each A/B season;
  - **HFCC**: the High Frequency Coordination Conference operational schedule, i.e. what broadcasters actually
    filed, with transmitter power and antenna azimuth (beam direction);
  - **Aoki / NDXC**: Nobuo Aoki's list from the Nihon DX Club, an independent cross-check that's especially strong
    on Asia and the Pacific (sites are located by matching names to the HFCC/EiBi site tables);
  - **FCC**: North American AM stations, with power and transmitter coordinates;
  - **USER**: stations you add.

  The same broadcast listed by several of them is **merged into one row**. The SRC column shows which lists
  carry it (e.g. `EiBi+Aoki+HFCC ✓`), and the merged row uses the best of each: EiBi's readable name, HFCC's
  power, coordinates and beam. The DATA SOURCES panel shows counts and refresh times.
- **Search** by station, frequency (± tolerance), band or source.
- **ON AIR**: *now*, *now or in the next 3/6/12 h*, *next 24 h*, *any time*. **MIN CHANCE**: ≥ 5/10/30/55.
- **SORT BY**: *possibility*, *chance now*, *soonest*, *frequency*, *distance*.
- **Columns**:
  - kHz, UTC, days, station, country, language, target, site, distance, bearing;
  - **NOW** chance;
  - **WINDOW**: best time, open stretch, "on air in …";
  - **POSSIBILITY**.
- **Actions**: TUNE, ◇ add to wishlist, ⟿ open the path in the LAB, + ADD STATION.

## 7. MISSIONS

<p align="center"><img src="img/missions.png" width="100%" alt="MISSIONS"></p>

- **RE-CHECK**:
  - every logged station, grouped;
  - the same-time-tomorrow chance and the best window in the next 24 hours;
  - HEARD / MISSED buttons that save an attempt with a snapshot.
  
  Attempts and logs feed the model's per-band correction.
- **TONIGHT'S TARGETS**: unlogged stations ranked for the next hours.
- **WISHLIST**: yours plus suggestions, possible from your location (broadcast bands, more than 400 km away, no
  jammers or utility stations). Achieved automatically on a clear ID. **24 h PLAN** gives a per-hour chance strip
  with TUNE buttons.

## 8. RADIO & ANTENNA

<p align="center"><img src="img/radio.png" width="100%" alt="RADIO & ANTENNA"></p>

- **Presets**: save the current control positions as named presets ("MW night DX") and apply them later.
- **Quick reference**: how each control *your* radio has affects DX, plus general tips (fine tuning, SSB, cables,
  storms).
- **Antenna profiles**: type, length, unun/balun, coax, choke, ground and notes. The active one is recorded with
  every log and quality sample. **Build notes** are tailored to your antenna type (wire, loop, whip, ferrite,
  dipole, vertical, SDR).
- **Settings analytics**:
  - average signal quality by band × switch positions;
  - by band × antenna;
  - every guided A/B test result.

## 9. SYSTEM

<p align="center"><img src="img/system-radio.png" width="100%" alt="SYSTEM: radio and controls"></p>

| Card | What it does |
|---|---|
| **HOME LOCATION** | Coordinates, OpenStreetMap search, browser location, Maidenhead grid |
| **OPERATOR & ANTENNA** | Name / callsign ("logged by"), everyday antenna. RUN FIRST-TIME SETUP AGAIN |
| **RADIO & CONTROLS** | Templates, model, kind, line-out, SSB, and the control table (on my radio · coach may suggest · name · scale / positions), with a live preview of what the coach will suggest |
| **SCREEN THEME** | Live sample cards for the five themes |
| **AI SETUP** | Machine scan, tiers and consented downloads with progress ([AI.md](AI.md)) |
| **AUDIO DEVICES** | Input/output, USE LINE-IN, SIMULATOR (with impairment sliders), PLAY FILE, CALIBRATE LEVEL |
| **RADIO INPUT LEVEL & PATH** | Raw peak verdict, the app's gain, OS-specific level tips. On Windows, a one-click switch to the WASAPI path of the same device |
| **AI MODELS / HARDWARE / OLLAMA** | Model status, GPU/CUDA/MLX diagnostics with installers, Ollama host and model, Whisper size and device |
| **INTERFACE** | Boot sequence, reduced motion, contact sounds |

<p align="center"><img src="img/system-theme.png" width="49%"> <img src="img/system-ai.png" width="49%"></p>

---

## The smart filter rack

The signal path, in order:

`INPUT AUTO-LEVEL → DC / TONE CLEAN → HIGH-PASS → HUM / BUZZ → CRASH REPAIR → HETERODYNE NOTCH → BAND-PASS → SPECTRAL NR (+ FADE EQ) → NEURAL NR → LMS → SMART LEVELER → COMPRESSOR → VOICE EQ → SOFT LIMITER`

| Module | Plain words | How |
|---|---|---|
| Input auto-level | Keeps the input loud enough but never distorting | p99 peaks to −6 dBFS; −3 dB at once on overload, +1 dB/s up; ignores dead air |
| DC / tone clean | Removes DC offset and steady whines (USB 1 kHz noise, etc.) | Detected spectral lines → narrow notches |
| High-pass | Cuts rumble below the voice | Adaptive cutoff |
| Hum / buzz | Removes 50/60 Hz hum and its buzz overtones | Tracks the exact mains frequency; up to 33 harmonic notches |
| Crash repair | Removes clicks and static crashes but leaves the voice | Three-band detection, robust threshold with a rate cap, LPC gap fill |
| Heterodyne notch | Removes whistles from neighbouring carriers | Tracked notch |
| Band-pass | Keeps only where the station's audio is | Edges follow the measured program bandwidth |
| Spectral NR | Quiets hiss, follows fades | Speech-detector-gated noise learning, decision-directed Wiener gain, comfort floor |
| Fade EQ | Restores the tone when selective fading carves notches | 12-band slow correction where SNR permits |
| Neural NR | AI denoiser for really noisy speech | GTCRN model (optional download) at 16 kHz, wet/dry mix |
| LMS | Adaptive line enhancer | Normalised LMS |
| Smart leveler | Smooths fades without pumping hiss in the gaps | 200 ms lookahead; holds during pauses and deep fades |
| Compressor / Voice EQ | Evens out loudness and adds clarity | Classic |
| Soft limiter | Prevents output clipping | −1 dBFS ceiling |

**AUTO** switches each module on and off from live measurements, with hysteresis so nothing flaps. **SELF-TUNE**
(every 8 s) re-runs the last 4 s of audio through slightly different settings in the background and keeps a change
only if speech stands out more. **SIGNAL HUNT** looks for a station buried in the noise and tries isolation
recipes. The **RAW** path is delay-matched and level-matched, so A/B comparisons are fair.

## Coach and learning

- **Radio-agnostic.** Your radio profile defines which controls exist, their names and scales, and which the coach
  may suggest. A basic portable gets VOLUME and TONE tips; a communications receiver gets RF GAIN, AGC,
  BANDWIDTH, ATTENUATOR and PREAMP tips.
- **Steady advice.** Rules look at 45 s of medians, vote every 5 s, show a tip only when it wins most votes, and
  keep it at least a minute. After you change a control, tips about it wait while the effect is measured on fresh
  audio.
- **Knob-turn detection.** A sudden change in treble tilt, bass level or noise floor (without a fade) prompts "Did
  you just turn … ?". A YES becomes a learning sample.
- **LEARN.** Every SELF-TUNE result, confirmed knob move, A/B test, RAW preference and AI EAR verdict is stored
  with its context: band, solar hour, SFI, Kp, noise, SNR and fade period.
  - **Starting settings:** a kernel-weighted average of what won in similar situations.
  - **Knob advice:** an upper-confidence bandit per band × day/night, which can say "learned: helped before" or
    "explore: not tried yet".

## Identification

For the tuned frequency (± tolerance), DX-HQ takes every schedule entry on air now and scores it:
- the propagation model's chance for that path, time, power and beam direction;
- distance;
- schedule fit;
- your past logs;
- the language heard, if you ran 🗣 LANGUAGE (local Whisper language ID);
- **agreement between lists**: the same broadcast found in EiBi, HFCC and Aoki is merged into one candidate.
  Independent lists agreeing adds up to +25% confidence ("listed by 3 schedules"), and the hover shows the
  other names it's listed under.

Candidates show their confidence. Close calls are flagged so you can log *tentative* with the alternatives kept.

## Propagation model

A teaching and planning model (not VOACAP), fast enough to rank thousands of schedules:

- **foF2 from solar flux** with day/night, winter-anomaly and twilight terms, corrected by the nearest real
  ionosondes (KC2G/GIRO), weighted by distance and age.
- **Groundwave** below 6 MHz, and **skywave** with hops at ≥3° elevation (1° on MW):
  - MUF from the reflection points;
  - D-layer absorption (ITU P.533-like) boosted by X-ray flares on the sunlit side;
  - an above-MUF penalty;
  - MW reflection loss;
  - a geomagnetic-storm penalty for paths beyond the auroral oval.
- **Noise:** ITU P.372 residential.
- **Transmitter:** power from HFCC / FCC / EiBi. Beam factor from the HFCC antenna azimuth when known, otherwise the
  EiBi target area.
- **Score** = 100·(1 − e^(−SNR/25)): 10 dB ≈ 33, 20 dB ≈ 55, 40 dB ≈ 80.
- A **learned per-band bias** from your logs and HEARD/MISSED re-checks, capped at ±10 dB.
- **Reasons** in plain words ("dark path, below the MUF: good") appear in tooltips and the LAB.

## What a log entry remembers

Schema v1, saved as JSON with every entry, recording and re-check:
- **time**: UTC, local, local solar, season;
- **sun**: elevation, sunset/sunrise at home, at the transmitter and at the path midpoint;
- **space weather**: summary, Kp series, flux, X-ray, solar wind, alerts, aurora edge;
- **ionosphere**: the nearest stations to home and all stations;
- **weather** at home and at the transmitter;
- **path**: distance, bearings, grids, geomagnetic latitudes;
- **prediction**: score, SNR, mode, hops, MUF, absorption, reasons and reflection points;
- **layer profiles**;
- **audio metrics**, the DSP state, the **radio** (model, kind, every control's value and label) and the
  **antenna**;
- the **reception capture**, notes and the operator.

## Themes

<p align="center"><img src="img/gif-themes.gif" width="100%" alt="Themes"></p>

| Theme | Look | Fonts |
|---|---|---|
| CLASSIC (default) | Phosphor green, cyan and amber on deep navy; scanlines on readouts and graphs | JetBrains Mono |
| PHOSPHOR | One-colour green-screen CRT, heavy scanlines | VT323 headings, Share Tech Mono |
| MODERN | Deep teal sonar console, light scanlines, rounded panels | Oxanium, Nova Mono |
| TACTICAL | Olive field radio, cream accents, orange alerts, no glow | Stardos Stencil headings, Anonymous Pro |
| DEEP SPACE | Mission-control navy, green and blue | Orbitron headings, Azeret Mono |

The logo wordmark is always VT323. Fonts are bundled (SIL OFL), so every machine looks the same. The theme changes
waterfall colour ramps, map and chart colours too. *Reduced motion* turns off animations and the readout
scanlines.

<p align="center"><img src="img/theme-phosphor.png" width="49%"> <img src="img/theme-modern.png" width="49%"></p>
<p align="center"><img src="img/theme-tactical.png" width="49%"> <img src="img/theme-deepspace.png" width="49%"></p>

## Built-in help

- **TOOLTIPS** (top bar): rest the pointer on any control for 4 s to get a plain explanation, the technical term,
  and a live **"why now"** computed from the current measurements.
- **GLOSSARY**: about 60 radio and propagation terms, searchable.
- **HOW TO READ**: the RECEIVE displays and the patterns to recognise.
- **AI explain** (with Ollama): "tell me more" about any metric, in the context of what's happening now.
