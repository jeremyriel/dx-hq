# Local AI in DX-HQ

DX-HQ works fully **without** AI. The optional models add transcription, language identification, a neural
denoiser and plain-English explanations. **Everything runs on your own computer**: no account, no cloud, no audio
leaves the machine.

<p align="center"><img src="img/system-ai.png" width="100%" alt="SYSTEM → AI SETUP"></p>

## What each model does

| Model | Size | Used for | Where |
|---|---|---|---|
| **Silero VAD** (speech detector) | bundled, no download | Knows when someone is talking, so noise reduction learns the hiss in the pauses and the leveler never turns pauses up | Filter rack, SQI, SIGNAL HUNT |
| **GTCRN** neural noise reducer (MIT) | 0.5 MB | AI denoiser for weak, noisy speech (NEURAL NR module) | Filter rack |
| **Whisper** speech-to-text (faster-whisper / MLX) | 75 MB – 1.6 GB | TRANSCRIBE recordings, detect the language (🗣 LANGUAGE re-ranks IDENTIFY candidates) | LOG, RECEIVE |
| **Whisper tiny** for AI EAR (optional) | 75 MB | Every ~25 s checks whether processed audio is more intelligible than raw; the verdict teaches the learner | RECEIVE (AI EAR toggle) |
| **Ollama** + a small language model (optional) | 1.3 – 4.9 GB | Tonight's briefing (SKYWATCH), "AI READ" of the signal (COACH), "explain more" tooltips | SKYWATCH, RECEIVE, tooltips |

## Tiers: chosen for your machine

**SYSTEM → AI SETUP** (also step 6 of the first-time setup) scans the computer's CPU, RAM, GPU and VRAM, Apple
Silicon, free disk and installed packages, and recommends a tier:

| Tier | When it's recommended | Whisper | Ollama model |
|---|---|---|---|
| **LITE** | under 12 GB RAM and no usable GPU | `base` (≈145 MB) | `llama3.2:1b` (≈1.3 GB) |
| **STANDARD** | 12 GB RAM or more | `small` (≈480 MB) | `llama3.2:3b` (≈2.0 GB) |
| **POWER** | NVIDIA with ≥ 6 GB VRAM, or Apple Silicon with ≥ 16 GB | `large-v3-turbo` (≈1.6 GB; MLX on Mac) | `llama3.1:8b` (≈4.9 GB) |

- Click any tier to see its models.
- **USE … SETTINGS** writes the tier's choices into SYSTEM → AI / OLLAMA.
- Each model has its own **GET** button. It shows the source (Hugging Face, GitHub, Ollama library) and the size
  first, and nothing downloads until you confirm. Progress bars show the download, and you can keep using DX-HQ
  meanwhile.

## Ollama

[Ollama](https://ollama.com) is a free app that runs language models locally.

1. Install it from [ollama.com/download](https://ollama.com/download) and start it (it runs in the background on
   port 11434).
2. Press **RESCAN** in AI SETUP, then **GET** next to the Ollama model.
3. Ollama can run on **another computer** (e.g. a desktop with a GPU): start it there with
   `OLLAMA_HOST=0.0.0.0 ollama serve` and put `http://that-computer:11434` in SYSTEM → AI / OLLAMA → OLLAMA HOST.

DX-HQ tells the assistant about **your** setup (radio model and kind, antenna and the controls you allow) so its
suggestions fit your receiver.

## Acceleration

- **Apple Silicon:** the launcher installs `mlx-whisper`. Transcription runs on the Metal GPU, and Ollama uses
  Metal too.
- **NVIDIA:** install the driver; the launcher then adds the CUDA runtime for faster-whisper. If the hardware panel
  says *"CUDA libraries are not usable"*, press **INSTALL** next to that recommendation and restart DX-HQ.
- **CPU:** Whisper uses int8. `base` and `small` transcribe a 12-second clip in a few seconds on a modern 4-core
  CPU.

## Privacy and storage

- Audio, transcripts and prompts never leave the computer. Ollama talks to DX-HQ over `localhost` (or the host you
  set).
- Downloaded models are cached in standard places:
  - Whisper: the Hugging Face cache (`~/.cache/huggingface`);
  - GTCRN: `data/models/`;
  - Ollama: its own folder.
- To free space, delete the Hugging Face cache folder for a model, use **REMOVE MODEL** for GTCRN, or run
  `ollama rm <model>`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Speech-to-text not installed" | AI SETUP → INSTALL (installs faster-whisper), then restart |
| Transcription is slow | Choose a smaller Whisper model (SYSTEM → AI / OLLAMA → WHISPER MODEL), or enable CUDA / MLX |
| NEURAL NR says "too slow for this CPU" | It turns itself off when it can't keep up in real time. Spectral NR still works. Switch NEURAL NR on manually to retry |
| "Ollama not reachable" | Start the Ollama app; check the host address; `ollama list` should show your model |
| AI EAR does nothing | It only runs when speech is present for ≥30% of the time, every ~25 s. Needs Whisper tiny (GET it in AI SETUP) |
