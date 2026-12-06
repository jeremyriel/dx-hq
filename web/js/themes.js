// Theme picker: a live sample card per theme (rendered with that theme's own variables), click to apply.
import { $$, THEMES, applyTheme, fmt, toast } from './core.js';

const MARK = `<svg viewBox="0 0 64 64" class="tmark"><circle cx="32" cy="32" r="28" style="fill:none;stroke:var(--grn);stroke-width:2.5"/>
  <circle cx="32" cy="32" r="18" style="fill:none;stroke:var(--grn);stroke-width:1.2;opacity:.55"/>
  <path d="M32 32 L32 4 A28 28 0 0 1 56.2 18 Z" style="fill:var(--grn);opacity:.28"/>
  <line x1="32" y1="32" x2="56.2" y2="18" style="stroke:var(--grn);stroke-width:2.5"/>
  <circle cx="44" cy="40" r="3" style="fill:var(--cyan)"/><circle cx="20" cy="22" r="2" style="fill:var(--mag)"/></svg>`;

function wfCells(theme) {
  // read this theme's waterfall ramp from a probe element carrying data-theme
  const probe = document.createElement('div');
  probe.dataset.theme = theme; probe.style.display = 'none';
  document.body.appendChild(probe);
  const ramp = getComputedStyle(probe).getPropertyValue('--wf').split(',').map(s => s.trim()).filter(Boolean);
  probe.remove();
  const col = d3.scaleSequential(d3.interpolateRgbBasis(ramp)).domain([0, 1]);
  let s = '', r = 7 + theme.length;
  const rnd = () => (r = (r * 9301 + 49297) % 233280) / 233280;
  for (let y = 0; y < 7; y++) for (let x = 0; x < 40; x++) {
    const d = Math.min(Math.abs(x - 12 - y * .3), Math.abs(x - 28 + y * .2) * 1.3);
    const v = Math.min(1, Math.max(0, 1 - d / 3.2) * .85 + rnd() * .3);
    s += `<i style="background:${col(v)}"></i>`;
  }
  return s;
}

export function themePicker(el) {
  const cur = document.documentElement.dataset.theme || 'classic';
  el.innerHTML = Object.entries(THEMES).map(([k, t]) => `
    <button class="themecard ${k === cur ? 'cur' : ''}" data-theme-pick="${k}" data-theme="${k}">
      <div class="tc-top">${MARK}<div><div class="tc-word">DX-HQ</div><div class="tc-tag">DX HEADQUARTERS // SW·MW</div></div></div>
      <div class="tc-tabs"><b class="on">RECEIVE</b><b>LOG</b><b>MAP</b><b>SKY</b></div>
      <div class="tc-body">
        <div class="tc-panel"><h5>WATERFALL · 49 m</h5><div class="tc-wf scanfx">${wfCells(k)}</div></div>
        <div class="tc-panel"><h5>TUNED</h5><div class="tc-freq scanfx">5 950 <small>kHz</small></div>
          <div class="tc-line">Radio Taiwan Intl <span class="g">78%</span></div>
          <div class="tc-line"><span class="a">M1.4</span> · <span class="c">Kp 3</span> · <span class="r">ALERT</span></div></div>
      </div>
      <div class="tc-name">${fmt.esc(t.title)} ${k === cur ? '<span class="tc-cur">● IN USE</span>' : ''}</div>
      <div class="tc-desc">${fmt.esc(t.desc)}</div>
    </button>`).join('');
  $$('[data-theme-pick]', el).forEach(b => b.onclick = () => {
    applyTheme(b.dataset.themePick);
    toast(`Theme: ${THEMES[b.dataset.themePick].title}`, 'ok');
    themePicker(el);
  });
}
