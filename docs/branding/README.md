# DX-HQ brand sheet

<p align="center"><img src="../../web/dxhq-256.png" width="128" alt="DX-HQ radar mark"></p>

Chosen from the 30 concepts in [concepts.html](concepts.html) (open it in a browser):

| Element | Choice |
|---|---|
| **Logo mark** | Concept #2 radar: outer ring, two range rings, a sweep wedge from 12 o'clock to the beam, a cyan and a magenta contact |
| **Wordmark** | "DX-HQ" in **VT323** (concept #1), always, in every theme |
| **Default look** | Concept #2 "HQ CLASSIC+" = the CLASSIC theme, with a richer waterfall colour ramp and scanlines on readouts and graphs |
| **Selectable themes** | PHOSPHOR (#1), MODERN (#23), TACTICAL (#14), DEEP SPACE (#17) |

## CLASSIC palette

| Role | Hex | Use |
|---|---|---|
| bg | `#03070b` | page background |
| panel | `#081620` | panels |
| line | `#12394a` / `#1d5a70` | borders, grid |
| **green** (primary) | `#39ff8f` | logo, active tab, good values, cleaned audio |
| cyan | `#2de2ff` | headings, links, radio-in trace |
| amber | `#ffb627` | warnings, clocks, highlights |
| red | `#ff3b4e` | errors, closed paths |
| magenta | `#ff4fd8` | hum, music, high SW |
| text | `#b8e6f0` / dim `#5f8b99` | body text |
| waterfall ramp | `#000306 → #050c3a → #1c1470 → #0a5a9a → #12b6d8 → #39ff8f → #d4ff3a → #ffb627 → #ff3b4e → #ffe9f0` | quiet → loud |

Every theme is a `[data-theme]` block of the same custom properties in `web/css/hud.css`. Canvas and SVG code
reads them through `tc()` in `web/js/core.js`, so a theme recolours everything, maps and waterfalls included.

## Typography

| Theme | Headings / big numbers | Text and data |
|---|---|---|
| CLASSIC | JetBrains Mono 700 | JetBrains Mono |
| PHOSPHOR | VT323 | Share Tech Mono |
| MODERN | Oxanium 700 | Nova Mono |
| TACTICAL | Stardos Stencil 700 | Anonymous Pro |
| DEEP SPACE | Orbitron 700 | Azeret Mono |

All fonts are bundled from Google Fonts' GitHub (SIL Open Font License 1.1); see [web/fonts](../../web/fonts/README.md).
Display faces are used only for headings and large numbers, so long text stays readable.

## Icons

`tools/make_icon.py` renders the mark (numpy only) into `web/dxhq-256.png`, `web/dxhq-512.png` (page,
app-window and manifest icons) and `dxhq.ico` (Windows shortcuts, 16–256 px). Small sizes use thicker strokes and
drop the inner rings.

## README banner and social cards

- `docs/img/banner.png`: the rounded black README banner (`tools/make_banner.py`, source `banner.html`).
- `docs/social/`: sharing cards for link previews, GitHub, square feeds and stories, with alt text, post copy,
  hashtags and Open Graph / Twitter meta tags ([share kit](../social/README.md); `tools/make_social.py`, source
  `social.html`).
