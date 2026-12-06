# About DX-HQ

<p align="center"><img src="../web/dxhq-256.png" width="96" alt="DX-HQ logo"></p>

**DX-HQ (DX Headquarters)** is a free, open-source listening post for shortwave and medium-wave (AM) radio, created
by **Jeremy Riel** and released under the MIT licence.

## Why it exists

Listening for distant stations ("DXing") is a hobby of patience and detective work: knowing when a path will open,
pulling a voice out of hiss and fading, working out who it was, and keeping a record. The tools for each part
usually live in different places: schedule spreadsheets, propagation websites, audio software, a paper logbook.

DX-HQ puts them in one place and ties them together:

- **the conditions decide what you look for**: space weather, the ionosphere and a propagation model rank every
  schedule;
- **the audio is cleaned and measured**, so you hear more and the app knows how good the signal is;
- **every catch keeps its context**: the full environment at that moment, which becomes data you (or a model) can
  learn from;
- **it teaches as it goes**: every display has a plain-language explanation and a live "why now", and the
  PROPAGATION LAB animates what the ionosphere is doing.

It is radio-agnostic: you describe your receiver and antenna, and DX-HQ adapts its coaching to the controls you
actually have.

## Design

- **Local first.** One Python process on your computer and a browser window as the screen. Your data is a folder
  you can copy.
- **Live and explainable.** Automatic changes always say what they did and why (the DSP EVENT FEED, SELF-TUNE
  lines, coach reasons, model reasons).
- **Steady.** Advice is voted over 45 seconds and held, so it doesn't flicker with every fade.
- **Safe by default.** Speakers are off until you turn them on. Downloads happen only when you press a button that
  shows what and how big. Nothing is uploaded.
- **Readable HUD.** A mission-control look (five themes) with real type hierarchy, big numbers and scanlines only
  where they add character.

**Built with:** Python 3 · FastAPI and Uvicorn · NumPy and SciPy · SQLModel/SQLite · sounddevice/PortAudio ·
APScheduler · Astral · D3.js and TopoJSON · faster-whisper / MLX-Whisper · ONNX Runtime · Ollama (optional).

## Data sources

| Source | Used for | Terms |
|---|---|---|
| [EiBi](http://www.eibispace.de/) (Eike Bierwirth) | Worldwide shortwave broadcast schedules and transmitter sites | Free to use; credit EiBi |
| [HFCC](https://www.hfcc.org/data/) (High Frequency Coordination Conference) | Coordinated operational HF schedule with transmitter sites, power and antenna azimuth | Public data files, credit HFCC |
| [Aoki / NDXC](https://ndxc.info/freqdb/) (Nobuo Aoki, Nihon DX Club) | Independent shortwave schedule, strong on Asia and the Pacific | Public club database; fetched at most weekly, credit Aoki / NDXC |
| [FCC AM Query](https://www.fcc.gov/media/radio/am-query) | North American AM stations, power, coordinates | US government public data |
| [NOAA SWPC](https://www.swpc.noaa.gov/) | Kp, solar flux, X-ray, solar wind, alerts, solar cycle, aurora (OVATION) | US government public data |
| [KC2G](https://prop.kc2g.com/) / [GIRO](https://giro.uml.edu/) | Live ionosonde foF2, MUF, hmF2 | Free, polled at most every 15 min as requested |
| [NASA SDO](https://sdo.gsfc.nasa.gov/) | Live Sun images and 48-hour movies | NASA public domain |
| [Open-Meteo](https://open-meteo.com/) | Weather and thunderstorm (QRN) risk at home and transmitter sites | CC BY 4.0, free non-commercial API |
| [OpenStreetMap Nominatim](https://nominatim.org/) | Address search (only when you search) | ODbL; usage policy respected |
| [Natural Earth](https://www.naturalearthdata.com/) / [world-atlas](https://github.com/topojson/world-atlas) | Map borders, coastlines, cities | Public domain |

The demo station's station names and transmitter sites are real public broadcasters. Every log, recording,
transcript, operator and weather value in it is synthetic.

## Models and libraries

| Component | Licence |
|---|---|
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) / [OpenAI Whisper](https://github.com/openai/whisper) models | MIT |
| [MLX-Whisper](https://github.com/ml-explore/mlx-examples) | MIT |
| [Silero VAD](https://github.com/snakers4/silero-vad) | MIT |
| [GTCRN](https://github.com/Xiaobin-Rong/gtcrn) (Rong et al., ICASSP 2024) | MIT |
| [Ollama](https://ollama.com) and the Llama 3.x models | MIT / Llama Community License |
| [D3.js](https://d3js.org/), [TopoJSON](https://github.com/topojson/topojson-client) | ISC |
| Fonts: VT323, JetBrains Mono, Share Tech Mono, Oxanium, Nova Mono, Stardos Stencil, Anonymous Pro, Orbitron, Azeret Mono | SIL Open Font License 1.1 ([web/fonts](../web/fonts/README.md)) |

## Privacy

- **Stays on your computer:** logs, recordings, transcripts, captures, settings, your location and everything the
  AI processes.
- **Sent, and why:**
  - your home coordinates go to Open-Meteo, for local weather and thunderstorm risk;
  - transmitter coordinates go to Open-Meteo, for weather at the far end of a logged path;
  - address searches go to Nominatim, only when you search.
  
  All requests use a generic DX-HQ user agent.
- **Never:** analytics, telemetry, accounts or crash reporting.

## Credits

- **Created by** Jeremy Riel.
- **Station data:** Eike Bierwirth (EiBi), the High Frequency Coordination Conference (HFCC), Nobuo Aoki and the
  Nihon DX Club (NDXC), the FCC.
- **Space weather and ionosphere:** NOAA SWPC, KC2G, GIRO, NASA SDO.
- **Speech and denoising models:** OpenAI Whisper, SYSTRAN, Silero, Xiaobin Rong et al.
- **The shortwave listening community**, whose logs, forums and schedule work make the hobby possible.

## Contributing

Issues and pull requests are welcome.

- **Run from source:** clone, then run `python launcher.py` (or a `start_dxhq` launcher).
- **Tests:** `python -m pytest -q` inside `.venv`. Please add a test with fixes and features.
- **Layout:**
  - `dxhq/`: the server (`app.py`, `api_data.py`, `audio/`, `prop/`, `advisor/`, `ai/`);
  - `web/`: the interface (ES modules, no build step);
  - `tools/`: the demo generator, screenshots and GIFs, icons, release packaging.
- **Radio templates** live in `dxhq/radio_templates.py`. Keep them generic (categories, not exact model specs) so
  nothing is misstated.
- **Themes:** a theme is one `[data-theme]` block of CSS custom properties in `web/css/hud.css` plus an entry in
  `THEMES` (`web/js/core.js`). Canvas code maps colours through `tc()`.
- **Docs and screenshots:** `python tools/make_demo.py --force` then `python tools/screenshots.py`. Never use real
  personal data in screenshots.

## License

MIT © 2026 Jeremy Riel. See [LICENSE](../LICENSE).
