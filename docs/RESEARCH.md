# DX-HQ — Research Notes

Reference notes behind every feature in DX-HQ: audio cleanup, propagation physics, data sources,
and practical receiver and antenna advice. Examples use a typical portable receiver fed by an outdoor
random wire + 9:1 unun; DX-HQ itself adapts to whatever radio and antenna you describe in SYSTEM.

---

## 1. A typical receive chain, end to end

```
 wire antenna ──► 9:1 unun ──► coax ──► [common-mode choke] ──► receiver (external antenna input)
                                                                   │  (AM demodulator, Wide/Narrow IF,
                                                                   │   RF gain, DX/Local, bass/treble)
                                                                   ▼
                                    line / headphone out ──► [ground-loop isolator] ──► PC line-in
                                                                   ▼
                                    DX-HQ: gain → filters → speakers / browser / recorder
```

Important consequence: the radio has **already demodulated** the AM signal. The PC only sees audio
(roughly 50 Hz – 5 kHz). Software can remove hum, hiss, whistles, clicks and level problems, but it
cannot recover a signal buried below the noise *before* demodulation — that job belongs to the antenna,
the choke, the radio's bandwidth filter and RF gain. That's why DX-HQ's **Coach** tells you which
*knobs* to turn, not just which filters to enable.

### Common receiver controls (what the coach can model)
| Control | What it does | When to use |
|---|---|---|
| Band / frequency (coarse + fine dial-in-dial) | Tunes the station | Fine-step ±1 kHz: some transmitters are slightly off-frequency |
| Wide / Narrow bandwidth | Changes the IF filter width (~6 kHz vs ~3 kHz typ.) | Narrow when a neighbour splatters or whistles; Wide for clean strong music |
| DX / Local, attenuator | Front-end attenuation | Local when a long wire overloads the receiver (mush, phantom stations, distortion) |
| RF Gain | Continuous front-end gain | Reduce in the evening on crowded bands; max for weak daytime DX |
| Bass / Treble or Tone | Audio tone | Treble down to tame hiss; bass down to reduce hum/rumble |
| Antenna input | Whip / clip terminals / F-connector / coax | External wire for SW; MW mainly via the internal ferrite bar |
| Ferrite orientation | Internal MW bar antenna is directional | Rotate the radio: broadside to the station = peak, end-on = null (great for nulling interference) |

Which of these the coach suggests depends on your radio profile (SYSTEM → RADIO & CONTROLS): it never suggests a control your radio lacks. Many portables have no SSB/sync detector; that is recorded in the profile too.

| Also common | What it does | When to use |
|---|---|---|
| AGC fast/slow | Gain-control speed | Slow rides shortwave fading more smoothly |
| Preamp | Extra front-end gain | Weak signals on a quiet band; off on busy bands |
| Bandwidth steps (6/4/3/2 kHz) | IF filter on DSP radios | Narrowest that keeps the voice intelligible |

---

## 2. Audio filters — catalogue of everything worth doing

