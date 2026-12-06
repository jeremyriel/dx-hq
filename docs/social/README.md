# DX-HQ social sharing kit

Ready-made cards, alt text, post copy and link-preview metadata. All cards use the brand radar mark and the VT323
wordmark, with real app screenshots from the demo station. Regenerate them with `python tools/make_social.py`
(source: [`docs/branding/social.html`](../branding/social.html)).

## Cards

| Card | Size | Use it for |
|---|---|---|
| <img src="dxhq-og-1200x630.png" width="300"> | **1200×630** · [dxhq-og-1200x630.png](dxhq-og-1200x630.png) | Link previews: X/Twitter (large card), Facebook, LinkedIn, Discord, Slack, Reddit, iMessage, WhatsApp |
| <img src="dxhq-github-1280x640.png" width="300"> | **1280×640** · [dxhq-github-1280x640.png](dxhq-github-1280x640.png) | GitHub repository social preview (see below) |
| <img src="dxhq-square-1080x1080.png" width="200"> | **1080×1080** · [dxhq-square-1080x1080.png](dxhq-square-1080x1080.png) | Instagram, Mastodon, Bluesky and Facebook feed posts, forum avatars/threads |
| <img src="dxhq-story-1080x1920.png" width="140"> | **1080×1920** · [dxhq-story-1080x1920.png](dxhq-story-1080x1920.png) | Instagram / Facebook stories, TikTok and YouTube Shorts covers |

Each PNG also carries embedded text metadata (iTXt: Title, Description, Author, Copyright, Source URL,
Keywords), so the details travel with the file.

### Alt text (paste into the image description field)

> DX-HQ logo: a green radar scope with a sweeping beam next to the pixel-style wordmark "DX-HQ", subtitled "DX
> Headquarters // SW · MW". Beside it, screenshots of the app: a world map with great-circle lines from Chicago to
> logged radio stations, and a live audio console with a spectrum, colourful waterfalls and a signal-quality gauge.
> Text: "Your shortwave & AM listening headquarters", "Free & open source, runs locally, Windows · macOS · Linux,
> any radio."

## Post copy

**One-liner (X / Bluesky / Mastodon, under 280 characters)**
> 📻 DX-HQ: a free, open-source listening HQ for shortwave & AM radio. It cleans up the audio live, identifies what
> you're hearing, logs every catch with full conditions and maps it. Works with any radio. Runs locally.
> github.com/jeremyriel/dx-hq #shortwave #SWL #DXing

**Short (Facebook / LinkedIn / Discord)**
> Meet **DX-HQ**, a free, open-source app for shortwave and medium-wave (AM) listeners. Plug your radio's audio into
> your computer and DX-HQ:
> - cleans out hiss, hum, whistles and static crashes in real time;
> - tells you which stations are likely on the air right now, and identifies what you hear;
> - logs each catch with SINPO, a recording and the full space-weather and ionosphere conditions;
> - draws great-circle traces to everything you've heard;
> - coaches you on which control on *your* radio to turn.
>
> Works with portables, communications receivers and SDRs. Everything runs on your own machine, with optional
> local AI for transcripts and language ID. Windows, macOS and Linux.
> 👉 github.com/jeremyriel/dx-hq

**Long (Reddit r/shortwave, r/amateurradio, r/RTLSDR, forums)**
> **I built DX-HQ, a free "mission control" for shortwave and AM DXing, and it's open source**
>
> It started as a way to learn propagation and keep a better log, and turned into a full listening headquarters:
> - **RECEIVE**: live spectrum plus raw and cleaned waterfalls, and a self-tuning filter rack (hum/buzz,
>   USB-whine and heterodyne notches, crash repair, speech-aware noise reduction, an optional neural denoiser).
>   Flip RAW/PROCESSED with the space bar.
> - **IDENTIFY**: ranks every scheduled broadcast on the frequency by a propagation model that uses live solar
>   flux, Kp, X-rays and real ionosonde data. Optional local Whisper language ID re-ranks the candidates.
> - **LOG**: SINPO, ID confidence, recordings with transcripts, and a 30-second signal capture. Every entry stores
>   a full snapshot (space weather, ionosphere, weather at both ends, path prediction, your radio's settings).
>   CSV and JSONL export.
> - **MAP / SKYWATCH / LAB**: great-circle traces, greyline, aurora oval, the live Sun from NASA SDO, and an animated
>   ray-trace of any path.
> - **DATABASE / MISSIONS**: about 25k schedules from EiBi, HFCC, Aoki/NDXC and FCC, merged, ranked by your chance of hearing them in the next
>   hours, re-check reminders and a wishlist.
>
> It's radio-agnostic: you tick which controls your receiver has, and the coach only suggests those. It runs
> 100% locally, and there's a demo station if you want to look around first.
> Screenshots and install guide: github.com/jeremyriel/dx-hq. Feedback welcome!

**Hashtags**: `#shortwave #SWL #DXing #DX #AMradio #mediumwave #MWDX #radio #ham #hamradio #SDR #RTLSDR #propagation
#spaceweather #opensource`

## Link-preview metadata (for a project website or GitHub Pages)

```html
<title>DX-HQ: DX Headquarters for shortwave & AM radio</title>
<meta name="description" content="Free, open-source listening headquarters for shortwave and AM radio: live audio cleanup, station identification, logging with full conditions, great-circle map, space weather and a coach for your own radio. Windows, macOS, Linux.">
<meta name="theme-color" content="#03070b">
<!-- Open Graph (Facebook, LinkedIn, Discord, Slack, iMessage) -->
<meta property="og:type" content="website">
<meta property="og:site_name" content="DX-HQ">
<meta property="og:title" content="DX-HQ: your shortwave & AM listening headquarters">
<meta property="og:description" content="Clean up the audio, identify what you hear, log every catch with full conditions and see it on the map. Free, open source, runs locally, any radio.">
<meta property="og:url" content="https://github.com/jeremyriel/dx-hq">
<meta property="og:image" content="https://raw.githubusercontent.com/jeremyriel/dx-hq/main/docs/social/dxhq-og-1200x630.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="DX-HQ radar logo and wordmark with screenshots of the map and live audio console">
<!-- X / Twitter -->
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="DX-HQ: your shortwave & AM listening headquarters">
<meta name="twitter:description" content="Live audio cleanup, station ID, rich logging, great-circle map and space weather. Free, open source, runs locally.">
<meta name="twitter:image" content="https://raw.githubusercontent.com/jeremyriel/dx-hq/main/docs/social/dxhq-og-1200x630.png">
<meta name="twitter:image:alt" content="DX-HQ radar logo and wordmark with screenshots of the map and live audio console">
```

The `raw.githubusercontent.com` image URLs work once the repository is public.

## GitHub repository social preview

GitHub uses this image when the repo link is shared. It can only be set in the web UI:
1. Open the repository → **Settings** → **General**.
2. Under **Social preview**, click **Edit** → **Upload an image…** and choose
   [`dxhq-github-1280x640.png`](dxhq-github-1280x640.png).

## Repository topics (Settings → About → Topics)

`shortwave` `swl` `dxing` `am-radio` `mediumwave` `radio` `sdr` `propagation` `space-weather` `ham-radio`
`audio-processing` `fastapi` `d3js` `whisper` `local-first`
