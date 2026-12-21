# Using DX-HQ: a listening session, step by step

This walks through a typical evening, from picking a target to seeing the catch on the map, with the demo station
(UIC, Chicago) as the example. Every step works the same with your own radio.

**Contents**
1. [Find something to listen for](#1-find-something-to-listen-for)
2. [Tune and listen](#2-tune-and-listen)
3. [Let the coach help](#3-let-the-coach-help)
4. [Identify what you hear](#4-identify-what-you-hear)
5. [Record and log it](#5-record-and-log-it)
6. [See it on the map](#6-see-it-on-the-map)
7. [Come back later: re-checks and the wishlist](#7-come-back-later-re-checks-and-the-wishlist)
8. [Understand the conditions](#8-understand-the-conditions)
9. [Get better over time](#9-get-better-over-time)
10. [Keyboard shortcuts](#keyboard-shortcuts)

---

## 1. Find something to listen for

Two places answer "what can I hear right now?"

**MISSIONS → TONIGHT'S TARGETS** lists the stations most likely to reach you in the next hours, given your
location, the time, the season, today's solar activity and each transmitter's power and beam direction.

**DATABASE** searches every scheduled broadcast (about 16,000 entries). Leave the search empty, set **ON AIR** to
*now or next 3 h* and **SORT BY** *possibility*, and the list ranks everything by your chance of hearing it:
- **NOW**: the chance this minute;
- **WINDOW**: the best time inside the broadcast, and when the opening starts and ends;
- **POSSIBILITY**: the best chance while it's on air in that window.

<p align="center"><img src="img/database.png" width="100%" alt="DATABASE ranked by possibility"></p>

Click **TUNE** on a row. DX-HQ sets its tuned frequency, and you set your radio to match.

> Scores read like this: under 10 is a long shot, 10–30 is possible, 30–55 likely, above 55 strong. They come from
> a teaching propagation model ([FEATURES → propagation](FEATURES.md#propagation-model)), corrected by real
> ionosonde measurements and by your own logs.

## 2. Tune and listen

Open **RECEIVE** (key **1**). The top half is the audio console:

<p align="center"><img src="img/receive.png" width="100%" alt="RECEIVE"></p>

- **Spectrum** (top): loudness by pitch.
  - Cyan line: what arrives from the radio.
  - Green: what you hear after the filters.
  - Amber dashes: the noise floor.
  - Labelled zones show where hum, voice, intelligibility, splatter and hiss live.
- **RAW waterfall**: the last few seconds straight from the radio. **CLEANED waterfall**: after the filter rack.
  The coloured strip on the left of the cleaned one marks speech, music or noise.
- **▶ PROCESSED / ■ RAW** (or the **space bar**): compare the cleaned and untouched audio. The levels are matched,
  so you hear only the difference the filters make.
- **HEARD QUALITY (SQI)** on the right: 0–100 intelligibility of what you hear, with the trend underneath.

**? HOW TO READ** explains the displays and the patterns to look for (whistles, hum lines, speech blobs, static
crashes, fading).

To actually hear the audio through the computer, switch on **PC SPEAKERS** in the top bar (off by default), or
**BROWSER AUDIO** to stream it into the window.

## 3. Let the coach help

Leave the rack's modules on **AUTO**. DX-HQ measures the signal ten times a second and switches filters on and off
as conditions change:
- notches mains hum and USB whine;
- repairs static crashes;
- narrows the band-pass to the station's real audio;
- follows fading with noise reduction and a leveler that never pumps up the hiss.

Every change, with its reason, goes into the **DSP EVENT FEED**. **SELF-TUNE** tests small variations silently
every few seconds and keeps the ones that make words stand out more.

The **COACH** card (right column) tells you the single best thing to try *on your radio*, judged over the last 45
seconds so it doesn't flicker:

- "Turn RF GAIN down 2–3 steps": static crashes or overload;
- "Try a narrower BANDWIDTH": hiss and splatter;
- "Rotate the radio slowly": MW ferrite null.

It only suggests controls you ticked in SYSTEM → RADIO & CONTROLS.

When you turn a tone or gain knob, DX-HQ often notices the change in the sound and asks *"Did you just turn TREBLE
down?"*. Answer **YES** and it measures whether it helped and remembers that for this band and time of day.

The SMART EAR buttons give you direct feedback:

| Button | What it does |
|---|---|
| **🗣 I HEAR SPEECH** | Tells DX-HQ there's a voice in there, even if it's buried |
| **♪ I HEAR MUSIC** | Tells DX-HQ it's music: the rack opens to the full band, noise reduction gets gentler, and voice-only processing switches off |
| **▲ BETTER** | Marks the current settings as good |
| **▼ WORSE** | Undoes the last automatic change, or tries something new |
| **⏸ HOLD** | Freezes the automatic adjustments |

## 4. Identify what you hear

Type the frequency in the **TUNED** box, or use TUNE from DATABASE or MISSIONS, then press **⌖ IDENTIFY**.

<p align="center"><img src="img/receive-identify.png" width="100%" alt="IDENTIFY candidates"></p>

DX-HQ lists every station scheduled on that frequency right now, scored by distance, power, beam direction and
the propagation model. Each chip shows its confidence. Click the one you believe and it's marked **✓ SELECTED**;
the pick stays through re-identifying and recording.

- **🗣 LANGUAGE** listens for about 8 seconds with local AI and re-ranks the candidates by the language it hears
  (needs the AI EAR / Whisper models, see [AI.md](AI.md)).
- Not sure? That's fine: log it as **tentative**, and DX-HQ keeps the alternatives with the entry.

## 5. Record and log it

<p align="center"><img src="img/gif-identify-log.gif" width="100%" alt="Identify, select and log"></p>

- **● REC** records the audio (FLAC) with a snapshot of conditions. Press again to stop. The recording attaches
  itself to the log entry you make next on that frequency.
- **✎ LOG IT** takes a **30-second signal capture** and opens the LOG form already filled in with the station,
  country, language, site, coordinates and a measured **SINPO** suggestion. It includes:
  - the spectrum tapes;
  - SQI over the window;
  - your radio's control settings;
  - the filter state.
- Adjust anything and press **SAVE**. *Logged by* defaults to your operator name. Several listeners can share
  one DX-HQ.

Each entry stores a complete snapshot:
- time (UTC, local, local solar);
- space weather;
- the nearest ionosondes;
- weather at home and at the transmitter;
- the path geometry and the model's prediction;
- audio metrics, filter settings, radio controls and antenna.

Open any row in the LOG to see it.

<p align="center"><img src="img/log.png" width="49%" alt="Logbook"> <img src="img/log-detail.png" width="49%" alt="Log entry detail"></p>

Recordings live under the logbook, where **TRANSCRIBE** turns speech into text with local Whisper and records the
detected language:

<p align="center"><img src="img/log-recordings.png" width="100%" alt="Recordings with transcripts"></p>

## 6. See it on the map

**MAP** (key **3**) draws a great-circle trace from home to every station in your log:
- MW in red;
- SW from cyan to magenta by frequency;
- brightness follows the signal (SINPO O).

Pulses travel along the traces. Toggle layers on the left:
- night shading and the greyline;
- ionosondes with live foF2;
- on-air transmitters, the wishlist and the aurora oval;
- range rings and cities.

<p align="center"><img src="img/map.png" width="100%" alt="MAP with traces from Chicago"></p>

- **GLOBE** rotates a 3D Earth; **RADAR** shows an azimuthal scope centred on home, with bearings and distances.
- Click any station mark to see every time you logged it. *Send to LAB* opens the path in the propagation lab.
- The **replay** slider plays your log back in time.
- **SHIFT+click** sets a new home location.

<p align="center"><img src="img/map-globe.png" width="49%"> <img src="img/map-radar.png" width="49%"></p>

## 7. Come back later: re-checks and the wishlist

**MISSIONS** keeps your log working for you:

- **RE-CHECK**: every station you've heard, with the best time in the next 24 hours to hear it again and its chance
  now. Press **HEARD** or **MISSED** after trying. The result (with a snapshot) teaches DX-HQ's model how your path
  really behaves.
- **TONIGHT'S TARGETS**: the most promising stations you haven't logged yet.
- **WISHLIST**: stations you want, plus suggestions that are possible from your location. A wish is ticked off
  automatically when you log that station with a clear ID. **24 h PLAN** shows its hour-by-hour chances.

<p align="center"><img src="img/missions.png" width="100%" alt="MISSIONS"></p>

## 8. Understand the conditions

- **SKYWATCH** (key **4**): the live Sun (NASA SDO, 48-hour movie), X-ray flares (they wipe out the daylit side of
  shortwave), Kp and solar wind (geomagnetic storms hurt high-latitude paths), solar flux (higher = higher bands
  open), ionosondes, the band board and an AI briefing. Each instrument flips to a LEARN card.
- **PROPAGATION LAB** (key **5**): an animated cross-section of any path showing the D, E and F layers, the rays
  that return and the ones that escape, the skip zone and hops. Drag the time, frequency, SFI and Kp sliders to see
  why a path opens at dusk and closes at dawn. The 24-hour heatmap and 48-hour forecast plan your next session.

<p align="center"><img src="img/skywatch.png" width="49%"> <img src="img/lab.png" width="49%"></p>

## 9. Get better over time

- **RADIO & ANTENNA** compares which switch positions and which antennas gave the best signal quality per band,
  from samples taken every 10 seconds while you listen. It also lists every guided A/B test.
- **A/B TEST** (COACH card): DX-HQ measures 5 s, you change one control, it measures again and tells you whether to
  keep it.
- **LEARN** (rack header): every self-tune result, confirmed knob move, A/B test and RAW preference becomes a
  learning sample. When you tune in later, DX-HQ starts the filters where they worked best before in a similar
  situation (band, time of day, noise).
- **Export** the logbook as CSV, or the full dataset as JSONL (one line per entry with every snapshot field) for
  your own analysis.

## Keyboard shortcuts

| Key | Action |
|---|---|
| **1 – 9** | Switch pages (RECEIVE, LOG, MAP, SKYWATCH, LAB, DATABASE, MISSIONS, RADIO, SYSTEM) |
| **Space** or **R** | Toggle RAW / PROCESSED audio |
| **Esc** | Close a dialog or the glossary |
| **SHIFT + click** on the map | Set home location |
| Hover any control for 4 s | Plain-language explanation, the technical term and a live "why now" (TOOLTIPS on) |
