# Installing DX-HQ

DX-HQ is a local app: a small Python server plus a window that shows the interface. You install Python once; the
launcher takes care of everything else (a private `.venv` folder with the packages, offline map data, the app window).

**Contents**
1. [Requirements](#1-requirements)
2. [Install Python](#2-install-python)
3. [Download DX-HQ and start it](#3-download-dx-hq-and-start-it)
   - [Windows first run](#windows-first-run) · [macOS first run](#macos-first-run) · [Linux](#linux)
4. [Connect your radio](#4-connect-your-radio)
5. [First-time setup wizard](#5-first-time-setup-wizard)
6. [Optional: GPU acceleration and local AI](#6-optional-gpu-acceleration-and-local-ai)
7. [The demo station](#7-the-demo-station)
8. [Updating, moving, backing up, uninstalling](#8-updating-moving-backing-up-uninstalling)
9. [Command-line options](#9-command-line-options)

---

## 1. Requirements

| | Minimum | Comfortable |
|---|---|---|
| OS | Windows 10, macOS 12, a 2022+ Linux | Windows 11, macOS 14, Ubuntu 24.04 |
| CPU | any 64-bit, 4 threads | 8 threads |
| RAM | 8 GB | 16 GB (for the STANDARD AI tier) |
| Disk | 1.5 GB (app + packages) | +0.5–3 GB for optional AI models |
| Browser | Chrome, Edge, Brave or Chromium (for the app window) | — |
| Python | 3.10 – 3.13 | 3.12 |

Internet is needed for the first install and for live data (station schedules, space weather). Listening, logging
and the AI models work offline once installed.

## 2. Install Python

<details open><summary><b>Windows</b></summary>

- **Easiest:** double-click `start_dxhq.bat`. If Python is missing it offers to install Python 3.12 with *winget*
  (Microsoft's package manager): press **Y**, wait, then close the window and double-click the launcher again.
- **Manual:** download the installer from [python.org/downloads](https://www.python.org/downloads/). On the first
  screen tick **"Add python.exe to PATH"**, then *Install Now*.
- The Microsoft Store "python" stub doesn't count. The launcher checks for a real Python 3.10+.
</details>

<details open><summary><b>macOS</b></summary>

- The `python3` that ships with macOS (or the Xcode tools) is **3.9, which is too old**.
- Install the **macOS 64-bit universal2 installer** from [python.org/downloads/macos](https://www.python.org/downloads/macos/).
  At the end of the installer, run *Install Certificates.command* when offered.
- Or with Homebrew: `brew install python@3.12`.
- The launcher finds python.org and Homebrew Pythons automatically.
</details>

<details open><summary><b>Linux</b></summary>

```bash
# Debian / Ubuntu / Mint
sudo apt install python3 python3-venv libportaudio2
# Fedora
sudo dnf install python3 portaudio
# Arch
sudo pacman -S python portaudio
```
`libportaudio2` / `portaudio` is the audio library DX-HQ uses to read your sound card.
</details>

## 3. Download DX-HQ and start it

1. On the project's GitHub page open **Releases** and download `DX-HQ-<version>.zip`. You can also use
   **Code → Download ZIP**, or `git clone`.
2. Unzip it somewhere permanent, e.g. `Documents\DX-HQ` (not inside the Downloads zip preview).
3. Double-click the launcher for your system:

| System | Launcher | Demo station |
|---|---|---|
| Windows | `start_dxhq.bat` | `start_dxhq_demo.bat` |
| macOS | `start_dxhq.command` | `start_dxhq_demo.command` |
| Linux | `./start_dxhq.sh` | `./start_dxhq.sh --demo` |

The first start shows a console window while it:
1. creates `.venv`;
2. installs the packages from `requirements.txt` (plus `requirements-mlx.txt` on Apple Silicon or
   `requirements-cuda.txt` when an NVIDIA driver is present);
3. downloads the offline map and chart libraries;
4. starts the server on `http://localhost:8765`, or the next free port;
5. opens DX-HQ in **its own app window**.

This takes 3–10 minutes the first time, depending on your connection, and a few seconds after that.

**Keep the console window open** while you use DX-HQ: it *is* the server. Close it (or press Ctrl+C in it) to quit.

> **The app window.** DX-HQ opens in a dedicated Chrome / Edge / Brave window with its own taskbar or dock icon,
> no tabs and no address bar. It uses a separate browser profile, so it never mixes with your everyday browsing,
> whichever browser is your default. If none of those browsers is installed, DX-HQ falls back to a normal tab in
> your default browser.

### Windows first run

Windows protects you from files downloaded from the internet. You may see some of these the first time. All are
expected for an unsigned open-source app.

1. **"Windows protected your PC" (SmartScreen)** when you double-click `start_dxhq.bat`:
   click **More info**, then **Run anyway**.
2. **Unblock the zip before extracting (recommended).** Right-click the downloaded `.zip` → **Properties** →
   at the bottom tick **Unblock** → **OK**, then extract. This removes the "downloaded from the internet" mark from
   every file inside, so SmartScreen won't ask for each launcher.
3. **Windows Defender Firewall** may ask whether Python can use networks. DX-HQ listens only on your own computer
   (`127.0.0.1`), so you can click **Cancel** or allow *Private networks* only. Allow it only if you plan to open
   DX-HQ from a phone on your Wi-Fi (`--host 0.0.0.0`).
4. **Microphone access.** Windows treats a line-in like a microphone. If DX-HQ shows a flat, silent input:
   **Settings → Privacy & security → Microphone →** turn on **Microphone access** and **Let desktop apps access
   your microphone**.
5. **Sound settings for a clean line-in:** Settings → System → Sound → *Input* → your device:
   - set *Input volume* so peaks sit around −10 dBFS on DX-HQ's meter;
   - turn **Audio enhancements** off;
   - under *Advanced*, pick **48000 Hz**;
   - turn any *Mic Boost* off when feeding a line-level signal.
6. **Pin it.** Right-click the DX-HQ window's taskbar icon → **Pin to taskbar**. Or create a desktop shortcut to
   `start_dxhq.bat` and give it the icon `dxhq.ico` from the DX-HQ folder.

### macOS first run

macOS Gatekeeper blocks scripts downloaded from the internet that aren't signed by an Apple developer account.

1. **"start_dxhq.command cannot be opened because it is from an unidentified developer"** or **"Apple could not
   verify…"**:
   - **Right-click** (or Control-click) `start_dxhq.command` → **Open** → **Open**. You only need to do this once.
   - On macOS 15 Sequoia and newer, right-click → Open may not offer *Open*. Instead, double-click once (it gets
     blocked), then go to **System Settings → Privacy & Security**, scroll to *Security*, click **Open Anyway** next
     to the message about `start_dxhq.command`, and confirm with your password.
2. **"Permission denied" or nothing happens:** the zip lost the executable flag. Open **Terminal** and run:
   ```bash
   cd ~/Documents/DX-HQ          # wherever you unzipped it
   chmod +x start_dxhq.command start_dxhq_demo.command start_dxhq.sh
   ```
3. **Remove the quarantine flag in one go** (an alternative to step 1 for every file):
   ```bash
   xattr -dr com.apple.quarantine ~/Documents/DX-HQ
   ```
4. **Microphone permission.** The first time DX-HQ opens an audio input, macOS asks whether **Terminal** may use the
   microphone. Click **OK**. If you clicked *Don't Allow*, DX-HQ hears silence: go to **System Settings → Privacy &
   Security → Microphone** and switch **Terminal** on (or iTerm, or whichever app runs the launcher). Then restart
   DX-HQ.
5. **Audio MIDI Setup** (Applications → Utilities): select your USB audio adapter and set the format to
   **48,000 Hz**.
6. **Keep it in the Dock.** While DX-HQ's window is open, right-click its Dock icon → Options → **Keep in Dock**.
   That icon reopens the window; start the server with the launcher first.

### Linux

```bash
cd ~/DX-HQ
chmod +x start_dxhq.sh
./start_dxhq.sh
```
- If no input devices appear, install PortAudio (see above) and restart.
- Use `pavucontrol` (PulseAudio/PipeWire) to set the input level and to pick which device DX-HQ records from.
- For SDR software, route its audio with a PipeWire/PulseAudio null sink and choose the sink's *monitor* as
  DX-HQ's input.

## 4. Connect your radio

<p align="center"><img src="img/setup-audio.png" width="90%" alt="The audio step of the setup wizard"></p>

```
 RADIO                          COMPUTER                        DX-HQ
 line out / REC out   ──3.5 mm stereo cable──►  line-in  (best)          SYSTEM → AUDIO DEVICES
 or headphone jack                              mic jack (turn level down)    or the setup wizard
                                                USB audio adapter (~$10, very common)
 SDR software  ──virtual audio cable (VB-CABLE / BlackHole / PipeWire null sink)──►
```

- **Line out vs headphone jack.** A *line out* (or *REC out*) has a fixed level, so the radio's volume doesn't
  matter: tick **"audio from a fixed-level line out"** in SYSTEM → RADIO & CONTROLS. With the **headphone jack**,
  start with the volume low and raise it until DX-HQ's meter peaks around −10 dBFS. Leave that box unticked, and
  the coach will include VOLUME in its suggestions.
- **Hum or a whine near 1 kHz?** That's usually a ground loop or USB noise. DX-HQ's HUM/BUZZ and TONE CLEAN
  filters remove most of it, but a **ground-loop isolator** (a small audio transformer, a few dollars) on the
  cable fixes it at the source. A laptop running on battery is also a quick test.
- **Too loud / distorted?** Lower the input level in the operating system (Windows Sound settings, macOS Sound,
  pavucontrol), or put a 20 dB attenuator cable in line when the source is a headphone jack.
- **SDR:**
  - Windows: [VB-CABLE](https://vb-audio.com/Cable/).
  - macOS: [BlackHole](https://existential.audio/blackhole/).
  - Linux: a PipeWire/PulseAudio null sink.
  - Set the SDR program's audio output to the virtual device, and DX-HQ's input to the same device. Choose the
    **SDR via virtual audio cable** template in RADIO & CONTROLS.
- **Nothing connected yet?** The built-in **SIMULATOR** produces a synthetic AM signal with adjustable hiss, hum,
  whistles, crashes and fading, so you can learn the filters. It is silent unless you turn **PC SPEAKERS** on.

## 5. First-time setup wizard

The first time DX-HQ opens, it walks you through seven short steps. Every step can be skipped and changed later in
**SYSTEM**, and *RUN FIRST-TIME SETUP AGAIN* reopens the wizard.

| Step | What you do | Why it matters |
|---|---|---|
| 1 Welcome | Read the overview, pick a screen theme, or open the demo station | — |
| 2 Location | Search your town, use the device's location, or type coordinates | Distances, bearings, day/night, greyline and the propagation model all start from home |
| 3 Radio | Pick a template, type your model, tick the controls it has and the ones the coach may suggest | The coach and learner only work with real controls on your radio |
| 4 Antenna & you | Antenna type, length, description; your name/callsign | Saved with every log; used for advice and as "logged by" |
| 5 Audio | Pick the input, check the level meter, read OS-specific tips | Clean audio is what everything else is built on |
| 6 AI | See the recommended tier for this computer and download the models you want | Optional transcription, language ID, neural denoiser, briefings |
| 7 Ready | A tour of the nine pages | — |

<p align="center"><img src="img/setup-welcome.png" width="49%"> <img src="img/setup-radio.png" width="49%"></p>
<p align="center"><img src="img/setup-ai.png" width="70%"></p>

## 6. Optional: GPU acceleration and local AI

AI is optional. DX-HQ is fully usable without it. See [AI.md](AI.md) for what each model does.

- **Apple Silicon (M1–M4):** the launcher installs `mlx-whisper` automatically, so transcription runs on the Metal
  GPU.
- **NVIDIA GPU (Windows/Linux):**
  1. Install the current driver from [nvidia.com/drivers](https://www.nvidia.com/Download/index.aspx) and restart.
  2. Start DX-HQ: the launcher detects `nvidia-smi` and adds the CUDA libraries (`requirements-cuda.txt`, about
     1 GB).
  3. SYSTEM → HARDWARE & AI DIAGNOSTICS should show *faster-whisper on cuda*.
- **CPU only:** works fine with the LITE or STANDARD tier.
- **Ollama** (optional, for plain-English briefings and explanations):
  1. Install from [ollama.com/download](https://ollama.com/download) and start it.
  2. Press **GET** next to the Ollama model in SYSTEM → AI SETUP.
  3. Ollama can also run on another computer: set its address in SYSTEM → AI / OLLAMA.

## 7. The demo station

`start_dxhq_demo.bat` / `start_dxhq_demo.command` / `./start_dxhq.sh --demo` builds and opens a synthetic station
at the University of Illinois Chicago. It includes:
- 160 log entries from 37 stations over 90 days;
- 26 recordings with transcripts;
- re-check attempts, a wishlist, settings analytics;
- a frozen space-weather snapshot that includes an M1.4 flare.

It runs from its own `data-demo/` folder on port 8785+, so it can run next to your real station without touching
it. Rebuild it any time with `python tools/make_demo.py --force`. Every screenshot in this documentation comes from
it.

## 8. Updating, moving, backing up, uninstalling

- **Update:** download the new release and unzip it over the old folder (or `git pull`). Your `data/` folder is
  never overwritten. On the next start the launcher notices the changed requirements and updates `.venv` itself.
- **Back up:** copy the `data/` folder. It holds:
  - `config.toml` (your settings);
  - `dxhq.db` (logbook, missions, analytics);
  - `recordings/`, `captures/` and `models/`.
- **Move to another computer:** copy the whole DX-HQ folder except `.venv`, or just copy `data/` into a fresh
  install.
- **Use a different data folder:** `start_dxhq.bat --data D:\Radio\dxhq-data`, or set the environment variable
  `DXHQ_DATA`.
- **Uninstall:** delete the DX-HQ folder. Optional AI models live in your user cache. Delete them too if you like:
  - Whisper models: `%USERPROFILE%\.cache\huggingface` on Windows, `~/.cache/huggingface` on macOS/Linux;
  - Ollama models: `ollama rm <model>`.

## 9. Command-line options

All launchers pass their options to `run.py`:

| Option | Effect |
|---|---|
| `--demo` | Run the synthetic demo station (`data-demo/`, port 8785+) |
| `--data DIR` | Use another data folder |
| `--port 8765` | Preferred port (the next free one is used if it's busy) |
| `--host 0.0.0.0` | Also listen on your network (open `http://<this-pc>:8765` from a phone or tablet) |
| `--tab` | Open a normal browser tab instead of the app window |
| `--no-browser` | Don't open any window (server only) |

Manual start without the launcher: `python launcher.py` (same as the launchers), or `.venv/bin/python run.py`
(`.venv\Scripts\python run.py` on Windows).
