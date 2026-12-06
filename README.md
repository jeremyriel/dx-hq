<p align="center"><img src="docs/img/banner.png" width="85%" alt="DX-HQ: DX Headquarters, shortwave and medium-wave listening"></p>

<p align="center"><b>A listening post for shortwave and medium-wave (AM) radio</b><br>
Clean up your radio's audio · identify what you hear · log it with the conditions · see it on the map · know what to try next</p>

<p align="center">
  <a href="docs/INSTALL.md">Install</a> ·
  <a href="docs/USAGE.md">Usage</a> ·
  <a href="docs/FEATURES.md">Features</a> ·
  <a href="docs/AI.md">Local AI</a> ·
  <a href="docs/FAQ.md">FAQ</a> ·
  <a href="docs/ABOUT.md">About</a>
</p>

<p align="center"><img src="docs/img/hero-receive.gif" width="100%" alt="DX-HQ RECEIVE: live spectrum, raw and cleaned waterfalls, filter rack, signal quality gauge and coach"></p>

DX-HQ runs on your own computer, next to any shortwave or AM receiver. Plug the radio's audio into the computer and DX-HQ:

- **cleans the audio live** with a self-tuning filter rack (hum, whine, static crashes, hiss, fading), and lets you flip to RAW with the space bar;
- **identifies stations** from the frequency, time, your location and a propagation model, and can listen for the language with local AI;
- **logs every catch** with a full snapshot: SINPO, a 30-second signal recording of the spectrum, space weather, the ionosphere, weather at both ends, the path prediction and your radio's settings;
- **draws your log on a map** with great-circle traces, the greyline, ionosondes and the aurora oval;
- **coaches you**: which station is likely right now, which control on *your* radio to turn next, and when to re-check a station you've heard before.

It works with any receiver: a pocket portable, a tabletop communications receiver or an SDR. You tell DX-HQ which controls your radio has, and the coach only ever suggests those.

<p align="center"><img src="docs/img/hero-map.gif" width="100%" alt="MAP: great-circle traces from Chicago to every logged station, greyline and ionosondes"></p>

## A quick tour

<p align="center"><img src="docs/img/hero-tour.gif" width="100%" alt="Tour of the DX-HQ pages: RECEIVE, LOG, MAP, SKYWATCH, DATABASE, MISSIONS, LAB"></p>

> All screenshots and animations come from the built-in **demo station**: a made-up listener at the University of Illinois Chicago with 160 synthetic log entries. Run it yourself with `start_dxhq_demo`.

| | |
|---|---|
| **1 · RECEIVE**: live audio console. Spectrum, RAW and CLEANED waterfalls, the smart filter rack, signal-quality gauge, your radio's controls, the COACH, and ⌖ IDENTIFY / ● REC / ✎ LOG IT. | <img src="docs/img/receive.png" width="480"> |
| **2 · LOG**: your logbook. Every entry keeps SINPO, ID confidence, recordings with transcripts, and a complete snapshot of conditions at that moment. CSV and JSONL export. | <img src="docs/img/log.png" width="480"> |
| **3 · MAP**: traces to everything you've heard, on a flat map, a 3D globe or a radar scope centred on home. Greyline, ionosondes, aurora, range rings, replay. | <img src="docs/img/map.png" width="480"> |
| **4 · SKYWATCH**: space weather that matters for radio. The live Sun, flares, Kp, solar wind, ionosondes, band conditions and an AI briefing. | <img src="docs/img/skywatch.png" width="480"> |
| **5 · PROPAGATION LAB**: an animated ray-trace of any path, 24-hour band heatmaps and 48-hour path forecasts. See *why* a station is in or out. | <img src="docs/img/lab.png" width="480"> |
| **6 · DATABASE**: every scheduled broadcast from four lists (EiBi, HFCC, Aoki/NDXC, FCC AM), merged and ranked by your chance of hearing it now or in the next hours. | <img src="docs/img/database.png" width="480"> |
| **7 · MISSIONS**: tonight's targets, stations to re-check at their best time, and a wishlist with suggestions for your location. | <img src="docs/img/missions.png" width="480"> |
| **8 · RADIO & ANTENNA**: presets, antenna profiles and which settings and antennas worked best on each band. | <img src="docs/img/radio.png" width="480"> |
| **9 · SYSTEM**: location, your radio and its controls, antenna, audio, screen themes and machine-aware local AI setup. | <img src="docs/img/system-radio.png" width="480"> |