| # | Stage | Problem it fixes | Technique | Notes / risk |
|---|---|---|---|---|
| 1 | Input gain + soft clip | Headphone jack is a weak/variable source | Gain, `tanh` soft limiter | Calibrate so loud peaks stay below −3 dBFS |
| 2 | High-pass (80–250 Hz) | Rumble, mains hum fundamentals | 4th-order Butterworth HPF | AM voice has little useful content below 200 Hz |
| 3 | Hum notch comb | 50/60 Hz + harmonics from ground loops / PSUs | Cascade of IIR notches at n·f₀, f₀ auto-detected | Hardware fix: ground-loop isolator |
| 4 | Band-pass / low-pass | Hiss above voice band, adjacent-channel splatter | Butterworth BP (e.g. 250–3400 Hz), edges auto-set | Narrower = cleaner but muffled |
| 5 | Automatic heterodyne notch | Steady whistles: adjacent carriers 5/9/10 kHz away beating, birdies | Persistent narrow FFT peak detection → tracked IIR notch (Q≈30) | Classic broadcast DX problem (e.g. 5 kHz splits on SW) |
| 6 | Spectral noise reduction | Steady hiss / static floor | STFT Wiener gain from a minimum-statistics noise estimate; "learn noise" snapshot | Too strong = "underwater/musical noise"; cap the attenuation (≈12–15 dB) |
| 7 | Impulse noise blanker | Lightning crashes (QRN), electric fences, switching PSUs, LED drivers | Detect samples far above local median envelope; interpolate across | Lightning static is the big summer MW killer |
| 8 | LMS adaptive line enhancer ("DSP NR") | Random noise around tonal/voiced sounds | Delayed-input normalized LMS predictor; predictable part = signal | Old-school ham-radio NR, light on CPU |
| 9 | Fade-compensating AGC | QSB fading (multipath / polarisation rotation) | Envelope follower, fast attack / slow release, max gain cap | Too-fast AGC "pumps" noise up between words |
| 10 | Compressor / leveler | Loudness jumps between stations | RMS compressor with makeup gain | |
| 11 | Voice presence EQ | Muffled audio (esp. after Narrow filter) | Peaking EQ +3–6 dB around 1.5–2.5 kHz | Improves intelligibility more than loudness does |
| 12 | Treble shelf | Harsh splatter | High-shelf cut | |
| 13 | ML denoise (optional) | Heavy noise | RNNoise (CPU), DeepFilterNet (GPU) | Can mangle music; best for speech |

### Analysis (measurement) taps
- **Spectrum / waterfall** — see whistles (vertical lines), hum (lines at 60/120/180 Hz), fading (horizontal banding).
- **Noise floor** — low percentile of frame energies.
- **SNR estimate** — loud-frame energy vs. noise-floor energy (speech-band).
- **Spectral flatness** — geometric/arithmetic mean of spectrum: ~1 = pure noise, ≪1 = program audio.
- **Fade depth/rate** — envelope variance over ~5 s.
- **Clipping** — fraction of samples near full scale.
- **Hum level** — energy in 60 Hz harmonic bins vs. neighbours.
- **Heterodyne detection** — narrow peaks persisting > 1 s.
- **Impulse rate** — clicks per second above envelope threshold.
- **Signal Quality Index (SQI)** — DX-HQ's 0–100 blend of the above; used by the Coach to say
  "better/worse" after every knob turn.

---

## 2b. What real audio from this setup looks like, and the adaptive design (2026-11-30)
A 6-minute passive measurement of the live line-in (5950 kHz, evening) found:

| Finding | Number | Consequence |
|---|---|---|
| Input hot | raw peaks median −3.9, p95 −0.1 dBFS | soft-clip distortion; auto-level to −6 dBFS peaks |
| Hiss-limited | speech-band SNR ~4.5 dB, flatness 0.4 | noise reduction is the main job; learn noise in the *gaps* |
| Buzz, not only hum | lines at 120 (+21 dB), 360, 420, 480, 600 Hz | rectifier/switching buzz in the voice band; needs many very narrow notches locked to exact f₀ |
| USB whine | 1014–1020 Hz cluster (+15 dB) | USB 1 kHz frame noise from the dongle; one narrow notch |
| Fading | envelope autocorrelation half-time ~11 s; 50 s dead-air dropout | the radio's AGC levels loudness, so fades raise the *hiss*; never boost gaps |

**Why each adaptive pass exists:**
- **Speech detector (Silero VAD):** knowing when someone talks lets NR estimate noise only between words. That's the classic weakness of minimum statistics on fading signals. The leveler won't pump hiss up in pauses, and SNR can be measured as speech level minus gap level.
- **Decision-directed a-priori SNR** (Ephraim & Malah 1984) instead of plain spectral subtraction: much less "musical noise" at the same attenuation.
- **Fade equalizer:** multipath (selective) fading puts moving notches in the audio spectrum. Restoring the long-term spectral shape, bounded and only where SNR allows, undoes some of the hollow sound.
- **Crash repair by linear prediction:** filling a 1–10 ms gap with an LPC extrapolation from both sides, as audio restoration tools do, sounds far better than muting or interpolating. Detection must be robust (median-based) and require short, broadband events, or it chops speech. The old blanker did exactly that.
- **Closed loop (SELF-TUNE):** filters were previously tuned from the *input* only. Scoring the *output* on the same recent audio with candidate settings lets the system pick what actually works on tonight's signal.
- **Learning:** settings that won are stored with their context (band, solar hour, SNR, fade period, space weather) and become the starting point next time. Knob moves (RF/BASS/TREBLE) are treated as a bandit problem: exploit what helped, occasionally suggest something untried.
- **Neural denoiser (optional):** GTCRN (Rong et al., ICASSP 2024) is a ~48k-parameter speech enhancement network small enough for real-time CPU use. It helps most on speech buried in noise.
- **AI EAR (optional):** speech-recognizer confidence on processed vs raw audio is a practical, non-intrusive intelligibility proxy.

