// About DX-HQ: credits and license (shown in SYSTEM tab and the ABOUT button modal).
export const VERSION = '1.0.0';

export function aboutHTML() {
  return `
  <div class="row wrap" style="align-items:flex-start;gap:24px">
    <div style="min-width:260px">
      <div class="row" style="gap:12px"><img src="/static/dxhq-256.png" width="64" height="64" alt="">
        <div><div style="font-family:var(--logo-font);font-size:46px;line-height:.9;letter-spacing:.06em" class="g">DX-HQ</div>
        <div class="a" style="letter-spacing:.2em">DX HEADQUARTERS</div></div></div>
      <div class="dim small" style="margin-top:4px">Shortwave &amp; mediumwave reception, logging and propagation ops · v${VERSION}</div>
      <div style="margin-top:12px">Created by <b class="c">Jeremy Riel</b></div>
      <div class="small" style="margin-top:4px">Copyright © 2026 Jeremy Riel</div>
      <div class="small" style="margin-top:8px">Released as open source under the <b class="g">MIT License</b>.</div>
      <div class="small"><a href="https://github.com/jeremyriel/dx-hq" target="_blank" rel="noopener">github.com/jeremyriel/dx-hq</a></div>
    </div>
    <div class="grow small" style="min-width:300px">
      <h4>MIT LICENSE</h4>
      <div class="dim" style="line-height:1.5">Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
      documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use,
      copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is
      furnished to do so, subject to the conditions in the LICENSE file. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.</div>
      <h4 style="margin-top:10px">DATA &amp; LIBRARY CREDITS</h4>
      <div class="dim" style="line-height:1.5">
        Broadcast schedules: EiBi (eibispace.de) · North American AM: FCC AM Query ·
        Space weather: NOAA Space Weather Prediction Center · Ionosondes: GIRO via prop.kc2g.com ·
        Solar imagery: NASA SDO/AIA · Weather: Open-Meteo · Geocoding: OpenStreetMap Nominatim ·
        Map data: Natural Earth / world-atlas · Visualization: D3.js, topojson-client ·
        Speech-to-text: OpenAI Whisper via faster-whisper / mlx-whisper · Local AI: Ollama ·
        Backend: FastAPI, NumPy, SciPy, SQLModel, sounddevice · Speech detector: Silero VAD · Neural denoiser: GTCRN ·
        Fonts (SIL OFL): VT323, JetBrains Mono, Share Tech Mono, Oxanium, Nova Mono, Stardos Stencil, Anonymous Pro, Orbitron, Azeret Mono.</div>
      <div class="dim tiny" style="margin-top:8px">Propagation predictions are a simplified teaching model, not VOACAP. Third-party data remains subject to its providers' terms.</div>
    </div>
  </div>`;
}
