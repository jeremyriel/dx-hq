# DX-HQ — Frequently asked questions

**Jump to:** [General](#general) · [Radios & antennas](#radios--antennas) · [Audio, hum & noise](#audio-hum--noise) ·
[Identification & logging](#identification--logging) · [Propagation & scores](#propagation--scores) ·
[Data & privacy](#data--privacy) · [AI](#ai) · [Windows](#windows) · [macOS](#macos) · [Linux](#linux) ·
[Performance](#performance) · [Themes & display](#themes--display) · [Development](#development)

---

## General

**What is DX-HQ for?**
Listening to distant shortwave (SW, 2.3–26 MHz) and medium-wave (MW, the AM broadcast band, 530–1710 kHz) stations
("DXing"). It helps you find what's likely to be on, hear it more clearly, work out what it is, and keep a rich
record of every catch.

**Is it a radio, or does it control my radio?**
Neither. DX-HQ listens to the **audio** coming out of your radio. You still tune the radio yourself. You tell
DX-HQ the frequency (or press TUNE in DATABASE / MISSIONS), and it suggests which of your radio's controls to
adjust.

**Does it cost anything? Is there an account?**
No. It's free and open source (MIT licence), runs on your own computer, and has no account, telemetry or ads.

**Do I need to be a ham radio operator?**
No licence is needed to listen. DX-HQ is aimed at broadcast listeners (SWL / BCL). A callsign field is there if
you have one.

**Can I try it without a radio?**
Yes, two ways:
- the **demo station** (`start_dxhq_demo`) has a full synthetic logbook, map and missions;
- the **SIMULATOR** (SYSTEM → AUDIO DEVICES) generates a fake AM signal with adjustable hiss, hum, whistles,
  crashes and fading. It's silent unless you switch PC SPEAKERS on.

**Can several people use one DX-HQ?**
Yes. Each log entry has a *logged by* field, and re-check attempts record who tried. Run it with `--host 0.0.0.0`
to open it from other devices on your network.

**Does it work on a phone or tablet?**
The server needs a Windows, macOS or Linux computer, but you can *view* it from a phone or tablet browser on the
same network (`--host 0.0.0.0`, then open `http://<computer-name>:8765`). The layout is designed for screens 1250
px and wider.

## Radios & antennas

**Which radios work?**
Any receiver with a headphone, line-out or recording jack, or any SDR whose audio you can route to the computer.
- **Portables:** Tecsun, Sangean, XHDATA, Eton, C.Crane, Sony and others.
- **Tabletop and communications receivers.**
- **SDRs:** RTL-SDR, SDRplay, Airspy, or a KiwiSDR in the browser.

**How do I tell DX-HQ about my radio?**
SYSTEM → RADIO & CONTROLS (or step 3 of the setup wizard):
1. Pick the closest template.
2. Type the model.
3. In the table, tick **ON MY RADIO** for each control it really has. Name it as printed on your radio and set its
   scale (e.g. 0–10, or positions like "6 kHz, 4 kHz, 2 kHz").
4. Tick **COACH MAY SUGGEST** for the ones you're happy to adjust while listening.

**Why is a control ticked "on my radio" but never suggested?**
Because **COACH MAY SUGGEST** is unticked for it. That's useful for controls you never want to touch mid-session.
They're still saved with every log. VOLUME is also never suggested when "audio from a fixed-level line out" is
ticked, because then it doesn't change what DX-HQ hears.

**My radio has a control that's not in the list.**
Use the closest one and rename it (the NAME ON MY RADIO column). For example, use TONE for a "voice/music" switch,
or ATTENUATOR for a "local/DX/far" switch, with your own positions in SCALE / POSITIONS.

**The MW ROTATE SWEEP: what is it?**
Portable radios receive MW with an internal ferrite bar, which is directional: loudest broadside, with a deep null
end-on. The sweep guides you through measuring every 30°, then shows the best heading and the null, which you can
use to reject an interfering station. It appears when your profile has "ROTATE RADIO (MW)".

**Which antenna should I use?**
For most people: a length of wire outdoors (10–25 m) with a 9:1 unun and a common-mode choke, or an active loop
away from the house. Indoors, a loop usually beats a wire because it picks up less household noise. RADIO &
ANTENNA shows build notes for your antenna type, and its analytics compare antennas on real signals.

**Can I compare two antennas properly?**
Yes. Add both as antenna profiles and mark one ACTIVE while you listen. DX-HQ takes a quality sample every 10
seconds and stamps every log with the active antenna. RADIO & ANTENNA → ANTENNA COMPARISON shows average signal
quality per band. For a direct test on one station, use the A/B TEST in the COACH card.

**Does DX-HQ decode SSB, CW or digital modes?**
No. It's built for AM broadcast audio. With an SSB-capable radio you can listen to SSB through DX-HQ's filters,
but identification and scheduling are broadcast-oriented.

## Audio, hum & noise

**DX-HQ shows a flat line / no audio.**
1. SYSTEM → AUDIO DEVICES: pick the right input, then press **USE LINE-IN**.
2. **Windows:** Settings → Privacy & security → Microphone → *Let desktop apps access your microphone* must be ON.
3. **macOS:** System Settings → Privacy & Security → Microphone → allow **Terminal**.
4. Check the cable is in the *line-in* (blue) or *mic* (pink) jack, and that the radio is on with volume up if you
   use the headphone jack.
5. **Linux:** install `libportaudio2` and check `pavucontrol` isn't muting the input.

**It's distorted / the input meter is red.**
Lower the level at the source:
- with the headphone jack, turn the radio's volume down;
- otherwise lower the input level in the OS (Windows Sound → input volume, macOS Sound → input volume), and turn
  off Windows *Audio enhancements* and any *Mic Boost*.

INPUT AUTO-LEVEL reduces gain at once, but it can't undo clipping that already happened in the sound card.

**I hear a 60 Hz (or 50 Hz) hum or buzz.**
That's usually a ground loop between the radio, computer and any mains-powered supply. The HUM / BUZZ module
removes up to 33 harmonics automatically. For the cleanest audio:
- add a **ground-loop isolator** on the audio cable;
- run the radio on batteries;
- try the laptop unplugged.

**There's a steady whine near 1 kHz.**
Typical of cheap USB audio adapters (USB frame noise). DC / TONE CLEAN finds and notches it automatically. A
different USB port, a short extension cable or a powered hub often helps.

**Lots of crackling / static crashes.**
- Lightning (QRN) and electric fences cause crashes: CRASH REPAIR handles them.
- If the coach suggests lowering RF GAIN or switching the attenuator on, try it. Less gain lowers the crashes as
  much as the signal.
- Thunderstorm risk is shown on SKYWATCH.

**The noise is a constant buzz that changes when I switch things off.**
That's local electrical noise from LED bulbs, phone chargers, routers, plasma TVs or solar inverters. Tune an
empty frequency, watch NOISE on RECEIVE, and switch devices off one at a time. Moving the antenna away from the
house beats any filter.

**Do the filters change what's recorded?**
**● REC** records the processed (filtered) audio by default; the recorder can also take the raw input. The log's
reception capture stores both the raw and the cleaned spectrum, so you can always compare.

**Will DX-HQ ever play sound on its own?**
No. PC SPEAKERS is **off** by default and stays off until you switch it on. The simulator and demo are silent too.

## Identification & logging

**How does IDENTIFY decide?**
It takes every scheduled broadcast on the tuned frequency (± tolerance) that's on air now, and scores each by the
propagation model (path, time, power, beam direction), distance, schedule fit and your past logs. With 🗣 LANGUAGE
it also listens for the language. Candidates show their confidence. It's a ranked shortlist, not a guarantee:
schedules change, and stations relay each other.

**What do verified, probable, tentative and unidentified mean?**
- **verified**: you're sure (heard the ID, or confirmed later);
- **probable**: very likely;
- **tentative**: possible, with the alternatives kept with the entry;
- **unidentified**: logged for the record, station unknown.

Only *verified* and *probable* count in totals and tick off wishlist items.

**What is SINPO?**
A 5-digit reception report, each digit 1 (worst) to 5 (best): **S**ignal strength, **I**nterference, **N**oise,
**P**ropagation (fading), **O**verall. DX-HQ suggests one from the measurements, and your ear has the last word.

**My station isn't in the database.**
Press **+ ADD STATION** on the DATABASE page (USER source). Schedules come from four independent lists, merged so
each broadcast appears once:
- **EiBi** (worldwide SW, seasonal);
- **HFCC** (the broadcasters' own coordinated filings, with power and beam direction);
- **Aoki / NDXC** (Nihon DX Club, strong on Asia and the Pacific);
- **FCC** (North American AM).

They refresh weekly (FCC monthly). A station missing from one list is often in another; the SRC column shows
which lists carry each row.

**Why does a station show "EiBi+Aoki+HFCC"?**
Because all three lists carry that broadcast. DX-HQ merges them (same frequency, overlapping time, same country or a
nearby transmitter) and treats the agreement as evidence that the schedule is real and current, so IDENTIFY ranks it
a little higher.

**Can I import my old logbook?**
There's no importer yet. Each entry needs a frequency, time and station (coordinates help). The LOG form accepts a
past UTC time, and a script can POST entries to `/api/log`. See [ABOUT → contributing](ABOUT.md#contributing).

**How do I export?**
LOG → **CSV** (spreadsheet) or **DATASET .JSONL** (every field of every snapshot, one line per entry, for analysis
or machine learning).

## Propagation & scores

**What do the percentages mean?**
A 0–100 **chance score** from the model's predicted signal-to-noise ratio:

| Score | Meaning |
|---|---|
| under 10 | long shot |
| 10–30 | possible |
| 30–55 | likely |
| above 55 | strong |

**POSSIBILITY** in DATABASE is the best chance while the station is on air within the window you chose.

**How accurate is it?**
It's a teaching and planning model, much simpler than VOACAP, but it uses live inputs: solar flux, Kp, X-ray flux
and real ionosonde measurements. It also learns a per-band correction from your logs and HEARD/MISSED re-checks.
Treat it as "where to look first", not a promise.

**Why are MW stations strong at night and gone by day?**
The D layer absorbs MW skywave in daylight. After dark it disappears and MW signals reflect off the E/F layers for
hundreds to thousands of km. The LAB animates exactly this.

**What's the greyline?**
The band of dawn and dusk around the Earth. Paths along it often have low absorption and strong signals. MAP shows
it live, and the LAB has a lesson on it.

**A flare happened and everything went quiet.**
X-ray flares (M and X class) cause sudden D-layer absorption on the sunlit side: a shortwave fade-out lasting
minutes to an hour. SKYWATCH's Sun turns orange/white and the model lowers sunlit-path scores. Night-side paths
are unaffected.

## Data & privacy

**Where is my data?**
In the `data/` folder inside the DX-HQ folder (or the folder you set with `--data` / `DXHQ_DATA`):
- `config.toml`;
- `dxhq.db` (SQLite);
- `recordings/`, `captures/`, `models/` and `cache/`.

Back it up by copying the folder.

**What goes over the internet?**
Only requests for public data:
- EiBi, HFCC, Aoki/NDXC and FCC station schedules (one request each per refresh);
- NOAA SWPC space weather;
- KC2G ionosondes;
- Open-Meteo weather for your home and the transmitter sites you log;
- NASA SDO solar images;
- OpenStreetMap search, only when you search an address.

AI models download only when you press GET. No logs, audio or recordings are ever uploaded.

**Is my location sent anywhere?**
Your home coordinates go to Open-Meteo (to fetch local weather and thunderstorm risk). They never go anywhere else,
and the coordinates themselves stay in `data/config.toml`. Set a city-level location if you prefer.

## AI

**Do I need AI?** No. See [AI.md](AI.md) for what it adds.

**Which model should I pick?** The one AI SETUP recommends for your machine. You can switch tiers any time.

**Can I use a cloud AI?** Not built in; DX-HQ is designed to stay local. Ollama can run on another computer on your
network.

## Windows

**"Windows protected your PC."** Click **More info → Run anyway**. Unblocking the zip first (Properties → Unblock)
avoids it. See [INSTALL → Windows first run](INSTALL.md#windows-first-run).

**"Python was not found" even though I installed it.** Re-run the installer and tick **Add python.exe to PATH**, or
install it with `winget install Python.Python.3.12`, then open a *new* window. The launcher ignores the Microsoft
Store stub.

**A firewall prompt appeared.** DX-HQ listens on localhost only. Cancel, or allow Private networks only (needed only
for `--host 0.0.0.0`).

**Which audio device: "MME", "WASAPI", "DirectSound"?** They're different Windows drivers for the same hardware.
Use WASAPI for the cleanest path: SYSTEM → RADIO INPUT LEVEL & PATH offers a one-click switch.

## macOS

**"Cannot be opened because the developer cannot be verified."** Right-click → **Open → Open**, or System Settings
→ Privacy & Security → **Open Anyway**. Or run `xattr -dr com.apple.quarantine <DX-HQ folder>` once. See
[INSTALL → macOS first run](INSTALL.md#macos-first-run).

**It says Python is too old.** macOS's built-in python3 is 3.9. Install 3.12 from python.org or
`brew install python@3.12`.

**No audio input, even though the adapter is connected.** Allow **Terminal** in System Settings → Privacy & Security
→ Microphone, then restart DX-HQ.

**Does it run natively on Apple Silicon?** Yes, including MLX-accelerated Whisper.

## Linux

**No input devices are listed.** `sudo apt install libportaudio2` (Debian/Ubuntu), then restart.

**"ensurepip is not available".** `sudo apt install python3-venv`.

**The window opens as a browser tab.** Install Chrome, Chromium, Edge or Brave. DX-HQ uses one of them for its own
app window.

## Performance

**DX-HQ uses a lot of CPU.** The DSP chain runs 48,000 samples a second through up to 15 modules. Options:
- switch off NEURAL NR, LOOKAHEAD or SELF-TUNE;
- close the MAP tab (heavy redraws);
- turn on *Reduced motion* in SYSTEM.

The rack header shows the audio CPU load and pauses background jobs when it's busy.

**There's a delay between RAW and PROCESSED.** The filters need up to ~250 ms (noise reduction, neural model,
200 ms lookahead). RAW is delayed by the same amount so switching is seamless. Turning LOOKAHEAD off cuts 200 ms.

**DATABASE searches are slow the first time.** Ranking thousands of schedules over a 24-hour window runs the model
many times. Results are cached and pre-warmed in the background, so the next searches take about a second.

## Themes & display

**How do I change the look?** SYSTEM → SCREEN THEME: CLASSIC, PHOSPHOR, MODERN, TACTICAL or DEEP SPACE. Saved
per computer.

**The scanlines bother me.** Turn on *Reduced motion* in SYSTEM → INTERFACE. It removes the scanlines from readouts
and graphs and stops animations. MODERN has the lightest scanlines.

**The text is too small.** Use your browser zoom in the DX-HQ window (Ctrl/Cmd + and −). The layout adapts.

**Can I hide the boot sequence?** SYSTEM → INTERFACE → untick BOOT SEQUENCE.

## Development

**How is it built?** Python (FastAPI, numpy/scipy, SQLModel) on the server, plain JavaScript modules with D3 in the
browser. No build step.

**Run the tests:** `.venv/bin/python -m pytest -q` (Windows: `.venv\Scripts\python -m pytest -q`).

**Regenerate the demo and screenshots:** `python tools/make_demo.py --force`, then `python tools/screenshots.py`.

**Contributing:** see [ABOUT → contributing](ABOUT.md#contributing).