## 3. How MW and SW travel — propagation primer

### The ionosphere layers
| Layer | Height | Day | Night | Effect |
|---|---|---|---|---|
| **D** | 60–90 km | Strong (needs sunlight) | Vanishes ~30 min after sunset | **Absorbs** MW and low SW; absorption ∝ 1/f² |
| **E** | 90–130 km | Moderate | Weak | Reflects MW at night; Sporadic-E in summer |
| **F1** | 150–220 km | Daytime only | Merges into F2 | |
| **F2** | 220–400 km | Densest; highest critical frequency | Persists, lower density | **Reflects SW** over thousands of km |

### Key quantities
- **foF2** – critical frequency: highest frequency reflected straight up. Typically 3–12 MHz.
- **MUF(3000)** ≈ foF2 × M(3000)F2 (M ≈ 3–3.5): highest frequency usable for a 3000 km hop.
  Above the MUF signals **punch through** into space (skip over you).
- **LUF** – lowest usable frequency: below it, D-layer absorption wins. High at midday, ~0 at night.
- **Skip zone** – region between groundwave range and first skywave landing where nothing is heard.
- **Hops** – long paths take several bounces (≈ 4000 km per F2 hop max); each hop costs a few dB.

### Rules of thumb (built into the prediction engine)
- **MW (530–1700 kHz)**: groundwave by day (100–300 km). Skywave only when the **path is dark** —
  the D layer must be gone. Best: deep night, winter, solar minimum, low Kp. Dusk/dawn at one end =
  "sunset/sunrise skip" enhancement.
- **SW day**: higher bands (13, 15, 17, 19 MHz / 22–16 m) — MUF is high, low bands absorbed.
- **SW night**: lower bands (49, 41, 31 m / 6–10 MHz) — MUF drops, D layer gone.
- **Greyline**: along the day/night terminator, D layer is thin on both ends while F2 is still dense —
  favourable long-distance window.
- **Season**: winter nights are quieter (less lightning QRN) and longer; summer has more static.

### Space weather indices
| Index | Source | Meaning for you |
|---|---|---|
| **SFI / F10.7** | Penticton 10.7 cm flux | Higher = denser F2 = higher MUF = higher bands open |
| **Sunspot number (SSN)** | SILSO / SWPC | Correlates with SFI; SSN ≈ 1.14·SFI − 73 (rough) |
| **Kp (0–9)** | Planetary geomagnetic | ≥5 = storm: auroral absorption, polar paths die, MW nights degrade |
| **A index** | Daily geomagnetic | <10 quiet, >30 disturbed |
| **X-ray flux (GOES)** | A/B/C/M/X classes | M/X flare = sudden ionospheric disturbance: **dayside SW blackout** for minutes–hours |
| **Solar wind / Bz** | DSCOVR at L1 | Fast wind + southward Bz → geomagnetic storm in hours |
| **Aurora oval (Ovation)** | SWPC | Paths crossing the oval are absorbed/fluttery |

Solar Cycle 25 peaked around 2024–2025; in late 2026 it is declining, so MUFs will slowly drop and
lower SW bands become relatively more important. DX-HQ uses **live** SFI rather than assumptions.

### Simplified model used in DX-HQ (`dxhq/prop/model.py`)
For a transmitter → home path at time *t* and frequency *f*:
1. Great-circle distance *d*, bearing, number of hops *n = ceil(d / 3500 km)*.
2. Solar zenith angle χ at each hop's reflection point (and endpoints).
3. foF2 estimate at each reflection point:
   `foF2 ≈ (4.0 + 0.04·SFI^0.9) · max(cos χ, 0.1)^0.33 · season` (night floor ~ 2.5–4 MHz), then
   **corrected by the nearest live ionosonde** (KC2G) when available.