## Five looks

The default **CLASSIC** HUD, plus **PHOSPHOR**, **MODERN**, **TACTICAL** and **DEEP SPACE**. Switch in SYSTEM → SCREEN THEME. Colours, fonts and scanlines change everywhere, waterfalls and maps included.

<p align="center"><img src="docs/img/gif-themes.gif" width="100%" alt="The five DX-HQ themes"></p>

## Quick start

You need **Python 3.10 or newer** ([python.org](https://www.python.org/downloads/)) and **Chrome, Edge or Brave**, which gives DX-HQ its own app window.

1. **Download** the latest release zip from the [Releases](../../releases) page and unzip it anywhere.
2. **Double-click the launcher:**

   | Windows | macOS | Linux |
   |---|---|---|
   | `start_dxhq.bat` | `start_dxhq.command` | `./start_dxhq.sh` |

   The first start installs everything it needs into a private `.venv` folder, which takes a few minutes. Later starts take seconds.
3. **Follow the first-time setup**: location, radio and controls, antenna, audio input and (optionally) local AI.

First time on Windows or macOS? The system may warn about a downloaded script. [INSTALL.md](docs/INSTALL.md) explains each prompt (SmartScreen, Gatekeeper, microphone permission) step by step.

**Just looking?** Double-click `start_dxhq_demo.bat` / `start_dxhq_demo.command` (or run `start_dxhq.sh --demo`) to open the demo station in its own window. Your own data isn't touched.

## What you need

- **A receiver** with a headphone or line-out jack, or an SDR.
- **A way into the computer**: the line-in or mic jack, a cheap USB audio adapter, or a virtual audio cable for SDR software. See [hook-up](docs/INSTALL.md#4-connect-your-radio).
- **A computer:** Windows 10/11, macOS 12+ (Intel or Apple Silicon) or Linux. 8 GB RAM is enough; local AI is optional and sized to your machine.

## Privacy

Everything stays on your computer: logs, recordings, location and AI. DX-HQ contacts only public data services (station schedules, NOAA space weather, ionosondes, weather, NASA solar images), and AI model hosts only when you press a download button. [Details](docs/ABOUT.md#privacy).

## Documentation

| | |
|---|---|
| [INSTALL](docs/INSTALL.md) | Python, first run on Windows/macOS/Linux, security prompts, audio hook-up, GPU extras, updating |
| [USAGE](docs/USAGE.md) | A complete listening session, step by step, plus keyboard shortcuts |
| [FEATURES](docs/FEATURES.md) | Every page and panel in depth |
| [AI](docs/AI.md) | What the local models do, tiers, sizes, Ollama, CUDA and Apple MLX |
| [FAQ](docs/FAQ.md) | Radios, antennas, audio, identification, propagation, troubleshooting |
| [ABOUT](docs/ABOUT.md) | Purpose, design, data sources and licences, credits, contributing |

## License

MIT © 2026 Jeremy Riel. See [LICENSE](LICENSE). Bundled fonts are under the SIL Open Font License ([web/fonts](web/fonts/README.md)). Third-party data (EiBi, HFCC, Aoki/NDXC, FCC, NOAA SWPC, KC2G/GIRO, NASA SDO, Open-Meteo, OpenStreetMap, Natural Earth) stays subject to each provider's terms; see [ABOUT](docs/ABOUT.md#data-sources).