4. MUF = foF2 × M (M from hop length & layer height via secant law).
5. D-layer absorption ∝ Σ cos(χ)^0.75 · (1 + 0.0037·SSN) / (f + fH)² over sunlit hops.
6. Penalties: Kp on high-latitude paths, X-ray flare on sunlit paths.
7. MW: groundwave from power & distance, skywave gated by path darkness.
8. Score 0–100, combined with transmitter power and **your own log history** (learned correction).

This is intentionally a teaching/planning model, not VOACAP — but it captures the day/night, band,
distance and storm behaviour that matters for a portable receiver.

---

## 4. Data sources

| Data | Source | Notes |
|---|---|---|
| SW broadcast schedules | **EiBi** (eibispace.de) `sked-xNN.csv` | Semicolon-delimited; seasons A (summer) / B (winter); app discovers current file |
| Transmitter sites | EiBi site/transmitter list | Gives lat/lon for distance/bearing |
| SW schedules (alt) | **Aoki / NDXC**, **HFCC** | Optional importers |
| North American MW | **FCC AM Query** (pipe-delimited) | call, freq, power, coords, day/night |
| Other MW | EiBi MW entries, mwlist.org, your own entries | |
| Planetary Kp + forecast | `services.swpc.noaa.gov/products/noaa-planetary-k-index(-forecast).json` | SWPC format changed in 2026 (SCN 26-21) – parsed tolerantly |
| Solar flux | `services.swpc.noaa.gov/json/f107_cm_flux.json`, `solar-radio-flux.json` | |
| X-rays | `services.swpc.noaa.gov/json/goes/primary/xrays-1-day.json` | |
| Solar wind | `services.swpc.noaa.gov/products/solar-wind/plasma-1-day.json`, `mag-1-day.json` | |
| Aurora | `services.swpc.noaa.gov/json/ovation_aurora_latest.json` | |
| Ionosondes | `prop.kc2g.com/api/stations.json` | foF2, MUF(3000), hmF2; polled ≤ every 15 min (author's request) |
| Thunderstorm / QRN risk | Open-Meteo (`api.open-meteo.com`) CAPE + weather code | No key |
| Address → coordinates | Nominatim (OpenStreetMap) | Only when you press Search |
| Map | Natural Earth 50m borders, states, populated places | Bundled offline |

---

## 5. Antenna & station improvements (bigger gains than any filter)

1. **Random-wire length for a 9:1 unun** – avoid half-wave resonances on bands you care about.
   Common non-resonant lengths: **29, 35.5, 41, 58, 71, 84 ft**. Longer helps MW/low SW.
2. **Common-mode choke at the radio end** (8–12 turns of coax through a type-31/43 ferrite, or clip-ons).
   Near a house (or in an attic) surrounded by wiring, noise riding the coax shield is usually the #1 problem.
3. **Ground / counterpoise** on the unun's ground terminal (a wire run along the floor or ground, or to a ground rod outside).
4. **Keep the wire away from mains wiring, LED lights, routers, solar inverters** and run it as high/straight as possible.
5. **DX/Local + RF gain** – a long wire can overload a portable at night ("mush", stations appearing everywhere).
6. **Ground-loop isolator** on the 3.5 mm cable into the PC if you hear hum only when connected.
7. **Noise hunting** – run DX-HQ's noise floor meter on an empty frequency and switch breakers/devices off one by one.
8. **MW via the ferrite bar** – rotate the radio: turn broadside for peak, end-on to null an interfering station. The Coach includes a guided 360° sweep.
9. **Lightning safety** – disconnect the coax (or use a grounded lightning arrestor) during storms.

---

## 6. Logging conventions
- **SINPO**: Signal, Interference, Noise, Propagation (fading), Overall — each 1 (bad) to 5 (excellent).
- **SIO**: simpler Signal / Interference / Overall.
- Times always in **UTC**; schedules use UTC.
- Station ID tips: listen at the top of the hour; interval signals; language; check schedules for *who is on that frequency at that UTC* and whether the path is plausible (DX-HQ ranks candidates this way).
